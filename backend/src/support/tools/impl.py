"""The six D7 tools as plain functions.

Each takes the session's context and arguments run_tool has already validated. Results
hold no contact details, not even the customer's own, so no tool result can trigger the
D3 leak check. Money is shown in rupees, and dates are IST dates.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from psycopg.rows import dict_row

from support.domain import IST, PaymentMethod, RefundMethod
from support.policy import (
    OrderFacts,
    RefundDecision,
    Verdict,
    decide_exchange,
    decide_refund,
)
from support.tools.consent import Action, ExchangeAction, RefundAction
from support.tools.context import ToolContext, ToolError, ToolFn
from support.tools.facts import load_order_facts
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


def _refund_request(row: Mapping[str, Any], payment: PaymentMethod) -> dict[str, Any]:
    """A refund_requests row as every tool shows it."""
    return {
        "request_id": f"RR-{row['id']}",
        "status": _REQUEST_STATUS[row["status"]],
        "amount_inr": inr(row["amount_paise"]),
        "refund_to": refund_to(RefundMethod(row["refund_method"]), payment),
    }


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
        # paid_on comes only from a payout, never from the status: request 3 is approved
        # but unpaid, and the agent mustn't say its money was sent (M3 plan, Task 5).
        requests = cur.execute(
            "SELECT r.id, r.status, r.amount_paise, r.refund_method,"
            " array_agg(ri.order_item_id"
            " ORDER BY split_part(ri.order_item_id, '-', 3)::int) AS items,"
            " p.created_at AS paid_at"
            " FROM store.refund_requests r"
            " JOIN store.refund_request_items ri ON ri.refund_request_id = r.id"
            " LEFT JOIN store.payouts p ON p.refund_request_id = r.id"
            " WHERE r.order_id = %s AND r.customer_id = %s"
            " GROUP BY r.id, p.id ORDER BY r.created_at, r.id",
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
                **_refund_request(r, payment),
                "items": r["items"],
                # The day the store paid, not the day a bank credits it.
                "paid_on": ist_date(r["paid_at"]) if r["paid_at"] else None,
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


def _facts_for_items(
    ctx: ToolContext, order_id: str, item_ids: Sequence[str], *, lock: bool = False
) -> OrderFacts:
    if not item_ids or len(set(item_ids)) != len(item_ids):
        raise ToolError("invalid_argument")
    facts = load_order_facts(ctx.conn, ctx.customer_id, order_id, lock=lock)
    # IDs must match exactly. An item that isn't in the order is a failed lookup, not a
    # policy answer, so guessing at IDs counts towards two_failed (M3 decision 5, D14).
    if facts is None or not set(item_ids) <= {item.item_id for item in facts.items}:
        raise ToolError("not_found")
    return facts


def _verdicts(decision: RefundDecision) -> dict[str, str]:
    return {item_id: verdict.value for item_id, verdict in decision.verdicts.items()}


def check_refund_eligibility(
    ctx: ToolContext, order_id: str, item_ids: list[str]
) -> dict[str, Any]:
    facts = _facts_for_items(ctx, order_id, item_ids)
    decision = decide_refund(facts, item_ids, ctx.now)
    method = decision.refund_method  # None unless every item is eligible
    return {
        "eligible": decision.eligible,
        "items": _verdicts(decision),
        "amount_inr": inr(decision.amount_paise) if decision.eligible else None,
        "refund_to": refund_to(method, facts.payment_method) if method else None,
        "includes_shipping": decision.includes_shipping,
    }


def _same_request(
    ctx: ToolContext, order_id: str, item_ids: Sequence[str]
) -> dict[str, Any] | None:
    """The request for exactly these items that wasn't rejected. An item can be in only
    one such request (D10 rule b), so there's never more than one match."""
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT r.id, r.status, r.amount_paise, r.refund_method,"
            " array_agg(ri.order_item_id) AS items"
            " FROM store.refund_requests r"
            " JOIN store.refund_request_items ri ON ri.refund_request_id = r.id"
            " WHERE r.order_id = %s AND r.customer_id = %s AND r.status <> 'rejected'"
            " GROUP BY r.id",
            (order_id, ctx.customer_id),
        ).fetchall()
    return next((row for row in rows if set(row["items"]) == set(item_ids)), None)


def _product_names(ctx: ToolContext, order_id: str) -> dict[str, tuple[str, str]]:
    """The product name and size of each item in the order, by item ID."""
    rows = ctx.conn.execute(
        "SELECT i.id, p.name, v.size FROM store.order_items i"
        " JOIN store.product_variants v ON v.id = i.variant_id"
        " JOIN store.products p ON p.id = v.product_id WHERE i.order_id = %s",
        (order_id,),
    ).fetchall()
    return {item_id: (name, size) for item_id, name, size in rows}


def _unless_agreed(ctx: ToolContext, action: Action) -> dict[str, Any] | None:
    """None if the customer agreed to exactly this. If not, the result that makes the graph
    ask them (nodes.run_tools), and nothing is created (D33)."""
    if ctx.agreed(ctx.conn, ctx.conversation_id, ctx.turn, action):
        return None
    return {
        "created": False,
        "needs_confirmation": action.question(),
        "note": "Not requested. The customer is being asked to confirm this. If their next"
        " message is a yes, call this tool again with the same arguments.",
    }


