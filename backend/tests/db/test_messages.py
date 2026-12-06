"""log.messages rows: their order, the tool-call link and the conversation's owner (D6, D10;
M4 plan, Task 2)."""

import psycopg
import pytest
from psycopg import errors

from support.db.conversations import create_conversation
from support.db.messages import MessageRow, append_message, conversation_info, load_messages

pytestmark = pytest.mark.db


def test_seq_counts_up_per_conversation(conn: psycopg.Connection) -> None:
    first, second = create_conversation(conn, 1), create_conversation(conn, 2)
    append_message(conn, first, MessageRow("user", "hi"))
    append_message(conn, second, MessageRow("user", "hello"))
    append_message(conn, first, MessageRow("assistant", "How can I help?", agent="orders"))
    rows = conn.execute(
        "SELECT conversation_id, seq FROM log.messages WHERE conversation_id IN (%s, %s)"
        " ORDER BY id",
        (first, second),
    ).fetchall()
    assert rows == [(first, 1), (second, 1), (first, 2)]
    assert [r.content for r in load_messages(conn, first)] == ["hi", "How can I help?"]


def test_append_returns_the_row_id(conn: psycopg.Connection) -> None:
    conversation = create_conversation(conn, 1)
    row_id = append_message(conn, conversation, MessageRow("user", "hi"))
    found = conn.execute("SELECT content FROM log.messages WHERE id = %s", (row_id,)).fetchone()
    assert found == ("hi",)


@pytest.mark.parametrize(
    "row",
    [
        MessageRow("tool", '{"ok": true}', tool_name="get_order"),  # no tool_call_id
        MessageRow("user", "hi", tool_call_id="call-1"),  # only tool rows have one
    ],
)
def test_tool_row_needs_its_call_id(conn: psycopg.Connection, row: MessageRow) -> None:
    conversation = create_conversation(conn, 1)
    with pytest.raises(errors.CheckViolation), conn.transaction():
        append_message(conn, conversation, row)


def test_agent_must_be_a_known_node(conn: psycopg.Connection) -> None:
    conversation = create_conversation(conn, 1)
    with pytest.raises(errors.CheckViolation), conn.transaction():
        # Deliberately not an Agent: the CHECK must stop what the type checker would.
        bad = MessageRow("assistant", "x", agent="billing")  # pyright: ignore[reportArgumentType]
        append_message(conn, conversation, bad)


def test_conversation_info(conn: psycopg.Connection) -> None:
    labelled = create_conversation(conn, 3, architecture="single")
    plain = create_conversation(conn, 4)
    assert conversation_info(conn, labelled) == (3, "single")
    assert conversation_info(conn, plain) == (4, None)
    assert conversation_info(conn, plain + 1000) is None
