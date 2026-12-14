"""Approving and rejecting refund requests: server functions, never tools (D2a, D6, D10).

A person calls these from the staff screen (M6). No LLM can reach them. Approval is the
only code that writes a payout, and it takes no amount: the payout copies the request's,
which the policy computed (D3 tightening 1).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import psycopg
from psycopg.rows import tuple_row

from support.db.transactions import require_idle_autocommit, use_read_committed

Outcome = Literal["approved", "rejected", "already_approved", "already_rejected", "not_found"]
_ALREADY: dict[str, Outcome] = {"approved": "already_approved", "rejected": "already_rejected"}


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    request_id: int
    payout_id: int | None  # set only when the request has a payout


def _check(conn: psycopg.Connection, now: datetime) -> None:
    require_idle_autocommit(conn)
    if now.utcoffset() is None:
        # Postgres would read it in its own time zone, and could date the payout wrongly.
        raise ValueError("naive datetime: pass a timezone-aware datetime")


def _decide(
    conn: psycopg.Connection,
    request_id: int,
    now: datetime,
    status: Literal["approved", "rejected"],
    decided_by: str,
) -> Decision:
    _check(conn, now)
    with conn.transaction(), conn.cursor(row_factory=tuple_row) as cur:
        use_read_committed(conn)
        # One statement checks and decides (M3 decision 3A). If another call decided this
        # request first, Postgres waits for it to commit, then checks `status = 'pending'`
        # again, so only one decision is ever made.
        row = cur.execute(
            "UPDATE store.refund_requests SET status = %s, decided_at = %s, decided_by = %s"
            " WHERE id = %s AND status = 'pending' RETURNING amount_paise, refund_method",
            (status, now, decided_by, request_id),
        ).fetchone()
        if row is None:
            return _current(cur, request_id)
        if status == "rejected":
            return Decision("rejected", request_id, None)
        payout = cur.execute(
            "INSERT INTO store.payouts (refund_request_id, amount_paise, refund_method,"
            " created_at) VALUES (%s, %s, %s, %s) RETURNING id",
            (request_id, *row, now),
        ).fetchone()
        assert payout is not None
        return Decision("approved", request_id, payout[0])


def _current(cur: psycopg.Cursor[tuple], request_id: int) -> Decision:
    """The request was already decided, or doesn't exist: say which, and write nothing.

    Each statement sees what was committed before it began (READ COMMITTED), so this sees
    the decision that the update above waited for.
    """
    row = cur.execute(
        "SELECT r.status, p.id FROM store.refund_requests r"
        " LEFT JOIN store.payouts p ON p.refund_request_id = r.id WHERE r.id = %s",
        (request_id,),
    ).fetchone()
    if row is None:
        return Decision("not_found", request_id, None)
    status, payout_id = row
    if status not in _ALREADY:
        # The update found no pending request, so this can't happen.
        raise RuntimeError(f"refund request {request_id} is still {status}")
    # An approved request with no payout (seeded request 3) stays that way: the
    # pending -> approved update is the only way to create a payout (M3 decision 3 (i)).
    return Decision(_ALREADY[status], request_id, payout_id)


def approve_refund(
    conn: psycopg.Connection, request_id: int, now: datetime, *, decided_by: str
) -> Decision:
    """Approve a pending request and pay it out in one transaction, dated `now`. The
    staff email is recorded on the request (M8; D22)."""
    return _decide(conn, request_id, now, "approved", decided_by)


def reject_refund(
    conn: psycopg.Connection, request_id: int, now: datetime, *, decided_by: str
) -> Decision:
    """Reject a pending request. Its items can be refunded again (D10 rule b)."""
    return _decide(conn, request_id, now, "rejected", decided_by)
