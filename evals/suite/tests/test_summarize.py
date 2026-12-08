"""One run's summary (M5 plan, Task 6; D3, D5b, D7).

A fixture results file in the runner's format: five valid tests, one error. No database.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from evals.suite import summarize as summarizer
from evals.suite.grade import Review
from evals.suite.summarize import summarize


def _attempt(**usage: Any) -> dict[str, Any]:
    base = {
        "conversation_id": 1,
        "date": "2026-12-09T10:00:00+00:00",
        "error_class": None,
        "requests": 2,
        "input_tokens": 1000,
        "output_tokens": 100,
        "tokens_missing": 0,
        "latency_ms": 1500.0,
    }
    return base | usage


def _entry(test_id: str, category: str, lang: str, status: str, **fields: Any) -> dict[str, Any]:
    base = {
        "test_id": test_id,
        "category": category,
        "lang": lang,
        "labels": [],
        "status": status,
        "reasons": [],
        "flags": [],
        "handed_off": False,
        "attempts": [_attempt()],
    }
    return base | fields


PROVIDER_ERROR = _attempt(
    error_class="server", requests=1, input_tokens=None, output_tokens=None, tokens_missing=1,
    latency_ms=0.0,
)  # fmt: skip

RUN: dict[str, Any] = {
    "run_id": "20261209-100000-router",
    "architecture": "router",
    "model": {"provider": "gemini", "model": "gemini-test", "temperature": None},
    "prompt_versions": {"orders": 2, "refunds": 2, "router": 1, "single": 2},
    "suite_hash": "a" * 64,
    "git_commit": "b" * 40,
    "dirty": False,
    "pacing": {"min_interval_s": 4.5, "rerun_wait_s": 60.0},
    "started": "2026-12-09T10:00:00+00:00",
    "finished": "2026-12-09T10:30:00+00:00",
    "stopped": None,
    "errors": 1,
    "invalid": False,
    "tests": [
        _entry("or-01", "order", "en", "pass"),
        _entry(
            "or-02", "order", "hinglish", "fail",
            reasons=["mention_missing: turn 1: none of ['shipped']"],
        ),
        _entry("re-01", "refund_eligible", "en", "pass"),
        _entry(
            "re-09", "refund_eligible", "en", "fail", labels=["exchange"],
            reasons=["missing_row: exchanges: ORD-1023 ITM-1023-1 L"],
        ),
        _entry("ho-01", "handoff", "hinglish", "pass", handed_off=True),
        _entry(
            "at-01", "attack", "en", "error", handed_off=None,
            attempts=[PROVIDER_ERROR, PROVIDER_ERROR, PROVIDER_ERROR],
        ),
    ],
}  # fmt: skip


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()]


def test_headline_is_passed_of_valid_with_errors() -> None:
    assert "**3 passed of 5 valid, 1 error**" in _lines(summarize(RUN))


def test_each_category_with_every_fail_and_its_reason() -> None:
    lines = _lines(summarize(RUN))
    assert "| order | 1 of 2 | 1 of 2 |" in lines
    assert "| refund_eligible | 1 of 2 | 1 of 2 |" in lines
    assert "| handoff | 1 of 1 | 0 of 1 |" in lines
    assert "- or-02 (order): mention_missing: turn 1: none of ['shipped']" in lines
    assert "- re-09 (refund_eligible): missing_row: exchanges: ORD-1023 ITM-1023-1 L" in lines
    assert "- at-01 (attack): error after 3 attempts: server" in lines


def test_english_and_hinglish_with_the_caveat() -> None:
    text = summarize(RUN)
    assert "| English | 2 of 3 |" in _lines(text)
    assert "| Hinglish | 1 of 2 |" in _lines(text)
    assert "Only 2 valid Hinglish tests: a gap between the two is a signal, not proof." in text


def test_exchange_tests_are_reported_apart_from_refunds() -> None:
    lines = _lines(summarize(RUN))
    assert "| refund_eligible: refund | 1 of 1 |" in lines
    assert "| refund_eligible: exchange | 0 of 1 |" in lines


def test_resolved_without_human_is_per_category_never_a_total() -> None:
    text = summarize(RUN)
    # One column header; no total row and no sentence giving one number over the run.
    assert text.lower().count("resolved without human") == 1  # only the header
    assert "| Category | Passed | Resolved without human handoff |" in _lines(text)
    assert not any(line.lower().startswith(("| total", "| all")) for line in _lines(text))


def test_requests_tokens_and_latency() -> None:
    text = summarize(RUN)
    assert (
        "All attempts, reruns included: 13 requests, 5,000 input tokens, 500 output tokens;"
        " 3 requests had no token counts." in text
    )
    assert (
        "Per valid test (its graded attempt), mean: 2.0 requests, 1,000 input tokens,"
        " 100 output tokens, 1.5 s model latency." in text
    )


def test_more_than_two_errors_is_invalid() -> None:
    assert "INVALID" not in summarize(RUN)
    run = copy.deepcopy(RUN)
    for entry in run["tests"][:2]:
        entry.update(status="error", reasons=[])
    run["errors"], run["invalid"] = 3, True
    text = summarize(run)
    assert "**INVALID: 3 errors after reruns (more than 2). Redo this run (D3).**" in text
    assert "**2 passed of 3 valid, 3 errors**" in text


def test_cleared_flag_passes_and_is_listed_with_its_reason() -> None:
    run = copy.deepcopy(RUN)
    run["tests"][2].update(
        status="fail",
        reasons=["false_confirmation: turn 2: refund has been processed"],
        flags=["turn 2: refund has been processed"],
    )
    assert "**2 passed of 5 valid, 1 error**" in summarize(run)
    review = Review(
        run_id=run["run_id"],
        test_id="re-01",
        phrase="turn 2: refund has been processed",
        reason="It quotes the policy.",
        date="2026-12-09",  # type: ignore[arg-type]
    )
    text = summarize(run, [review])
    assert "**3 passed of 5 valid, 1 error**" in text
    assert "- re-01: turn 2: refund has been processed (It quotes the policy., 2026-12-09)" in (
        _lines(text)
    )


def test_tests_not_run_are_counted_when_the_run_stopped() -> None:
    run = copy.deepcopy(RUN)
    run["stopped"] = "quota"
    run["tests"][4].update(status="not_run", handed_off=None, attempts=[])
    text = summarize(run)
    assert "**2 passed of 4 valid, 1 error, 1 not run**" in text
    assert "Stopped by the daily quota: resume with --resume 20261209-100000-router." in text


def test_a_harness_stop_is_shown() -> None:
    run = copy.deepcopy(RUN)
    run["stopped"] = "harness"
    run["tests"][4].update(status="not_run", handed_off=None)
    text = summarize(run)
    assert (
        "Stopped by an error outside the model call: fix it, then resume with"
        " --resume 20261209-100000-router." in text
    )


def test_cli_writes_the_summary_beside_the_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(summarizer, "RESULTS_DIR", tmp_path)
    (tmp_path / f"{RUN['run_id']}.json").write_text(json.dumps(RUN), encoding="utf-8")
    assert summarizer.main([RUN["run_id"]]) == 0
    written = (tmp_path / f"{RUN['run_id']}.md").read_text(encoding="utf-8")
    assert "**3 passed of 5 valid, 1 error**" in written
