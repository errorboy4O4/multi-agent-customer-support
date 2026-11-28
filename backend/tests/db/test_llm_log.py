"""The log schema and log.llm_calls (D8, D10; M2 plan, Task 6).

The llm_calls.error_class CHECK list is compared with the wrapper's ErrorClass in
test_enum_drift.py, next to the other value lists.
"""

import psycopg
import pytest
from psycopg import errors

from support.db.llm_log import insert_llm_call
from support.llm.wrapper import CallRecord

pytestmark = pytest.mark.db


def _read_back(conn: psycopg.Connection, row_id: int) -> tuple[object, ...]:
    row = conn.execute(
        "SELECT conversation_id, provider, model, input_tokens, output_tokens, latency_ms,"
        " error_class, failed_generation FROM log.llm_calls WHERE id = %s",
        (row_id,),
    ).fetchone()
    assert row is not None
    return tuple(row)


def test_insert_llm_call_round_trip(conn: psycopg.Connection) -> None:
    ok = CallRecord("gemini", "gemini-test", 120, 15, 812.25, None)
    failed = CallRecord("groq", "groq-test", None, None, 95.5, "tool_use_failed", "Sure!")
    conversation = conn.execute(
        "INSERT INTO log.conversations (customer_id, run_id, test_id, architecture)"
        " VALUES (1, 'run-1', 'T01', 'router') RETURNING id"
    ).fetchone()
    assert conversation is not None
    first = insert_llm_call(conn, ok, conversation[0])
    second = insert_llm_call(conn, failed)
    assert second != first
    assert _read_back(conn, first) == (conversation[0], "gemini", "gemini-test", 120, 15, 812.25,
                                       None, None)  # fmt: skip
    # No usage data stays NULL, never 0 (D8).
    assert _read_back(conn, second) == (None, "groq", "groq-test", None, None, 95.5,
                                        "tool_use_failed", "Sure!")  # fmt: skip


def test_llm_call_error_class_check(conn: psycopg.Connection) -> None:
    with pytest.raises(errors.CheckViolation):
        insert_llm_call(conn, CallRecord("gemini", "m", None, None, 1.0, "oops"))  # type: ignore[arg-type]


def test_log_has_no_fk_into_store(conn: psycopg.Connection) -> None:
    def foreign_keys(from_schema: str, to_schema: str) -> list[str]:
        rows = conn.execute(
            "SELECT c.conname FROM pg_constraint c"
            " JOIN pg_class src ON src.oid = c.conrelid"
            " JOIN pg_namespace sn ON sn.oid = src.relnamespace"
            " JOIN pg_class dst ON dst.oid = c.confrelid"
            " JOIN pg_namespace dn ON dn.oid = dst.relnamespace"
            " WHERE c.contype = 'f' AND sn.nspname = %s AND dn.nspname = %s",
            (from_schema, to_schema),
        ).fetchall()
        return [r[0] for r in rows]

    # log keeps customer and order IDs as plain values, so a store reset never touches it.
    assert foreign_keys("log", "store") == []
    # store -> log is allowed (D10): a handoff points at its conversation.
    assert foreign_keys("store", "log") == ["handoffs_conversation_id_fkey"]
