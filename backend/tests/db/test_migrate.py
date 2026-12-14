from pathlib import Path

import psycopg
import pytest

from support.db.migrate import MigrationError, apply_migrations

pytestmark = pytest.mark.db


def _write(folder: Path, name: str, sql: str) -> None:
    (folder / name).write_text(sql, encoding="utf-8")


def test_migrations_apply_in_order_once(conn: psycopg.Connection, tmp_path: Path) -> None:
    # 002 depends on 001's table, so applying them out of order would fail.
    _write(tmp_path, "002_b.sql", "INSERT INTO mig_probe (x) VALUES (2);")
    _write(tmp_path, "001_a.sql", "CREATE TABLE mig_probe (x int);")
    assert apply_migrations(conn, tmp_path) == ["001_a.sql", "002_b.sql"]
    assert apply_migrations(conn, tmp_path) == []
    rows = conn.execute("SELECT x FROM mig_probe").fetchall()
    assert rows == [(2,)]


def test_changed_applied_migration_is_refused(conn: psycopg.Connection, tmp_path: Path) -> None:
    _write(tmp_path, "001_a.sql", "CREATE TABLE mig_probe (x int);")
    apply_migrations(conn, tmp_path)
    _write(tmp_path, "001_a.sql", "CREATE TABLE mig_probe (x bigint);")
    with pytest.raises(MigrationError, match="001_a.sql"):
        apply_migrations(conn, tmp_path)


def test_line_endings_do_not_count_as_a_change(conn: psycopg.Connection, tmp_path: Path) -> None:
    # Git on Windows may check a file out with CRLF line endings: the same migration.
    (tmp_path / "001_a.sql").write_bytes(b"CREATE TABLE mig_probe (x int);\n-- end\n")
    apply_migrations(conn, tmp_path)
    (tmp_path / "001_a.sql").write_bytes(b"CREATE TABLE mig_probe (x int);\r\n-- end\r\n")
    assert apply_migrations(conn, tmp_path) == []


def test_migration_007_adds_the_demo_columns(conn: psycopg.Connection) -> None:
    # The session's one conversation (M6 decision 5) and the hashed IP address (decision 7).
    rows = conn.execute(
        "SELECT table_schema, table_name, column_name, data_type, is_nullable"
        " FROM information_schema.columns"
        " WHERE (table_schema, table_name, column_name) IN"
        " (('store', 'sessions', 'conversation_id'), ('log', 'conversations', 'ip_hash'))"
        " ORDER BY table_schema"
    ).fetchall()
    assert rows == [
        ("log", "conversations", "ip_hash", "text", "YES"),
        ("store", "sessions", "conversation_id", "bigint", "YES"),
    ]


def test_migration_008_adds_staff_sessions_and_decided_by(conn: psycopg.Connection) -> None:
    # Staff sign-in (M8 Task 2; D22): sessions outside the store schema, so the demo
    # reseed keeps them, and who decided each refund (nullable: the seed's rows predate it).
    rows = conn.execute(
        "SELECT table_schema, table_name, column_name, data_type, is_nullable"
        " FROM information_schema.columns"
        " WHERE (table_schema, table_name) = ('auth', 'staff_sessions')"
        " OR (table_schema, table_name, column_name) = ('store', 'refund_requests', 'decided_by')"
        " ORDER BY table_schema, column_name"
    ).fetchall()
    assert rows == [
        ("auth", "staff_sessions", "created_at", "timestamp with time zone", "NO"),
        ("auth", "staff_sessions", "email", "text", "NO"),
        ("auth", "staff_sessions", "expires_at", "timestamp with time zone", "NO"),
        ("auth", "staff_sessions", "token_hash", "text", "NO"),
        ("store", "refund_requests", "decided_by", "text", "YES"),
    ]
