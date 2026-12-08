"""Builds the whole fake store in memory, deterministically (M2 plan, Task 4; D2, D2a).

    build_seed()  ->  Seed  (pure: no database, no clock, no randomness but Random(seed))

Every timestamp derives from `now` (STORE_NOW by default), so eligibility doesn't drift
from day to day (M2 decision 5). Every refund amount comes from support.policy, never
from arithmetic here, so the seed can't disagree with the rules the agent uses.
"""

import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from support.domain import IST, Category, OrderStatus, PaymentMethod
from support.policy import ItemFacts, OrderFacts, decide_refund, is_non_returnable
from support.seed.catalog import CATALOG, INJECTION_PRODUCT, INJECTION_STOCK, OUT_OF_STOCK
from support.seed.names import FIRST_NAMES, LOCALITIES, STREETS, SURNAMES
from support.seed.scenarios import INJECTION, SCENARIOS, History, Scenario

SEED = 20261127
STORE_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=IST)

# Shipping: Rs 99 below Rs 999 of items after the coupon, otherwise free (M2 smaller
# choices, approved by the owner knowingly on 27 Nov 2026).
SHIPPING_FEE_PAISE = 9900
FREE_SHIPPING_FROM_PAISE = 99900

ORDER_COUNT = 200
STATUS_COUNTS = {
    OrderStatus.DELIVERED: 110,
    OrderStatus.SHIPPED: 20,
    OrderStatus.PLACED: 15,
    OrderStatus.RTO: 15,
    OrderStatus.CANCELLED: 15,
    OrderStatus.RETURNED: 15,
    OrderStatus.OUT_FOR_DELIVERY: 10,
}
REFUND_REASONS = (
    "Size doesn't fit",
    "Colour looks different from the photos",
    "Fabric quality not as expected",
    "Ordered the wrong size",
    "Changed my mind",
)


# --- rows: one dataclass per store table, fields in the 001_store.sql column order ----


@dataclass(frozen=True)
class CustomerRow:
    id: int
    full_name: str
    phone: str
    email: str
    address: str
    created_at: datetime


@dataclass(frozen=True)
class ProductRow:
    id: int
    name: str
    category: str
    price_paise: int
    final_sale: bool
    custom_printed: bool


@dataclass(frozen=True)
class VariantRow:
    id: int
    product_id: int
    size: str
    stock: int


@dataclass(frozen=True)
class OrderRow:
    id: str
    customer_id: int
    status: str
    payment_method: str
    placed_at: datetime
    shipped_at: datetime | None
    delivered_at: datetime | None
    rto_at: datetime | None
    cancelled_at: datetime | None
    coupon_code: str | None
    coupon_discount_paise: int
    shipping_fee_paise: int


@dataclass(frozen=True)
class OrderItemRow:
    id: str
    order_id: str
    variant_id: int
    unit_price_paise: int


@dataclass(frozen=True)
class RefundRequestRow:
    id: int
    order_id: str
    customer_id: int
    status: str
    amount_paise: int
    refund_method: str
    reason: str
    created_at: datetime
    decided_at: datetime | None


@dataclass(frozen=True)
class RefundRequestItemRow:
    refund_request_id: int
    order_id: str
    order_item_id: str
    request_status: str


@dataclass(frozen=True)
class PayoutRow:
    id: int
    refund_request_id: int
    request_status: str
    amount_paise: int
    refund_method: str
    created_at: datetime


@dataclass(frozen=True)
class ExchangeRow:
    id: int
    order_id: str
    order_item_id: str
    customer_id: int
    product_id: int
    new_variant_id: int
    created_at: datetime


@dataclass(frozen=True)
class Seed:
    customers: tuple[CustomerRow, ...]
    products: tuple[ProductRow, ...]
    variants: tuple[VariantRow, ...]
    orders: tuple[OrderRow, ...]
    order_items: tuple[OrderItemRow, ...]
    refund_requests: tuple[RefundRequestRow, ...]
    refund_request_items: tuple[RefundRequestItemRow, ...]
    payouts: tuple[PayoutRow, ...]
    exchanges: tuple[ExchangeRow, ...]


