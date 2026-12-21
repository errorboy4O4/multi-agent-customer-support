"""The staff endpoints: refund approvals and the handoff inbox (M6 plan, Task 5; Review
Focus 4). The `api` fixture resets the store before and after each test."""

import psycopg
import pytest
from api_helpers import STAFF_EMAIL, staff_login, start
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from google_keys import FakeGoogleKeys
from langchain_core.messages import AIMessage

from support.agents.nodes import FIXED_REPLIES
from support.auth.tokens import token_hash

pytestmark = pytest.mark.db

PENDING = 2  # seeded: ORD-1018
UNPAID = 3  # seeded: ORD-1019, approved with no payout (M3 decision 3 (i))


@pytest.fixture(autouse=True)
def signed_in(api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection) -> None:
    """Every request in this file carries a staff token (M8 Task 3; D22)."""
    db.execute("DELETE FROM auth.staff_sessions")
    api.headers.update(staff_login(api, google))


def _payouts(db: psycopg.Connection, request_id: int) -> list[int]:
    rows = db.execute(
        "SELECT id FROM store.payouts WHERE refund_request_id = %s", (request_id,)
    ).fetchall()
    return [r[0] for r in rows]


def _decide(api: TestClient, request_id: int, action: str) -> dict:
    response = api.post(f"/api/staff/refunds/{request_id}/{action}")
    assert response.status_code == 200, response.text
    return response.json()


def test_refunds_list_shows_seed_requests_with_paid_flag(
    api: TestClient, db: psycopg.Connection
) -> None:
    refunds = api.get("/api/staff/refunds").json()
    assert len(refunds) == 18
    created = [r["created_at"] for r in refunds]
    assert created == sorted(created, reverse=True)  # newest first
    by_order = {r["order_id"]: r for r in refunds}
    unpaid = by_order["ORD-1019"]
    product = db.execute(
        "SELECT p.name, v.size FROM store.order_items i"
        " JOIN store.product_variants v ON v.id = i.variant_id"
        " JOIN store.products p ON p.id = v.product_id WHERE i.id = 'ITM-1019-1'"
    ).fetchone()
    assert product is not None
    name = db.execute(
        "SELECT full_name FROM store.customers c JOIN store.orders o"
        " ON o.customer_id = c.id WHERE o.id = 'ORD-1019'"
    ).fetchone()
    assert name is not None
    assert {k: unpaid[k] for k in unpaid if k not in ("created_at", "decided_at")} == {
        "id": UNPAID,
        "order_id": "ORD-1019",
        "customer_name": name[0],
        "items": [{"item_id": "ITM-1019-1", "product": product[0], "size": product[1]}],
        "amount_inr": "1299.00",
        "refund_method": "original_payment",
        "reason": unpaid["reason"],
        "status": "approved",
        "paid": False,
        "decided_by": None,  # the seed's decision predates staff sign-in (M8)
    }
    assert unpaid["reason"] and unpaid["decided_at"]
    assert by_order["ORD-1017"]["paid"] is True
    assert (by_order["ORD-1018"]["status"], by_order["ORD-1018"]["decided_at"]) == (
        "pending",
        None,
    )


def test_approve_twice_gives_one_payout(api: TestClient, db: psycopg.Connection) -> None:
    first = _decide(api, PENDING, "approve")
    assert first["outcome"] == "approved" and first["payout_id"] is not None
    second = _decide(api, PENDING, "approve")
    assert second == {
        "outcome": "already_approved",
        "request_id": PENDING,
        "payout_id": first["payout_id"],
    }
    assert _payouts(db, PENDING) == [first["payout_id"]]
    listed = {r["id"]: r for r in api.get("/api/staff/refunds").json()}[PENDING]
    assert (listed["status"], listed["paid"]) == ("approved", True)


def test_approve_after_reject_is_already_rejected(api: TestClient, db: psycopg.Connection) -> None:
    assert _decide(api, PENDING, "reject") == {
        "outcome": "rejected",
        "request_id": PENDING,
        "payout_id": None,
    }
    assert _decide(api, PENDING, "approve")["outcome"] == "already_rejected"
    assert _payouts(db, PENDING) == []


def test_approving_the_unpaid_seed_request_writes_nothing(
    api: TestClient, db: psycopg.Connection
) -> None:
    assert _decide(api, UNPAID, "approve") == {
        "outcome": "already_approved",
        "request_id": UNPAID,
        "payout_id": None,
    }
    assert _payouts(db, UNPAID) == []


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_unknown_request_is_404(api: TestClient, action: str) -> None:
    response = api.post(f"/api/staff/refunds/9999/{action}")
    assert (response.status_code, response.json()) == (
        404,
        {"detail": "No such refund request."},
    )


def test_handoff_from_a_chat_appears_with_its_transcript(
    api: TestClient, db: psycopg.Connection, model: ScriptedChatModel
) -> None:
    headers = start(api, customer_id=2)
    model.replies.append(AIMessage("human_requested"))
    reply = api.post("/api/chat", headers=headers, json={"text": "I want a person"}).json()
    conversation = db.execute(
        "SELECT conversation_id FROM store.sessions WHERE token_hash = %s",
        (token_hash(headers["X-Session-Token"]),),
    ).fetchone()
    name = db.execute("SELECT full_name FROM store.customers WHERE id = 2").fetchone()
    assert conversation is not None and name is not None
    handoffs = api.get("/api/staff/handoffs").json()
    assert len(handoffs) == 1
    handoff = handoffs[0]
    assert handoff["created_at"]
    assert {k: v for k, v in handoff.items() if k != "created_at"} == {
        "id": "HO-1",
        "reason": "human_requested",
        "summary": "Routed as human_requested. Customer said: I want a person",
        "customer_name": name[0],
        "order_id": None,
        "conversation_id": conversation[0],
    }
    transcript = api.get(f"/api/staff/conversations/{conversation[0]}").json()
    assert transcript == {
        "customer_name": name[0],
        "messages": [
            {"role": "customer", "text": "I want a person"},
            {"role": "agent", "text": FIXED_REPLIES["handoff"].format(handoff_id="HO-1")},
        ],
    }
    assert reply["reply"] == transcript["messages"][1]["text"]


def test_unknown_conversation_is_404(api: TestClient) -> None:
    response = api.get("/api/staff/conversations/999999999")
    assert (response.status_code, response.json()) == (404, {"detail": "No such conversation."})


@pytest.mark.parametrize(("action", "status"), [("approve", "approved"), ("reject", "rejected")])
def test_a_decision_records_who_made_it(
    api: TestClient, db: psycopg.Connection, action: str, status: str
) -> None:
    _decide(api, PENDING, action)
    row = db.execute(
        "SELECT status, decided_by FROM store.refund_requests WHERE id = %s", (PENDING,)
    ).fetchone()
    assert row == (status, STAFF_EMAIL)
    listed = {r["id"]: r for r in api.get("/api/staff/refunds").json()}
    assert listed[PENDING]["decided_by"] == STAFF_EMAIL
    assert listed[UNPAID]["decided_by"] is None  # the seed's decision predates sign-in
