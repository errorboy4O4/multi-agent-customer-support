"""Resets the store schema to the fixed seed (D10; M2 plan, Task 5).

    uv run python -m support.db.reset     (from backend/, against DATABASE_URL)

Only `store` is touched: the `log` schema (conversations, LLM calls) survives every
reset (D10). The table list is read from the database, never kept by hand, so a new
store table can't be missed (D10, option B's rejection reason).
"""

import psycopg
from psycopg import sql

from support.db.connection import connect, database_url, describe_target
from support.seed.build import Seed, build_seed
from support.seed.load import load_seed


def _tables(conn: psycopg.Connection, schema: str) -> list[str]:
    rows = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = %s ORDER BY tablename", (schema,)
    ).fetchall()
    return [r[0] for r in rows]


def reset_store(conn: psycopg.Connection, seed: Seed | None = None) -> None:
    """Truncate every store table, restarting its IDs, and load the seed: one transaction,
    so a failure leaves the old data in place."""
    seed = seed or build_seed()
    with conn.transaction():
        tables = sql.SQL(", ").join(sql.Identifier("store", t) for t in _tables(conn, "store"))
        conn.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(tables))
        load_seed(conn, seed)


def table_hashes(conn: psycopg.Connection, schema: str = "store") -> dict[str, str]:
    """One md5 per table over its rows' text, in a fixed order: equal hashes, equal data."""
    hashes: dict[str, str] = {}
    for table in _tables(conn, schema):
        row = conn.execute(
            sql.SQL(
                "SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) FROM {} t"
            ).format(sql.Identifier(schema, table))
        ).fetchone()
        assert row is not None
        hashes[table] = row[0]
    return hashes


def main() -> int:
    url = database_url()
    print(f"resetting store on {describe_target(url)}")
    with connect(url) as conn:
        reset_store(conn)
        for table in _tables(conn, "store"):
            count = conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier("store", table))
            ).fetchone()
            print(f"  {table}: {count[0] if count else 0}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
