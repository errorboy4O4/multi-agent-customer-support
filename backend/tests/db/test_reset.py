"""The reset rebuilds the identical seed, IDs included (D10, spec §4 A6; M2 plan, Task 5).

These tests commit, so they use the autocommit `db` fixture (conftest.py), which resets
again on the way out: the other db tests always find the plain seed.
"""

import psycopg
import pytest
from psycopg import sql

from support.db.reset import reset_store, table_hashes
from support.seed.build import Seed, build_seed

pytestmark = pytest.mark.db

SEEDED_TABLES = {
    "customers": "customers",
    "products": "products",
    "product_variants": "variants",
    "orders": "orders",
    "order_items": "order_items",
    "refund_requests": "refund_requests",
    "refund_request_items": "refund_request_items",
    "payouts": "payouts",
    "exchanges": "exchanges",
}


@pytest.fixture(scope="module")
def seed() -> Seed:
    return build_seed()


def _count(conn: psycopg.Connection, table: str) -> int:
    row = conn.execute(sql.SQL("SELECT count(*) FROM store.{}").format(sql.Identifier(table)))
    result = row.fetchone()
    assert result is not None
    return int(result[0])


def _new_refund_request(conn: psycopg.Connection) -> int:
    # Request and item in one transaction: a request with no items is refused (003).
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO store.refund_requests (order_id, customer_id, amount_paise,"
            " refund_method, reason) VALUES ('ORD-1001', 1, 49900, 'original_payment', 'test')"
            " RETURNING id"
        ).fetchone()
        assert row is not None
        conn.execute(
            "INSERT INTO store.refund_request_items (refund_request_id, order_id, order_item_id)"
            " VALUES (%s, 'ORD-1001', 'ITM-1001-1')",
            (row[0],),
        )
    return int(row[0])


def _new_handoff(conn: psycopg.Connection) -> int:
    row = conn.execute(
        "INSERT INTO store.handoffs (customer_id, reason, summary) VALUES (1, 'angry', 'x')"
        " RETURNING id"
    ).fetchone()
    assert row is not None
    return int(row[0])


def test_reset_twice_identical_hashes(db: psycopg.Connection, seed: Seed) -> None:
    first = table_hashes(db)
    reset_store(db, seed)
    assert table_hashes(db) == first
    assert set(first) >= set(SEEDED_TABLES) | {"handoffs", "sessions"}


def test_reset_restarts_identity(db: psycopg.Connection, seed: Seed) -> None:
    expected = max(r.id for r in seed.refund_requests) + 1
    assert _new_refund_request(db) == expected
    assert _new_handoff(db) == 1  # a table the seed leaves empty
    reset_store(db, seed)
    assert _new_refund_request(db) == expected
    assert _new_handoff(db) == 1


def test_reset_clears_runtime_rows(db: psycopg.Connection, seed: Seed) -> None:
    db.execute("INSERT INTO store.sessions (token_hash, customer_id) VALUES ('t-1', 1)")
    db.execute("INSERT INTO store.handoffs (customer_id, reason, summary) VALUES (1, 'angry', 'x')")
    _new_refund_request(db)
    reset_store(db, seed)
    assert _count(db, "sessions") == 0
    assert _count(db, "handoffs") == 0
    assert _count(db, "refund_requests") == len(seed.refund_requests)


def test_reset_keeps_log_rows(db: psycopg.Connection, seed: Seed) -> None:
    # D10: the log outlives every reset, so eval runs can be read back afterwards.
    row = db.execute(
        "INSERT INTO log.llm_calls (provider, model, latency_ms) VALUES ('gemini', 'm', 1)"
        " RETURNING id"
    ).fetchone()
    assert row is not None
    try:
        reset_store(db, seed)
        kept = db.execute("SELECT count(*) FROM log.llm_calls WHERE id = %s", (row[0],))
        assert kept.fetchone() == (1,)
    finally:
        db.execute("DELETE FROM log.llm_calls WHERE id = %s", (row[0],))


def test_db_counts_match_seed(db: psycopg.Connection, seed: Seed) -> None:
    tables = [
        r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'store'")
    ]
    for table in tables:
        expected = len(getattr(seed, SEEDED_TABLES[table])) if table in SEEDED_TABLES else 0
        assert _count(db, table) == expected, table
    assert (_count(db, "customers"), _count(db, "products"), _count(db, "orders")) == (50, 41, 201)


def test_reset_keeps_staff_sessions(db: psycopg.Connection) -> None:
    # The deployed demo reseeds on every start (D13); staff stay signed in (M8 decision 5).
    db.execute("INSERT INTO auth.staff_sessions (token_hash, email) VALUES ('h-reset', 'a@b.in')")
    try:
        reset_store(db)
        row = db.execute(
            "SELECT email FROM auth.staff_sessions WHERE token_hash = 'h-reset'"
        ).fetchone()
        assert row == ("a@b.in",)
    finally:
        db.execute("DELETE FROM auth.staff_sessions WHERE token_hash = 'h-reset'")
