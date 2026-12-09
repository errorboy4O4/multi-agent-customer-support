"""Writes log.conversations (D10; M3 plan, Task 1). M4 adds the messages."""

from typing import Literal

import psycopg

Architecture = Literal["router", "single"]


def create_conversation(
    conn: psycopg.Connection,
    customer_id: int,
    *,
    run_id: str | None = None,
    test_id: str | None = None,
    architecture: Architecture | None = None,
    ip_hash: str | None = None,
) -> int:
    """Start a conversation; returns its ID. Log rows use real time, so there's no `now`.

    `ip_hash` is the demo visitor's hashed address (M6 decision 7), never a raw one.
    """
    row = conn.execute(
        "INSERT INTO log.conversations (customer_id, run_id, test_id, architecture, ip_hash)"
        " VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (customer_id, run_id, test_id, architecture, ip_hash),
    ).fetchone()
    assert row is not None
    return int(row[0])
