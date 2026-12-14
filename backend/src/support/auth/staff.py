"""The staff allowlist and staff sessions (M8 plan, Task 2; D22).

A staff token is random, given to the browser once, and stored only as its SHA-256, so
a copy of the database can't be used to sign in. Sessions last 8 hours (the table's
default) and are checked against the database clock.
"""

import hashlib
import secrets

import psycopg


def parse_allowlist(raw: str) -> frozenset[str]:
    """STAFF_EMAILS as typed into a dashboard: commas, spaces and capitals don't matter."""
    return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())


def is_staff(email: str, allowlist: frozenset[str]) -> bool:
    return email.strip().lower() in allowlist


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_staff_session(conn: psycopg.Connection, email: str) -> str:
    """A new 8-hour session for the email; returns the raw token. Expired rows go first."""
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        conn.execute("DELETE FROM auth.staff_sessions WHERE expires_at <= now()")
        conn.execute(
            "INSERT INTO auth.staff_sessions (token_hash, email) VALUES (%s, %s)",
            (_hash(token), email.strip().lower()),
        )
    return token


def staff_session_email(conn: psycopg.Connection, token: str) -> str | None:
    """The session's email, or None for an unknown or expired token."""
    row = conn.execute(
        "SELECT email FROM auth.staff_sessions WHERE token_hash = %s AND expires_at > now()",
        (_hash(token),),
    ).fetchone()
    return None if row is None else str(row[0])


def end_staff_session(conn: psycopg.Connection, token: str) -> None:
    conn.execute("DELETE FROM auth.staff_sessions WHERE token_hash = %s", (_hash(token),))