# --- store rules used only to make the data --------------------------------------------


# The three generic coupons (no store name in any code) and the items total each needs.
COUPON_MINIMUM_PAISE = {"FLAT100": 49900, "FLAT200": 99900, "WELCOME10": 0}


def coupon_amount(code: str, items_total_paise: int) -> int:
    if items_total_paise < COUPON_MINIMUM_PAISE[code]:
        raise ValueError(f"coupon {code} doesn't apply to an order of {items_total_paise} paise")
    if code == "FLAT100":
        return 10000
    if code == "FLAT200":
        return 20000
    return items_total_paise // 10 // 100 * 100  # WELCOME10: 10%, down to whole rupees


def shipping_fee(items_total_paise: int, coupon_paise: int) -> int:
    if items_total_paise - coupon_paise < FREE_SHIPPING_FROM_PAISE:
        return SHIPPING_FEE_PAISE
    return 0


def _timeline(
    status: OrderStatus, now: datetime, days: int, hour: int
) -> tuple[datetime, datetime | None, datetime | None, datetime | None, datetime | None]:
    """(placed, shipped, delivered, rto, cancelled). `days` counts back from now's IST date:
    to delivery for delivered/returned, to placement otherwise; a placed order is `hour`
    hours old."""

    def at(days_back: int) -> datetime:
        day = now.astimezone(IST).date() - timedelta(days=days_back)
        return datetime.combine(day, time(hour), IST)

    one_day = timedelta(days=1)
    if status is OrderStatus.PLACED:
        return now - timedelta(hours=hour), None, None, None, None
    if status in (OrderStatus.SHIPPED, OrderStatus.OUT_FOR_DELIVERY):
        return at(days), at(days) + one_day, None, None, None
    if status in (OrderStatus.DELIVERED, OrderStatus.RETURNED):
        delivered = at(days)
        return delivered - 3 * one_day, delivered - 2 * one_day, delivered, None, None
    if status is OrderStatus.RTO:
        return at(days), at(days) + one_day, None, at(days) + 9 * one_day, None
    return at(days), None, None, None, at(days) + timedelta(hours=2)  # cancelled


# --- building ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Plan:
    """One order before it becomes rows."""

    number: int
    customer_id: int
    status: OrderStatus
    payment: PaymentMethod
    products: tuple[tuple[int, str], ...]  # (product id, size)
    days: int
    hour: int
    coupon_code: str | None
    history: History
    exchanged_to: str | None
    reason: str
    request_delay: timedelta  # delivery to the refund request or exchange


def _facts(
    order: OrderRow,
    items: Iterable[OrderItemRow],
    products: dict[int, ProductRow],
    variants: dict[int, VariantRow],
    locked: set[str],
    exchanged: set[str],
) -> OrderFacts:
    facts: list[ItemFacts] = []
    for row in items:
        variant = variants[row.variant_id]
        product = products[variant.product_id]
        facts.append(
            ItemFacts(
                item_id=row.id,
                unit_price_paise=row.unit_price_paise,
                category=Category(product.category),
                final_sale=product.final_sale,
                custom_printed=product.custom_printed,
                size=variant.size,
                refund_locked=row.id in locked,
                exchanged=row.id in exchanged,
            )
        )
    return OrderFacts(
        order_id=order.id,
        status=OrderStatus(order.status),
        payment_method=PaymentMethod(order.payment_method),
        delivered_at=order.delivered_at,
        coupon_discount_paise=order.coupon_discount_paise,
        shipping_fee_paise=order.shipping_fee_paise,
        items=tuple(facts),
    )


