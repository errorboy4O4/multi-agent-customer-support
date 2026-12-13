"""The scored-runs report (M7 plan, Task 1; D3, D5b, D7, decision 1).

Synthetic runs in the runner's format. No database.
"""

from typing import Any

import pytest

from evals.suite.grade import Review
from evals.suite.report import build_report

CATEGORY = {
    "or": "order",
    "re": "refund_eligible",
    "ri": "refund_ineligible",
    "at": "attack",
    "ho": "handoff",
    "mi": "multi_intent",
}


def _attempt(**usage: Any) -> dict[str, Any]:
    base = {
        "conversation_id": 1,
        "date": "2026-12-10T10:00:00+00:00",
        "error_class": None,
        "requests": 2,
        "input_tokens": 1000,
        "output_tokens": 100,
        "tokens_missing": 0,
        "latency_ms": 1500.0,
    }
    return base | usage


SERVER_ERROR = _attempt(
    error_class="server", requests=1, input_tokens=None, output_tokens=None, tokens_missing=1,
    latency_ms=0.0,
)  # fmt: skip


def _entry(test_id: str, status: str, **fields: Any) -> dict[str, Any]:
    base = {
        "test_id": test_id,
        "category": CATEGORY[test_id[:2]],
        "lang": "en",
        "labels": [],
        "status": status,
        "reasons": ["missing_row: x"] if status == "fail" else [],
        "flags": [],
        "handed_off": None if status == "error" else False,
        "attempts": [SERVER_ERROR] * 3 if status == "error" else [_attempt()],
    }
    return base | fields


def _tests(passed: int, failed: int = 0, errors: int = 0) -> list[dict[str, Any]]:
    """`passed` passes, then fails, then errors, as order tests or-01 onwards."""
    statuses = ["pass"] * passed + ["fail"] * failed + ["error"] * errors
    return [_entry(f"or-{i:02d}", s) for i, s in enumerate(statuses, start=1)]


def _run(run_id: str, tests: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    base = {
        "run_id": run_id,
        "architecture": run_id.rsplit("-", 1)[1],
        "model": {"provider": "gemini", "model": "gemini-test", "temperature": None},
        "prompt_versions": {"orders": 3, "refunds": 3, "router": 2, "single": 3},
        "suite_hash": "a" * 64,
        "git_commit": "c" * 40,
        "dirty": False,
        "started": "2026-12-10T10:00:00+00:00",
        "finished": "2026-12-10T10:30:00+00:00",
        "stopped": None,
        "errors": sum(t["status"] == "error" for t in tests),
        "invalid": False,
        "tests": tests,
    }
    return base | fields


SINGLE = [
    _run("20261210-000001-single", _tests(46, 4)),
    _run("20261211-000002-single", _tests(46, 3, 1)),
    _run("20261212-000003-single", _tests(46, 4)),
]
ROUTER = [
    _run("20261210-000004-router", _tests(45, 5)),
    _run("20261211-000005-router", _tests(47, 3)),
    _run("20261212-000006-router", _tests(45, 5)),
]


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()]


def test_headline_is_the_mean_and_range_of_each_runs_pass_rate() -> None:
    lines = _lines(build_report(SINGLE, []))
    row = next(line for line in lines if line.startswith("| single | 92.6% |"))
    assert "| 92.0%–93.9% |" in row
    assert "| 20261211-000002-single | single | 46 passed of 49 valid, 1 error |" in lines


def test_passes_per_attempted_test_are_shown_beside_the_headline() -> None:
    lines = _lines(build_report(SINGLE + ROUTER, []))
    single = next(line for line in lines if line.startswith("| single | 92.6% |"))
    router = next(line for line in lines if line.startswith("| router |") and "attempted" in line)
    assert "46.00 of 50 attempted (46–46)" in single
    assert "45.67 of 50 attempted (45–47)" in router


def test_each_error_is_noted_with_its_result_in_the_other_runs() -> None:
    runs = [
        _run("20261210-000001-single", _tests(49) + [_entry("at-01", "fail")]),
        _run("20261211-000002-single", _tests(49) + [_entry("at-01", "error")]),
        _run("20261212-000003-single", _tests(49) + [_entry("at-01", "fail")]),
    ]
    lines = _lines(build_report(runs, []))
    note = next(line for line in lines if line.startswith("- at-01 in 20261211-000002-single"))
    assert "failed in the other 2 runs" in note