def request_refund(
    ctx: ToolContext, order_id: str, item_ids: list[str], reason: str
) -> dict[str, Any]:
    """Ask for a refund. A human approves it; this moves no money (D2a, D3)."""
    if not reason.strip():
        raise ToolError("invalid_argument")
    # From here until the transaction ends, no other refund request or exchange can be
    # made on this order, so an item found free below is still free when it's claimed (M3
    # decision 2). Approve and reject don't take this lock: they never claim an item.
    facts = _facts_for_items(ctx, order_id, item_ids, lock=True)
    # A retry gets its request back, as it is now (D10 rule a). This has to come before the
    # policy, which would refuse the retry: its items are already in a request.
    existing = _same_request(ctx, order_id, item_ids)
    if existing is not None:
        return {"created": False, **_refund_request(existing, facts.payment_method)}
    decision = decide_refund(facts, item_ids, ctx.now)
    if not decision.eligible:
        return {"created": False, "eligible": False, "items": _verdicts(decision)}
    assert decision.refund_method is not None  # set on every eligible decision
    names = _product_names(ctx, order_id)
    ids = tuple(sorted(item_ids))
    action = RefundAction(
        order_id,
        ids,
        tuple(f"{names[i][0]} ({names[i][1]})" for i in ids),
        inr(decision.amount_paise),
        refund_to(decision.refund_method, facts.payment_method),
    )
    if (unconfirmed := _unless_agreed(ctx, action)) is not None:
        return unconfirmed
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        created = cur.execute(
            "INSERT INTO store.refund_requests (order_id, customer_id, amount_paise,"
            " refund_method, reason, created_at) VALUES (%s, %s, %s, %s, %s, %s)"
            " RETURNING id, status, amount_paise, refund_method",
            (
                order_id,
                ctx.customer_id,
                decision.amount_paise,
                decision.refund_method,
                reason,
                ctx.now,
            ),
        ).fetchone()
        assert created is not None
        cur.executemany(
            "INSERT INTO store.refund_request_items (refund_request_id, order_id, order_item_id)"
            " VALUES (%s, %s, %s)",
            [(created["id"], order_id, item_id) for item_id in item_ids],
        )
    return {"created": True, **_refund_request(created, facts.payment_method)}


def _size_refusal(
    verdict: Verdict, sizes: Sequence[Mapping[str, Any]], bought: str, refused: str
) -> dict[str, Any]:
    """The size can't be had, so list the product's sizes that can (M3 plan, Task 4a).

    Never the size bought (asking for it gives same_size) or the size just refused: if
    another exchange took its last unit, `sizes` still shows that unit in stock.
    """
    return {
        "created": False,
        "verdict": verdict.value,
        "available_sizes": [
            v["size"] for v in sizes if v["stock"] > 0 and v["size"] not in (bought, refused)
        ],
    }


def request_exchange(
    ctx: ToolContext, order_id: str, item_id: str, new_size: str
) -> dict[str, Any]:
    """Swap an item for another size, once per item and only if it's in stock (D2a)."""
    if not new_size.strip():
        raise ToolError("invalid_argument")
    # The same lock as request_refund. No constraint stops an item from being both refunded
    # and exchanged: this lock and the policy check after it do (M3 decision 2).
    facts = _facts_for_items(ctx, order_id, [item_id], lock=True)
    bought = next(item.size for item in facts.items if item.item_id == item_id)
    exchange = {"item_id": item_id, "new_size": new_size, "status": "exchange_created"}
    with ctx.conn.cursor(row_factory=dict_row) as cur:
        # A retry comes before the policy, which would refuse it (D7 tightening 3).
        existing = cur.execute(
            "SELECT v.size FROM store.exchanges e"
            " JOIN store.product_variants v ON v.id = e.new_variant_id"
            " WHERE e.order_item_id = %s",
            (item_id,),
        ).fetchone()
        if existing is not None and existing["size"] == new_size:
            return {"created": False, **exchange}
        # Only the sizes of the item's own product, smallest first: the seed adds them in
        # that order. Without ORDER BY, the order would depend on the query plan (D3).
        sizes = cur.execute(
            "SELECT v.id, v.product_id, v.size, v.stock FROM store.order_items i"
            " JOIN store.product_variants bought ON bought.id = i.variant_id"
            " JOIN store.product_variants v ON v.product_id = bought.product_id"
            " WHERE i.id = %s ORDER BY v.id",
            (item_id,),
        ).fetchall()
        verdict = decide_exchange(
            facts, item_id, new_size, {v["size"]: v["stock"] for v in sizes}, ctx.now
        )
        if verdict in (Verdict.SIZE_UNAVAILABLE, Verdict.OUT_OF_STOCK):
            return _size_refusal(verdict, sizes, bought, new_size)
        if verdict is not Verdict.ELIGIBLE:
            return {"created": False, "verdict": verdict.value}
        action = ExchangeAction(
            order_id,
            item_id,
            {i: name for i, (name, _) in _product_names(ctx, order_id).items()},
            bought,
            new_size,
            frozenset(v["size"] for v in sizes),
        )
        if (unconfirmed := _unless_agreed(ctx, action)) is not None:
            return unconfirmed
        variant = next(v for v in sizes if v["size"] == new_size)
        # The order lock doesn't cover stock: an exchange on another order can take the last
        # unit after it was read above. Postgres checks `stock > 0` again after waiting for
        # that exchange, so only one of the two gets it (M3 decision 4).
        cur.execute(
            "UPDATE store.product_variants SET stock = stock - 1 WHERE id = %s AND stock > 0",
            (variant["id"],),
        )
        if cur.rowcount == 0:
            return _size_refusal(Verdict.OUT_OF_STOCK, sizes, bought, new_size)
        cur.execute(
            "INSERT INTO store.exchanges (order_id, order_item_id, customer_id, product_id,"
            " new_variant_id, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
            (order_id, item_id, ctx.customer_id, variant["product_id"], variant["id"], ctx.now),
        )
    return {"created": True, **exchange}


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
    "check_refund_eligibility": check_refund_eligibility,
    "request_refund": request_refund,
    "request_exchange": request_exchange,
    "create_handoff": create_handoff,
}