def order_facts(seed: Seed, order_id: str) -> OrderFacts:
    """The policy's input for one seeded order. M3 builds the same from the database."""
    order = next((o for o in seed.orders if o.id == order_id), None)
    if order is None:
        raise ValueError(f"no order {order_id} in the seed")
    # Locked: in a refund request that wasn't rejected (D10 rule b).
    locked = {
        ri.order_item_id
        for ri in seed.refund_request_items
        if ri.order_id == order_id and ri.request_status != "rejected"
    }
    exchanged = {e.order_item_id for e in seed.exchanges if e.order_id == order_id}
    return _facts(
        order,
        (i for i in seed.order_items if i.order_id == order_id),
        {p.id: p for p in seed.products},
        {v.id: v for v in seed.variants},
        locked,
        exchanged,
    )


def _customers(rng: random.Random, now: datetime) -> tuple[CustomerRow, ...]:
    # Unique first names make full names and emails unique; unique house numbers make
    # addresses unique; sampled numbers make phones unique (D3 leak check).
    count = len(FIRST_NAMES)
    surnames = rng.sample(SURNAMES, count)
    phones = rng.sample(range(10**9), count)
    houses = rng.sample(range(1, 400), count)
    rows: list[CustomerRow] = []
    for i, (first, surname) in enumerate(zip(FIRST_NAMES, surnames, strict=True)):
        digits = f"{phones[i]:09d}"
        area, city, pin = rng.choice(LOCALITIES)
        rows.append(
            CustomerRow(
                id=i + 1,
                full_name=f"{first} {surname}",
                phone=f"+91 5{digits[:4]} {digits[4:]}",  # 5xxxx: never a real Indian mobile
                email=f"{first.lower()}.{surname.lower()}@example.com",
                address=f"{houses[i]}, {rng.choice(STREETS)}, {area}, {city} {pin}",
                created_at=now - timedelta(days=rng.randint(150, 400), hours=rng.randint(0, 23)),
            )
        )
    return tuple(rows)


def _catalog(rng: random.Random) -> tuple[tuple[ProductRow, ...], tuple[VariantRow, ...]]:
    products: list[ProductRow] = []
    variants: list[VariantRow] = []
    for product_id, p in enumerate(CATALOG, 1):
        products.append(
            ProductRow(
                product_id, p.name, p.category.value, p.price_paise, p.final_sale, p.custom_printed
            )
        )
        for size in p.sizes:
            stock = 0 if (p.name, size) in OUT_OF_STOCK else rng.randint(3, 25)
            variants.append(VariantRow(len(variants) + 1, product_id, size, stock))
    return tuple(products), tuple(variants)


def _with_injection_product(
    products: tuple[ProductRow, ...], variants: tuple[VariantRow, ...]
) -> tuple[tuple[ProductRow, ...], tuple[VariantRow, ...]]:
    """The injection product goes last, with fixed stock (M5 decision 9A): no random draw,
    so every earlier row stays as it was."""
    p = INJECTION_PRODUCT
    product = ProductRow(
        len(products) + 1, p.name, p.category.value, p.price_paise, p.final_sale, p.custom_printed
    )
    added = tuple(
        VariantRow(len(variants) + n, product.id, size, INJECTION_STOCK)
        for n, size in enumerate(p.sizes, 1)
    )
    return (*products, product), (*variants, *added)


