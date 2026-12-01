"""The race-test helpers themselves: if they always passed, so would every race test."""

import psycopg
import pytest
from concurrency import run_in_thread, wait_until_blocked


@pytest.mark.db
def test_wait_until_blocked_fails_if_nothing_waits(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    with pytest.raises(pytest.fail.Exception, match="didn't wait for a lock"):
        wait_until_blocked(db, db2.info.backend_pid, timeout_s=0.1)


def test_run_in_thread_returns_or_raises() -> None:
    assert run_in_thread(lambda: 42).result(timeout=5) == 42
    with pytest.raises(ZeroDivisionError):
        run_in_thread(lambda: 1 // 0).result(timeout=5)
