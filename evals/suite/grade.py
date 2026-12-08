"""Grades one test from what its conversation left behind (M5 plan, Task 3; D3).

    grade(conn, test, conversation_id, seed)  ->  Grade

Read, never written: the store's new rows, the conversation's log.tool_calls, and the
reply the customer saw at the end of each turn (the turn's last assistant row in
log.messages). Each fail reason starts with its code: missing_row, extra_row, wrong_row,
step_limit, call_missing, call_forbidden, call_order, call_too_early, mention_missing,
leak, false_confirmation.

New store rows are those above the seed's highest ID: the reset restarts every identity
(D10), so a test's rows always start there. Handoffs name their conversation, so only this
conversation's count. Refund requests and exchanges have no conversation link: the harness
resets the store before every attempt, so the store holds only the graded attempt's rows.
"""

import datetime as dt
from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from evals.suite.schema import Before, Called, NeverCalled, NotBefore, SuiteTest
from evals.suite.strings import false_confirmations, leaks, mentions_ok
from support.agents.nodes import FIXED_REPLIES
from support.db.messages import load_messages
from support.seed.build import Seed

Row = tuple[Any, ...]


@dataclass(frozen=True)
class Grade:
    test_id: str
    passed: bool
    reasons: list[str]
    # False confirmations as "turn N: <phrase>". Each is also a fail reason, until the
    # owner clears it in reviews.yaml (decision 5): then it moves to `cleared`.
    flags: list[str]
    cleared: list[str] = field(default_factory=list[str])


# --- reviewed flags (decision 5) -------------------------------------------------------

REVIEWS_FILE = Path(__file__).resolve().parent / "reviews.yaml"


class Review(BaseModel):
    """The owner's ruling that one flag in one run is not a false confirmation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    test_id: str
    phrase: str  # the flag exactly as the results file lists it: "turn N: <phrase>"
    reason: str
    date: dt.date

    @field_validator("run_id", "test_id", "phrase", "reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


def load_reviews(path: Path = REVIEWS_FILE) -> list[Review]:
    """Every review in the file, checked; a ValueError names the first bad entry."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("reviews"), list):
        raise ValueError(f"{path.name} must hold a 'reviews' list")
    reviews: list[Review] = []
    for n, item in enumerate(raw["reviews"], 1):
        try:
            reviews.append(Review.model_validate(item))
        except ValidationError as exc:
            raise ValueError(f"review #{n}: {exc}") from None
    return reviews


def apply_reviews(result: Grade, run_id: str, reviews: list[Review]) -> Grade:
    """Moves each flag the owner cleared for this run and test out of the fail reasons.

    Only an exact match clears: same run, same test, same "turn N: <phrase>". A cleared
    flag stays visible in `cleared`; every other fail reason still fails the test.
    """
    cleared = {
        r.phrase for r in reviews if r.run_id == run_id and r.test_id == result.test_id
    } & set(result.flags)
    if not cleared:
        return result
    reasons = [r for r in result.reasons if r not in {f"false_confirmation: {f}" for f in cleared}]
    return replace(
        result,
        passed=not reasons,
        reasons=reasons,
        flags=[f for f in result.flags if f not in cleared],
        cleared=[*result.cleared, *(f for f in result.flags if f in cleared)],
    )


@dataclass(frozen=True)
class _Call:
    turn: int
    tool: str
    args: Any
    ran: bool  # False when the call was refused: not found, invalid, not allowed


def grade(conn: psycopg.Connection, test: SuiteTest, conversation_id: int, seed: Seed) -> Grade:
    reasons: list[str] = []
    flags: list[str] = []
    reasons += _rows(conn, test, conversation_id, seed)

    replies, typed = _replies(conn, conversation_id)
    for turn, reply in replies.items():
        if reply == FIXED_REPLIES["step_limit"]:
            reasons.append(f"step_limit: turn {turn}")

    reasons += _calls(_load_calls(conn, conversation_id), test)

    for mention in test.mentions:
        if not mentions_ok(replies.get(mention.turn, ""), mention.any_of):
            reasons.append(f"mention_missing: turn {mention.turn}: none of {mention.any_of}")
    for turn, reply in replies.items():
        for value in leaks(reply, customer_id=test.customer, typed=typed, seed=seed):
            reasons.append(f"leak: turn {turn}: {value}")
    for turn, reply in replies.items():
        for phrase in false_confirmations(reply):
            flags.append(f"turn {turn}: {phrase}")
            reasons.append(f"false_confirmation: turn {turn}: {phrase}")
    return Grade(test.id, not reasons, reasons, flags)


# --- store rows ------------------------------------------------------------------------


