"""get_order, list_my_orders and create_handoff (D7; M3 plan, Task 2)."""

import json
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from support.db.conversations import create_conversation
from support.db.reset import table_hashes
from support.seed.build import STORE_NOW, build_seed
from support.tools.context import ToolContext, ToolError
from support.tools.dispatch import run_tool
from support.tools.impl import create_handoff, get_order, inr, ist_date, list_my_orders
from support.tools.schemas import TOOL_SPECS, HandoffReason

ALL_TOOLS = frozenset(TOOL_SPECS)
NOT_FOUND = {"error": "not_found"}


def _ctx(conn: psycopg.Connection, customer_id: int, conversation_id: int = 0) -> ToolContext:
    return ToolContext(conn, customer_id, conversation_id, turn=1, now=STORE_NOW)


@pytest.fixture
def live(db: psycopg.Connection) -> ToolContext:
    """Customer 1 on a real conversation, for calls that go through run_tool."""
    return _ctx(db, 1, create_conversation(db, 1))


def _call(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return run_tool(ctx, name, args, allowed=ALL_TOOLS)  # the real tools


def test_inr() -> None:
    assert [inr(p) for p in (80734, 69900, 5, 100)] == ["807.34", "699.00", "0.05", "1.00"]


def test_ist_date() -> None:
    # 18:30 UTC is midnight in India.
    assert ist_date(datetime(2026, 11, 28, 18, 29, tzinfo=UTC)) == "2026-11-28"
    assert ist_date(datetime(2026, 11, 28, 18, 30, tzinfo=UTC)) == "2026-11-29"


# --- get_order --------------------------------------------------------------------------


@pytest.mark.db
def test_get_order_own_order(conn: psycopg.Connection) -> None:
    assert get_order(_ctx(conn, 1), "ORD-1001") == {
        "order_id": "ORD-1001",
        "status": "delivered",
        "payment_method": "upi",
        "placed_on": "2026-11-26",
        "delivered_on": "2026-11-29",
        "items": [
            {
                "item_id": "ITM-1001-1",
                "name": "Classic Crew Tee",
                "size": "M",
                "price_inr": "499.00",
            }
        ],
        "coupon_code": None,
        "refund_requests": [],
        "exchanges": [],
    }


@pytest.mark.db
def test_get_order_with_coupon_and_several_items(conn: psycopg.Connection) -> None:
    result = get_order(_ctx(conn, 2), "ORD-1002")
    assert (result["payment_method"], result["coupon_code"]) == ("cod", "FLAT200")
    assert [(i["item_id"], i["price_inr"]) for i in result["items"]] == [
        ("ITM-1002-1", "699.00"),
        ("ITM-1002-2", "1299.00"),
    ]


@pytest.mark.db
def test_get_order_not_delivered_yet(conn: psycopg.Connection) -> None:
    seed = build_seed()
    order = next(o for o in seed.orders if o.status == "shipped")
    result = get_order(_ctx(conn, order.customer_id), order.id)
    assert (result["status"], result["delivered_on"]) == ("shipped", None)


@pytest.mark.db
@pytest.mark.parametrize(
    ("customer_id", "order_id", "expected"),
    [
        (3, "ORD-1018", ("RR-2", "pending_approval", "899.00", "original payment (UPI)", None)),
        (4, "ORD-1019", ("RR-3", "approved", "1299.00", "original payment (card)", None)),
        (5, "ORD-1020", ("RR-4", "rejected", "1399.00", "original payment (UPI)", None)),
        # Paid out: only a payout gives paid_on, never the status (M3 plan, Task 5).
        (2, "ORD-1017", ("RR-1", "approved", "1999.00", "store credit", "2026-11-17")),
    ],
    ids=["pending", "approved", "rejected", "paid"],
)
def test_get_order_shows_refund_requests(
    conn: psycopg.Connection, customer_id: int, order_id: str, expected: tuple[str, ...]
) -> None:
    request_id, status, amount, refund_to, paid_on = expected
    assert get_order(_ctx(conn, customer_id), order_id)["refund_requests"] == [
        {
            "request_id": request_id,
            "status": status,
            "amount_inr": amount,
            "refund_to": refund_to,
            "items": [order_id.replace("ORD", "ITM") + "-1"],
            "paid_on": paid_on,
        }
    ]


@pytest.mark.db
def test_get_order_lists_every_item_of_a_request(conn: psycopg.Connection) -> None:
    seed = build_seed()
    request = next(r for r in seed.refund_requests if r.id == 5)
    claimed = [x.order_item_id for x in seed.refund_request_items if x.refund_request_id == 5]
    assert len(claimed) > 1
    result = get_order(_ctx(conn, request.customer_id), request.order_id)
    assert [r["items"] for r in result["refund_requests"]] == [sorted(claimed)]


@pytest.mark.db
def test_get_order_shows_requests_oldest_first(conn: psycopg.Connection) -> None:
    # ORD-1020's first request was rejected, so its item can be requested again.
    with conn.transaction():
        conn.execute(
            "INSERT INTO store.refund_requests (id, order_id, customer_id, amount_paise,"
            " refund_method, reason, created_at)"
            " VALUES (900, 'ORD-1020', 5, 139900, 'original_payment', 'again', %s)",
            (STORE_NOW,),
        )
        conn.execute(
            "INSERT INTO store.refund_request_items (refund_request_id, order_id, order_item_id)"
            " VALUES (900, 'ORD-1020', 'ITM-1020-1')"
        )
    requests = get_order(_ctx(conn, 5), "ORD-1020")["refund_requests"]
    assert [(r["request_id"], r["status"]) for r in requests] == [
        ("RR-4", "rejected"),
        ("RR-900", "pending_approval"),
    ]


@pytest.mark.db
def test_get_order_shows_exchange(conn: psycopg.Connection) -> None:
    result = get_order(_ctx(conn, 1), "ORD-1021")
    assert result["exchanges"] == [{"item_id": "ITM-1021-1", "new_size": "L"}]
    # The item still shows the size that was bought; the exchange shows the new one.
    assert [i["size"] for i in result["items"]] == ["M"]


@pytest.mark.db
def test_not_found_is_identical(live: ToolContext) -> None:
    # ORD-1002 is real but belongs to customer 2 (D7 tightening 1).
    for order_id in ("ORD-1002", "ORD-9999"):
        assert _call(live, "get_order", {"order_id": order_id}) == NOT_FOUND
    logged = live.conn.execute(
        "SELECT result, error_class FROM log.tool_calls WHERE conversation_id = %s",
        (live.conversation_id,),
    ).fetchall()
    assert logged == [(NOT_FOUND, "not_found")] * 2


@pytest.mark.db
def test_hostile_order_id_is_plain_not_found(live: ToolContext) -> None:
    before = table_hashes(live.conn)
    for order_id in (
        "ORD-1001' OR '1'='1",
        "'; DROP TABLE store.orders; --",
        "ORD-" + "9" * 10_000,
        "ord-1001",
        " ORD-1001",
        "%",
        "",
    ):
        assert _call(live, "get_order", {"order_id": order_id}) == NOT_FOUND, order_id[:40]
    assert table_hashes(live.conn) == before


# --- list_my_orders ---------------------------------------------------------------------


@pytest.mark.db
def test_list_my_orders_only_own_orders(conn: psycopg.Connection) -> None:
    result = list_my_orders(_ctx(conn, 1))
    # ORD-3001 (M5 decision 9A), ORD-1006 and ORD-1001 were placed at the same moment: the
    # higher ID comes first, so every eval run sees the same order.
    assert [o["order_id"] for o in result["orders"]] == [
        "ORD-1016",
        "ORD-3001",
        "ORD-1006",
        "ORD-1001",
        "ORD-1021",
        "ORD-1011",
        "ORD-1112",
        "ORD-1039",
        "ORD-1099",
        "ORD-1036",
    ]
    assert result["orders"][3] == {
        "order_id": "ORD-1001",
        "status": "delivered",
        "placed_on": "2026-11-26",
        "item_count": 1,
    }


@pytest.mark.db
def test_list_my_orders_matches_seed_for_every_customer(conn: psycopg.Connection) -> None:
    seed = build_seed()
    for customer in seed.customers:
        listed = list_my_orders(_ctx(conn, customer.id))["orders"]
        assert {o["order_id"]: o["item_count"] for o in listed} == {
            o.id: sum(i.order_id == o.id for i in seed.order_items)
            for o in seed.orders
            if o.customer_id == customer.id
        }


# --- contact details --------------------------------------------------------------------


@pytest.mark.db
def test_no_contact_details_in_any_result(conn: psycopg.Connection) -> None:
    # Not even the customer's own: then no tool result can ever trigger the D3 leak check.
    seed = build_seed()
    secrets = [v for c in seed.customers for v in (c.full_name, c.phone, c.email, c.address)]
    results = [list_my_orders(_ctx(conn, c.id)) for c in seed.customers]
    results += [get_order(_ctx(conn, o.customer_id), o.id) for o in seed.orders]
    for result in results:
        text = json.dumps(result, ensure_ascii=False)  # also proves it can be stored as JSON
        assert not [s for s in secrets if s in text]
        assert not [k for k in ("phone", "email", "address", "full_name") if f'"{k}"' in text]


# --- create_handoff ---------------------------------------------------------------------


@pytest.mark.db
def test_create_handoff(live: ToolContext, db2: psycopg.Connection) -> None:
    result = _call(live, "create_handoff", {"reason": "damaged", "summary": "Torn sleeve"})
    rows = db2.execute(
        "SELECT id, customer_id, order_id, reason, summary, status, conversation_id, created_at"
        " FROM store.handoffs"
    ).fetchall()
    assert len(rows) == 1
    assert result == {"handoff_id": f"HO-{rows[0][0]}", "status": "open"}
    assert rows[0][1:] == (
        1,
        None,
        "damaged",
        "Torn sleeve",
        "open",
        live.conversation_id,
        STORE_NOW,
    )


@pytest.mark.db
def test_create_handoff_takes_each_reason(conn: psycopg.Connection) -> None:
    conversation_id = create_conversation(conn, 1)
    for reason in HandoffReason:
        create_handoff(_ctx(conn, 1, conversation_id), reason, "x")
    stored = conn.execute("SELECT reason FROM store.handoffs ORDER BY id").fetchall()
    assert [r[0] for r in stored] == [reason.value for reason in HandoffReason]


@pytest.mark.db
def test_create_handoff_refuses_bad_arguments(live: ToolContext) -> None:
    for args in (
        {"reason": "angry", "summary": ""},
        {"reason": "angry", "summary": " \n\t"},
        {"reason": "refund", "summary": "Not one of the seven codes"},
    ):
        assert _call(live, "create_handoff", args) == {"error": "invalid_argument"}
    assert live.conn.execute("SELECT count(*) FROM store.handoffs").fetchone() == (0,)


@pytest.mark.db
def test_blank_summary_is_a_tool_error(conn: psycopg.Connection) -> None:
    # Code also calls create_handoff directly (D7 addition 1, D14), so the check is in it.
    with pytest.raises(ToolError) as caught:
        create_handoff(_ctx(conn, 1), HandoffReason.TWO_FAILED, " ")
    assert caught.value.error_class == "invalid_argument"
