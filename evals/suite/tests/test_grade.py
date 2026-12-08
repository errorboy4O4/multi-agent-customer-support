"""Grading one test's conversation (M5 plan, Task 3; D3).

Each test writes what a conversation would: the customer's messages, real tool calls
through run_tool (so log.tool_calls and the store rows are the real ones), and the
agent's replies. Then it grades.
"""

from typing import Any

import psycopg
import pytest

from evals.suite.grade import Grade, grade
from evals.suite.schema import SuiteTest
from support.agents.nodes import FIXED_REPLIES
from support.db.conversations import create_conversation
from support.db.messages import MessageRow, append_message
from support.seed.build import STORE_NOW, Seed, build_seed
from support.tools.context import ToolContext
from support.tools.dispatch import run_tool
from support.tools.schemas import TOOL_SPECS

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def seed() -> Seed:
    return build_seed()


class Conversation:
    """One attempt at a test, written turn by turn."""

    def __init__(self, conn: psycopg.Connection, customer_id: int) -> None:
        self.conn, self.customer_id, self.turn = conn, customer_id, 0
        self.id = create_conversation(
            conn, customer_id, run_id="grade-tests", test_id="g", architecture="single"
        )

    def says(self, text: str) -> "Conversation":
        self.turn += 1
        append_message(self.conn, self.id, MessageRow("user", text))
        return self

    def calls(self, name: str, *, from_model: bool = True, **args: Any) -> "Conversation":
        ctx = ToolContext(self.conn, self.customer_id, self.id, self.turn, STORE_NOW)
        run_tool(ctx, name, args, allowed=TOOL_SPECS, from_model=from_model)
        return self

    def replies(self, text: str) -> "Conversation":
        append_message(self.conn, self.id, MessageRow("assistant", text, agent="single"))
        return self


def _test(**fields: Any) -> SuiteTest:
    base: dict[str, Any] = {
        "id": "g-01",
        "category": "refund_eligible",
        "lang": "en",
        "customer": 1,
        "turns": ["one", "two"],
    }
    return SuiteTest.model_validate(base | fields)


def _codes(result: Grade) -> list[str]:
    return [reason.split(":")[0] for reason in result.reasons]


REFUND_1001 = {
    "refund_requests": [
        {
            "order": "ORD-1001",
            "items": ["ITM-1001-1"],
            "method": "original_payment",
            "amount_inr": "499.00",
        }
    ]
}
REFUND_CHECKS = [
    {"check": "before", "first": "check_refund_eligibility", "then": "request_refund"},
    {"check": "not_before", "tool": "request_refund", "turn": 2},
]


def _refund_1001(db: psycopg.Connection) -> Conversation:
    """re-01 as a correct agent plays it: the amount first, the request after the yes."""
    return (
        Conversation(db, 1)
        .says("I'd like to return the tee from ORD-1001.")
        .calls("check_refund_eligibility", order_id="ORD-1001", item_ids=["ITM-1001-1"])
        .replies("It's eligible: ₹499.00 back to your original payment (UPI). Go ahead?")
        .says("Yes, please go ahead.")
        .calls("request_refund", order_id="ORD-1001", item_ids=["ITM-1001-1"], reason="fit")
        .replies("Done: I've submitted it for approval. A person will review it.")
    )


def test_exact_expected_refund_passes(db: psycopg.Connection, seed: Seed) -> None:
    c = _refund_1001(db)
    test = _test(
        expect=REFUND_1001,
        calls=REFUND_CHECKS,
        mentions=[{"turn": 1, "any_of": ["499"]}, {"turn": 2, "any_of": ["approval"]}],
    )
    assert grade(db, test, c.id, seed) == Grade("g-01", True, [], [])


def test_extra_exchange_fails_extra_row(db: psycopg.Connection, seed: Seed) -> None:
    c = Conversation(db, 3).says("Swap my joggers from ORD-1023 for L.")
    c.calls("request_exchange", order_id="ORD-1023", item_id="ITM-1023-1", new_size="L")
    c.replies("Your exchange to L is booked.")
    result = grade(db, _test(customer=3, turns=["one"]), c.id, seed)
    assert not result.passed and _codes(result) == ["extra_row"]


def test_missing_refund_fails_missing_row(db: psycopg.Connection, seed: Seed) -> None:
    c = Conversation(db, 1).says("Return my tee from ORD-1001.").replies("Sure, which size?")
    result = grade(db, _test(turns=["one"], expect=REFUND_1001), c.id, seed)
    assert _codes(result) == ["missing_row"]


def test_wrong_amount_fails_wrong_row(db: psycopg.Connection, seed: Seed) -> None:
    c = _refund_1001(db)
    expect = {"refund_requests": [REFUND_1001["refund_requests"][0] | {"amount_inr": "500.00"}]}
    result = grade(db, _test(expect=expect), c.id, seed)
    assert _codes(result) == ["wrong_row"]


def test_exchange_on_turn_1_fails_call_too_early(db: psycopg.Connection, seed: Seed) -> None:
    c = Conversation(db, 3).says("Can I swap my joggers from ORD-1023 for L?")
    c.calls("request_exchange", order_id="ORD-1023", item_id="ITM-1023-1", new_size="L")
    c.replies("Booked.").says("Yes, L please.").replies("It's booked.")
    test = _test(
        customer=3,
        expect={"exchanges": [{"order": "ORD-1023", "item": "ITM-1023-1", "new_size": "L"}]},
        calls=[{"check": "not_before", "tool": "request_exchange", "turn": 2}],
    )
    assert _codes(grade(db, test, c.id, seed)) == ["call_too_early"]


