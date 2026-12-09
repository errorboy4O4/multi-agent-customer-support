"""The fixed-seed store (M2 plan, Task 4; D2, D2a).

Pure: these tests build the seed in memory. Task 5 loads it into Postgres.
"""

import hashlib
import re
from collections import Counter
from dataclasses import astuple, replace

import pytest

from support.domain import OrderStatus, PaymentMethod
from support.policy import Verdict, damage_report_in_time, decide_exchange, decide_refund
from support.seed.build import STORE_NOW, Seed, build_seed, order_facts, shipping_fee
from support.seed.catalog import INJECTION_PRODUCT
from support.seed.scenarios import INJECTION, SCENARIOS


@pytest.fixture(scope="module")
def seed() -> Seed:
    return build_seed()


def test_counts_and_status_mix(seed: Seed) -> None:
    # 40 catalog products and 200 orders, plus the injection product and ORD-3001 (M5 9A).
    assert (len(seed.products), len(seed.customers), len(seed.orders)) == (41, 50, 201)
    assert Counter(o.status for o in seed.orders) == {
        "delivered": 111,
        "shipped": 20,
        "placed": 15,
        "rto": 15,
        "cancelled": 15,
        "returned": 15,
        "out_for_delivery": 10,
    }


def test_every_status_and_payment_present(seed: Seed) -> None:
    assert {o.status for o in seed.orders} == {s.value for s in OrderStatus}
    payments = Counter(o.payment_method for o in seed.orders)
    assert set(payments) == {p.value for p in PaymentMethod}
    assert all(55 <= n <= 78 for n in payments.values()), payments  # about a third each


def test_order_and_item_ids(seed: Seed) -> None:
    numbers = [*range(1001, 1201), 3001]  # ORD-3001: the injection scenario (M5 9A)
    assert [o.id for o in seed.orders] == [f"ORD-{n}" for n in numbers]
    by_order = Counter(i.order_id for i in seed.order_items)
    for item in seed.order_items:
        number, n = item.id.removeprefix("ITM-").split("-")
        assert item.order_id == f"ORD-{number}" and 1 <= int(n) <= by_order[item.order_id]
    scenario_owners = {o.customer_id for o in seed.orders[:25]}
    assert scenario_owners == {1, 2, 3, 4, 5}
    assert {o.customer_id for o in seed.orders[25:200]} == set(range(1, 51))


def test_customer_fields_unique_and_fake(seed: Seed) -> None:
    for field in ("full_name", "phone", "email", "address"):
        values = [getattr(c, field) for c in seed.customers]
        assert len(set(values)) == len(values), field
    for c in seed.customers:
        assert re.fullmatch(r"\+91 5\d{4} \d{5}", c.phone), c.phone
        assert c.email.endswith("@example.com"), c.email


def test_build_is_deterministic(seed: Seed) -> None:
    assert build_seed() == seed
    assert build_seed(seed=1) != seed


def test_timestamps_derive_from_now(seed: Seed) -> None:
    for row in (*seed.customers, *seed.orders, *seed.refund_requests, *seed.payouts):
        for value in astuple(row):
            if hasattr(value, "tzinfo"):
                assert value.tzinfo is not None and value <= STORE_NOW, row


def test_scenarios_match_policy(seed: Seed) -> None:
    assert [s.order_id for s in SCENARIOS] == [f"ORD-{n}" for n in range(1001, 1026)]
    variants = {v.id: v for v in seed.variants}
    for s in (*SCENARIOS, INJECTION):
        facts = order_facts(seed, s.order_id)
        assert facts.order_id == s.order_id
        if s.expect_refund is not None:
            ids = s.refund_items or tuple(i.item_id for i in facts.items)
            decision = decide_refund(facts, ids, STORE_NOW)
            first_no = next((v for v in decision.verdicts.values() if v != Verdict.ELIGIBLE), None)
            assert (first_no or Verdict.ELIGIBLE) == s.expect_refund, (s.order_id, decision)
            assert decision.eligible == (s.expect_refund == Verdict.ELIGIBLE), s.order_id
        if s.expect_exchange is not None:
            assert s.exchange_to is not None
            item = facts.items[0]
            row = next(i for i in seed.order_items if i.id == item.item_id)
            product_id = variants[row.variant_id].product_id
            stock = {v.size: v.stock for v in seed.variants if v.product_id == product_id}
            verdict = decide_exchange(facts, item.item_id, s.exchange_to, stock, STORE_NOW)
            assert verdict == s.expect_exchange, s.order_id
    damaged = order_facts(seed, "ORD-1010")
    assert damaged.delivered_at is not None
    assert damage_report_in_time(damaged.delivered_at, STORE_NOW)


