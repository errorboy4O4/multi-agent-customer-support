"""A refund request always has items, and claims and payouts are never deleted (M2 review I2).

Migration 003 closes two ways around the item lock (D10 rule b): a request with no item
rows locks nothing, and deleting a claim row would free a paid-out item for a second
refund. These tests commit, so they use the autocommit `db` fixture (conftest.py).
"""

import psycopg
import pytest
from psycopg import errors

pytestmark = pytest.mark.db


def _one(conn: psycopg.Connection, query: str, params: tuple[object, ...] = ()) -> object:
    row = conn.execute(query, params).fetchone()  # type: ignore[arg-type]
    assert row is not None
    return row[0]


def _insert_request(conn: psycopg.Connection, order_id: str) -> int:
    customer_id = _one(conn, "SELECT customer_id FROM store.orders WHERE id = %s", (order_id,))
    return int(
        _one(  # type: ignore[arg-type]
            conn,
            "INSERT INTO store.refund_requests (order_id, customer_id, amount_paise,"
            " refund_method, reason) VALUES (%s, %s, 49900, 'original_payment', 'test')"
            " RETURNING id",
            (order_id, customer_id),
        )
    )


def _claim(conn: psycopg.Connection, request_id: int, order_id: str, item_id: str) -> None:
    conn.execute(
        "INSERT INTO store.refund_request_items (refund_request_id, order_id, order_item_id)"
        " VALUES (%s, %s, %s)",
        (request_id, order_id, item_id),
    )


def _requests(conn: psycopg.Connection) -> int:
    return int(_one(conn, "SELECT count(*) FROM store.refund_requests"))  # type: ignore[arg-type]


def _paid_claim(conn: psycopg.Connection) -> tuple[int, str, str]:
    """A seeded request that was paid out, with one of its claimed items."""
    row = conn.execute(
        "SELECT i.refund_request_id, i.order_id, i.order_item_id"
        " FROM store.payouts p JOIN store.refund_request_items i USING (refund_request_id)"
        " ORDER BY p.id, i.order_item_id LIMIT 1"
    ).fetchone()
    assert row is not None
    return int(row[0]), str(row[1]), str(row[2])


def test_refund_request_without_items_is_refused(db: psycopg.Connection) -> None:
    before = _requests(db)
    # Autocommit: the commit-time check runs as soon as the statement ends.
    with pytest.raises(errors.CheckViolation, match="no items"):
        _insert_request(db, "ORD-1001")
    with pytest.raises(errors.CheckViolation, match="no items"), db.transaction():
        _insert_request(db, "ORD-1001")
    assert _requests(db) == before


def test_request_and_items_in_one_transaction_commit(db: psycopg.Connection) -> None:
    before = _requests(db)
    with db.transaction():
        request_id = _insert_request(db, "ORD-1001")
        _claim(db, request_id, "ORD-1001", "ITM-1001-1")
    assert _requests(db) == before + 1


def test_claim_rows_cannot_be_deleted(db: psycopg.Connection) -> None:
    request_id, order_id, item_id = _paid_claim(db)
    with pytest.raises(errors.RestrictViolation, match="permanent"):
        db.execute(
            "DELETE FROM store.refund_request_items WHERE refund_request_id = %s", (request_id,)
        )
    # The paid-out item is still locked, so a second claim on it is refused.
    with pytest.raises(errors.UniqueViolation), db.transaction():
        second = _insert_request(db, order_id)
        _claim(db, second, order_id, item_id)


def test_payouts_cannot_be_deleted(db: psycopg.Connection) -> None:
    request_id, _, _ = _paid_claim(db)
    with pytest.raises(errors.RestrictViolation, match="permanent"):
        db.execute("DELETE FROM store.payouts WHERE refund_request_id = %s", (request_id,))
    assert (
        _one(db, "SELECT count(*) FROM store.payouts WHERE refund_request_id = %s", (request_id,))
        == 1
    )


