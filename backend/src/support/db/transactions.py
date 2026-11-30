"""Checks on a connection's transaction state (M3 plan, Task 1).

Separate from support.db.connection, which imports support.llm.config: the tools and
approvals must not load any LLM code (D6).
"""

import psycopg
from psycopg.pq import TransactionStatus


def require_idle_autocommit(conn: psycopg.Connection) -> None:
    """Refuse a connection on which `conn.transaction()` might not really commit.

    Inside an open transaction that block is only a savepoint, so its work is lost if the
    outer transaction rolls back. With autocommit off, any earlier statement (even a
    SELECT) has opened one.
    """
    if not conn.autocommit:
        raise RuntimeError("this needs an autocommit connection")
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("this can't run inside an open transaction")


def require_open_transaction(conn: psycopg.Connection) -> None:
    """Refuse to take a row lock that would be released as soon as the statement ends."""
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("a row lock needs an open transaction")
