"""The obs tests' fixture (M9 plan, Tasks 1 and 3)."""

from collections.abc import Iterator

import psycopg
import pytest


@pytest.fixture
def log(conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """Empty log tables inside the `conn` fixture's transaction, which is always rolled back,
    so other tests' committed rows can't leak into the counts."""
    conn.execute("TRUNCATE log.llm_calls, log.tool_calls, log.messages, log.conversations CASCADE")
    yield conn