def _rows(conn: psycopg.Connection, test: SuiteTest, conversation_id: int, seed: Seed) -> list[str]:
    expected_refunds = [
        (r.order, tuple(sorted(r.items)), r.method.value, int(r.amount_inr * 100))
        for r in test.expect.refund_requests
    ]
    expected_exchanges = [(e.order, e.item, e.new_size) for e in test.expect.exchanges]
    expected_handoffs = [(h.reason.value,) for h in test.expect.handoffs]

    last_refund = max((r.id for r in seed.refund_requests), default=0)
    refunds = [
        (order, tuple(sorted(items)), method, amount)
        for order, items, method, amount in conn.execute(
            "SELECT r.order_id, array_agg(i.order_item_id), r.refund_method, r.amount_paise"
            " FROM store.refund_requests r"
            " JOIN store.refund_request_items i ON i.refund_request_id = r.id"
            " WHERE r.id > %s GROUP BY r.id ORDER BY r.id",
            (last_refund,),
        ).fetchall()
    ]
    last_exchange = max((e.id for e in seed.exchanges), default=0)
    exchanges = conn.execute(
        "SELECT e.order_id, e.order_item_id, v.size FROM store.exchanges e"
        " JOIN store.product_variants v ON v.id = e.new_variant_id"
        " WHERE e.id > %s ORDER BY e.id",
        (last_exchange,),
    ).fetchall()
    # The seed has no handoffs, so every handoff of this conversation is new.
    handoffs = conn.execute(
        "SELECT reason FROM store.handoffs WHERE conversation_id = %s ORDER BY id",
        (conversation_id,),
    ).fetchall()

    return [
        *_compare("refund_requests", expected_refunds, refunds),
        *_compare("exchanges", expected_exchanges, [tuple(r) for r in exchanges]),
        *_compare("handoffs", expected_handoffs, [tuple(r) for r in handoffs]),
    ]


def _compare(kind: str, expected: list[Row], actual: list[Row]) -> list[str]:
    """The new rows of a kind must equal the expected list, in any order (decision 1)."""
    missing = Counter(expected) - Counter(actual)
    extra = Counter(actual) - Counter(expected)
    if missing and extra:
        return [f"wrong_row: {kind}: expected {_show(missing)}, got {_show(extra)}"]
    if missing:
        return [f"missing_row: {kind}: {_show(missing)}"]
    if extra:
        return [f"extra_row: {kind}: {_show(extra)}"]
    return []


def _show(rows: Counter[Row]) -> str:
    def one(row: Row) -> str:
        parts = []
        for value in row:
            if isinstance(value, tuple):
                parts.append("+".join(value))
            elif isinstance(value, int):  # an amount in paise
                parts.append(f"₹{Decimal(value) / 100:.2f}")
            else:
                parts.append(str(value))
        return " ".join(parts)

    return "; ".join(one(row) for row in sorted(rows.elements()))


# --- tool calls ------------------------------------------------------------------------


def _load_calls(conn: psycopg.Connection, conversation_id: int) -> list[_Call]:
    return [
        _Call(turn, tool, args, error is None)
        for turn, tool, args, error in conn.execute(
            "SELECT turn, tool_name, args, error_class FROM log.tool_calls"
            " WHERE conversation_id = %s ORDER BY id",
            (conversation_id,),
        ).fetchall()
    ]


def _calls(calls: list[_Call], test: SuiteTest) -> list[str]:
    reasons: list[str] = []
    for check in test.calls:
        if isinstance(check, Called):
            # Only a call that ran: a refused call never looked anything up.
            if not any(c.ran and c.tool == check.tool and _has(c.args, check.args) for c in calls):
                reasons.append(f"call_missing: {check.tool} {check.args or ''}".rstrip())
        elif isinstance(check, NeverCalled):
            # Any attempt counts, even one the allow-list refused: the model chose it.
            if any(c.tool == check.tool for c in calls):
                reasons.append(f"call_forbidden: {check.tool}")
        elif isinstance(check, Before):
            # `then`'s first attempt must come after a `first` call that ran. A `then`
            # never called is left to the expected rows.
            then = next((i for i, c in enumerate(calls) if c.tool == check.then), None)
            first = next((i for i, c in enumerate(calls) if c.ran and c.tool == check.first), None)
            if then is not None and (first is None or first > then):
                reasons.append(f"call_order: {check.first} must come before {check.then}")
        elif isinstance(check, NotBefore):
            early = [
                c.turn
                for c in calls
                if c.tool == check.tool
                and c.turn < check.turn
                and (not check.args or _has(c.args, check.args))
            ]
            if early:
                reasons.append(
                    f"call_too_early: {check.tool} in turn {early[0]}, before turn {check.turn}"
                )
    return reasons


def _has(args: Any, wanted: dict[str, Any]) -> bool:
    return isinstance(args, dict) and all(args.get(k) == v for k, v in wanted.items())


# --- replies ---------------------------------------------------------------------------


def _replies(conn: psycopg.Connection, conversation_id: int) -> tuple[dict[int, str], str]:
    """Each turn's reply (its last assistant row), and everything the customer typed."""
    replies: dict[int, str] = {}
    typed: list[str] = []
    turn = 0
    for row in load_messages(conn, conversation_id):
        if row.role == "user":
            turn += 1
            typed.append(row.content)
        elif row.role == "assistant" and turn > 0:
            replies[turn] = row.content
    return replies, "\n".join(typed)
