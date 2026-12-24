"""One customer turn (M4 plan, Task 5). M5's eval harness and M6's API both call run_turn.

It checks the conversation belongs to the customer, saves the customer's message, reloads
the whole history from log.messages (D6 tightening 3), runs the conversation's graph, and
writes every model request to log.llm_calls (D8).
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

import psycopg
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphRecursionError

from support.agents.graphs import build_graph
from support.agents.memory import to_messages, to_row
from support.agents.nodes import (
    FIXED_REPLIES,
    RECURSION_LIMIT,
    Outcome,
    TurnDeps,
    TurnState,
    new_turn_state,
)
from support.db.conversations import Architecture
from support.db.llm_log import insert_llm_call
from support.db.messages import Agent, MessageRow, append_message, conversation_info, load_messages
from support.db.transactions import require_idle_autocommit
from support.llm.client import ChatClient, Reply
from support.llm.wrapper import CallRecord


@dataclass(frozen=True)
class TurnResult:
    reply: str  # what the customer sees
    outcome: Outcome
    turn: int
    agent: Agent | None  # the node that wrote the reply


def run_turn(
    conn: psycopg.Connection,
    client: ChatClient,
    *,
    conversation_id: int,
    customer_id: int,
    text: str,
    now: datetime,
    on_saved: Callable[[], None] | None = None,
    client_message_id: UUID | None = None,
    in_reply_to: int | None = None,
) -> TurnResult:
    """Run one customer turn. Every check happens before anything is saved or a model runs.

    `on_saved` is called once, right after the customer's message is saved and before any
    model runs: the chat route releases its cap lock there (D25). `client_message_id` is
    saved with the message, so the route can refuse a resend of it (D28). `in_reply_to` is
    the reply the page showed when the message was written: a yes counts only for that one (D34).

    Raises RuntimeError unless `conn` is an idle autocommit connection, as its tools need
    (M4 review Minor 1); PermissionError if the conversation isn't this customer's (or
    doesn't exist); and ValueError for a blank message or a conversation with no
    architecture.
    """
    require_idle_autocommit(conn)
    info = conversation_info(conn, conversation_id)
    if info is None or info[0] != customer_id:
        raise PermissionError("no such conversation for this customer")
    architecture = info[1]
    if architecture is None:
        raise ValueError("the conversation has no architecture")
    if not text.strip():
        raise ValueError("a blank message")

    turn = _customer_turns(conn, conversation_id) + 1
    _answer_open_calls(conn, conversation_id)
    said = replace(
        to_row(HumanMessage(text), None),
        client_message_id=client_message_id,
        in_reply_to=in_reply_to,
    )
    append_message(conn, conversation_id, said)
    if on_saved is not None:
        on_saved()
    history = to_messages(load_messages(conn, conversation_id))
    logged = _LoggedClient(client, conn, conversation_id)
    deps = TurnDeps(conn, logged, customer_id, conversation_id, turn, now)
    graph = build_graph(architecture, deps)
    try:
        final: TurnState = graph.invoke(  # pyright: ignore[reportAssignmentType]
            new_turn_state(history), {"recursion_limit": RECURSION_LIMIT}
        )
    except GraphRecursionError:  # a bug in the edges: the backstop (decision 4)
        return _end_at_recursion(conn, conversation_id, architecture, turn)
    reply, outcome = final["reply"], final["outcome"]
    assert reply is not None and outcome is not None, "a graph run always ends with a reply"
    return TurnResult(reply, outcome, turn, final["agent"])


class _LoggedClient:
    """The ChatClient, with every request it made written to log.llm_calls, fallbacks
    included. The conversation comes from run_turn, so a row can't be logged to another."""

    def __init__(self, client: ChatClient, conn: psycopg.Connection, conversation_id: int):
        self._client = client
        self._conn = conn
        self._conversation_id = conversation_id

    def invoke(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        *,
        force: str | None = None,
        fallback_rule: str | None = None,
    ) -> Reply:
        return self._client.invoke(
            messages, tools, force=force, fallback_rule=fallback_rule, on_record=self._log
        )

    def _log(self, record: CallRecord) -> None:
        # Written as each request ends, so a request that a later one's error would
        # otherwise take down with it is still logged (M4 review, Minor 3).
        insert_llm_call(self._conn, record, self._conversation_id)


def _customer_turns(conn: psycopg.Connection, conversation_id: int) -> int:
    row = conn.execute(
        "SELECT count(*) FROM log.messages WHERE conversation_id = %s AND role = 'user'",
        (conversation_id,),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _end_at_recursion(
    conn: psycopg.Connection, conversation_id: int, architecture: Architecture, turn: int
) -> TurnResult:
    """End the turn as step_limit from what's already saved: the graph's state is lost.

    The graph can stop between an agent's calls and their results, so those calls get a
    result saying they didn't run.
    """
    _answer_open_calls(conn, conversation_id)
    rows = load_messages(conn, conversation_id)
    agent: Agent = "router" if architecture == "router" else "single"
    for row in reversed(rows):  # the node that was running saved the last row
        if row.agent is not None:
            agent = row.agent
            break
    text = FIXED_REPLIES["step_limit"]
    append_message(conn, conversation_id, MessageRow("assistant", text, agent=agent))
    return TurnResult(text, "step_limit", turn, agent)


def _answer_open_calls(conn: psycopg.Connection, conversation_id: int) -> None:
    """Give each call of the last assistant message that has no result one saying it
    didn't run. A provider refuses a history with an unanswered call (M1 review item 3),
    so without this a turn that stopped between a call and its result (the step limit, a
    crash, a dropped connection) would break every later turn (M4 review, Important 1).

    Only the last assistant message can be open: run_turn calls this before it saves the
    customer's message, so the results go straight after their calls.
    """
    rows = load_messages(conn, conversation_id)
    last = max((i for i, r in enumerate(rows) if r.role == "assistant"), default=None)
    if last is None:
        return
    answered = {r.tool_call_id for r in rows[last + 1 :] if r.role == "tool"}
    not_run = json.dumps({"error": "not_run"})
    for call in rows[last].tool_calls or []:
        if call.get("type") == "tool_call" and call["id"] not in answered:
            row = MessageRow(
                "tool",
                not_run,
                tool_call_id=call["id"],
                tool_name=call["name"],
                agent=rows[last].agent,
            )
            append_message(conn, conversation_id, row)
