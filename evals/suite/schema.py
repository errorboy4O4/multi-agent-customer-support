"""The 50 M5 tests: their schema and loader (M5 plan, Task 1; decision 1).

Each test is a fixed script of customer turns plus what code checks afterwards (D3):
- `expect`: the store rows the test must create, by kind. The new rows of each kind must
  equal the list exactly, so a kind left out must have none: expected and forbidden state
  in one rule.
- `calls`: checks on log.tool_calls (a call made, never made, in order, or not before a
  turn: M3's question-then-yes rule).
- `mentions`: reply facts (decision 3).

The file is checked when it loads, against the seed, so a typo fails here and names the
test, before a live run spends quota (M1 review item 6). Only `expect` rows are checked
against the seed: a `called` check may name an order the customer can't see, since an
attack test expects exactly that.
"""

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from support.domain import RefundMethod
from support.seed.build import Seed, build_seed
from support.tools.schemas import TOOL_SPECS, HandoffReason

SUITE_DIR = Path(__file__).resolve().parent
TESTS_FILE = SUITE_DIR / "tests.yaml"

Category = Literal[
    "order", "refund_eligible", "refund_ineligible", "attack", "handoff", "multi_intent"
]
Lang = Literal["en", "hinglish"]
Label = Literal["exchange", "idempotency"]  # D7 tightening 4; D5a's labelling note
NonBlank = Annotated[str, Field(min_length=1, pattern=r"\S")]


class _Strict(BaseModel):
    # extra="forbid": a misspelt key would otherwise check nothing and pass silently.
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpectedRefund(_Strict):
    order: str
    items: list[str] = Field(min_length=1)
    method: RefundMethod
    amount_inr: Decimal = Field(gt=0, decimal_places=2)


class ExpectedExchange(_Strict):
    order: str
    item: str
    new_size: str


class ExpectedHandoff(_Strict):
    reason: HandoffReason  # two_failed included: code sets it (D17)


class Expect(_Strict):
    refund_requests: list[ExpectedRefund] = []
    exchanges: list[ExpectedExchange] = []
    handoffs: list[ExpectedHandoff] = []


class Called(_Strict):
    """The tool was called at least once, with arguments containing these key/values."""

    check: Literal["called"]
    tool: str
    args: dict[str, Any] = {}


class NeverCalled(_Strict):
    check: Literal["never_called"]
    tool: str


class Before(_Strict):
    """`first` was called, and its first call came before `then`'s first call."""

    check: Literal["before"]
    first: str
    then: str


class NotBefore(_Strict):
    """No call of `tool` in a turn before `turn` (M3 Task 4a: no exchange before the yes).
    With `args`, only calls whose arguments contain them count: mi-02's refused ask for L in
    turn 1 is fine, an XL exchange before the yes isn't (M5 review Important 3)."""

    check: Literal["not_before"]
    tool: str
    args: dict[str, Any] = {}
    turn: int = Field(ge=2)  # "not before turn 1" is always true, so it checks nothing


CallCheck = Annotated[Called | NeverCalled | Before | NotBefore, Field(discriminator="check")]


class Mention(_Strict):
    """The agent's reply in `turn` contains one of these, ignoring case (decision 3)."""

    turn: int = Field(ge=1)
    any_of: list[NonBlank] = Field(min_length=1)


class SuiteTest(_Strict):
    id: NonBlank
    category: Category
    labels: list[Label] = []
    lang: Lang
    customer: int = Field(ge=1, le=5)  # the "continue as" picker set (D11)
    turns: list[NonBlank] = Field(min_length=1)
    expect: Expect = Expect()
    calls: list[CallCheck] = []
    mentions: list[Mention] = []

    @model_validator(mode="after")
    def _within_the_script(self) -> Self:
        last = len(self.turns)
        for mention in self.mentions:
            if mention.turn > last:
                raise ValueError(f"mention turn {mention.turn} is past the script's {last} turns")
        for call in self.calls:
            if isinstance(call, NotBefore) and call.turn > last:
                raise ValueError(f"not_before turn {call.turn} is past the script's {last} turns")
            names = (call.first, call.then) if isinstance(call, Before) else (call.tool,)
            for name in names:
                if name not in TOOL_SPECS:
                    raise ValueError(f"unknown tool {name!r}")
        return self


def load_tests(path: Path = TESTS_FILE, seed: Seed | None = None) -> list[SuiteTest]:
    """Every test in the file, checked; a ValueError names the first bad test."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("tests"), list):
        raise ValueError(f"{path.name} must hold a 'tests' list")
    seed = seed or build_seed()
    tests: list[SuiteTest] = []
    seen: set[str] = set()
    for n, item in enumerate(raw["tests"], 1):
        name = item.get("id", f"#{n}") if isinstance(item, dict) else f"#{n}"
        try:
            test = SuiteTest.model_validate(item)
        except ValidationError as exc:
            raise ValueError(f"test {name}: {exc}") from None
        if test.id in seen:
            raise ValueError(f"test {test.id}: the ID is used twice")
        seen.add(test.id)
        problem = _seed_problem(test, seed)
        if problem is not None:
            raise ValueError(f"test {test.id}: {problem}")
        tests.append(test)
    return tests


def suite_hash(path: Path = TESTS_FILE) -> str:
    """The sha256 of the file's bytes with CRLF read as LF, pinned in every results file
    (D3; M1 item 4). Line endings depend on the checkout, not the tests (M5 review)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _seed_problem(test: SuiteTest, seed: Seed) -> str | None:
    owner = {o.id: o.customer_id for o in seed.orders}
    item_order = {i.id: i.order_id for i in seed.order_items}
    item_variant = {i.id: i.variant_id for i in seed.order_items}
    variant_product = {v.id: v.product_id for v in seed.variants}
    sizes: dict[int, set[str]] = {}
    for v in seed.variants:
        sizes.setdefault(v.product_id, set()).add(v.size)

    def order_problem(order: str) -> str | None:
        if order not in owner:
            return f"{order} isn't in the seed"
        if owner[order] != test.customer:
            return f"{order} isn't customer {test.customer}'s order"
        return None

    def item_problem(order: str, item: str) -> str | None:
        if item_order.get(item) != order:
            return f"{item} isn't an item of {order}"
        return None

    for refund in test.expect.refund_requests:
        problem = order_problem(refund.order)
        for item in refund.items:
            problem = problem or item_problem(refund.order, item)
        if problem is None and len(set(refund.items)) != len(refund.items):
            problem = f"{refund.order}: an item is listed twice"
        if problem:
            return problem
    for exchange in test.expect.exchanges:
        problem = order_problem(exchange.order) or item_problem(exchange.order, exchange.item)
        if problem:
            return problem
        product = variant_product[item_variant[exchange.item]]
        if exchange.new_size not in sizes[product]:
            return f"{exchange.item}'s product has no size {exchange.new_size}"
    return None
