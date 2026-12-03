"""Helpers for two-connection race tests (M3 plan, Task 3).

A race test controls the timing instead of hoping for it. Connection A holds a lock, B
starts in a thread, and the test goes on only once Postgres says B is waiting for a lock.
"""

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future

import psycopg
import pytest


def run_in_thread[T](fn: Callable[[], T]) -> Future[T]:
    """Run fn in a thread. The future gives its result, or raises what it raised."""
    future: Future[T] = Future()

    def work() -> None:
        try:
            future.set_result(fn())
        except BaseException as exc:
            future.set_exception(exc)

    # A daemon, so a call that is stuck on a lock can't keep pytest from exiting.
    threading.Thread(target=work, daemon=True).start()
    return future


# A stricter default than Postgres's own, as a pool, a role or a database setting could
# give a connection (M3 final review, Important 1).
STRICTER_DEFAULTS = ["read committed", "repeatable read"]


def set_default_isolation(conn: psycopg.Connection, level: str) -> None:
    """Set the isolation level every later transaction on this connection starts with."""
    conn.execute("SELECT set_config('default_transaction_isolation', %s, false)", (level,))


def default_isolation(conn: psycopg.Connection) -> str:
    row = conn.execute("SHOW default_transaction_isolation").fetchone()
    assert row is not None
    return row[0]


def wait_until_blocked(observer: psycopg.Connection, pid: int, timeout_s: float = 5.0) -> None:
    """Return once that backend is waiting for a lock, or fail the test.

    The observer can be inside its own transaction: Postgres reads wait_event_type live
    there. `state` is cached until the transaction ends, so this doesn't use it.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        row = observer.execute(
            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (pid,)
        ).fetchone()
        if row == ("Lock",):
            return
        if time.monotonic() >= deadline:
            pytest.fail(f"backend {pid} didn't wait for a lock within {timeout_s} s: {row}")
        time.sleep(0.02)
