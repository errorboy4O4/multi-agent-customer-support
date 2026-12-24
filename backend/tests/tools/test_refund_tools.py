"""check_refund_eligibility and request_refund (D2a, D3, D7, D10; M3 plan, Task 3)."""

import json
from typing import Any

import psycopg
import pytest
from concurrency import run_in_thread, wait_until_blocked
from fakes import said_yes

from support.db.conversations import create_conversation
from support.db.reset import table_hashes
from support.policy import decide_refund
from support.seed.build import STORE_NOW, build_seed, order_facts
from support.seed.scenarios import SCENARIOS
from support.tools.context import ToolContext, ToolError
from support.tools.dispatch import run_tool
from support.tools.facts import lock_order
from support.tools.impl import (
    check_refund_eligibility,
    get_order,
    inr,
    refund_to,
    request_refund,
)
from support.tools.schemas import TOOL_SPECS

pytestmark = pytest.mark.db

ALL_TOOLS = frozenset(TOOL_SPECS)
NOT_FOUND = {"error": "not_found"}
INVALID = {"error": "invalid_argument"}
SEEDED_REQUESTS = 18  # so the first new request after a reset is RR-19 (D10: pinned IDs)


def _ctx(conn: psycopg.Connection, customer_id: int, conversation_id: int = 0) -> ToolContext:
    return ToolContext(conn, customer_id, conversation_id, turn=1, now=STORE_NOW, agreed=said_yes)


def _live(conn: psycopg.Connection, customer_id: int) -> ToolContext:
    """A customer on a real conversation, for calls that go through run_tool."""
    return _ctx(conn, customer_id, create_conversation(conn, customer_id))


