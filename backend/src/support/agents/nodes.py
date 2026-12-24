"""The graph's nodes: the agent step, the tool runner, the gate, the router and the handoff
node (D6, D7, D14; M4 plan, Tasks 4 and 5).

A turn runs agent_step, then run_tools, then agent_step again, until agent_step sets a
reply. The gate runs first and can end the turn before any agent speaks. In the router
graph the router picks the agent, or the handoff node ends the turn. Every message is
saved to log.messages as it's produced, so a turn that crashes still leaves its log.

Nodes never name a provider (D8 tightening 1): they call the ChatClient they're given.
`support.llm.client` loads the provider packages, so it's imported for type checking only.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict, get_args

import psycopg
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import tool_call
from langchain_core.tools import BaseTool

from support.agents.failures import failed_turns, open_handoff
from support.agents.memory import to_row
from support.agents.reply_text import contains_code, customer_text
from support.agents.spec import ALLOWED, FALLBACK_SCOPE_RULE, load_prompt
from support.db.messages import Agent, append_message
from support.tools.consent import asks, held_back
from support.tools.context import ToolContext
from support.tools.dispatch import run_tool
from support.tools.schemas import HandoffReason, as_langchain_tools

if TYPE_CHECKING:
    from support.llm.client import Reply

logger = logging.getLogger(__name__)

# Decision 4: at most 6 model calls per agent per customer turn; LangGraph's recursion
# limit is a backstop for a bug in the graph's edges.
MAX_MODEL_CALLS_PER_TURN = 6
RECURSION_LIMIT = 20

# Decision 10: a code-written handoff summary keeps the newest 1,000 characters.
CODE_SUMMARY_CHARS = 1000

Outcome = Literal["replied", "handoff", "step_limit", "provider_error", "closed"]
Specialist = Literal["orders", "refunds", "single"]
# The router's labels (decision 1). The last three go to the handoff node, as the reason.
Route = Literal["orders", "refunds", "technical", "complaint", "human_requested"]

# Decision 10, wording approved by the owner on 7 Dec 2026 (M4 plan, Task 3 Step 3). Staff can
# review a handoff but can't reply or contact anyone, so the handoff replies say so (D28).
_DEMO_ENDS = " This demo ends at the handoff: no one will reply or get in touch."
FIXED_REPLIES: dict[str, str] = {
    "handoff": "I've passed this to our support team for review (reference {handoff_id})."
    + _DEMO_ENDS,
    "two_failed": "I couldn't sort this out here, so I've passed it to our support team"
    " for review (reference {handoff_id})." + _DEMO_ENDS,
    "closed": "This conversation is with our support team for review (reference {handoff_id})."
    + _DEMO_ENDS,
    "step_limit": "Sorry, I couldn't finish that. Please try again, or ask to talk to a person.",
    "provider_error": "Sorry, something went wrong on our side. Please try again in a minute.",
    "empty": "Sorry, I don't have an answer for that. Could you ask again in a different way?",
    "scope": "I can only help with Neel Dhaga orders, refunds and exchanges. What do you need?",
}

# A reply that says a request was made, and what code adds if none was (D34).
_SAYS_IT_IS_DONE = re.compile(
    r"\b(submitted|requested|booked)\b|\b(submit|request|book)\s+(ho|kar)\s+(ga|di|li)\w*", re.I
)
NOTHING_REQUESTED = "Please note: no refund or exchange has been requested in this chat."


@dataclass(frozen=True)
class PendingCall:
    """One call from the last assistant message, waiting for run_tools."""

    call_id: str  # the ID its ToolMessage answers; unique within the message
    name: Any  # the raw name and arguments, as the model sent them: run_tool logs these
    args: Any
    shown_name: str  # the name on the call in the kept message
    message_id: int  # the log.messages row of the assistant message


class TurnState(TypedDict):
    messages: list[BaseMessage]  # the history the model sees; the system prompt is added per call
    agent: Agent | None
    model_calls: int  # this agent's calls in this turn (decision 4)
    outcome: Outcome | None
    reply: str | None  # set when the turn ends: what the customer sees
    pending: list[PendingCall]
    route: Route | None  # the router's pick; None in the single-agent graph


class ModelClient(Protocol):
    """What the nodes need from support.llm.client.ChatClient: one model call."""

    def invoke(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        *,
        force: str | None = None,
        fallback_rule: str | None = None,
    ) -> Reply: ...


@dataclass(frozen=True)
class TurnDeps:
    conn: psycopg.Connection
    client: ModelClient
    customer_id: int
    conversation_id: int
    turn: int
    now: datetime  # the store clock (M3 decision 1)


def new_turn_state(messages: Sequence[BaseMessage]) -> TurnState:
    return TurnState(
        messages=list(messages),
        agent=None,
        model_calls=0,
        outcome=None,
        reply=None,
        pending=[],
        route=None,
    )


def route_from_text(text: str) -> Route:
    """The router's label (decision 1): exactly one distinct label word is the route; none
    or several means `orders`, whose tools move no money and which can hand off."""
    words = set(re.findall(r"[a-z_]+", text.lower()))
    found = [route for route in get_args(Route) if route in words]
    return found[0] if len(found) == 1 else "orders"


def router_step(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """One model call with no tools; it sees only the customer's and the assistant's text.

    The raw reply is saved as a system row, so a wrong route can be traced. A provider
    error ends the turn. The router's call isn't counted in `model_calls` (decision 4).
    """
    history = [m for m in map(_text_only, state["messages"]) if m is not None]
    prompt = SystemMessage(load_prompt("router").text)
    result = deps.client.invoke([prompt, *history], [])
    if result.message is None:
        return _finish(deps, state, "router", "provider_error", FIXED_REPLIES["provider_error"])
    raw = result.message.text
    _save(deps, SystemMessage(raw), "router")
    return {"route": route_from_text(raw)}


def handoff_step(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """The router's technical, complaint and human_requested routes: code makes the handoff,
    with the route as its reason, and the customer gets the fixed reply (decision 10)."""
    route = state["route"]
    assert route in ("technical", "complaint", "human_requested"), route
    handoff_id = code_handoff(deps, state["messages"], HandoffReason(route))
    reply = FIXED_REPLIES["handoff"].format(handoff_id=handoff_id)
    return _finish(deps, state, "handoff", "handoff", reply)


def agent_step(deps: TurnDeps, state: TurnState, agent: Specialist) -> dict[str, Any]:
    """One model call with the agent's prompt and allowed tools.

    Ends the turn (sets `reply`) on a reply with no tool calls, at the step limit, or on a
    provider error. After a handoff the call has no tools: the model only writes the reply.
    """
    calls = state["model_calls"]
    handed_off = state["outcome"] == "handoff"
    if calls >= MAX_MODEL_CALLS_PER_TURN:  # strict: never a 7th call, even after a handoff
        if handed_off:
            return _finish(deps, state, agent, "handoff", _handoff_reply(deps, "handoff"))
        return _finish(deps, state, agent, "step_limit", FIXED_REPLIES["step_limit"])
    tools = [] if handed_off else as_langchain_tools(ALLOWED[agent])
    prompt = SystemMessage(load_prompt(agent).text)
    result = deps.client.invoke(
        [prompt, *state["messages"]], tools, fallback_rule=FALLBACK_SCOPE_RULE
    )
    counted: dict[str, Any] = {"agent": agent, "model_calls": calls + 1}
    message = result.message
    if message is None:
        if handed_off:  # the handoff stands; only the model's reply failed
            return counted | _finish(deps, state, agent, "handoff", _handoff_reply(deps, "handoff"))
        return counted | _finish(
            deps, state, agent, "provider_error", FIXED_REPLIES["provider_error"]
        )
    if handed_off or not (message.tool_calls or message.invalid_tool_calls):
        text = customer_text(message).strip()
        if text != message.text.strip():
            logger.warning("reasoning withheld from a reply by %s", agent)  # never the text
        if contains_code(text):
            logger.warning("code withheld from a reply by %s", agent)
            text = "" if handed_off else FIXED_REPLIES["scope"]
        if not handed_off and _SAYS_IT_IS_DONE.search(text) and not _saw_a_request(deps):
            logger.warning("%s said a request was made, but there is none", agent)
            text = f"{text}\n\n{NOTHING_REQUESTED}"
        if handed_off:
            return counted | _finish(
                deps, state, agent, "handoff", text or _handoff_reply(deps, "handoff")
            )
        return counted | _finish(deps, state, agent, "replied", text or FIXED_REPLIES["empty"])
    kept, pending = _save_calls(deps, message, agent, f"{deps.turn}-{calls + 1}")
    return counted | {"messages": [*state["messages"], kept], "pending": pending}


def run_tools(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """Run the last assistant message's calls one after another, in the model's order.

    Each result is saved as a ToolMessage. A create_handoff that succeeds sets the outcome
    to `handoff`; the agent's next step only writes the reply.

    A refund or an exchange the customer hasn't agreed to ends the turn with code's own
    question (D33). The model doesn't write it: it has just skipped that step, and it could
    say the request was made.
    """
    agent = state["agent"]
    assert agent is not None, "run_tools runs only after an agent step"
    messages = list(state["messages"])
    outcome = state["outcome"]
    held = False
    for call in state["pending"]:
        # After a handoff a human owns the conversation (decision 9): any later call in the
        # same message is refused as not_allowed, still logged and answered.
        allowed = frozenset() if outcome == "handoff" else ALLOWED[agent]
        result = run_tool(
            _ctx(deps),
            _tool_name(call.name),
            call.args,
            allowed=allowed,
            message_id=call.message_id,
        )
        messages.append(_answer(deps, call, result, agent))
        if _tool_name(call.name) == "create_handoff" and "error" not in result:
            outcome = "handoff"
        held = held or "needs_confirmation" in result
    # Read back from the log: the next turn checks the yes against these same rows (D34).
    waiting = held_back(deps.conn, deps.conversation_id, deps.turn) if held else ()
    if waiting and outcome != "handoff":
        text = "\n\n".join([*_made_this_turn(deps), asks(waiting)])
        return _finish(deps, {**state, "messages": messages}, agent, "replied", text)
    return {"messages": messages, "pending": [], "outcome": outcome}


def _saw_a_request(deps: TurnDeps) -> bool:
    """Whether any tool in this chat made, returned or mentioned a refund request or exchange."""
    row = deps.conn.execute(
        "SELECT EXISTS (SELECT 1 FROM log.tool_calls WHERE conversation_id = %s AND result::text"
        """ ~ '"created": true|"request_id"|"new_size"|"already_(requested|exchanged)"')""",
        (deps.conversation_id,),
    ).fetchone()
    return bool(row and row[0])


def _made_this_turn(deps: TurnDeps) -> list[str]:
    """What this turn did create, so code's question doesn't hide it."""
    rows = deps.conn.execute(
        "SELECT tool_name, args->>'order_id' FROM log.tool_calls WHERE conversation_id = %s"
        " AND turn = %s AND result->>'created' = 'true' ORDER BY id",
        (deps.conversation_id, deps.turn),
    ).fetchall()
    return [
        f"Your refund request for order {order_id} has been submitted for approval."
        if tool == "request_refund"
        else f"Your exchange for order {order_id} is booked."
        for tool, order_id in rows
    ]


def gate(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """Before any agent: a closed conversation gets the fixed reply with no model call
    (decision 9); two failed turns get the forced handoff (D14, decisions 5 and 6)."""
    handoff_id = open_handoff(deps.conn, deps.conversation_id)
    if handoff_id is not None:
        reply = FIXED_REPLIES["closed"].format(handoff_id=handoff_id)
        return _finish(deps, state, "gate", "closed", reply)
    if failed_turns(deps.conn, deps.conversation_id) < 2:
        return {}
    return _forced_handoff(deps, state)


def code_handoff(deps: TurnDeps, messages: Sequence[BaseMessage], reason: HandoffReason) -> str:
    """create_handoff made by code, with a code-written summary (decision 10). Returns the
    handoff's ID. It goes through run_tool, so it's checked and logged like any call."""
    said = "\n".join(m.text for m in messages if isinstance(m, HumanMessage))
    summary = f"Routed as {reason.value}. Customer said: {said[-CODE_SUMMARY_CHARS:]}"
    result = run_tool(
        _ctx(deps),
        "create_handoff",
        {"reason": reason.value, "summary": summary},
        allowed={"create_handoff"},
        from_model=False,
    )
    if "error" in result:
        raise RuntimeError(f"code's own handoff failed: {result['error']}")
    return str(result["handoff_id"])


def _forced_handoff(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    """The model must call create_handoff; code sets the reason to two_failed (D14).

    If the model makes no usable call, or its call fails, or the provider fails, code makes
    the handoff itself (decision 6). The baseline's prompt is used in both architectures, so
    the forced handoff is the same in both (D14).

    This is the way to a human, so it doesn't depend on the provider: a provider error that
    raises (a bad request, a bad key) also ends in code's handoff (M4 review, Important 1).
    A database error still raises: a request that couldn't be logged must not pass as done.
    """
    prompt = SystemMessage(load_prompt("single").text)
    tools = as_langchain_tools(["create_handoff"])
    message: AIMessage | None
    try:
        result = deps.client.invoke([prompt, *state["messages"]], tools, force="create_handoff")
        message = result.message
    except psycopg.Error:
        raise
    except Exception:  # any provider failure: code's handoff below
        message = None
    messages = list(state["messages"])
    handoff_id: str | None = None
    if message is not None and (message.tool_calls or message.invalid_tool_calls):
        kept, pending = _save_calls(deps, message, "gate", f"{deps.turn}-gate")
        messages.append(kept)
        for call in pending:
            name, args, from_model = _tool_name(call.name), call.args, True
            if handoff_id is None and name == "create_handoff" and isinstance(args, dict):
                # The model's summary, code's reason: the model's own reason is not used.
                args, from_model = {"reason": "two_failed", "summary": args.get("summary")}, False
            done = run_tool(
                _ctx(deps),
                name,
                args,
                allowed=ALLOWED["gate"] if handoff_id is None else frozenset(),
                message_id=call.message_id,
                from_model=from_model,
            )
            messages.append(_answer(deps, call, done, "gate"))
            if not from_model and "error" not in done:
                handoff_id = str(done["handoff_id"])
    if handoff_id is None:
        handoff_id = code_handoff(deps, state["messages"], HandoffReason.TWO_FAILED)
    reply = FIXED_REPLIES["two_failed"].format(handoff_id=handoff_id)
    return _finish(deps, {**state, "messages": messages}, "gate", "handoff", reply)


def _save_calls(
    deps: TurnDeps, reply: AIMessage, agent: Agent, tag: str
) -> tuple[AIMessage, list[PendingCall]]:
    """Save a reply with tool calls; return it as kept in the state, and its calls to run.

    Every call gets its own ToolMessage, so the kept message has one valid-shaped call per
    call made, each with a unique ID (M1 review item 3). A missing or repeated ID gets a
    generated one; an invalid call becomes a call with `{}` arguments, and its raw name and
    arguments go to run_tool, which logs them. The row keeps the invalid calls as received
    (M1 review item 2); the kept message drops them, so no provider sees an ID-less call.
    The reply is copied, not rebuilt, so provider data such as Gemini's thought signatures
    stays with it. Text beside the calls is dropped: it isn't a reply, it can be leaked
    reasoning (D30), and the chat page shows any assistant text it reads mid-turn.
    """
    calls: list[Any] = []
    raw: list[tuple[str, Any, Any, str]] = []
    used: set[str] = set()
    provided = {c["id"] for c in reply.tool_calls}

    def generated(call_id: str) -> str:
        while call_id in provided:  # the provider's own ID, here or in a later call
            call_id += "-x"
        return call_id

    for i, c in enumerate(reply.tool_calls):
        call_id = c["id"] if c["id"] and c["id"] not in used else generated(f"call-{tag}-{i}")
        used.add(call_id)
        calls.append(tool_call(name=c["name"], args=c["args"], id=call_id))
        raw.append((call_id, c["name"], c["args"], c["name"]))
    for i, c in enumerate(reply.invalid_tool_calls):
        call_id = generated(f"invalid-{tag}-{i}")
        name = c.get("name")
        shown = name if isinstance(name, str) and name else "unknown_tool"
        calls.append(tool_call(name=shown, args={}, id=call_id))
        raw.append((call_id, name, c.get("args"), shown))
    kept = reply.model_copy(update={"tool_calls": calls, "invalid_tool_calls": []})
    if kept.text:
        kept = kept.model_copy(update={"content": ""})
    logged = kept.model_copy(update={"invalid_tool_calls": reply.invalid_tool_calls})
    message_id = _save(deps, logged, agent)
    return kept, [PendingCall(i, n, a, s, message_id) for i, n, a, s in raw]


def _answer(deps: TurnDeps, call: PendingCall, result: dict[str, Any], agent: Agent) -> ToolMessage:
    answer = ToolMessage(
        json.dumps(result, ensure_ascii=False), tool_call_id=call.call_id, name=call.shown_name
    )
    _save(deps, answer, agent)
    return answer


def _finish(
    deps: TurnDeps, state: TurnState, agent: Agent, outcome: Outcome, text: str
) -> dict[str, Any]:
    """End the turn with this reply, saved as the customer sees it."""
    reply = AIMessage(text)
    _save(deps, reply, agent)
    return {
        "agent": agent,
        "messages": [*state["messages"], reply],
        "outcome": outcome,
        "reply": text,
        "pending": [],
    }


def _text_only(message: BaseMessage) -> BaseMessage | None:
    """The router's view of a message: customer text and assistant text, nothing else."""
    if isinstance(message, HumanMessage):
        return message
    if isinstance(message, AIMessage) and message.text.strip():
        return AIMessage(message.text)
    return None


def _handoff_reply(deps: TurnDeps, key: str) -> str:
    handoff_id = open_handoff(deps.conn, deps.conversation_id)
    assert handoff_id is not None, "a handoff reply needs a handoff"
    return FIXED_REPLIES[key].format(handoff_id=handoff_id)


def _tool_name(name: Any) -> str:
    """A tool name as text (M3 Minor 3): None is "", anything else that isn't text is str()."""
    if isinstance(name, str):
        return name
    return "" if name is None else str(name)


def _save(deps: TurnDeps, message: BaseMessage, agent: Agent) -> int:
    return append_message(deps.conn, deps.conversation_id, to_row(message, agent))


def _ctx(deps: TurnDeps) -> ToolContext:
    return ToolContext(deps.conn, deps.customer_id, deps.conversation_id, deps.turn, deps.now)
