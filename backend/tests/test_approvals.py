"""approve_refund and reject_refund (D2a, D6, D10; M3 plan, Task 5)."""

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from concurrency import (
    STRICTER_DEFAULTS,
    default_isolation,
    run_in_thread,
    set_default_isolation,
    wait_until_blocked,
)
from fakes import said_yes

from support.approvals import Decision, Outcome, approve_refund, reject_refund
from support.db.reset import table_hashes
from support.seed.build import STORE_NOW
from support.tools.context import ToolContext
from support.tools.impl import get_order, request_refund

pytestmark = pytest.mark.db

PENDING = 2  # RR-2 on ORD-1018, customer 3: ₹899 to UPI, the only pending seeded request
NEXT_PAYOUT = 16  # 15 payouts are seeded
LATER = STORE_NOW + timedelta(hours=3)
DECIDE = {"approve": approve_refund, "reject": reject_refund}


def _ctx(conn: psycopg.Connection, customer_id: int) -> ToolContext:
    return ToolContext(conn, customer_id, 0, turn=1, now=STORE_NOW, agreed=said_yes)


def _request(conn: psycopg.Connection, request_id: int) -> tuple[Any, ...] | None:
    return conn.execute(
        "SELECT status, decided_at FROM store.refund_requests WHERE id = %s", (request_id,)
    ).fetchone()


def _payouts(conn: psycopg.Connection, request_id: int) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT id, request_status, amount_paise, refund_method, created_at"
        " FROM store.payouts WHERE refund_request_id = %s",
        (request_id,),
    ).fetchall()


def _changed(before: dict[str, str], after: dict[str, str]) -> set[str]:
    return {table for table in after if after[table] != before[table]}


def _paid_on(conn: psycopg.Connection, customer_id: int, order_id: str) -> list[Any]:
    requests = get_order(_ctx(conn, customer_id), order_id)["refund_requests"]
    return [(r["status"], r["paid_on"]) for r in requests]


# --- one decision -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("order", "amount", "method"),
    [
        (None, 89900, "original_payment"),  # the seeded pending request
        (("ORD-1002", 2), 62903, "store_credit"),  # a new one: COD, after the coupon split
    ],
    ids=["seeded_upi", "new_store_credit"],
)
def test_approve_pays_out_exact_amount(
    db: psycopg.Connection, order: tuple[str, int] | None, amount: int, method: str
) -> None:
    request_id = PENDING
    if order is not None:
        order_id, customer_id = order
        with db.transaction():
            item_ids = [order_id.replace("ORD", "ITM") + "-1"]
            made = request_refund(_ctx(db, customer_id), order_id, item_ids, "Too big")
        request_id = int(made["request_id"].removeprefix("RR-"))
    before = table_hashes(db)
    decision = approve_refund(db, request_id, LATER, decided_by="staff@example.com")
    assert decision == Decision("approved", request_id, NEXT_PAYOUT)
    assert _request(db, request_id) == ("approved", LATER)
    # The payout copies the request: nobody passes an amount or a method.
    assert _payouts(db, request_id) == [(NEXT_PAYOUT, "approved", amount, method, LATER)]
    # refund_request_items changes only by its copy of the request's status.
    after = table_hashes(db)
    assert _changed(before, after) == {"refund_requests", "refund_request_items", "payouts"}


def test_reject_pays_nothing_and_frees_items(db: psycopg.Connection) -> None:
    before = table_hashes(db)
    assert reject_refund(db, PENDING, LATER, decided_by="staff@example.com") == Decision(
        "rejected", PENDING, None
    )
    assert _request(db, PENDING) == ("rejected", LATER)
    assert _payouts(db, PENDING) == []
    after = table_hashes(db)
    assert _changed(before, after) == {"refund_requests", "refund_request_items"}
    # D10 rule b: a rejected request no longer holds its item.
    with db.transaction():
        again = request_refund(_ctx(db, 3), "ORD-1018", ["ITM-1018-1"], "Still too big")
    assert again["created"] is True


@pytest.mark.parametrize("request_id", [0, -1, 19, 2**63])  # 19: the next ID; 2**63: no bigint
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_approve_unknown_request(db: psycopg.Connection, action: str, request_id: int) -> None:
    before = table_hashes(db)
    assert DECIDE[action](db, request_id, LATER, decided_by="staff@example.com") == Decision(
        "not_found", request_id, None
    )
    assert table_hashes(db) == before


