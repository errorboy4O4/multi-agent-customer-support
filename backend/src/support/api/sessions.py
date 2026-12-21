"""A demo session and its one conversation (M6 plan, decision 5; D11 tightening 1).

The token is the only thing the browser keeps. The customer and the conversation are
both looked up from it on the server, so a request can never name either.
"""

from datetime import datetime

import psycopg

from support.api.quota import CAP_LOCK, SESSION_CAPS, CapReached, check_session_caps
from support.api.settings import Caps
from support.auth.tokens import token_hash
from support.db.conversations import Architecture, create_conversation
from support.db.transactions import use_read_committed
from support.tools.context import SessionError, create_session


def start_session(
    conn: psycopg.Connection,
    customer_id: int,
    *,
    architecture: Architecture,
    ip_hash: str,
    now: datetime,
    caps: Caps,
) -> str:
    """Create the session and its conversation in one transaction; returns the token.

    The session caps are checked inside it, under a lock the commit releases (D25), so
    simultaneous requests can't both pass them. Raises CapReached if one would be passed,
    and LookupError if there's no such customer.
    """
    with conn.transaction():
        # First, so the count after the lock wait sees a session committed during it,
        # whatever the connection's default isolation (D25 final review; M3's rule).
        use_read_committed(conn)
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (CAP_LOCK, SESSION_CAPS))
        reached = check_session_caps(conn, ip_hash=ip_hash, caps=caps)
        if reached is not None:
            raise CapReached(reached)
        found = conn.execute(
            "SELECT 1 FROM store.customers WHERE id = %s", (customer_id,)
        ).fetchone()
        if found is None:
            raise LookupError("no such customer")
        conversation = create_conversation(
            conn, customer_id, architecture=architecture, ip_hash=ip_hash
        )
        token = create_session(conn, customer_id, now)
        conn.execute(
            "UPDATE store.sessions SET conversation_id = %s WHERE token_hash = %s",
            (conversation, token_hash(token)),
        )
    return token


def session_conversation(conn: psycopg.Connection, token: str) -> tuple[int, int]:
    """(customer_id, conversation_id) for the token. Raises SessionError for an unknown
    token, for example one issued before a store reset."""
    row = conn.execute(
        "SELECT customer_id, conversation_id FROM store.sessions WHERE token_hash = %s",
        (token_hash(token),),
    ).fetchone()
    if row is None or row[1] is None:
        raise SessionError("unknown session token")  # never the token itself: it's a secret
    return int(row[0]), int(row[1])