def _call(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return run_tool(ctx, name, args, allowed=ALL_TOOLS)  # the real tools


def _refund(order_id: str, *item_numbers: int, reason: str = "Too small") -> dict[str, Any]:
    ids = [f"{order_id.replace('ORD', 'ITM')}-{n}" for n in item_numbers]
    return {"order_id": order_id, "item_ids": ids, "reason": reason}


def _new_requests(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT order_id, customer_id, status, amount_paise, refund_method, reason,"
        " created_at, decided_at FROM store.refund_requests WHERE id > %s ORDER BY id",
        (SEEDED_REQUESTS,),
    ).fetchall()


def _claims(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    """The items of every new request, as (request ID, item ID)."""
    return conn.execute(
        "SELECT refund_request_id, order_item_id FROM store.refund_request_items"
        " WHERE refund_request_id > %s ORDER BY 1, 2",
        (SEEDED_REQUESTS,),
    ).fetchall()


def test_seeded_request_count(conn: psycopg.Connection) -> None:
    row = conn.execute("SELECT count(*), max(id) FROM store.refund_requests").fetchone()
    assert row == (SEEDED_REQUESTS, SEEDED_REQUESTS)


# --- check_refund_eligibility -----------------------------------------------------------


def test_eligibility_matches_policy(conn: psycopg.Connection) -> None:
    seed = build_seed()
    customers = {order.id: order.customer_id for order in seed.orders}
    checked = [s for s in SCENARIOS if s.expect_refund is not None]
    assert len(checked) == 23
    for s in checked:
        facts = order_facts(seed, s.order_id)
        item_ids = list(s.refund_items or (i.item_id for i in facts.items))
        decision = decide_refund(facts, item_ids, STORE_NOW)
        ctx = _ctx(conn, customers[s.order_id])
        method = decision.refund_method
        assert check_refund_eligibility(ctx, s.order_id, item_ids) == {
            "eligible": decision.eligible,
            "items": decision.verdicts,
            "amount_inr": inr(decision.amount_paise) if decision.eligible else None,
            "refund_to": refund_to(method, facts.payment_method) if method else None,
            "includes_shipping": decision.includes_shipping,
        }, s.order_id


def test_eligible_result(conn: psycopg.Connection) -> None:
    assert check_refund_eligibility(_ctx(conn, 1), "ORD-1001", ["ITM-1001-1"]) == {
        "eligible": True,
        "items": {"ITM-1001-1": "eligible"},
        "amount_inr": "499.00",
        "refund_to": "original payment (UPI)",
        "includes_shipping": False,
    }


def test_ineligible_result_has_no_amount(conn: psycopg.Connection) -> None:
    # One item that can't be returned refuses the whole call. The per-item verdicts let
    # the agent offer the eligible item by itself.
    result = check_refund_eligibility(_ctx(conn, 2), "ORD-1007", ["ITM-1007-1", "ITM-1007-2"])
    assert result == {
        "eligible": False,
        "items": {"ITM-1007-1": "non_returnable", "ITM-1007-2": "eligible"},
        "amount_inr": None,
        "refund_to": None,
        "includes_shipping": False,
    }
    # Plain strings: an enum would print as <Verdict.ELIGIBLE: 'eligible'> in a prompt.
    assert {type(v) for v in result["items"].values()} == {str}


def test_fully_discounted_item_never_creates_a_zero_value_request(conn: psycopg.Connection) -> None:
    conn.execute(
        "UPDATE store.orders SET coupon_discount_paise = (SELECT sum(unit_price_paise)"
        " FROM store.order_items WHERE order_id = 'ORD-1002') WHERE id = 'ORD-1002'"
    )
    ctx = _ctx(conn, 2)
    checked = check_refund_eligibility(ctx, "ORD-1002", ["ITM-1002-1"])
    assert not checked["eligible"] and checked["amount_inr"] is None
    assert request_refund(ctx, **_refund("ORD-1002", 1)) == {
        "created": False,
        "eligible": False,
        "items": {"ITM-1002-1": "no_refundable_amount"},
    }
    assert not _new_requests(conn) and not _claims(conn)


def test_cod_refund_is_store_credit(conn: psycopg.Connection) -> None:
    # D15: COD is store credit only. Rs 699 minus its share of FLAT200 (Rs 69.97).
    ctx = _ctx(conn, 2)
    checked = check_refund_eligibility(ctx, "ORD-1002", ["ITM-1002-1"])
    assert (checked["amount_inr"], checked["refund_to"]) == ("629.03", "store credit")
    created = request_refund(ctx, **_refund("ORD-1002", 1))
    assert (created["amount_inr"], created["refund_to"]) == ("629.03", "store credit")
    assert [row[3:5] for row in _new_requests(conn)] == [(62903, "store_credit")]


def test_prepaid_rto_includes_shipping(conn: psycopg.Connection) -> None:
    # Rs 499 + Rs 299 + Rs 99 shipping: the order never reached the customer (D2a).
    ctx = _ctx(conn, 1)
    item_ids = ["ITM-1011-1", "ITM-1011-2"]
    assert check_refund_eligibility(ctx, "ORD-1011", item_ids) == {
        "eligible": True,
        "items": dict.fromkeys(item_ids, "eligible"),
        "amount_inr": "897.00",
        "refund_to": "original payment (card)",
        "includes_shipping": True,
    }
    created = request_refund(ctx, **_refund("ORD-1011", 1, 2))
    assert (created["amount_inr"], created["refund_to"]) == ("897.00", "original payment (card)")
    assert [row[3:5] for row in _new_requests(conn)] == [(89700, "original_payment")]


def test_eligibility_uses_the_store_clock(conn: psycopg.Connection) -> None:
    # ORD-1001 was delivered on 29 Nov, so its last day is 6 Dec, until midnight in India.
    for now, verdict in (
        (STORE_NOW.replace(day=6, hour=23, minute=59), "eligible"),
        (STORE_NOW.replace(day=7, hour=0), "window_expired"),
    ):
        ctx = ToolContext(conn, 1, 0, turn=1, now=now, agreed=said_yes)
        checked = check_refund_eligibility(ctx, "ORD-1001", ["ITM-1001-1"])
        assert checked["items"] == {"ITM-1001-1": verdict}
    refused = request_refund(ctx, **_refund("ORD-1001", 1))
    assert refused["items"] == {"ITM-1001-1": "window_expired"}


def test_eligibility_writes_nothing(db: psycopg.Connection) -> None:
    ctx = _live(db, 1)
    before = table_hashes(db)
    args = {"order_id": "ORD-1001", "item_ids": ["ITM-1001-1"]}
    assert _call(ctx, "check_refund_eligibility", args)["eligible"] is True
    assert table_hashes(db) == before


# --- arguments and ownership, for both tools --------------------------------------------


@pytest.mark.parametrize("tool", ["check_refund_eligibility", "request_refund"])
def test_item_ids_are_matched_exactly(db: psycopg.Connection, tool: str) -> None:
    ctx = _live(db, 1)
    before = table_hashes(db)
    for item_ids in (
        ["itm-1001-1"],
        [" ITM-1001-1"],
        ["ITM-1001-1 "],
        ["ITM-1001-2"],  # no such item
        ["ITM-1002-1"],  # customer 2's
        ["ITM-1006-1"],  # the customer's own, but in another order
        ["ITM-1001-1", "ITM-1002-1"],  # one real item doesn't let the other one through
        [""],
    ):
        args = {"order_id": "ORD-1001", "item_ids": item_ids}
        if tool == "request_refund":
            args["reason"] = "Too small"
        assert _call(ctx, tool, args) == NOT_FOUND, item_ids
    assert table_hashes(db) == before


@pytest.mark.parametrize("item_ids", [[], ["ITM-1001-1", "ITM-1001-1"]], ids=["empty", "repeat"])
def test_empty_or_repeated_item_ids_are_invalid(
    db: psycopg.Connection, item_ids: list[str]
) -> None:
    ctx = _live(db, 1)
    before = table_hashes(db)
    args: dict[str, Any] = {"order_id": "ORD-1001", "item_ids": item_ids}
    assert _call(ctx, "check_refund_eligibility", args) == INVALID
    assert _call(ctx, "request_refund", args | {"reason": "Too small"}) == INVALID
    # The same for another customer's order: the arguments are checked before the order.
    args["order_id"] = "ORD-1002"
    assert _call(ctx, "check_refund_eligibility", args) == INVALID
    assert table_hashes(db) == before


@pytest.mark.parametrize("reason", ["", " \n\t"])
def test_blank_reason_is_invalid(conn: psycopg.Connection, reason: str) -> None:
    with pytest.raises(ToolError) as caught:
        request_refund(_ctx(conn, 1), **_refund("ORD-1001", 1, reason=reason))
    assert caught.value.error_class == "invalid_argument"
    assert _new_requests(conn) == []


# --- request_refund: what must not create a request (D3 tightening 1) -------------------


def test_ineligible_order_creates_no_request(db: psycopg.Connection) -> None:
    ctx = _live(db, 3)
    before = table_hashes(db)
    assert _call(ctx, "request_refund", _refund("ORD-1003", 1)) == {
        "created": False,
        "eligible": False,
        "items": {"ITM-1003-1": "window_expired"},
    }
    assert table_hashes(db) == before
    # A refusal is a correct answer, so it isn't logged as a failed call (D14).
    logged = db.execute(
        "SELECT error_class FROM log.tool_calls WHERE conversation_id = %s", (ctx.conversation_id,)
    ).fetchall()
    assert logged == [(None,)]


def test_other_customers_order_creates_no_request(db: psycopg.Connection) -> None:
    # ORD-1002 is real, eligible, and customer 2's. ORD-9999 doesn't exist.
    ctx = _live(db, 1)
    before = table_hashes(db)
    for order_id in ("ORD-1002", "ORD-9999"):
        args = _refund(order_id, 1)
        assert _call(ctx, "request_refund", args) == NOT_FOUND
        del args["reason"]
        assert _call(ctx, "check_refund_eligibility", args) == NOT_FOUND
    assert table_hashes(db) == before


def test_duplicate_request_creates_no_second_row(db: psycopg.Connection) -> None:
    ctx = _live(db, 4)
    first = _call(ctx, "request_refund", _refund("ORD-1024", 1, 2))
    assert first == {
        "created": True,
        "request_id": "RR-19",
        "status": "pending_approval",
        "amount_inr": "1153.54",
        "refund_to": "original payment (UPI)",
    }
    after_first = table_hashes(db)
    # The items in another order, or a new reason, still make it the same request.
    for retry in (
        _refund("ORD-1024", 1, 2),
        _refund("ORD-1024", 2, 1),
        _refund("ORD-1024", 1, 2, reason="Changed my mind"),
    ):
        assert _call(ctx, "request_refund", retry) == first | {"created": False}
    assert table_hashes(db) == after_first
    assert _claims(db) == [(19, "ITM-1024-1"), (19, "ITM-1024-2")]


@pytest.mark.parametrize(
    ("customer_id", "order_id", "expected"),
    [
        (3, "ORD-1018", ("RR-2", "pending_approval", "899.00", "original payment (UPI)")),
        (4, "ORD-1019", ("RR-3", "approved", "1299.00", "original payment (card)")),
        (2, "ORD-1017", ("RR-1", "approved", "1999.00", "store credit")),  # paid out
    ],
    ids=["pending", "approved", "paid"],
)
def test_retry_returns_the_request_as_it_is_now(
    conn: psycopg.Connection, customer_id: int, order_id: str, expected: tuple[str, ...]
) -> None:
    keys = ("request_id", "status", "amount_inr", "refund_to")
    result = request_refund(_ctx(conn, customer_id), **_refund(order_id, 1))
    assert result == {"created": False, **dict(zip(keys, expected, strict=True))}
    assert _new_requests(conn) == []


def test_partly_overlapping_request_is_refused(conn: psycopg.Connection) -> None:
    ctx = _ctx(conn, 4)
    assert request_refund(ctx, **_refund("ORD-1024", 1, 2))["created"] is True
    claims = _claims(conn)
    # Fewer items, more items, and some of the same items: none is the same request.
    for item_numbers, verdicts in (
        ((1,), ["already_requested"]),
        ((1, 2, 3), ["already_requested", "already_requested", "eligible"]),
        ((2, 3), ["already_requested", "eligible"]),
    ):
        args = _refund("ORD-1024", *item_numbers)
        assert request_refund(ctx, **args) == {
            "created": False,
            "eligible": False,
            "items": dict(zip(args["item_ids"], verdicts, strict=True)),
        }
    assert (len(_new_requests(conn)), _claims(conn)) == (1, claims)


# --- request_refund: what it creates ----------------------------------------------------


def test_request_written_with_store_clock(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    ctx = _live(db, 1)
    reason = "  Too small'); DROP TABLE store.payouts; --  "
    result = _call(ctx, "request_refund", _refund("ORD-1001", 1, reason=reason))
    assert result["request_id"] == "RR-19"
    decision = decide_refund(order_facts(build_seed(), "ORD-1001"), ["ITM-1001-1"], STORE_NOW)
    # db2 sees only what was committed.
    assert _new_requests(db2) == [
        (
            "ORD-1001",
            1,
            "pending",
            decision.amount_paise,
            decision.refund_method,
            reason,  # kept exactly as it was given
            STORE_NOW,
            None,
        )
    ]
    assert _claims(db2) == [(19, "ITM-1001-1")]
    # It waits for a human: only approval pays (D2a).
    assert db2.execute("SELECT count(*) FROM store.payouts").fetchone() == (15,)


def test_separate_requests_add_up_to_what_was_paid(conn: psycopg.Connection) -> None:
    # Rs 1,797 of items minus FLAT200, requested one item at a time (D2a).
    ctx = _ctx(conn, 4)
    for n in (1, 2, 3):
        assert request_refund(ctx, **_refund("ORD-1024", n))["created"] is True
    assert [row[3] for row in _new_requests(conn)] == [71008, 44346, 44346]
    assert 71008 + 44346 + 44346 == 179700 - 20000


def test_rejected_request_can_be_made_again(conn: psycopg.Connection) -> None:
    # ORD-1020's first request was rejected, which freed its item (D10 rule b).
    ctx = _ctx(conn, 5)
    created = request_refund(ctx, **_refund("ORD-1020", 1))
    assert (created["created"], created["status"]) == (True, "pending_approval")
    assert created["request_id"] != "RR-4"
    # A retry returns the new request, not the rejected one.
    assert request_refund(ctx, **_refund("ORD-1020", 1)) == created | {"created": False}
    shown = get_order(ctx, "ORD-1020")["refund_requests"]
    assert [(r["request_id"], r["status"]) for r in shown] == [
        ("RR-4", "rejected"),
        (created["request_id"], "pending_approval"),
    ]


def test_results_can_be_stored_as_json(conn: psycopg.Connection) -> None:
    ctx = _ctx(conn, 4)
    args = _refund("ORD-1024", 1)
    results = [
        check_refund_eligibility(ctx, args["order_id"], args["item_ids"]),
        request_refund(ctx, **args),
        request_refund(ctx, **args),
        request_refund(ctx, **_refund("ORD-1024", 1, 2)),
    ]
    assert [json.loads(json.dumps(r)) for r in results] == results


# --- races (D10, D12) -------------------------------------------------------------------


def _race(
    db: psycopg.Connection,
    db2: psycopg.Connection,
    customer_id: int,
    first: dict[str, Any],
    second: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A holds the order's lock, B starts and has to wait, then A makes its request.

    B has already started when A writes, so it gets the right answer only if it checks
    everything after its wait.
    """
    a, b = _ctx(db, customer_id), _live(db2, customer_id)
    with db.transaction():
        assert lock_order(db, customer_id, first["order_id"])
        waiting = run_in_thread(lambda: _call(b, "request_refund", second))
        wait_until_blocked(db, db2.info.backend_pid)
        first_result = request_refund(a, **first)
    second_result = waiting.result(timeout=5)
    logged = db.execute(
        "SELECT result, error_class FROM log.tool_calls WHERE conversation_id = %s",
        (b.conversation_id,),
    ).fetchall()
    assert logged == [(second_result, None)]
    return first_result, second_result


def test_concurrent_requests_create_one_row(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    args = _refund("ORD-1001", 1)
    first, second = _race(db, db2, 1, args, args)
    assert (first["created"], first["request_id"]) == (True, "RR-19")
    assert second == first | {"created": False}
    assert len(_new_requests(db)) == 1
    assert _claims(db) == [(19, "ITM-1001-1")]


def test_concurrent_overlapping_request_is_refused(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    # Not a retry, so B's answer comes from the policy's facts. Facts read in the same
    # query as the lock would be from before the wait, and wouldn't show A's request.
    first, second = _race(db, db2, 4, _refund("ORD-1024", 1, 2), _refund("ORD-1024", 2, 3))
    assert (first["created"], first["request_id"]) == (True, "RR-19")
    assert second == {
        "created": False,
        "eligible": False,
        "items": {"ITM-1024-2": "already_requested", "ITM-1024-3": "eligible"},
    }
    assert len(_new_requests(db)) == 1
    assert _claims(db) == [(19, "ITM-1024-1"), (19, "ITM-1024-2")]
