"""Writes and reads log.messages, the conversation log that is also its memory (D6 tightening 3,
D10; M4 plan, Task 2).

Plain rows only: turning them into LangChain messages is support.agents.memory's job, so
nothing here loads LangChain.
"""

from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from support.db.conversations import Architecture

Role = Literal["user", "assistant", "tool", "system"]
# The graph node that wrote a row. Must equal migration 005's messages_agent_check.
Agent = Literal["router", "orders", "refunds", "single", "handoff", "gate"]


@dataclass(frozen=True)
class MessageRow:
    role: Role
    content: str
    # The model's calls as received, invalid ones included (M1 review item 2).
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None  # tool rows only: the call this result answers
    tool_name: str | None = None
    agent: Agent | None = None  # None for the customer's messages
    client_message_id: UUID | None = None  # the chat page's ID for a customer message (D28)


def append_message(conn: psycopg.Connection, conversation_id: int, row: MessageRow) -> int:
    """Add a row with the conversation's next `seq`; returns its ID.

    One statement, so the `seq` read and the insert can't be split. Two writers on one
    conversation would still collide on UNIQUE (conversation_id, seq) rather than both
    succeed; v1 runs one turn at a time per conversation.
    """
    found = conn.execute(
        "INSERT INTO log.messages (conversation_id, seq, role, content, tool_calls,"
        " tool_call_id, tool_name, agent, client_message_id)"
        " SELECT %(conversation)s, coalesce(max(seq), 0) + 1, %(role)s, %(content)s,"
        " %(tool_calls)s, %(tool_call_id)s, %(tool_name)s, %(agent)s, %(client_message_id)s"
        " FROM log.messages WHERE conversation_id = %(conversation)s"
        " RETURNING id",
        {
            "conversation": conversation_id,
            "role": row.role,
            "content": row.content,
            "tool_calls": None if row.tool_calls is None else Jsonb(row.tool_calls),
            "tool_call_id": row.tool_call_id,
            "tool_name": row.tool_name,
            "agent": row.agent,
            "client_message_id": row.client_message_id,
        },
    ).fetchone()
    assert found is not None
    return int(found[0])


def load_messages(conn: psycopg.Connection, conversation_id: int) -> list[MessageRow]:
    """Every row of the conversation, in `seq` order."""
    rows = conn.execute(
        "SELECT role, content, tool_calls, tool_call_id, tool_name, agent, client_message_id"
        " FROM log.messages WHERE conversation_id = %s ORDER BY seq",
        (conversation_id,),
    ).fetchall()
    return [MessageRow(*row) for row in rows]  # the CHECKs limit role and agent


def message_received(conn: psycopg.Connection, conversation_id: int, message_id: UUID) -> bool:
    """True if the conversation already holds the customer message with this ID (D28)."""
    row = conn.execute(
        "SELECT 1 FROM log.messages WHERE conversation_id = %s AND client_message_id = %s",
        (conversation_id, message_id),
    ).fetchone()
    return row is not None


def conversation_info(
    conn: psycopg.Connection, conversation_id: int
) -> tuple[int, Architecture | None] | None:
    """The conversation's customer and architecture, or None if there's no such conversation."""
    row = conn.execute(
        "SELECT customer_id, architecture FROM log.conversations WHERE id = %s",
        (conversation_id,),
    ).fetchone()
    if row is None:
        return None
    return int(row[0]), cast(Architecture | None, row[1])  # the CHECK limits the values
