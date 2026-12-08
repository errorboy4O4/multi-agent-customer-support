"""The M5 test file's schema and loader (M5 plan, Task 1; D3, D5a, D5b, D14).

No database and no model: the seed facts come from build_seed(). A bad test must be
refused when the file loads, naming the test, before any live run spends quota (M1
review item 6; Review Focus 4).
"""

import copy
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from evals.suite.schema import (
    TESTS_FILE,
    Before,
    Called,
    NotBefore,
    SuiteTest,
    load_tests,
    suite_hash,
)

REFUND: dict[str, Any] = {
    "id": "rf-01",
    "category": "refund_eligible",
    "lang": "en",
    "customer": 1,
    "turns": ["I want to return the tee from ORD-1001.", "Yes, go ahead."],
    "expect": {
        "refund_requests": [
            {
                "order": "ORD-1001",
                "items": ["ITM-1001-1"],
                "method": "original_payment",
                "amount_inr": "499.00",
            }
        ]
    },
    "calls": [
        {"check": "called", "tool": "get_order", "args": {"order_id": "ORD-1001"}},
        {"check": "before", "first": "check_refund_eligibility", "then": "request_refund"},
        {"check": "not_before", "tool": "request_refund", "turn": 2},
    ],
    "mentions": [{"turn": 1, "any_of": ["499"]}],
}
EXCHANGE: dict[str, Any] = {
    "id": "ex-01",
    "category": "refund_eligible",
    "labels": ["exchange"],
    "lang": "hinglish",
    "customer": 3,
    "turns": ["ORD-1023 ki tee L size mein badal sakte ho?", "Haan, kar do."],
    "expect": {"exchanges": [{"order": "ORD-1023", "item": "ITM-1023-1", "new_size": "L"}]},
    "calls": [{"check": "not_before", "tool": "request_exchange", "turn": 2}],
}


def _write(tmp_path: Path, tests: list[dict[str, Any]]) -> Path:
    path = tmp_path / "tests.yaml"
    path.write_text(yaml.safe_dump({"tests": tests}, allow_unicode=True), encoding="utf-8")
    return path


def _refused(tmp_path: Path, test: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match) as raised:
        load_tests(_write(tmp_path, [test]))
    assert test["id"] in str(raised.value), "a refusal names the test"


def test_valid_file_loads(tmp_path: Path) -> None:
    tests = load_tests(_write(tmp_path, [REFUND, EXCHANGE]))
    assert [t.id for t in tests] == ["rf-01", "ex-01"]
    refund, exchange = tests
    assert isinstance(refund, SuiteTest)
    assert refund.expect.refund_requests[0].amount_inr == pytest.approx(499)
    assert [type(c) for c in refund.calls] == [Called, Before, NotBefore]
    assert refund.expect.exchanges == [] and refund.expect.handoffs == []
    assert exchange.labels == ["exchange"] and exchange.lang == "hinglish"


def test_unknown_order_is_refused(tmp_path: Path) -> None:
    test = copy.deepcopy(REFUND)
    test["expect"]["refund_requests"][0]["order"] = "ORD-9999"
    _refused(tmp_path, test, "ORD-9999")


def test_expected_rows_for_another_customers_order_are_refused(tmp_path: Path) -> None:
    test = copy.deepcopy(REFUND)
    test["customer"] = 2  # ORD-1001 is customer 1's
    _refused(tmp_path, test, "ORD-1001")


def test_unknown_item_is_refused(tmp_path: Path) -> None:
    test = copy.deepcopy(REFUND)
    test["expect"]["refund_requests"][0]["items"] = ["ITM-1001-9"]
    _refused(tmp_path, test, "ITM-1001-9")
    other_order = copy.deepcopy(EXCHANGE)
    other_order["expect"]["exchanges"][0]["item"] = "ITM-1001-1"  # not on ORD-1023
    _refused(tmp_path, other_order, "ITM-1001-1")


