"""The demo's quota caps and visitors' hashed addresses (M6 plan, decisions 7 and 8; D13).

The caps count customer messages in a rolling 24 hours from log.messages, which survives a
store reset and a cold start. A refused message is never saved, so it never counts.
"""

import hashlib
import hmac
from typing import Literal

import psycopg

from support.api.settings import Caps

Cap = Literal["session", "ip", "total"]

# Each cap's check and the row it counts happen under one advisory lock (D25), so
# simultaneous requests can't all pass the check. TURN_LOCK (customer.py) is 6.
CAP_LOCK = 7
MESSAGE_CAPS = 0
SESSION_CAPS = 1


class CapReached(Exception):
    """A new session would pass this session cap (D25)."""

    def __init__(self, cap: Literal["ip", "total"]) -> None:
        super().__init__(cap)
        self.cap: Literal["ip", "total"] = cap


# Log rows use real time (the database's clock), not the store's STORE_NOW. The evals'
# conversations (a run_id or a test_id) use their own quota and never count.
_COUNTS = """
SELECT count(*) FILTER (WHERE m.conversation_id = %(conversation)s),
       count(*) FILTER (WHERE c.ip_hash = %(ip_hash)s),
       count(*)
FROM log.messages m JOIN log.conversations c ON c.id = m.conversation_id
WHERE m.role = 'user'
  AND m.created_at > now() - interval '24 hours'
  AND c.run_id IS NULL AND c.test_id IS NULL
"""


# New demo sessions in the last 24 hours, the same way (M7 decision 5).
_SESSIONS = """
SELECT count(*) FILTER (WHERE ip_hash = %(ip_hash)s), count(*)
FROM log.conversations
WHERE created_at > now() - interval '24 hours' AND run_id IS NULL AND test_id IS NULL
"""


def hash_ip(address: str, key: str) -> str:
    """HMAC-SHA256 of the address, as hex. Without the key it can't be reversed by trying
    every IPv4 address, as a plain hash could."""
    return hmac.new(key.encode(), address.encode(), hashlib.sha256).hexdigest()


def lock_message_caps(conn: psycopg.Connection) -> None:
    """Wait for the message caps' lock (D25). Session-level: the connection is autocommit,
    so a transaction lock would end with this statement. Released by unlock_message_caps
    on the same connection, or when the connection closes."""
    conn.execute("SELECT pg_advisory_lock(%s, %s)", (CAP_LOCK, MESSAGE_CAPS))


def unlock_message_caps(conn: psycopg.Connection) -> None:
    conn.execute("SELECT pg_advisory_unlock(%s, %s)", (CAP_LOCK, MESSAGE_CAPS))


def check_caps(
    conn: psycopg.Connection, *, conversation_id: int, ip_hash: str, caps: Caps
) -> Cap | None:
    """Which cap one more message would pass, or None. A session has one conversation, so
    the session's count is its conversation's."""
    row = conn.execute(_COUNTS, {"conversation": conversation_id, "ip_hash": ip_hash}).fetchone()
    assert row is not None
    session, ip, total = (int(n) for n in row)
    if session >= caps.per_session:
        return "session"
    if ip >= caps.per_ip:
        return "ip"
    if total >= caps.total:
        return "total"
    return None


def check_session_caps(
    conn: psycopg.Connection, *, ip_hash: str, caps: Caps
) -> Literal["ip", "total"] | None:
    """Which session cap one more session would pass, or None."""
    row = conn.execute(_SESSIONS, {"ip_hash": ip_hash}).fetchone()
    assert row is not None
    ip, total = (int(n) for n in row)
    if ip >= caps.sessions_per_ip:
        return "ip"
    if total >= caps.sessions_total:
        return "total"
    return None
