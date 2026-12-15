"""Rows for the log tables, for the obs tests (M9 plan, Tasks 1 and 3)."""

from datetime import timedelta

import psycopg


def conversation(
    conn: psycopg.Connection,
    *,
    ip_hash: str | None = "a" * 64,
    run_id: str | None = None,
    test_id: str | None = None,
    age: timedelta = timedelta(hours=1),
) -> int:
    row = conn.execute(
        "INSERT INTO log.conversations (customer_id, run_id, test_id, architecture, ip_hash,"
        " created_at) VALUES (1, %s, %s, 'router', %s, now() - %s) RETURNING id",
        (run_id, test_id, ip_hash, age),
    ).fetchone()
    assert row is not None
    return int(row[0])


def message(
    conn: psycopg.Connection, conversation_id: int, seq: int, role: str, at: timedelta
) -> None:
    """`at` is the time before now(), so a larger value is earlier."""
    conn.execute(
        "INSERT INTO log.messages (conversation_id, seq, role, content, created_at)"
        " VALUES (%s, %s, %s, 'x', now() - %s)",
        (conversation_id, seq, role, at),
    )


def llm_call(
    conn: psycopg.Connection,
    conversation_id: int,
    *,
    provider: str = "gemini",
    model: str = "gemini-3.5-flash-lite",
    tokens: tuple[int, int] | None = (100, 20),
    latency_ms: float = 500.0,
    error_class: str | None = None,
    age: timedelta = timedelta(hours=1),
) -> None:
    input_tokens, output_tokens = tokens if tokens is not None else (None, None)
    conn.execute(
        "INSERT INTO log.llm_calls (conversation_id, provider, model, input_tokens,"
        " output_tokens, latency_ms, error_class, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, now() - %s)",
        (
            conversation_id,
            provider,
            model,
            input_tokens,
            output_tokens,
            latency_ms,
            error_class,
            age,
        ),
    )


def tool_call(
    conn: psycopg.Connection, conversation_id: int, tool: str, error_class: str | None = None
) -> None:
    conn.execute(
        "INSERT INTO log.tool_calls (conversation_id, turn, tool_name, args, error_class,"
        " created_at) VALUES (%s, 1, %s, '{}', %s, now() - interval '1 hour')",
        (conversation_id, tool, error_class),
    )
