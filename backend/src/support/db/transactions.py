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


def use_read_committed(conn: psycopg.Connection) -> None:
    """Make the transaction that has just begun READ COMMITTED, whatever the default.

    It must be the transaction's first statement. Two money rules need each statement to
    see what was committed before it began: the facts read after the order lock, and the
    current state read after an approval's update found nothing pending. Under REPEATABLE
    READ, a refund and an exchange of one item could both be made (measured, M3 final
    review). A pool, a role or a database setting can change the default, and this
    transaction's level alone is set, so the caller's connection isn't changed.
    """
    conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")


def require_open_transaction(conn: psycopg.Connection) -> None:
    """Refuse to take a row lock that would be released as soon as the statement ends."""
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("a row lock needs an open transaction")
