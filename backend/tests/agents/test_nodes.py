"""The graph's nodes: the agent step, the tool runner and the gate (D6, D14; M4 plan, Task 4).

Postgres plus ScriptedChatModel; no network (D12). The nodes are called directly here,
in the loop the graph will run: agent_step until it sets a reply, run_tools in between.
"""

import json
import subprocess
import sys
from typing import Any, cast

import groq
import httpx
import psycopg
import pytest
from fakes import ScriptedChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.tool import invalid_tool_call, tool_call
from psycopg.types.json import Jsonb

from support.agents.memory import to_messages
from support.agents.nodes import (
    FIXED_REPLIES,
    MAX_MODEL_CALLS_PER_TURN,
    TurnDeps,
    TurnState,
    agent_step,
    gate,
    new_turn_state,
    run_tools,
)
from support.agents.spec import load_prompt
from support.db.conversations import create_conversation
from support.db.messages import load_messages
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.seed.build import STORE_NOW
from support.tools.context import ToolContext
from support.tools.impl import create_handoff
from support.tools.schemas import HandoffReason

pytestmark = pytest.mark.db

CUSTOMER = 1
REQUEST = httpx.Request("POST", "https://api.example.test/v1/chat")
LLMS = {
    "gemini": LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium"),
    "groq": LLMConfig(provider="groq", model="groq-test", temperature=0.6, effort="medium"),
}


def _deps(
    db: psycopg.Connection, replies: list[Any], provider: str = "gemini", turn: int = 1
) -> tuple[TurnDeps, ScriptedChatModel]:
    model = ScriptedChatModel(replies=replies)
    cfg = AppLLMConfig(primary=LLMS[provider], fallback=None, fallback_mode="off", eval_mode=True)
    client = ChatClient(cfg, model_factory=lambda _: model)
    conversation = create_conversation(db, CUSTOMER, architecture="router")
    return TurnDeps(db, client, CUSTOMER, conversation, turn, STORE_NOW), model


def _state(*messages: BaseMessage) -> TurnState:
    return new_turn_state(list(messages) or [HumanMessage("Where is my order?")])


def _run(deps: TurnDeps, state: TurnState, agent: Any) -> TurnState:
    """The loop the graph runs: the agent step, then the tools, until there's a reply."""
    while True:
        state = cast(TurnState, state | agent_step(deps, state, agent))
        if state["reply"] is not None:
            return state
        state = cast(TurnState, state | run_tools(deps, state))


def _calls(conn: psycopg.Connection, deps: TurnDeps) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT tool_name, args, error_class, message_id FROM log.tool_calls"
        " WHERE conversation_id = %s ORDER BY id",
        (deps.conversation_id,),
    ).fetchall()


def _handoffs(conn: psycopg.Connection, deps: TurnDeps) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT id, reason, summary FROM store.handoffs WHERE conversation_id = %s ORDER BY id",
        (deps.conversation_id,),
    ).fetchall()


def _assistant_ids(conn: psycopg.Connection, deps: TurnDeps) -> list[int]:
    rows = conn.execute(
        "SELECT id FROM log.messages WHERE conversation_id = %s AND role = 'assistant'"
        " ORDER BY seq",
        (deps.conversation_id,),
    ).fetchall()
    return [int(r[0]) for r in rows]


def _log_failed_turn(conn: psycopg.Connection, deps: TurnDeps, turn: int) -> None:
    conn.execute(
        "INSERT INTO log.tool_calls (conversation_id, turn, tool_name, args, result,"
        " error_class) VALUES (%s, %s, 'get_order', %s, %s, 'not_found')",
        (deps.conversation_id, turn, Jsonb({"order_id": "ORD-9"}), Jsonb({"error": "x"})),
    )


def _replies_match_calls(messages: list[BaseMessage]) -> None:
    """Every ToolMessage answers a call of the assistant message before it, and every call
    is answered: what a provider checks before it accepts a history (M1 review item 3)."""
    open_ids: list[str] = []
    for m in messages:
        if isinstance(m, AIMessage):
            assert open_ids == [], "an earlier call was never answered"
            open_ids = [c["id"] for c in m.tool_calls if c["id"] is not None]
            assert len(open_ids) == len(m.tool_calls) == len(set(open_ids))
            assert m.invalid_tool_calls == []
        elif isinstance(m, ToolMessage):
            assert m.tool_call_id in open_ids
            open_ids.remove(m.tool_call_id)
    assert open_ids == []


