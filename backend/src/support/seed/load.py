"""Inserts a built Seed into the store schema (M2 plan, Task 5)."""

from dataclasses import fields

import psycopg
from psycopg import sql

from support.seed.build import Seed

# Seed field -> store table, in foreign-key order (parents first). Row dataclass fields
# are named after the table's columns, so the column list comes from the dataclass.
TABLES = (
    ("customers", "customers"),
    ("products", "products"),
    ("variants", "product_variants"),
    ("orders", "orders"),
    ("order_items", "order_items"),
    ("refund_requests", "refund_requests"),
    ("refund_request_items", "refund_request_items"),
    ("payouts", "payouts"),
    ("exchanges", "exchanges"),
)


def load_seed(conn: psycopg.Connection, seed: Seed) -> None:
    """Insert every row with its explicit ID, then move each identity sequence past the
    seeded IDs, so the next runtime row gets max(id) + 1 (D10, spec §4 A6)."""
    with conn.cursor() as cur:
        for field_name, table in TABLES:
            rows = getattr(seed, field_name)
            if not rows:
                continue
            columns = [f.name for f in fields(rows[0])]
            insert = sql.SQL("INSERT INTO store.{} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() * len(columns)),
            )
            cur.executemany(insert, [tuple(getattr(r, c) for c in columns) for r in rows])
        identity_columns = cur.execute(
            "SELECT table_name, column_name FROM information_schema.columns"
            " WHERE table_schema = 'store' AND is_identity = 'YES' ORDER BY table_name"
        ).fetchall()
        for table, column in identity_columns:
            # setval with max = NULL (an empty table) changes nothing: the TRUNCATE before
            # the load already restarted that sequence.
            cur.execute(
                sql.SQL(
                    "SELECT setval(pg_get_serial_sequence({qualified}, {col}), max({ident}))"
                    " FROM store.{table}"
                ).format(
                    qualified=sql.Literal(f"store.{table}"),
                    col=sql.Literal(column),
                    ident=sql.Identifier(column),
                    table=sql.Identifier(table),
                )
            )