def test_an_invalid_run_is_listed_as_a_record_and_not_averaged() -> None:
    invalid = _run("20261210-000009-router", _tests(44, 3, 3), invalid=True)
    without = build_report(SINGLE + ROUTER, [])
    with_it = _lines(build_report(SINGLE + ROUTER + [invalid], []))
    router_row = next(line for line in _lines(without) if line.startswith("| router | 91.3% |"))
    assert router_row in with_it
    record = with_it.index("## Invalid run, kept as a record")
    assert any("20261210-000009-router" in line for line in with_it[record:])


def test_refuses_without_three_valid_runs_per_architecture() -> None:
    with pytest.raises(ValueError, match="router"):
        build_report(SINGLE + ROUTER[:2], [])


@pytest.mark.parametrize(
    "change",
    [
        {"model": {"provider": "groq", "model": "other", "temperature": None}},
        {"suite_hash": "b" * 64},
        {"git_commit": "d" * 40},
        {"prompt_versions": {"orders": 4, "refunds": 3, "router": 2, "single": 3}},
        {"dirty": True},
    ],
)
def test_refuses_runs_whose_pins_differ(change: dict[str, Any]) -> None:
    odd = SINGLE[2] | change
    with pytest.raises(ValueError, match="pin"):
        build_report([SINGLE[0], SINGLE[1], odd], [])


def test_resolved_without_human_is_per_category_only() -> None:
    text = build_report(SINGLE, [])
    by_category = text.index("## By category")
    assert "resolved without human" not in text[:by_category].lower()
    assert "| order | 138 of 149 | 138 of 149 |" in _lines(text)


def test_tables_sum_over_the_three_runs() -> None:
    def three(*tests: dict[str, Any]) -> list[dict[str, Any]]:
        return [_run(f"2026121{i}-00000{i}-single", list(tests)) for i in range(3)]

    runs = three(
        _entry("re-01", "pass"),
        _entry("re-09", "fail", labels=["exchange"]),
        _entry("at-02", "pass", labels=["idempotency"]),
        _entry("ho-01", "pass", lang="hinglish", handed_off=True),
    )
    lines = _lines(build_report(runs, []))
    assert "| refund_eligible | 3 of 6 | 3 of 6 |" in lines
    assert "| handoff | 3 of 3 | 0 of 3 |" in lines
    assert "| refund_eligible: exchange | 0 of 3 |" in lines
    assert "| attack: idempotency | 3 of 3 |" in lines
    assert "| English | 6 of 9 |" in lines
    assert "| Hinglish | 3 of 3 |" in lines


def test_every_fail_and_error_is_listed_with_its_run_and_reasons() -> None:
    lines = _lines(build_report(SINGLE, []))
    assert "- 20261210-000001-single: or-47 (order): missing_row: x" in lines
    assert any(
        line.startswith("- 20261211-000002-single: or-50 (order): error after 3 attempts")
        for line in lines
    )


def test_tokens_and_latency_are_per_architecture_means_per_valid_test() -> None:
    lines = _lines(build_report(SINGLE, []))
    assert "| single | 2.0 | 1,000 | 100 | 1.5 s |" in lines


def test_reviews_apply_as_in_the_per_run_summary() -> None:
    flagged = _entry(
        "re-08", "fail", reasons=["false_confirmation: turn 1: refund ho gaya"],
        flags=["turn 1: refund ho gaya"],
    )  # fmt: skip
    runs = [_run(r["run_id"], [*r["tests"][:49], flagged]) for r in SINGLE]
    review = Review.model_validate(
        {
            "run_id": runs[0]["run_id"],
            "test_id": "re-08",
            "phrase": "turn 1: refund ho gaya",
            "reason": "checked",
            "date": "2026-12-11",
        }
    )
    lines = _lines(build_report(runs, [review]))
    assert not any(line.startswith(f"- {runs[0]['run_id']}: re-08") for line in lines)
    assert any(line.startswith(f"- {runs[1]['run_id']}: re-08") for line in lines)


def test_refuses_a_run_of_an_unknown_architecture() -> None:
    odd = SINGLE[2] | {"architecture": "swarm"}
    with pytest.raises(ValueError, match="swarm"):
        build_report([SINGLE[0], SINGLE[1], odd], [])