def _paid_request_with_spare_item(conn: psycopg.Connection) -> tuple[int, str, str, str]:
    """A new paid-out request claiming one item of a two-item order; returns the other too."""
    row = conn.execute(
        "SELECT o.id FROM store.orders o WHERE o.payment_method <> 'cod'"
        " AND (SELECT count(*) FROM store.order_items x WHERE x.order_id = o.id) >= 2"
        " AND NOT EXISTS (SELECT 1 FROM store.refund_request_items r WHERE r.order_id = o.id)"
        " ORDER BY o.id LIMIT 1"
    ).fetchone()
    assert row is not None
    order_id = str(row[0])
    claimed, spare = (
        str(r[0])
        for r in conn.execute(
            "SELECT id FROM store.order_items WHERE order_id = %s ORDER BY id LIMIT 2",
            (order_id,),
        )
    )
    with conn.transaction():
        request_id = _insert_request(conn, order_id)
        _claim(conn, request_id, order_id, claimed)
    conn.execute(
        "UPDATE store.refund_requests SET status = 'approved', decided_at = now() WHERE id = %s",
        (request_id,),
    )
    conn.execute(
        "INSERT INTO store.payouts (refund_request_id, amount_paise, refund_method)"
        " VALUES (%s, 49900, 'original_payment')",
        (request_id,),
    )
    return request_id, order_id, claimed, spare


def test_claim_rows_cannot_be_moved(db: psycopg.Connection) -> None:
    # Moving a paid claim to another item would free the paid one, just as a delete would.
    request_id, order_id, claimed, spare = _paid_request_with_spare_item(db)

    def move(column: str, value: object) -> None:
        with pytest.raises(errors.RestrictViolation, match="permanent"):
            db.execute(
                f"UPDATE store.refund_request_items SET {column} = %s"  # type: ignore[arg-type]
                " WHERE refund_request_id = %s",
                (value, request_id),
            )

    move("order_item_id", spare)
    # A second, approved and unpaid request on the same order: every foreign key would
    # accept the paid claim moving to it, and that request could then be paid too.
    with db.transaction():
        other = _insert_request(db, order_id)
        _claim(db, other, order_id, spare)
    db.execute(
        "UPDATE store.refund_requests SET status = 'approved', decided_at = now() WHERE id = %s",
        (other,),
    )
    move("refund_request_id", other)
    claim = (request_id, order_id, claimed, "approved")
    assert db.execute(
        "SELECT refund_request_id, order_id, order_item_id, request_status"
        " FROM store.refund_request_items WHERE refund_request_id = %s",
        (request_id,),
    ).fetchall() == [claim]
    # The status copy still follows its request (ON UPDATE CASCADE): rejecting an unpaid
    # request frees its item.
    db.execute("UPDATE store.refund_requests SET status = 'rejected' WHERE id = %s", (other,))
    status = _one(
        db,
        "SELECT request_status FROM store.refund_request_items WHERE refund_request_id = %s",
        (other,),
    )
    assert status == "rejected"


def test_payouts_cannot_be_changed(db: psycopg.Connection) -> None:
    request_id, order_id, _, spare = _paid_request_with_spare_item(db)
    # A second approved request with the same amount and method: repointing the payout to
    # it would leave the first request unpaid again.
    with db.transaction():
        other = _insert_request(db, order_id)
        _claim(db, other, order_id, spare)
    db.execute(
        "UPDATE store.refund_requests SET status = 'approved', decided_at = now() WHERE id = %s",
        (other,),
    )
    for assignment, params in (
        ("refund_request_id = %s", (other,)),
        ("created_at = created_at - interval '1 day'", ()),
    ):
        with pytest.raises(errors.RestrictViolation, match="permanent"):
            db.execute(
                f"UPDATE store.payouts SET {assignment} WHERE refund_request_id = %s",  # type: ignore[arg-type]
                (*params, request_id),
            )
    paid = "SELECT count(*) FROM store.payouts WHERE refund_request_id = %s"
    assert (_one(db, paid, (request_id,)), _one(db, paid, (other,))) == (1, 0)
