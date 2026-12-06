"""Conversation memory: LangChain messages to log.messages rows and back (D6 tightening 3;
M4 plan, decision 3)."""

from collections.abc import Sequence

import psycopg
import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import invalid_tool_call, tool_call

from support.agents.memory import Agent, to_messages, to_row
from support.db.conversations import create_conversation
from support.db.messages import append_message, load_messages

pytestmark = pytest.mark.db

TURN = [
    HumanMessage("Refund the shirt from ORD-1002, please"),
    AIMessage(
        content="",
        tool_calls=[
            tool_call(name="get_order", args={"order_id": "ORD-1002"}, id="call-1"),
            tool_call(
                name="check_refund_eligibility",
                args={"order_id": "ORD-1002", "item_ids": ["ITM-1002-1"]},
                id="call-2",
            ),
        ],
    ),
    ToolMessage('{"order_id": "ORD-1002"}', tool_call_id="call-1", name="get_order"),
    ToolMessage('{"eligible": true}', tool_call_id="call-2", name="check_refund_eligibility"),
    AIMessage("It's eligible for ₹629.03. Shall I request it?"),
]


def _save(
    conn: psycopg.Connection, messages: Sequence[BaseMessage], agent: Agent = "refunds"
) -> int:
    conversation = create_conversation(conn, 1, architecture="router")
    for m in messages:
        append_message(
            conn, conversation, to_row(m, None if isinstance(m, HumanMessage) else agent)
        )
    return conversation


def test_messages_round_trip(conn: psycopg.Connection) -> None:
    conversation = _save(conn, TURN)
    seqs = conn.execute(
        "SELECT seq FROM log.messages WHERE conversation_id = %s ORDER BY seq", (conversation,)
    ).fetchall()
    assert [s[0] for s in seqs] == [1, 2, 3, 4, 5]  # one row per message, in order
    back = to_messages(load_messages(conn, conversation))
    assert [type(m) for m in back] == [type(m) for m in TURN]
    assert [m.text for m in back] == [m.text for m in TURN]
    assert isinstance(back[1], AIMessage)
    assert [(c["name"], c["args"], c["id"]) for c in back[1].tool_calls] == [
        ("get_order", {"order_id": "ORD-1002"}, "call-1"),
        (
            "check_refund_eligibility",
            {"order_id": "ORD-1002", "item_ids": ["ITM-1002-1"]},
            "call-2",
        ),
    ]
    tools = [m for m in back if isinstance(m, ToolMessage)]
    assert [(t.tool_call_id, t.name) for t in tools] == [
        ("call-1", "get_order"),
        ("call-2", "check_refund_eligibility"),
    ]


def test_rows_record_the_agent(conn: psycopg.Connection) -> None:
    conversation = _save(conn, TURN)
    agents = [r.agent for r in load_messages(conn, conversation)]
    assert agents == [None, "refunds", "refunds", "refunds", "refunds"]


def test_system_rows_are_not_reloaded(conn: psycopg.Connection) -> None:
    conversation = _save(conn, [HumanMessage("hi"), SystemMessage("refunds"), AIMessage("Hello!")])
    assert [r.role for r in load_messages(conn, conversation)] == ["user", "system", "assistant"]
    assert [type(m) for m in to_messages(load_messages(conn, conversation))] == [
        HumanMessage,
        AIMessage,
    ]


def test_invalid_calls_are_logged_but_not_reloaded(conn: psycopg.Connection) -> None:
    # The log keeps the model's calls as received (M1 review item 2). A reloaded history
    # must not send a call with no ID back to a provider (M1 review item 3).
    raw = invalid_tool_call(name="create_hando_ff", args="{bad json", id=None, error="parse")
    reply = AIMessage(
        content="",
        tool_calls=[tool_call(name="get_order", args={"order_id": "ORD-1"}, id="call-1")],
        invalid_tool_calls=[raw],
    )
    conversation = _save(conn, [HumanMessage("hi"), reply])
    stored = load_messages(conn, conversation)[1].tool_calls
    assert stored is not None
    assert [(c["type"], c["name"]) for c in stored] == [
        ("tool_call", "get_order"),
        ("invalid_tool_call", "create_hando_ff"),
    ]
    back = to_messages(load_messages(conn, conversation))[1]
    assert isinstance(back, AIMessage)
    assert [c["id"] for c in back.tool_calls] == ["call-1"]
    assert back.invalid_tool_calls == []


def test_reply_without_tool_calls_stores_null(conn: psycopg.Connection) -> None:
    conversation = _save(conn, [HumanMessage("hi"), AIMessage("Hello!")])
    assert [r.tool_calls for r in load_messages(conn, conversation)] == [None, None]


def test_content_parts_are_stored_as_text(conn: psycopg.Connection) -> None:
    # Gemini can return a list of content parts; only the text is kept (decision 3).
    parts = AIMessage(
        content=[{"type": "text", "text": "Your order "}, {"type": "text", "text": "shipped."}]
    )
    conversation = _save(conn, [HumanMessage("hi"), parts])
    assert load_messages(conn, conversation)[1].content == "Your order shipped."