@pytest.mark.parametrize(
    ("first", "second", "outcome"),
    [
        ("approve", "approve", "already_approved"),  # a double click
        ("approve", "reject", "already_approved"),  # a paid request can't be rejected
        ("reject", "reject", "already_rejected"),
        ("reject", "approve", "already_rejected"),
    ],
)
def test_second_decision_returns_current_state(
    db: psycopg.Connection, first: str, second: str, outcome: Outcome
) -> None:
    decided = DECIDE[first](db, PENDING, LATER, decided_by="staff@example.com")
    before = table_hashes(db)
    # Later, so a second write would show in decided_at.
    again = DECIDE[second](db, PENDING, LATER + timedelta(days=1), decided_by="staff@example.com")
    assert again == Decision(outcome, PENDING, decided.payout_id)
    assert table_hashes(db) == before


@pytest.mark.parametrize(
    ("request_id", "decision"),
    [
        (1, Decision("already_approved", 1, 1)),  # RR-1 on ORD-1017, paid
        (4, Decision("already_rejected", 4, None)),  # RR-4 on ORD-1020
    ],
    ids=["paid", "rejected"],
)
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_seeded_decisions_return_current_state(
    db: psycopg.Connection, action: str, request_id: int, decision: Decision
) -> None:
    before = table_hashes(db)
    assert DECIDE[action](db, request_id, LATER, decided_by="staff@example.com") == decision
    assert table_hashes(db) == before


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_approved_without_payout_is_not_paid(db: psycopg.Connection, action: str) -> None:
    # RR-3 on ORD-1019: approved in the seed, never paid. Nothing in v1 can pay it, and the
    # pending -> approved update is the only way to create a payout (M3 decision 3 (i)).
    before = table_hashes(db)
    assert DECIDE[action](db, 3, LATER, decided_by="staff@example.com") == Decision(
        "already_approved", 3, None
    )
    assert table_hashes(db) == before


def test_failed_payout_leaves_request_pending(db: psycopg.Connection) -> None:
    # The error reports the status the trigger sees, which proves the request was already
    # approved when the payout failed. Without one transaction, it would stay approved
    # with no payout, a state the app must never create. The reset doesn't remove
    # functions or triggers, so `finally` does.
    before = table_hashes(db)
    db.execute(
        "CREATE FUNCTION store.fail_payout_for_test() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN RAISE EXCEPTION 'request is %', (SELECT status FROM store.refund_requests"
        " WHERE id = NEW.refund_request_id) USING ERRCODE = 'restrict_violation'; END $$"
    )
    try:
        db.execute(
            "CREATE TRIGGER fail_payout_for_test BEFORE INSERT ON store.payouts"
            " FOR EACH ROW EXECUTE FUNCTION store.fail_payout_for_test()"
        )
        with pytest.raises(psycopg.errors.RestrictViolation, match="request is approved\n"):
            approve_refund(db, PENDING, LATER, decided_by="staff@example.com")
    finally:
        db.execute("DROP FUNCTION store.fail_payout_for_test() CASCADE")  # its trigger too
    assert table_hashes(db) == before
    assert _request(db, PENDING) == ("pending", None)
    # With the fault gone, the same call works. Its payout is 17, not 16: a rollback
    # doesn't give back an ID the failed insert took, so payout IDs can have gaps.
    assert approve_refund(db, PENDING, LATER, decided_by="staff@example.com") == Decision(
        "approved", PENDING, NEXT_PAYOUT + 1
    )


# --- paid_on in get_order ---------------------------------------------------------------


def test_approval_sets_paid_on(db: psycopg.Connection) -> None:
    assert _paid_on(db, 3, "ORD-1018") == [("pending_approval", None)]
    # 20:00 UTC on 4 Dec is 01:30 on 5 Dec in India: a UTC date would say the 4th.
    approve_refund(
        db, PENDING, datetime(2026, 12, 4, 20, 0, tzinfo=UTC), decided_by="staff@example.com"
    )
    assert _paid_on(db, 3, "ORD-1018") == [("approved", "2026-12-05")]
    approve_refund(
        db, PENDING, datetime(2026, 12, 9, 12, 0, tzinfo=UTC), decided_by="staff@example.com"
    )
    assert _paid_on(db, 3, "ORD-1018") == [("approved", "2026-12-05")]


def test_paid_on_stays_null_without_a_payout(db: psycopg.Connection) -> None:
    reject_refund(db, PENDING, LATER, decided_by="staff@example.com")
    assert _paid_on(db, 3, "ORD-1018") == [("rejected", None)]
    for decide in (approve_refund, reject_refund):
        decide(db, 3, LATER, decided_by="staff@example.com")
        # Approved, but not paid: the agent mustn't say the money was sent (D3).
        assert _paid_on(db, 4, "ORD-1019") == [("approved", None)]