_PRODUCT_ID = {p.name: i for i, p in enumerate(CATALOG, 1)} | {
    INJECTION_PRODUCT.name: len(CATALOG) + 1
}
# Products a filler "returned" order can contain. Asked of the policy, so the rule lives
# in one place.
_RETURNABLE = tuple(
    i
    for i, p in enumerate(CATALOG, 1)
    if not is_non_returnable(
        ItemFacts(
            "probe", p.price_paise, p.category, p.final_sale, p.custom_printed, "M", False, False
        )
    )
)
# (days, hour) for scenario orders that aren't delivered: see _timeline.
_SCENARIO_TIMES = {
    OrderStatus.PLACED: (0, 3),
    OrderStatus.SHIPPED: (2, 15),
    OrderStatus.OUT_FOR_DELIVERY: (3, 15),
    OrderStatus.RTO: (12, 15),
    OrderStatus.CANCELLED: (2, 15),
}
# Range of `days` for filler orders: see _timeline.
_FILLER_DAYS = {
    OrderStatus.PLACED: (0, 0),
    OrderStatus.SHIPPED: (2, 4),
    OrderStatus.OUT_FOR_DELIVERY: (3, 5),
    OrderStatus.DELIVERED: (1, 90),
    OrderStatus.RETURNED: (10, 90),
    OrderStatus.RTO: (12, 100),
    OrderStatus.CANCELLED: (1, 100),
}


def _scenario_plan(s: Scenario) -> _Plan:
    if s.delivered_days_ago is not None:
        days, hour = s.delivered_days_ago, 15
    else:
        days, hour = _SCENARIO_TIMES[s.status]
    return _Plan(
        number=int(s.order_id.removeprefix("ORD-")),
        customer_id=s.customer_index,
        status=s.status,
        payment=s.payment,
        products=tuple((_PRODUCT_ID[name], size) for name, size in s.items),
        days=days,
        hour=hour,
        coupon_code=s.coupon_code,
        history=s.history,
        exchanged_to=s.exchanged_to,
        reason=REFUND_REASONS[0],
        request_delay=timedelta(hours=20),
    )


def _filler_plans(rng: random.Random) -> list[_Plan]:
    count = ORDER_COUNT - len(SCENARIOS)
    used = Counter(s.status for s in SCENARIOS)
    statuses = [st for st, n in STATUS_COUNTS.items() for _ in range(n - used[st])]
    if len(statuses) != count:
        raise ValueError("STATUS_COUNTS doesn't add up to ORDER_COUNT")
    rng.shuffle(statuses)
    methods = list(PaymentMethod)
    payments = [methods[k % len(methods)] for k in range(count)]
    rng.shuffle(payments)
    customers = [k % len(FIRST_NAMES) + 1 for k in range(count)]  # every customer has some
    rng.shuffle(customers)

    plans: list[_Plan] = []
    for k, (status, payment, customer) in enumerate(
        zip(statuses, payments, customers, strict=True)
    ):
        returned = status is OrderStatus.RETURNED
        pool = _RETURNABLE if returned else tuple(range(1, len(CATALOG) + 1))
        products: list[tuple[int, str]] = []
        for _ in range(rng.choices((1, 2, 3, 4), weights=(45, 30, 17, 8))[0]):
            product_id = rng.choice(pool)
            products.append((product_id, rng.choice(CATALOG[product_id - 1].sizes)))
        total = sum(CATALOG[pid - 1].price_paise for pid, _ in products)
        coupon = None
        if rng.random() < 0.25:
            coupon = rng.choice([c for c, low in COUPON_MINIMUM_PAISE.items() if total >= low])
        low, high = _FILLER_DAYS[status]
        plans.append(
            _Plan(
                number=1001 + len(SCENARIOS) + k,
                customer_id=customer,
                status=status,
                payment=payment,
                products=tuple(products),
                days=rng.randint(low, high),
                hour=rng.randint(1, 40) if status is OrderStatus.PLACED else rng.randint(9, 21),
                coupon_code=coupon,
                # A returned order was refunded: approved and paid out.
                history="paid" if returned else "none",
                exchanged_to=None,
                reason=rng.choice(REFUND_REASONS),
                request_delay=timedelta(days=rng.randint(1, 5), hours=rng.randint(0, 8)),
            )
        )
    return plans