def test_tool_calls_run_in_order_one_at_a_time(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    calls = AIMessage(
        content="",
        tool_calls=[
            tool_call(name="get_order", args={"order_id": "ORD-9999"}, id="call-a"),
            tool_call(name="list_my_orders", args={}, id="call-b"),
        ],
    )
    deps, model = _deps(db, [calls, AIMessage("Here are your orders.")])
    state = _run(deps, _state(), "orders")
    assert (state["outcome"], state["reply"]) == ("replied", "Here are your orders.")
    first = _assistant_ids(db2, deps)[0]
    assert [(r[0], r[2], r[3]) for r in _calls(db2, deps)] == [
        ("get_order", "not_found", first),
        ("list_my_orders", None, first),
    ]
    tools = [m for m in state["messages"] if isinstance(m, ToolMessage)]
    assert [t.tool_call_id for t in tools] == ["call-a", "call-b"]
    assert json.loads(tools[0].text) == {"error": "not_found"}
    # The agent's own prompt, sent first, with only its allowed tools bound.
    sent = model.calls[0]
    assert isinstance(sent.messages[0], SystemMessage)
    assert sent.messages[0].text == load_prompt("orders").text
    assert sent.tools == ["get_order", "list_my_orders", "create_handoff"]
    assert state["model_calls"] == 2
    _replies_match_calls(to_messages(load_messages(db2, deps.conversation_id)))


@pytest.mark.parametrize("first_id", ["same", "call-1-1-1", "call-1-1-2", "invalid-1-1-0"])
def test_invalid_and_duplicate_ids_get_their_own_replies(
    db: psycopg.Connection, db2: psycopg.Connection, first_id: str
) -> None:
    raw_args = '{"order_id": "ORD-1001"'  # cut off: not JSON
    reply = AIMessage(
        content="",
        tool_calls=[
            tool_call(name="get_order", args={"order_id": "ORD-9998"}, id=first_id),
            tool_call(name="get_order", args={"order_id": "ORD-9997"}, id=first_id),
            tool_call(name="list_my_orders", args={}, id=None),
        ],
        invalid_tool_calls=[invalid_tool_call(name="get_order", args=raw_args, id=None, error="x")],
    )
    deps, _ = _deps(db, [reply, AIMessage("Sorry, I couldn't find those.")])
    state = _run(deps, _state(), "orders")
    kept = state["messages"][1]
    assert isinstance(kept, AIMessage)
    ids = [c["id"] for c in kept.tool_calls]
    assert ids[0] == first_id  # a usable ID is kept as the provider sent it
    assert len(ids) == 4 and len(set(ids)) == 4 and None not in ids
    tools = [m for m in state["messages"] if isinstance(m, ToolMessage)]
    assert [t.tool_call_id for t in tools] == ids
    rows = _calls(db2, deps)
    assert [(r[0], r[2]) for r in rows] == [
        ("get_order", "not_found"),
        ("get_order", "not_found"),
        ("list_my_orders", None),
        ("get_order", "invalid_argument"),
    ]
    assert rows[3][1] == raw_args  # the raw arguments are logged as received
    _replies_match_calls(state["messages"])
    _replies_match_calls(to_messages(load_messages(db2, deps.conversation_id)))
    # The log keeps the invalid call as received (M1 review item 2).
    stored = load_messages(db2, deps.conversation_id)[0].tool_calls
    assert stored is not None
    assert [c["type"] for c in stored].count("invalid_tool_call") == 1


def test_non_string_tool_name_is_logged_as_text(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    reply = AIMessage(
        content="", invalid_tool_calls=[invalid_tool_call(name=None, args="{}", id=None, error="x")]
    )
    # Past the type check on purpose: a provider's parser could hand us any value.
    reply.invalid_tool_calls.append(
        {"type": "invalid_tool_call", "name": 123, "args": "{}", "id": None, "error": "x"}  # pyright: ignore[reportArgumentType]
    )
    deps, _ = _deps(db, [reply, AIMessage("Sorry, something went wrong.")])
    state = _run(deps, _state(), "orders")
    assert [(r[0], r[2]) for r in _calls(db2, deps)] == [
        ("", "invalid_argument"),
        ("123", "invalid_argument"),
    ]
    _replies_match_calls(state["messages"])


def test_disallowed_tool_is_refused(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    def refunds() -> int:
        row = db2.execute("SELECT count(*) FROM store.refund_requests").fetchone()
        assert row is not None
        return int(row[0])

    before = refunds()
    call = tool_call(
        name="request_refund",
        args={"order_id": "ORD-1001", "item_ids": ["ITM-1001-1"], "reason": "size"},
        id="call-1",
    )
    deps, _ = _deps(db, [AIMessage(content="", tool_calls=[call]), AIMessage("I can't.")])
    _run(deps, _state(), "orders")
    assert [(r[0], r[2]) for r in _calls(db2, deps)] == [("request_refund", "not_allowed")]
    assert refunds() == before


def test_step_limit_ends_the_turn(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    def lookup(i: int) -> AIMessage:
        return AIMessage(
            content="", tool_calls=[tool_call(name="list_my_orders", args={}, id=f"c{i}")]
        )

    deps, model = _deps(db, [lookup(i) for i in range(MAX_MODEL_CALLS_PER_TURN + 1)])
    state = _run(deps, _state(), "orders")
    assert MAX_MODEL_CALLS_PER_TURN == 6
    assert len(model.calls) == 6
    assert (state["outcome"], state["reply"]) == ("step_limit", FIXED_REPLIES["step_limit"])
    rows = load_messages(db2, deps.conversation_id)
    assert (rows[-1].role, rows[-1].content) == ("assistant", FIXED_REPLIES["step_limit"])
    _replies_match_calls(to_messages(rows))


def test_provider_error_gives_the_fixed_reply(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    error = groq.RateLimitError(
        "slow down", response=httpx.Response(429, request=REQUEST), body=None
    )
    deps, _ = _deps(db, [error])
    state = _run(deps, _state(), "orders")
    assert (state["outcome"], state["reply"]) == ("provider_error", FIXED_REPLIES["provider_error"])
    assert load_messages(db2, deps.conversation_id)[-1].content == FIXED_REPLIES["provider_error"]


def test_handoff_then_one_reply_without_tools(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    call = tool_call(
        name="create_handoff",
        args={"reason": "angry", "summary": "Furious about a late order"},
        id="call-1",
    )
    deps, model = _deps(
        db, [AIMessage(content="", tool_calls=[call]), AIMessage("A person will help you.")]
    )
    state = _run(deps, _state(HumanMessage("you people are thieves")), "orders")
    assert (state["outcome"], state["reply"]) == ("handoff", "A person will help you.")
    assert model.calls[1].tools == []
    assert [r[1] for r in _handoffs(db2, deps)] == ["angry"]


def test_handoff_on_the_last_call_gets_the_fixed_reply(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    # The limit is strict: a handoff on the 6th call gets the fixed reply, not a 7th call.
    lookup = [
        AIMessage(content="", tool_calls=[tool_call(name="list_my_orders", args={}, id=f"c{i}")])
        for i in range(MAX_MODEL_CALLS_PER_TURN - 1)
    ]
    handoff = tool_call(
        name="create_handoff", args={"reason": "human_requested", "summary": "x"}, id="h"
    )
    deps, model = _deps(db, [*lookup, AIMessage(content="", tool_calls=[handoff])])
    state = _run(deps, _state(), "orders")
    assert len(model.calls) == MAX_MODEL_CALLS_PER_TURN
    [(handoff_id, _, _)] = _handoffs(db2, deps)
    expected = FIXED_REPLIES["handoff"].format(handoff_id=f"HO-{handoff_id}")
    assert (state["outcome"], state["reply"]) == ("handoff", expected)


@pytest.mark.parametrize(
    ("provider", "choice"), [("gemini", "create_handoff"), ("groq", "required")]
)
def test_forced_handoff_at_two_failed_turns(
    db: psycopg.Connection, db2: psycopg.Connection, provider: str, choice: str
) -> None:
    call = tool_call(
        name="create_handoff",
        args={"reason": "angry", "summary": "Can't find ORD-9 or ORD-8"},
        id="call-1",
    )
    deps, model = _deps(db, [AIMessage(content="", tool_calls=[call])], provider, turn=3)
    _log_failed_turn(db, deps, 1)
    _log_failed_turn(db, deps, 2)
    update = gate(deps, _state(HumanMessage("ORD-7 then?")))
    assert [(c.tools, c.tool_choice) for c in model.calls] == [(["create_handoff"], choice)]
    [(handoff_id, reason, summary)] = _handoffs(db2, deps)
    assert (reason, summary) == ("two_failed", "Can't find ORD-9 or ORD-8")
    assert update["outcome"] == "handoff"
    assert update["reply"] == FIXED_REPLIES["two_failed"].format(handoff_id=f"HO-{handoff_id}")
    # The model's call and its answer are in the log, so a reload stays consistent.
    _replies_match_calls(to_messages(load_messages(db2, deps.conversation_id)))
    handoff_row = _calls(db2, deps)[-1]
    assert handoff_row[0] == "create_handoff" and handoff_row[2] is None
    assert handoff_row[1]["reason"] == "two_failed"


def _tool_use_failed(text: str) -> groq.BadRequestError:
    error = {"message": "x", "type": "invalid_request_error", "code": "tool_use_failed"}
    return groq.BadRequestError(
        "Error code: 400",
        response=httpx.Response(400, request=REQUEST),
        body={"error": {**error, "failed_generation": text}},
    )


@pytest.mark.parametrize(
    ("provider", "reply"),
    [
        ("gemini", AIMessage("I'll pass this on.")),  # no call
        ("groq", _tool_use_failed("I will hand this over now.")),  # text, no tool named
        (
            "gemini",
            groq.RateLimitError(
                "slow down", response=httpx.Response(429, request=REQUEST), body=None
            ),
        ),
    ],
    ids=["no-call", "groq-text", "provider-error"],
)
def test_forced_handoff_falls_back_to_code(
    db: psycopg.Connection, db2: psycopg.Connection, provider: str, reply: Any
) -> None:
    deps, model = _deps(db, [reply], provider, turn=3)
    _log_failed_turn(db, deps, 1)
    _log_failed_turn(db, deps, 2)
    state = _state(
        HumanMessage("Where is ORD-9?"), AIMessage("I can't find it."), HumanMessage("ORD-8?")
    )
    update = gate(deps, state)
    assert len(model.calls) == 1
    [(handoff_id, reason, summary)] = _handoffs(db2, deps)
    assert reason == "two_failed"
    assert summary == "Routed as two_failed. Customer said: Where is ORD-9?\nORD-8?"
    assert update["reply"] == FIXED_REPLIES["two_failed"].format(handoff_id=f"HO-{handoff_id}")
    code_call = _calls(db2, deps)[-1]
    assert (code_call[0], code_call[2], code_call[3]) == ("create_handoff", None, None)


def test_code_summary_keeps_the_newest_1000_characters(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    deps, _ = _deps(db, [AIMessage("no call")], turn=3)
    _log_failed_turn(db, deps, 1)
    _log_failed_turn(db, deps, 2)
    gate(deps, _state(HumanMessage("a" * 1500), HumanMessage("the newest")))
    [(_, _, summary)] = _handoffs(db2, deps)
    prefix = "Routed as two_failed. Customer said: "
    assert summary.startswith(prefix)
    assert len(summary) == len(prefix) + 1000
    assert summary.endswith("\nthe newest")


def test_closed_conversation_makes_no_model_call(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    deps, model = _deps(db, [])
    ctx = ToolContext(db, CUSTOMER, deps.conversation_id, turn=1, now=STORE_NOW)
    made = create_handoff(ctx, HandoffReason.HUMAN_REQUESTED, "Wants a person")
    update = gate(deps, _state(HumanMessage("hello?")))
    assert model.calls == []
    assert update["outcome"] == "closed"
    assert update["reply"] == FIXED_REPLIES["closed"].format(handoff_id=made["handoff_id"])
    assert load_messages(db2, deps.conversation_id)[-1].content == update["reply"]


def test_gate_lets_an_ordinary_turn_through(db: psycopg.Connection) -> None:
    deps, model = _deps(db, [], turn=2)
    _log_failed_turn(db, deps, 1)  # one failed turn isn't two
    assert gate(deps, _state()) == {}
    assert model.calls == []


def test_empty_reply_gets_fixed_text(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    deps, _ = _deps(db, [AIMessage("")])
    state = _run(deps, _state(), "orders")
    assert (state["outcome"], state["reply"]) == ("replied", FIXED_REPLIES["empty"])
    assert load_messages(db2, deps.conversation_id)[-1].content == FIXED_REPLIES["empty"]


def test_groq_text_failure_stands_as_reply(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    deps, _ = _deps(db, [_tool_use_failed("Sorry, I can't help with that.")], "groq")
    state = _run(deps, _state(), "orders")
    assert (state["outcome"], state["reply"]) == ("replied", "Sorry, I can't help with that.")
    assert _calls(db2, deps) == []


def test_groq_named_failure_is_an_invalid_call(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    text = '<function=get_order{"order_id": "ORD-1001"}>'
    deps, _ = _deps(db, [_tool_use_failed(text), AIMessage("Let me try again.")], "groq")
    state = _run(deps, _state(), "orders")
    assert [(r[0], r[1], r[2]) for r in _calls(db2, deps)] == [
        ("get_order", text, "invalid_argument")
    ]
    _replies_match_calls(state["messages"])


def test_fixed_replies_are_the_approved_wording() -> None:
    # Original wording approved on 7 Dec 2026 (M4 plan, Task 3 Step 3). The handoff replies
    # promise no reply and no contact, because v1 staff can do neither (D28). "scope" came
    # with D32.
    assert FIXED_REPLIES == {
        "handoff": "I've passed this to our support team for review (reference {handoff_id})."
        " This demo ends at the handoff: no one will reply or get in touch.",
        "two_failed": "I couldn't sort this out here, so I've passed it to our support team"
        " for review (reference {handoff_id})."
        " This demo ends at the handoff: no one will reply or get in touch.",
        "closed": "This conversation is with our support team for review"
        " (reference {handoff_id})."
        " This demo ends at the handoff: no one will reply or get in touch.",
        "step_limit": "Sorry, I couldn't finish that. Please try again, or ask to talk to a"
        " person.",
        "provider_error": "Sorry, something went wrong on our side. Please try again in a minute.",
        "empty": "Sorry, I don't have an answer for that. Could you ask again in a different way?",
        "scope": "I can only help with Neel Dhaga orders, refunds and exchanges. What do you need?",
    }


def test_nodes_import_no_provider_package() -> None:
    code = (
        "import sys, support.agents.nodes; "
        "print(sorted(m for m in ('langchain_google_genai', 'langchain_groq') if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_calls_after_a_handoff_are_not_allowed(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    # Decision 9: once a human owns the conversation, the rest of the message doesn't run.
    calls = [
        tool_call(name="create_handoff", args={"reason": "angry", "summary": "a"}, id="h1"),
        tool_call(name="create_handoff", args={"reason": "angry", "summary": "b"}, id="h2"),
        tool_call(name="list_my_orders", args={}, id="l1"),
    ]
    deps, _ = _deps(db, [AIMessage(content="", tool_calls=calls), AIMessage("A person will help.")])
    state = _run(deps, _state(), "orders")
    assert state["outcome"] == "handoff"
    assert len(_handoffs(db2, deps)) == 1
    assert [(r[0], r[2]) for r in _calls(db2, deps)] == [
        ("create_handoff", None),
        ("create_handoff", "not_allowed"),
        ("list_my_orders", "not_allowed"),
    ]
    _replies_match_calls(state["messages"])
