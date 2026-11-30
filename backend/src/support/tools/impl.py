"""The six D7 tools as plain functions. M3 Tasks 3 and 4 add the other three.

Each takes the session's context and arguments run_tool has already validated. Results
hold no contact details, not even the customer's own, so no tool result can trigger the
D3 leak check. Money is shown in rupees, and dates are IST dates.
"""

from datetime import datetime
from typing import Any

from psycopg.rows import dict_row

from support.domain import IST, PaymentMethod, RefundMethod
from support.tools.context import ToolContext, ToolError, ToolFn
from support.tools.schemas import HandoffReason

_PAYMENT_LABELS = {PaymentMethod.UPI: "UPI", PaymentMethod.CARD: "card"}
_REQUEST_STATUS = {
    "pending": "pending_approval",
    "approved": "approved",
    "rejected": "rejected",
}


def inr(paise: int) -> str:
    """Whole paise as rupees, exactly: 80734 -> "807.34"."""
    return f"{paise // 100}.{paise % 100:02d}"


def ist_date(moment: datetime) -> str:
    return moment.astimezone(IST).date().isoformat()


def refund_to(method: RefundMethod, payment: PaymentMethod) -> str:
    if method is RefundMethod.STORE_CREDIT:
        return "store credit"
    return f"original payment ({_PAYMENT_LABELS[payment]})"


def get_order(ctx: ToolContext, order_id: str) -> dict[str, Any]:
    mine = (order_id, ctx.customer_id)
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        order = cur.execute(
            "SELECT status, payment_method, placed_at, delivered_at, coupon_code"
            " FROM store.orders WHERE id = %s AND customer_id = %s",
            mine,
        ).fetchone()
        if order is None:
            raise ToolError("not_found")
        items = cur.execute(
            "SELECT i.id, p.name, v.size, i.unit_price_paise"
            " FROM store.order_items i"
            " JOIN store.orders o ON o.id = i.order_id"
            " JOIN store.product_variants v ON v.id = i.variant_id"
            " JOIN store.products p ON p.id = v.product_id"
            " WHERE i.order_id = %s AND o.customer_id = %s"
            " ORDER BY split_part(i.id, '-', 3)::int",
            mine,
        ).fetchall()
        requests = cur.execute(
            "SELECT r.id, r.status, r.amount_paise, r.refund_method,"
            " array_agg(ri.order_item_id"
            " ORDER BY split_part(ri.order_item_id, '-', 3)::int) AS items"
            " FROM store.refund_requests r"
            " JOIN store.refund_request_items ri ON ri.refund_request_id = r.id"
            " WHERE r.order_id = %s AND r.customer_id = %s"
            " GROUP BY r.id ORDER BY r.created_at, r.id",
            mine,
        ).fetchall()
        exchanges = cur.execute(
            "SELECT e.order_item_id, v.size FROM store.exchanges e"
            " JOIN store.product_variants v ON v.id = e.new_variant_id"
            " WHERE e.order_id = %s AND e.customer_id = %s ORDER BY e.id",
            mine,
        ).fetchall()
    payment = PaymentMethod(order["payment_method"])
    delivered_at = order["delivered_at"]
    return {
        "order_id": order_id,
        "status": order["status"],
        "payment_method": order["payment_method"],
        "placed_on": ist_date(order["placed_at"]),
        "delivered_on": ist_date(delivered_at) if delivered_at else None,
        "items": [
            {
                "item_id": i["id"],
                "name": i["name"],
                "size": i["size"],
                "price_inr": inr(i["unit_price_paise"]),
            }
            for i in items
        ],
        "coupon_code": order["coupon_code"],
        "refund_requests": [
            {
                "request_id": f"RR-{r['id']}",
                "status": _REQUEST_STATUS[r["status"]],
                "amount_inr": inr(r["amount_paise"]),
                "refund_to": refund_to(RefundMethod(r["refund_method"]), payment),
                "items": r["items"],
            }
            for r in requests
        ],
        "exchanges": [{"item_id": e["order_item_id"], "new_size": e["size"]} for e in exchanges],
    }


def list_my_orders(ctx: ToolContext) -> dict[str, Any]:
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        # Some orders were placed at the same moment: the ID makes the order the same on
        # every run (D3).
        rows = cur.execute(
            "SELECT o.id, o.status, o.placed_at,"
            " (SELECT count(*) FROM store.order_items i WHERE i.order_id = o.id) AS item_count"
            " FROM store.orders o WHERE o.customer_id = %s"
            " ORDER BY o.placed_at DESC, split_part(o.id, '-', 2)::int DESC",
            (ctx.customer_id,),
        ).fetchall()
    return {
        "orders": [
            {
                "order_id": r["id"],
                "status": r["status"],
                "placed_on": ist_date(r["placed_at"]),
                "item_count": r["item_count"],
            }
            for r in rows
        ]
    }


def create_handoff(ctx: ToolContext, reason: HandoffReason, summary: str) -> dict[str, Any]:
    """Also called directly by code, not only by a model (D7 addition 1, D14)."""
    if not summary.strip():
        raise ToolError("invalid_argument")
    row = ctx.conn.execute(
        "INSERT INTO store.handoffs (customer_id, reason, summary, conversation_id, created_at)"
        " VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (ctx.customer_id, reason.value, summary, ctx.conversation_id, ctx.now),
    ).fetchone()
    assert row is not None
    return {"handoff_id": f"HO-{row[0]}", "status": "open"}


TOOLS: dict[str, ToolFn] = {
    "get_order": get_order,
    "list_my_orders": list_my_orders,
    "create_handoff": create_handoff,
}
