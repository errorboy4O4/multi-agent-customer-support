"""request_exchange (D2a, D7 tightening 3, D10; M3 plan, Task 4)."""

from datetime import timedelta
from typing import Any

import psycopg
import pytest
from concurrency import (
    STRICTER_DEFAULTS,
    run_in_thread,
    set_default_isolation,
    wait_until_blocked,
)
from fakes import said_yes
from psycopg import errors

from support.db.conversations import create_conversation
from support.db.reset import table_hashes
from support.seed.build import STORE_NOW, build_seed
from support.seed.scenarios import SCENARIOS
from support.tools.context import ToolContext, ToolError
from support.tools.dispatch import run_tool
from support.tools.facts import lock_order
from support.tools.impl import TOOLS, get_order, request_exchange, request_refund
from support.tools.schemas import TOOL_SPECS

pytestmark = pytest.mark.db

ALL_TOOLS = frozenset(TOOL_SPECS)
NOT_FOUND = {"error": "not_found"}
TEE_S, TEE_L, TEE_XL = 1, 3, 4  # sizes of the Classic Crew Tee (product 1)


def _ctx(conn: psycopg.Connection, customer_id: int, conversation_id: int = 0) -> ToolContext:
    return ToolContext(conn, customer_id, conversation_id, turn=1, now=STORE_NOW, agreed=said_yes)


def _live(conn: psycopg.Connection, customer_id: int) -> ToolContext:
    """A customer on a real conversation, for calls that go through run_tool."""
    return _ctx(conn, customer_id, create_conversation(conn, customer_id))