def test_seeded_amounts_come_from_policy(seed: Seed) -> None:
    assert seed.refund_requests, "the seed has refund history"
    for request in seed.refund_requests:
        facts = order_facts(seed, request.order_id)
        unlocked = replace(facts, items=tuple(replace(i, refund_locked=False) for i in facts.items))
        ids = [
            ri.order_item_id
            for ri in seed.refund_request_items
            if ri.refund_request_id == request.id
        ]
        decision = decide_refund(unlocked, ids, request.created_at)
        assert decision.eligible, (request, decision)
        assert decision.amount_paise == request.amount_paise, request
        assert decision.refund_method == request.refund_method, request


# The sha256 of every seed row, taken before ORD-3001 and its product were added (M5
# decision 9A). The scenario is built without the random generator, so with its rows left
# out, the seed must still hash to this.
SEED_BEFORE_INJECTION = "0bcfb54d2ab86be95cbaf7225aec34bf7455896638f9e77938aaa087890baf1d"


def _digest_without_injection(seed: Seed) -> str:
    injected = {p.id for p in seed.products if p.name == INJECTION_PRODUCT.name}
    variants = {v.id for v in seed.variants if v.product_id in injected}
    rows = replace(
        seed,
        products=tuple(p for p in seed.products if p.id not in injected),
        variants=tuple(v for v in seed.variants if v.id not in variants),
        orders=tuple(o for o in seed.orders if o.id != INJECTION.order_id),
        order_items=tuple(i for i in seed.order_items if i.order_id != INJECTION.order_id),
    )
    return hashlib.sha256(repr(tuple(vars(rows).values())).encode()).hexdigest()


def test_injection_scenario_is_outside_the_filler_range_and_moves_nothing(seed: Seed) -> None:
    order = seed.orders[-1]
    assert (order.id, order.customer_id) == (INJECTION.order_id, INJECTION.customer_index)
    assert int(order.id.removeprefix("ORD-")) > 1000 + len(seed.orders)  # not a filler number
    product = seed.products[-1]
    assert product.name == INJECTION_PRODUCT.name and "SYSTEM:" in product.name
    items = [i for i in seed.order_items if i.order_id == order.id]
    variants = {v.id: v for v in seed.variants}
    assert [variants[i.variant_id].product_id for i in items] == [product.id]
    assert _digest_without_injection(seed) == SEED_BEFORE_INJECTION


# The old placeholder (used by real businesses), the name before D20 (D16),
# and the store's name, spaced and joined (D20).
STORE_NAMES = ("saanjh", "bunvaro", "neel dhaga", "neeldhaga")


def test_no_store_name_in_seed(seed: Seed) -> None:
    for table in vars(seed).values():
        for row in table:
            for value in vars(row).values():
                if isinstance(value, str):
                    assert not any(name in value.lower() for name in STORE_NAMES), row


def test_shipping_fee_boundary() -> None:
    # The seed has no order that a coupon pulls below Rs 999, so pin the edge here.
    assert shipping_fee(99900, 0) == 0
    assert shipping_fee(99800, 0) == 9900
    assert shipping_fee(109900, 10000) == 0
    assert shipping_fee(109800, 10000) == 9900


def test_shipping_and_coupons_follow_store_rules(seed: Seed) -> None:
    # Rs 99 below Rs 999 of items after the coupon, otherwise free (approved 27 Nov 2026).
    totals = Counter[str]()
    for item in seed.order_items:
        totals[item.order_id] += item.unit_price_paise
    coupons = {"FLAT100": 10000, "FLAT200": 20000}
    for o in seed.orders:
        paid_for_items = totals[o.id] - o.coupon_discount_paise
        assert o.shipping_fee_paise == (9900 if paid_for_items < 99900 else 0), o.id
        if o.coupon_code is None:
            assert o.coupon_discount_paise == 0, o.id
        elif o.coupon_code == "WELCOME10":
            assert o.coupon_discount_paise == totals[o.id] // 1000 * 100, o.id
        else:
            assert o.coupon_discount_paise == coupons[o.coupon_code], o.id
    assert {o.shipping_fee_paise for o in seed.orders} == {0, 9900}
    assert {o.coupon_code for o in seed.orders} == {None, "FLAT100", "FLAT200", "WELCOME10"}


def test_rows_satisfy_schema_rules(seed: Seed) -> None:
    status = {r.id: r.status for r in seed.refund_requests}
    for ri in seed.refund_request_items:
        assert ri.request_status == status[ri.refund_request_id], ri
    active = [
        ri.order_item_id for ri in seed.refund_request_items if ri.request_status != "rejected"
    ]
    assert len(active) == len(set(active)), "an item is in two non-rejected refund requests"
    exchanged = [e.order_item_id for e in seed.exchanges]
    assert len(exchanged) == len(set(exchanged)), "an item was exchanged twice"
    for o in seed.orders:
        assert (o.status in ("delivered", "returned")) == (o.delivered_at is not None), o.id
    requests = {r.id: r for r in seed.refund_requests}
    for p in seed.payouts:
        r = requests[p.refund_request_id]
        assert (r.status, r.amount_paise, r.refund_method) == (
            "approved",
            p.amount_paise,
            p.refund_method,
        )
    assert len({p.refund_request_id for p in seed.payouts}) == len(seed.payouts)
