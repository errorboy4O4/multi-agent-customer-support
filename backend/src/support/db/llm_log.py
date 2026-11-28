"""Writes the wrapper's CallRecords to log.llm_calls (D8; M2 plan, Task 6).

The M4 graph passes `lambda r: insert_llm_call(conn, r, conversation_id)` as the
wrapper's on_record, so the wrapper itself never imports the database.
"""

import psycopg

from support.llm.wrapper import CallRecord


def insert_llm_call(
    conn: psycopg.Connection, record: CallRecord, conversation_id: int | None = None
) -> int:
    """Insert one call; returns the new row's ID."""
    row = conn.execute(
        "INSERT INTO log.llm_calls (conversation_id, provider, model, input_tokens,"
        " output_tokens, latency_ms, error_class, failed_generation)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            conversation_id,
            record.provider,
            record.model,
            record.input_tokens,
            record.output_tokens,
            record.latency_ms,
            record.error_class,
            record.failed_generation,
        ),
    ).fetchone()
    assert row is not None
    return int(row[0])