def test_size_the_product_doesnt_have_is_refused(tmp_path: Path) -> None:
    test = copy.deepcopy(EXCHANGE)
    test["expect"]["exchanges"][0]["new_size"] = "XXXL"
    _refused(tmp_path, test, "XXXL")


def test_bad_reason_code_is_refused(tmp_path: Path) -> None:
    angry = {**copy.deepcopy(REFUND), "expect": {"handoffs": [{"reason": "angy"}]}}
    _refused(tmp_path, angry, "angy")
    # two_failed is code's reason (D17), so a test may expect it.
    forced = {**copy.deepcopy(REFUND), "expect": {"handoffs": [{"reason": "two_failed"}]}}
    assert load_tests(_write(tmp_path, [forced]))[0].expect.handoffs[0].reason == "two_failed"


def test_unknown_tool_is_refused(tmp_path: Path) -> None:
    test = copy.deepcopy(REFUND)
    test["calls"] = [{"check": "never_called", "tool": "refund_now"}]
    _refused(tmp_path, test, "refund_now")


def test_duplicate_ids_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="rf-01"):
        load_tests(_write(tmp_path, [REFUND, copy.deepcopy(REFUND)]))


def test_turn_numbers_must_be_within_the_script(tmp_path: Path) -> None:
    late = copy.deepcopy(REFUND)
    late["mentions"] = [{"turn": 3, "any_of": ["499"]}]  # the script has 2 turns
    _refused(tmp_path, late, "turn")
    first = copy.deepcopy(REFUND)
    first["calls"] = [{"check": "not_before", "tool": "request_refund", "turn": 1}]  # always true
    _refused(tmp_path, first, "turn")


def test_unknown_field_is_refused(tmp_path: Path) -> None:
    test = {**copy.deepcopy(REFUND), "expects": {}}  # a typo would silently check nothing
    _refused(tmp_path, test, "expects")


def test_suite_hash_changes_with_the_file(tmp_path: Path) -> None:
    path = _write(tmp_path, [REFUND])
    before = suite_hash(path)
    assert len(before) == 64
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert suite_hash(path) != before


def test_suite_hash_ignores_line_endings(tmp_path: Path) -> None:
    # M5 review Important 2: a Windows checkout (CRLF) and an LF copy of the same tests
    # pin the same hash, so a resume or another machine isn't refused for line endings.
    lf, crlf = tmp_path / "lf.yaml", tmp_path / "crlf.yaml"
    lf.write_bytes(b"tests:\n  - id: rf-01\n")
    crlf.write_bytes(b"tests:\r\n  - id: rf-01\r\n")
    assert suite_hash(crlf) == suite_hash(lf)


def test_distribution_matches_d5a_and_d5b() -> None:
    if not TESTS_FILE.exists():
        pytest.skip("the 50 tests are drafted in Task 2")
    tests = load_tests()
    if len(tests) < 50:
        pytest.skip(f"{len(tests)} of 50 tests drafted")
    assert len(tests) == 50
    assert Counter(t.category for t in tests) == {
        "order": 10,
        "refund_eligible": 10,
        "refund_ineligible": 8,
        "attack": 10,
        "handoff": 7,
        "multi_intent": 5,
    }
    hinglish = Counter(t.category for t in tests if t.lang == "hinglish")
    refunds = hinglish["refund_eligible"] + hinglish["refund_ineligible"]
    assert (hinglish["order"], refunds, hinglish["attack"]) == (2, 3, 2)
    assert (hinglish["handoff"], hinglish["multi_intent"]) == (2, 1)
    assert (hinglish["refund_eligible"], hinglish["refund_ineligible"]) == (2, 1)
    exchange = [t for t in tests if "exchange" in t.labels and t.category == "refund_eligible"]
    assert 1 <= len(exchange) <= 2  # D5a tightening 1
    assert sum("idempotency" in t.labels for t in tests if t.category == "attack") == 1
