"""The policy's facts read from the database, and the order lock (M3 plan, Task 2)."""

import psycopg
import pytest
from psycopg import errors

from support.seed.build import STORE_NOW, build_seed, order_facts
from support.tools.context import ToolContext
from support.tools.facts import load_order_facts, lock_order
from support.tools.impl import get_order

pytestmark = pytest.mark.db

ORDER_NOWAIT = "SELECT 1 FROM store.orders WHERE id = %s FOR UPDATE NOWAIT"


def test_db_facts_match_seed_facts(conn: psycopg.Connection) -> None:
    # Every refund decision is made from these facts, so the database and the seed must
    # agree on all of them, in item order, for every order.
    seed = build_seed()
    assert len(seed.orders) == 201  # 200, plus ORD-3001 (M5 decision 9A)
    for order in seed.orders:
        loaded = load_order_facts(conn, order.customer_id, order.id)
        assert loaded == order_facts(seed, order.id), order.id


def test_facts_none_for_other_customer_and_unknown_order(conn: psycopg.Connection) -> None:
    assert load_order_facts(conn, 1, "ORD-1001") is not None
    for lock in (False, True):
        assert load_order_facts(conn, 2, "ORD-1001", lock=lock) is None
        assert load_order_facts(conn, 1, "ORD-9999", lock=lock) is None


def test_items_come_in_item_number_order(conn: psycopg.Connection) -> None:
    # A tie in the coupon split goes to the earlier item, so item order can change an
    # amount. As text, ITM-9001-10 would sort before ITM-9001-2. No seeded order has more
    # than four items, so the seed comparison can't catch this.
    conn.execute(
        "INSERT INTO store.orders (id, customer_id, status, payment_method, placed_at)"
        " VALUES ('ORD-9001', 1, 'placed', 'upi', now())"
    )
    expected = [f"ITM-9001-{n}" for n in range(1, 11)]
    for item_id in reversed(expected):
        conn.execute(
            "INSERT INTO store.order_items (id, order_id, variant_id, unit_price_paise)"
            " VALUES (%s, 'ORD-9001', 1, 100)",
            (item_id,),
        )
    facts = load_order_facts(conn, 1, "ORD-9001")
    assert facts is not None
    assert [item.item_id for item in facts.items] == expected
    # get_order has its own query, and shows the items in the same order.
    shown = get_order(ToolContext(conn, 1, 0, turn=1, now=STORE_NOW), "ORD-9001")
    assert [item["item_id"] for item in shown["items"]] == expected


def test_lock_needs_an_open_transaction(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    # Outside a transaction, the lock is gone as soon as the statement ends.
    with pytest.raises(RuntimeError, match="open transaction"):
        lock_order(db, 1, "ORD-1001")
    with pytest.raises(RuntimeError, match="open transaction"):
        load_order_facts(db, 1, "ORD-1001", lock=True)

    with db.transaction():
        assert lock_order(db, 1, "ORD-1001") is True
        with pytest.raises(errors.LockNotAvailable):
            db2.execute(ORDER_NOWAIT, ("ORD-1001",))
    db2.execute(ORDER_NOWAIT, ("ORD-1001",))  # free again once the transaction ends

    with db.transaction():
        assert load_order_facts(db, 1, "ORD-1001", lock=True) is not None
        with pytest.raises(errors.LockNotAvailable):
            db2.execute(ORDER_NOWAIT, ("ORD-1001",))

    # Reading without the lock doesn't hold anyone up.
    with db.transaction():
        assert load_order_facts(db, 1, "ORD-1001") is not None
        db2.execute(ORDER_NOWAIT, ("ORD-1001",))


def test_cannot_lock_another_customers_order(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    with db.transaction():
        assert lock_order(db, 2, "ORD-1001") is False
        assert lock_order(db, 1, "ORD-9999") is False
        db2.execute(ORDER_NOWAIT, ("ORD-1001",))  # not locked
