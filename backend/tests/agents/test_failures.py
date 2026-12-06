"""The failed-turn count and the open handoff (D14; M4 plan, decisions 5 and 9)."""

from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from support.agents.failures import failed_turns, open_handoff
from support.db.conversations import create_conversation
from support.seed.build import STORE_NOW
from support.tools.context import ToolContext
from support.tools.impl import create_handoff
from support.tools.schemas import HandoffReason

pytestmark = pytest.mark.db

OK: tuple[str | None, dict[str, Any]] = (None, {"order_id": "ORD-1001"})
REFUSED: tuple[str | None, dict[str, Any]] = (None, {"eligible": False, "verdicts": {}})
NOT_FOUND: tuple[str | None, dict[str, Any]] = ("not_found", {"error": "not_found"})
INVALID: tuple[str | None, dict[str, Any]] = ("invalid_argument", {"error": "invalid_argument"})
NOT_ALLOWED: tuple[str | None, dict[str, Any]] = ("not_allowed", {"error": "not_allowed"})
CRASHED: tuple[str | None, dict[str, Any]] = (None, {"exception": "RuntimeError"})


def _log(
    conn: psycopg.Connection, conversation: int, turn: int, call: tuple[str | None, dict[str, Any]]
) -> None:
    error_class, result = call
    conn.execute(
        "INSERT INTO log.tool_calls (conversation_id, turn, tool_name, args, result, error_class)"
        " VALUES (%s, %s, 'get_order', '{}', %s, %s)",
        (conversation, turn, Jsonb(result), error_class),
    )


@pytest.mark.parametrize(
    ("turns", "expected"),
    [
        ({}, 0),
        ({1: [NOT_FOUND]}, 1),
        ({1: [INVALID]}, 1),
        ({1: [NOT_FOUND, OK]}, 0),  # a later call in the same turn succeeded
        ({1: [OK, NOT_FOUND]}, 0),
        ({1: [NOT_ALLOWED]}, 0),  # D14: never counts
        ({1: [NOT_FOUND, NOT_ALLOWED]}, 1),  # and isn't a success either
        ({1: [REFUSED]}, 0),  # a policy refusal is a correct answer
        ({1: [CRASHED]}, 0),
        ({1: [NOT_FOUND, CRASHED]}, 1),  # a logged exception isn't a success (M3 Minor 1)
        ({1: [NOT_FOUND], 2: [INVALID]}, 2),
        ({1: [NOT_FOUND, NOT_FOUND]}, 1),  # turns are counted, not calls
        ({1: [NOT_FOUND], 2: [OK], 3: [NOT_FOUND]}, 2),  # no reset in v1 (D14)
    ],
)
def test_failed_turns(
    conn: psycopg.Connection,
    turns: dict[int, list[tuple[str | None, dict[str, Any]]]],
    expected: int,
) -> None:
    conversation = create_conversation(conn, 1)
    for turn, calls in turns.items():
        for call in calls:
            _log(conn, conversation, turn, call)
    other = create_conversation(conn, 1)
    _log(conn, other, 1, NOT_FOUND)  # another conversation's failures don't count
    assert failed_turns(conn, conversation) == expected


def test_open_handoff(conn: psycopg.Connection) -> None:
    conversation, other = create_conversation(conn, 1), create_conversation(conn, 1)
    assert open_handoff(conn, conversation) is None
    ctx = ToolContext(conn, 1, other, turn=1, now=STORE_NOW)
    create_handoff(ctx, HandoffReason.COMPLAINT, "Wants a bank transfer")
    assert open_handoff(conn, conversation) is None
    ctx = ToolContext(conn, 1, conversation, turn=2, now=STORE_NOW)
    made = create_handoff(ctx, HandoffReason.ANGRY, "Very upset about a late order")
    assert open_handoff(conn, conversation) == made["handoff_id"]