# --- connections they refuse ------------------------------------------------------------


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_approvals_refuse_a_connection_they_cannot_commit_on(
    db: psycopg.Connection, db2: psycopg.Connection, conn: psycopg.Connection, action: str
) -> None:
    # `conn` comes last, so it rolls back first. If a broken check let the call run on it,
    # its row lock would otherwise block db's reset at the end, and the test would hang
    # instead of failing (measured).
    before = table_hashes(db2)
    # `conn` isn't autocommit: its work would be lost when its transaction rolls back.
    with pytest.raises(RuntimeError, match="autocommit"):
        DECIDE[action](conn, PENDING, LATER, decided_by="staff@example.com")
    # Inside an open transaction, conn.transaction() would only be a savepoint.
    with db.transaction():
        with pytest.raises(RuntimeError, match="open transaction"):
            DECIDE[action](db, PENDING, LATER, decided_by="staff@example.com")
    assert table_hashes(db2) == before


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_approvals_refuse_a_naive_now(db: psycopg.Connection, action: str) -> None:
    # Postgres would read it in its own time zone, so the date could be wrong.
    before = table_hashes(db)
    with pytest.raises(ValueError, match="naive"):
        DECIDE[action](db, PENDING, datetime(2026, 12, 1, 12, 0), decided_by="staff@example.com")
    assert table_hashes(db) == before


# --- races (D10 rule c, D12) ------------------------------------------------------------


def _first_decision_waits_for(
    db: psycopg.Connection, db2: psycopg.Connection, first: str, second: str
) -> tuple[int | None, Decision]:
    """A decides by plain SQL in an open transaction; B's call has to wait until A
    commits. Returns A's payout ID and B's decision."""
    status = {"approve": "approved", "reject": "rejected"}[first]
    with db.transaction():
        row = db.execute(
            "UPDATE store.refund_requests SET status = %s, decided_at = %s"
            " WHERE id = %s AND status = 'pending' RETURNING amount_paise, refund_method",
            (status, STORE_NOW, PENDING),
        ).fetchone()
        assert row is not None
        payout_id = None
        if first == "approve":
            paid = db.execute(
                "INSERT INTO store.payouts (refund_request_id, amount_paise, refund_method,"
                " created_at) VALUES (%s, %s, %s, %s) RETURNING id",
                (PENDING, *row, STORE_NOW),
            ).fetchone()
            assert paid is not None
            payout_id = paid[0]
        waiting = run_in_thread(
            lambda: DECIDE[second](db2, PENDING, LATER, decided_by="staff@example.com")
        )
        wait_until_blocked(db, db2.info.backend_pid)
    return payout_id, waiting.result(timeout=5)


@pytest.mark.parametrize("default", STRICTER_DEFAULTS)
def test_concurrent_approvals_one_payout(
    db: psycopg.Connection, db2: psycopg.Connection, default: str
) -> None:
    # B read "pending" before A committed. Postgres checks `status = 'pending'` again
    # after A commits, so B updates nothing and reads A's payout. Under a stricter default
    # B would get a serialization error instead, so the approval sets READ COMMITTED.
    set_default_isolation(db2, default)
    payout_id, second = _first_decision_waits_for(db, db2, "approve", "approve")
    assert payout_id == NEXT_PAYOUT
    assert second == Decision("already_approved", PENDING, payout_id)
    assert [p[0] for p in _payouts(db, PENDING)] == [payout_id]
    assert _request(db, PENDING) == ("approved", STORE_NOW)


@pytest.mark.parametrize("default", STRICTER_DEFAULTS)
@pytest.mark.parametrize(
    ("first", "second", "outcome", "status"),
    [
        ("approve", "reject", "already_approved", "approved"),
        ("reject", "approve", "already_rejected", "rejected"),
    ],
)
def test_approve_and_reject_race(
    db: psycopg.Connection,
    db2: psycopg.Connection,
    first: str,
    second: str,
    outcome: Outcome,
    status: str,
    default: str,
) -> None:
    set_default_isolation(db2, default)
    payout_id, decision = _first_decision_waits_for(db, db2, first, second)
    assert decision == Decision(outcome, PENDING, payout_id)
    # Only the first decision sticks, and the payouts agree with it.
    assert _request(db, PENDING) == (status, STORE_NOW)
    assert [p[0] for p in _payouts(db, PENDING)] == ([payout_id] if payout_id else [])
    assert default_isolation(db2) == default  # the caller's connection is unchanged


def test_approvals_import_no_llm_code() -> None:
    # A fresh interpreter: this test process has already imported LangChain (D6).
    code = (
        "import sys, support.approvals\n"
        "print(','.join(sorted(m for m in sys.modules"
        " if m.startswith(('langchain', 'langgraph', 'support.llm')))))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""