def _call(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return run_tool(ctx, name, args, allowed=ALL_TOOLS)  # the real tools


def _swap(order_id: str, new_size: str, item_number: int = 1) -> dict[str, Any]:
    item_id = f"{order_id.replace('ORD', 'ITM')}-{item_number}"
    return {"order_id": order_id, "item_id": item_id, "new_size": new_size}


def _created(order_id: str, new_size: str, item_number: int = 1) -> dict[str, Any]:
    args = _swap(order_id, new_size, item_number)
    return {
        "created": True,
        "item_id": args["item_id"],
        "new_size": new_size,
        "status": "exchange_created",
    }


def _refused(verdict: str) -> dict[str, Any]:
    return {"created": False, "verdict": verdict}


def _no_size(verdict: str, *available_sizes: str) -> dict[str, Any]:
    """The size can't be had, so the result lists the sizes that can (Task 4a)."""
    return {"created": False, "verdict": verdict, "available_sizes": list(available_sizes)}


def _new_exchanges(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT order_id, order_item_id, customer_id, product_id, new_variant_id, created_at"
        " FROM store.exchanges WHERE order_id <> 'ORD-1021' ORDER BY order_item_id"
    ).fetchall()


def _stock(conn: psycopg.Connection) -> dict[int, int]:
    return dict(conn.execute("SELECT id, stock FROM store.product_variants").fetchall())


def _set_stock(conn: psycopg.Connection, variant_id: int, stock: int) -> None:
    conn.execute("UPDATE store.product_variants SET stock = %s WHERE id = %s", (stock, variant_id))


# --- the policy's answers ---------------------------------------------------------------


def test_exchange_scenarios_match_policy(conn: psycopg.Connection) -> None:
    customers = {order.id: order.customer_id for order in build_seed().orders}
    checked = [s for s in SCENARIOS if s.expect_exchange is not None]
    assert len(checked) == 3
    for s in checked:
        assert s.exchange_to is not None and s.expect_exchange is not None
        result = request_exchange(
            _ctx(conn, customers[s.order_id]), **_swap(s.order_id, s.exchange_to)
        )
        if s.expect_exchange == "eligible":
            assert result == _created(s.order_id, s.exchange_to)
        elif s.expect_exchange == "out_of_stock":
            assert result == _no_size("out_of_stock", "S", "XL")
        else:
            assert result == _refused(s.expect_exchange)


@pytest.mark.parametrize(
    ("customer_id", "order_id", "new_size", "refusal"),
    [
        (3, "ORD-1003", "M", _refused("window_expired")),
        (3, "ORD-1003", "XXL", _refused("window_expired")),  # so no size would help
        (2, "ORD-1007", "L", _refused("non_returnable")),
        (3, "ORD-1013", "L", _refused("not_delivered")),
        (1, "ORD-1011", "L", _refused("not_delivered")),  # RTO: never reached the customer
        (1, "ORD-1016", "L", _refused("order_cancelled")),
        (3, "ORD-1018", "L", _refused("already_requested")),
        (1, "ORD-1021", "XL", _refused("already_exchanged")),
        (1, "ORD-1021", "M", _refused("already_exchanged")),  # back to the size bought
        (1, "ORD-1001", "M", _refused("same_size")),
        # These two list the sizes the customer can have: never M, which they bought.
        (2, "ORD-1022", "L", _no_size("out_of_stock", "S", "XL")),
        (1, "ORD-1001", "XXL", _no_size("size_unavailable", "S", "L", "XL")),
        # A real size, but of another product.
        (1, "ORD-1001", "32", _no_size("size_unavailable", "S", "L", "XL")),
        # Sizes are matched exactly, so XL is still listed.
        (1, "ORD-1001", "xl", _no_size("size_unavailable", "S", "L", "XL")),
        (1, "ORD-1001", " XL", _no_size("size_unavailable", "S", "L", "XL")),
    ],
    ids=lambda value: value["verdict"] if isinstance(value, dict) else None,
)
def test_refused_exchange_changes_nothing(
    conn: psycopg.Connection,
    customer_id: int,
    order_id: str,
    new_size: str,
    refusal: dict[str, Any],
) -> None:
    before = table_hashes(conn)
    result = request_exchange(_ctx(conn, customer_id), **_swap(order_id, new_size))
    assert result == refusal
    # A plain string: an enum would print as <Verdict...> in a prompt.
    assert type(result["verdict"]) is str
    assert table_hashes(conn) == before


def test_exchange_window_uses_the_store_clock(conn: psycopg.Connection) -> None:
    # ORD-1001's last day is 6 Dec. The real clock has nothing to do with it.
    late = ToolContext(conn, 1, 0, turn=1, now=STORE_NOW + timedelta(days=6), agreed=said_yes)
    assert request_exchange(late, **_swap("ORD-1001", "XL")) == _refused("window_expired")
    last_day = ToolContext(conn, 1, 0, turn=1, now=STORE_NOW + timedelta(days=5), agreed=said_yes)
    assert request_exchange(last_day, **_swap("ORD-1001", "XL")) == _created("ORD-1001", "XL")


def test_refusal_is_not_logged_as_a_failed_call(db: psycopg.Connection) -> None:
    ctx = _live(db, 2)
    refusal = _no_size("out_of_stock", "S", "XL")
    assert _call(ctx, "request_exchange", _swap("ORD-1022", "L")) == refusal
    logged = db.execute(
        "SELECT result, error_class FROM log.tool_calls WHERE conversation_id = %s",
        (ctx.conversation_id,),
    ).fetchall()
    assert logged == [(refusal, None)]  # D14: it never counts


def test_available_sizes_leaves_out_sizes_with_no_stock(conn: psycopg.Connection) -> None:
    ctx = _ctx(conn, 1)
    _set_stock(conn, TEE_L, 0)
    assert request_exchange(ctx, **_swap("ORD-1001", "L")) == _no_size("out_of_stock", "S", "XL")
    result = request_exchange(ctx, **_swap("ORD-1001", "XXL"))
    assert result == _no_size("size_unavailable", "S", "XL")
    _set_stock(conn, TEE_S, 1)  # the last one still counts
    _set_stock(conn, TEE_XL, 0)
    assert request_exchange(ctx, **_swap("ORD-1001", "L")) == _no_size("out_of_stock", "S")
    # M, the size bought, is still in stock, but it's no use to the customer.
    _set_stock(conn, TEE_S, 0)
    assert request_exchange(ctx, **_swap("ORD-1001", "L")) == _no_size("out_of_stock")
    assert request_exchange(ctx, **_swap("ORD-1001", "XXL")) == _no_size("size_unavailable")


def test_available_sizes_are_for_the_item_asked_about(conn: psycopg.Connection) -> None:
    # One order: item 1 is a polo in M (its L is out of stock), item 3 is a tee in L.
    ctx = _ctx(conn, 4)
    polo = request_exchange(ctx, **_swap("ORD-1024", "XXL", item_number=1))
    assert polo == _no_size("size_unavailable", "S", "XL")
    tee = request_exchange(ctx, **_swap("ORD-1024", "XXL", item_number=3))
    assert tee == _no_size("size_unavailable", "S", "M", "XL")


def test_available_sizes_keep_the_size_order(conn: psycopg.Connection) -> None:
    # The list has to be the same on every run (D3). Without ORDER BY, the order depends on
    # how Postgres runs the query. Today it uses an index that happens to give the right
    # order. Reading the table directly gives M, L, XL, S, because the update moves S's row.
    _set_stock(conn, TEE_S, 5)
    conn.execute("SET LOCAL enable_indexscan = off")  # until this test is rolled back
    conn.execute("SET LOCAL enable_bitmapscan = off")
    result = request_exchange(_ctx(conn, 1), **_swap("ORD-1001", "XXL"))
    assert result == _no_size("size_unavailable", "S", "L", "XL")


# --- arguments and ownership ------------------------------------------------------------


def test_other_customers_order_is_not_found(db: psycopg.Connection) -> None:
    # ORD-1002 is real, can be exchanged, and is customer 2's. ORD-9999 doesn't exist.
    ctx = _live(db, 1)
    before = table_hashes(db)
    for order_id in ("ORD-1002", "ORD-9999"):
        assert _call(ctx, "get_order", {"order_id": order_id}) == NOT_FOUND
        assert _call(ctx, "request_exchange", _swap(order_id, "M")) == NOT_FOUND
    assert table_hashes(db) == before


def test_item_id_is_matched_exactly(db: psycopg.Connection) -> None:
    ctx = _live(db, 1)
    before = table_hashes(db)
    for item_id in (
        "itm-1001-1",
        " ITM-1001-1",
        "ITM-1001-2",  # no such item
        "ITM-1002-1",  # customer 2's
        "ITM-1006-1",  # the customer's own, but in another order
        "ITM-1021-1",  # the same, and already exchanged to L: not a retry of that one
        "",
    ):
        args = {"order_id": "ORD-1001", "item_id": item_id, "new_size": "L"}
        assert _call(ctx, "request_exchange", args) == NOT_FOUND, item_id
    assert table_hashes(db) == before


@pytest.mark.parametrize("new_size", ["", " \n\t"])
def test_blank_size_is_invalid(conn: psycopg.Connection, new_size: str) -> None:
    # The same for another customer's order: the arguments are checked before the order.
    for order_id in ("ORD-1001", "ORD-1002"):
        with pytest.raises(ToolError) as caught:
            request_exchange(_ctx(conn, 1), **_swap(order_id, new_size))
        assert caught.value.error_class == "invalid_argument"


def test_all_six_tools_are_registered() -> None:
    assert set(TOOLS) == set(TOOL_SPECS)


# --- what it writes ---------------------------------------------------------------------


def test_exchange_written_with_store_clock(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    result = _call(_live(db, 3), "request_exchange", _swap("ORD-1023", "L"))
    assert result == _created("ORD-1023", "L")
    # db2 sees only what was committed. Variant 55 is size L of the item's own product.
    assert _new_exchanges(db2) == [("ORD-1023", "ITM-1023-1", 3, 14, 55, STORE_NOW)]
    assert get_order(_ctx(db2, 3), "ORD-1023")["exchanges"] == [
        {"item_id": "ITM-1023-1", "new_size": "L"}
    ]


def test_exchange_uses_one_unit_of_stock(db: psycopg.Connection) -> None:
    before, hashes = _stock(db), table_hashes(db)
    _call(_live(db, 1), "request_exchange", _swap("ORD-1001", "XL"))
    # One unit of XL, and no other variant: the size sent back isn't in stock again yet.
    assert _stock(db) == before | {TEE_XL: before[TEE_XL] - 1}
    # The order item still says what was bought (M3 decision 4).
    after = table_hashes(db)
    assert {t for t in after if after[t] != hashes[t]} == {"exchanges", "product_variants"}


def test_item_with_a_rejected_refund_can_be_exchanged(conn: psycopg.Connection) -> None:
    # ORD-1020's refund was rejected, which freed its item (D10 rule b).
    assert request_exchange(_ctx(conn, 5), **_swap("ORD-1020", "L")) == _created("ORD-1020", "L")


# --- retries (D7 tightening 3) ----------------------------------------------------------


def test_retry_returns_same_exchange(db: psycopg.Connection) -> None:
    # It takes the last XL, so the retry must not be answered from the stock left (none).
    _set_stock(db, TEE_XL, 1)
    ctx = _live(db, 1)
    args = _swap("ORD-1001", "XL")
    first = _call(ctx, "request_exchange", args)
    assert first == _created("ORD-1001", "XL")
    after_first = table_hashes(db)
    assert _call(ctx, "request_exchange", args) == first | {"created": False}
    assert table_hashes(db) == after_first
    assert (len(_new_exchanges(db)), _stock(db)[TEE_XL]) == (1, 0)


def test_retry_finds_an_earlier_exchange(conn: psycopg.Connection) -> None:
    # The seeded exchange on ORD-1021, M to L.
    before = table_hashes(conn)
    result = request_exchange(_ctx(conn, 1), **_swap("ORD-1021", "L"))
    assert result == _created("ORD-1021", "L") | {"created": False}
    assert table_hashes(conn) == before


def test_other_size_after_exchange_is_already_exchanged(conn: psycopg.Connection) -> None:
    ctx = _ctx(conn, 1)
    assert request_exchange(ctx, **_swap("ORD-1001", "XL"))["created"] is True
    after_first = table_hashes(conn)
    for size in ("L", "M", "XXL"):  # another size, the size bought, and no such size
        assert request_exchange(ctx, **_swap("ORD-1001", size)) == _refused("already_exchanged")
    assert table_hashes(conn) == after_first


# --- a failure halfway (Review Focus 3) -------------------------------------------------


def test_failed_exchange_leaves_stock_unchanged(db: psycopg.Connection) -> None:
    ctx = _live(db, 1)
    before = table_hashes(db)
    stock = _stock(db)[TEE_XL]
    # The error reports the stock the trigger sees, which proves the unit had already
    # been taken when the insert failed. Otherwise this test could pass with nothing to
    # undo. The reset doesn't remove functions or triggers, so `finally` does.
    db.execute(
        "CREATE FUNCTION store.fail_exchange_for_test() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN RAISE EXCEPTION 'stock is %', (SELECT stock FROM store.product_variants"
        " WHERE id = NEW.new_variant_id) USING ERRCODE = 'restrict_violation'; END $$"
    )
    try:
        db.execute(
            "CREATE TRIGGER fail_exchange_for_test BEFORE INSERT ON store.exchanges"
            " FOR EACH ROW EXECUTE FUNCTION store.fail_exchange_for_test()"
        )
        with pytest.raises(errors.RestrictViolation, match=f"stock is {stock - 1}\n"):
            _call(ctx, "request_exchange", _swap("ORD-1001", "XL"))
    finally:
        db.execute("DROP FUNCTION store.fail_exchange_for_test() CASCADE")  # its trigger too
    assert table_hashes(db) == before
    logged = db.execute(
        "SELECT result, error_class FROM log.tool_calls WHERE conversation_id = %s",
        (ctx.conversation_id,),
    ).fetchall()
    assert logged == [({"exception": "RestrictViolation"}, None)]
    # With the fault gone, the same call works.
    assert _call(ctx, "request_exchange", _swap("ORD-1001", "XL")) == _created("ORD-1001", "XL")


# --- races (D7 tightening 3, D10; M3 decisions 2 and 4) ---------------------------------


@pytest.mark.parametrize(
    ("stock", "second_result"),
    # The loser had read one XL in stock, but mustn't be offered it.
    [(1, _no_size("out_of_stock", "S", "L")), (2, _created("ORD-1024", "XL", 2))],
    ids=["last_unit", "two_units"],
)
def test_last_unit_goes_to_one_customer(
    db: psycopg.Connection,
    db2: psycopg.Connection,
    stock: int,
    second_result: dict[str, Any],
) -> None:
    # Two customers' orders, so the order locks don't help. B reads the stock before A
    # commits, so its policy check says yes; only the conditional update can say no. With
    # two units, writing back "the stock I read, minus one" would lose A's update.
    _set_stock(db, TEE_XL, stock)
    b = _live(db2, 4)
    with db.transaction():
        first = request_exchange(_ctx(db, 1), **_swap("ORD-1001", "XL"))
        waiting = run_in_thread(
            lambda: _call(b, "request_exchange", _swap("ORD-1024", "XL", item_number=2))
        )
        wait_until_blocked(db, db2.info.backend_pid)
    assert first == _created("ORD-1001", "XL")
    assert waiting.result(timeout=5) == second_result
    assert _stock(db)[TEE_XL] == 0
    items = [row[1] for row in _new_exchanges(db)]
    assert items == ["ITM-1001-1", "ITM-1024-2"][:stock]


def _race(
    db: psycopg.Connection,
    db2: psycopg.Connection,
    customer_id: int,
    first: tuple[str, dict[str, Any]],
    second: tuple[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A holds the order's lock, B starts and has to wait, then A makes its call."""
    a, b = _ctx(db, customer_id), _live(db2, customer_id)
    (first_tool, first_args), (second_tool, second_args) = first, second
    with db.transaction():
        assert lock_order(db, customer_id, first_args["order_id"])
        waiting = run_in_thread(lambda: _call(b, second_tool, second_args))
        wait_until_blocked(db, db2.info.backend_pid)
        first_result = TOOLS[first_tool](a, **first_args)
    return first_result, waiting.result(timeout=5)


def _refund(order_id: str) -> tuple[str, dict[str, Any]]:
    item_ids = [order_id.replace("ORD", "ITM") + "-1"]
    return "request_refund", {"order_id": order_id, "item_ids": item_ids, "reason": "Too small"}


def _claim_count(conn: psycopg.Connection, item_id: str) -> int:
    return conn.execute(
        "SELECT 1 FROM store.refund_request_items WHERE order_item_id = %s", (item_id,)
    ).rowcount


@pytest.mark.parametrize("default", STRICTER_DEFAULTS)
def test_refund_then_exchange_race(
    db: psycopg.Connection, db2: psycopg.Connection, default: str
) -> None:
    # No constraint stops an item from having both: only the lock and the policy do. The
    # policy sees the refund only at READ COMMITTED, so run_tool sets it whatever the
    # connection's default (M3 final review, Important 1).
    set_default_isolation(db2, default)
    stock = _stock(db)
    exchange = ("request_exchange", _swap("ORD-1001", "XL"))
    first, second = _race(db, db2, 1, _refund("ORD-1001"), exchange)
    assert first["created"] is True
    assert second == _refused("already_requested")
    assert (_claim_count(db, "ITM-1001-1"), _new_exchanges(db)) == (1, [])
    assert _stock(db) == stock


@pytest.mark.parametrize("default", STRICTER_DEFAULTS)
def test_exchange_then_refund_race(
    db: psycopg.Connection, db2: psycopg.Connection, default: str
) -> None:
    # Measured under REPEATABLE READ without the fix: RR-19 was created, so the item had
    # one refund claim and one exchange.
    set_default_isolation(db2, default)
    exchange = ("request_exchange", _swap("ORD-1023", "L"))
    first, second = _race(db, db2, 3, exchange, _refund("ORD-1023"))
    assert first == _created("ORD-1023", "L")
    assert second == {
        "created": False,
        "eligible": False,
        "items": {"ITM-1023-1": "already_exchanged"},
    }
    assert (_claim_count(db, "ITM-1023-1"), len(_new_exchanges(db))) == (0, 1)


@pytest.mark.parametrize(
    ("second_size", "second_result"),
    [
        ("XL", _created("ORD-1001", "XL") | {"created": False}),
        ("L", _refused("already_exchanged")),
    ],
    ids=["double_click", "other_size"],
)
def test_concurrent_exchanges_of_one_item(
    db: psycopg.Connection,
    db2: psycopg.Connection,
    second_size: str,
    second_result: dict[str, Any],
) -> None:
    stock = _stock(db)
    first, second = _race(
        db,
        db2,
        1,
        ("request_exchange", _swap("ORD-1001", "XL")),
        ("request_exchange", _swap("ORD-1001", second_size)),
    )
    assert first == _created("ORD-1001", "XL")
    assert second == second_result
    assert [row[4] for row in _new_exchanges(db)] == [TEE_XL]
    assert _stock(db) == stock | {TEE_XL: stock[TEE_XL] - 1}


def test_refund_and_exchange_of_different_items(conn: psycopg.Connection) -> None:
    # The lock is for the whole order, but the rule is for each item.
    ctx = _ctx(conn, 4)
    item_ids = ["ITM-1024-1"]
    assert request_refund(ctx, "ORD-1024", item_ids, "Too small")["created"] is True
    result = request_exchange(ctx, **_swap("ORD-1024", "XL", item_number=2))
    assert result == _created("ORD-1024", "XL", 2)
