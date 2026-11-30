"""The policy's facts, read from the database, and the order lock (M3 plan, Task 2).

Every query filters on the session's customer, so another customer's order looks exactly
like one that doesn't exist (D7 tightening 1).
"""

import psycopg
from psycopg.rows import class_row, dict_row

from support.db.transactions import require_open_transaction
from support.policy import ItemFacts, OrderFacts


def lock_order(conn: psycopg.Connection, customer_id: int, order_id: str) -> bool:
    """Lock the order until the transaction ends; False if the customer has no such order.

    request_refund and request_exchange call this first, so the facts they check can't
    change before they write (M3 decision 2).
    """
    require_open_transaction(conn)
    row = conn.execute(
        "SELECT 1 FROM store.orders WHERE id = %s AND customer_id = %s FOR UPDATE",
        (order_id, customer_id),
    ).fetchone()
    return row is not None


def load_order_facts(
    conn: psycopg.Connection, customer_id: int, order_id: str, *, lock: bool = False
) -> OrderFacts | None:
    """The facts for one of the customer's orders, or None if they have no such order."""
    # The lock is its own statement. A query that waits for a lock still reads the other
    # tables as they were before the wait; the queries below start after it.
    if lock and not lock_order(conn, customer_id, order_id):
        return None
    with conn.cursor(row_factory=dict_row) as cur:
        order = cur.execute(
            "SELECT status, payment_method, delivered_at, coupon_discount_paise,"
            " shipping_fee_paise FROM store.orders WHERE id = %s AND customer_id = %s",
            (order_id, customer_id),
        ).fetchone()
    if order is None:
        return None
    with conn.cursor(row_factory=class_row(ItemFacts)) as cur:
        # By item number, not as text (ITM-1-10 would come before ITM-1-2): a tie in the
        # coupon split goes to the earlier item (D2a), so item order can change an amount.
        items = cur.execute(
            "SELECT i.id AS item_id, i.unit_price_paise, p.category, p.final_sale,"
            " p.custom_printed, v.size,"
            # Locked by any request that wasn't rejected (D10 rule b).
            " EXISTS (SELECT 1 FROM store.refund_request_items r"
            " WHERE r.order_item_id = i.id AND r.request_status <> 'rejected') AS refund_locked,"
            " EXISTS (SELECT 1 FROM store.exchanges e"
            " WHERE e.order_item_id = i.id) AS exchanged"
            " FROM store.order_items i"
            " JOIN store.orders o ON o.id = i.order_id"
            " JOIN store.product_variants v ON v.id = i.variant_id"
            " JOIN store.products p ON p.id = v.product_id"
            " WHERE i.order_id = %s AND o.customer_id = %s"
            " ORDER BY split_part(i.id, '-', 3)::int",
            (order_id, customer_id),
        ).fetchall()
    return OrderFacts(order_id=order_id, items=tuple(items), **order)