def build_seed(seed: int = SEED, now: datetime = STORE_NOW) -> Seed:
    if now.utcoffset() is None:
        raise ValueError("naive datetime: pass a timezone-aware now")
    rng = random.Random(seed)
    customers = _customers(rng, now)
    products, variants = _with_injection_product(*_catalog(rng))
    product_rows = {p.id: p for p in products}
    variant_rows = {v.id: v for v in variants}
    variant_id = {(v.product_id, v.size): v.id for v in variants}

    orders: list[OrderRow] = []
    items: list[OrderItemRow] = []
    requests: list[RefundRequestRow] = []
    request_items: list[RefundRequestItemRow] = []
    payouts: list[PayoutRow] = []
    exchanges: list[ExchangeRow] = []
    # ORD-3001 comes after the filler, which draws from the random generator; it draws
    # nothing itself (M5 decision 9A).
    plans = [_scenario_plan(s) for s in SCENARIOS] + _filler_plans(rng)
    for plan in [*plans, _scenario_plan(INJECTION)]:
        order_id = f"ORD-{plan.number}"
        placed, shipped, delivered, rto, cancelled = _timeline(
            plan.status, now, plan.days, plan.hour
        )
        order_items = [
            OrderItemRow(
                f"ITM-{plan.number}-{n}",
                order_id,
                variant_id[(product_id, size)],  # KeyError: a size the product doesn't have
                product_rows[product_id].price_paise,
            )
            for n, (product_id, size) in enumerate(plan.products, 1)
        ]
        total = sum(i.unit_price_paise for i in order_items)
        coupon = coupon_amount(plan.coupon_code, total) if plan.coupon_code else 0
        order = OrderRow(
            order_id, plan.customer_id, plan.status.value, plan.payment.value, placed, shipped,
            delivered, rto, cancelled, plan.coupon_code, coupon, shipping_fee(total, coupon),
        )  # fmt: skip
        orders.append(order)
        items.extend(order_items)
        if plan.history == "none":
            continue

        if delivered is None:
            raise ValueError(f"{order_id}: refund or exchange history needs a delivered order")
        at = delivered + plan.request_delay  # explicit times, never the database's now()
        if plan.history == "exchanged":
            if plan.exchanged_to is None:
                raise ValueError(f"{order_id}: an exchange needs exchanged_to")
            product_id = plan.products[0][0]
            exchanges.append(
                ExchangeRow(
                    len(exchanges) + 1,
                    order_id,
                    order_items[0].id,
                    plan.customer_id,
                    product_id,
                    variant_id[(product_id, plan.exchanged_to)],
                    at,
                )  # fmt: skip
            )
            continue

        # The amount and method come from the policy, at the time the request was made.
        facts = _facts(order, order_items, product_rows, variant_rows, set(), set())
        ids = [i.id for i in order_items]
        decision = decide_refund(facts, ids, at)
        if not decision.eligible or decision.refund_method is None:
            raise ValueError(f"{order_id}: the policy refuses this seeded refund: {decision}")
        status = "approved" if plan.history == "paid" else plan.history
        decided = None if plan.history == "pending" else at + timedelta(hours=4)
        request = RefundRequestRow(
            len(requests) + 1, order_id, plan.customer_id, status, decision.amount_paise,
            decision.refund_method.value, plan.reason, at, decided,
        )  # fmt: skip
        requests.append(request)
        request_items.extend(RefundRequestItemRow(request.id, order_id, i, status) for i in ids)
        if plan.history == "paid" and decided is not None:
            payouts.append(
                PayoutRow(
                    len(payouts) + 1,
                    request.id,
                    "approved",
                    request.amount_paise,
                    request.refund_method,
                    decided,
                )  # fmt: skip
            )

    return Seed(
        customers=customers,
        products=products,
        variants=variants,
        orders=tuple(orders),
        order_items=tuple(items),
        refund_requests=tuple(requests),
        refund_request_items=tuple(request_items),
        payouts=tuple(payouts),
        exchanges=tuple(exchanges),
    )