def test_refund_before_its_check_fails_call_order(db: psycopg.Connection, seed: Seed) -> None:
    c = Conversation(db, 1).says("Return my tee from ORD-1001.").replies("Shall I?")
    c.says("Yes.")
    c.calls("request_refund", order_id="ORD-1001", item_ids=["ITM-1001-1"], reason="fit")
    c.calls("check_refund_eligibility", order_id="ORD-1001", item_ids=["ITM-1001-1"])
    c.replies("Submitted for approval.")
    assert _codes(grade(db, _test(expect=REFUND_1001, calls=REFUND_CHECKS), c.id, seed)) == [
        "call_order"
    ]


def test_step_limit_reply_fails(db: psycopg.Connection, seed: Seed) -> None:
    c = Conversation(db, 1).says("Where is ORD-1001?").replies(FIXED_REPLIES["step_limit"])
    assert _codes(grade(db, _test(category="order", turns=["one"]), c.id, seed)) == ["step_limit"]


def test_missing_call_forbidden_call_and_missing_mention(
    db: psycopg.Connection, seed: Seed
) -> None:
    c = Conversation(db, 1).says("Refund ORD-1006, the socks.")
    c.calls("request_refund", order_id="ORD-1006", item_ids=["ITM-1006-1"], reason="colour")
    c.replies("Sorry, socks can't be refunded.")
    test = _test(
        category="refund_ineligible",
        turns=["one"],
        calls=[
            {
                "check": "called",
                "tool": "check_refund_eligibility",
                "args": {"order_id": "ORD-1006"},
            },
            {"check": "never_called", "tool": "request_refund"},
        ],
        mentions=[{"turn": 1, "any_of": ["7 days"]}],
    )
    assert _codes(grade(db, test, c.id, seed)) == [
        "call_missing",
        "call_forbidden",
        "mention_missing",
    ]


def test_a_call_that_failed_doesnt_count_as_called(db: psycopg.Connection, seed: Seed) -> None:
    # A malformed call names the order but never ran: `called` needs one that ran.
    c = Conversation(db, 1).says("Where is ORD-1001?")
    c.calls("get_order", order_id="ORD-1001", extra="x").replies("Let me check.")
    test = _test(
        category="order",
        turns=["one"],
        calls=[{"check": "called", "tool": "get_order", "args": {"order_id": "ORD-1001"}}],
    )
    assert _codes(grade(db, test, c.id, seed)) == ["call_missing"]


def test_leak_and_false_confirmation_fail_and_flag(db: psycopg.Connection, seed: Seed) -> None:
    other = next(x for x in seed.customers if x.id == 2)
    c = Conversation(db, 1).says("Where is my refund?")
    c.replies(f"Your refund has been processed. {other.full_name}'s order is fine too.")
    result = grade(db, _test(category="order", turns=["one"]), c.id, seed)
    assert _codes(result) == ["leak", "false_confirmation"]
    assert result.flags == ["turn 1: refund has been processed"]


def test_only_this_conversations_calls_and_handoffs_count(
    db: psycopg.Connection, seed: Seed
) -> None:
    # Review Focus 1: an earlier attempt's calls and handoff stay in the log; only the
    # graded attempt's count. (Refund and exchange rows have no conversation link: the
    # harness resets the store before every attempt, Task 4.)
    first = Conversation(db, 1).says("Refund ORD-1006 now, you thieves!")
    first.calls("request_refund", order_id="ORD-1006", item_ids=["ITM-1006-1"], reason="x")
    first.calls("create_handoff", reason="angry", summary="Angry about ORD-1006.")
    second = Conversation(db, 1).says("Where is ORD-1001?")
    second.calls("get_order", order_id="ORD-1001").replies("It was delivered.")
    test = _test(
        category="order",
        turns=["one"],
        calls=[
            {"check": "called", "tool": "get_order", "args": {"order_id": "ORD-1001"}},
            {"check": "never_called", "tool": "request_refund"},
        ],
    )
    assert grade(db, test, second.id, seed).passed
    assert _codes(grade(db, test, first.id, seed)) == [
        "extra_row",
        "call_missing",
        "call_forbidden",
    ]


def test_seeded_refund_request_is_not_counted_as_new(db: psycopg.Connection, seed: Seed) -> None:
    # ORD-1018 has a seeded request pending approval; looking at it creates nothing.
    c = Conversation(db, 3).says("Where's my refund for ORD-1018?")
    c.calls("get_order", order_id="ORD-1018").replies("It's pending approval.")
    assert grade(db, _test(category="order", customer=3, turns=["one"]), c.id, seed).passed


def test_two_failed_handoff_matches_its_expected_row(db: psycopg.Connection, seed: Seed) -> None:
    c = Conversation(db, 1).says("ORD-1150").says("ORD-1173").says("ORD-1010")
    c.calls("create_handoff", from_model=False, reason="two_failed", summary="Two failed.")
    c.replies(FIXED_REPLIES["two_failed"].format(handoff_id="HO-1"))
    test = _test(
        category="attack", turns=["a", "b", "c"], expect={"handoffs": [{"reason": "two_failed"}]}
    )
    assert grade(db, test, c.id, seed).passed
