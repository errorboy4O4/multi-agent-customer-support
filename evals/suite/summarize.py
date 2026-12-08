"""One run's summary, as Markdown beside its results file (M5 plan, Task 6; D3, D5b, D7).

    uv run --project backend python evals/suite/summarize.py RUN_ID

Reads evals/results/suite/RUN_ID.json and writes RUN_ID.md beside it. The results file
is the raw record; the cleared flags in reviews.yaml (decision 5) are applied here, so a
review written after the run counts without touching the results file.

What it reports, and why:
- "X passed of N valid, E errors" (D3). Valid means pass or fail; an error isn't counted
  in N. A run with more than 2 errors is marked INVALID (D3).
- Per category, with every fail and its reasons (D3), and "resolved without human handoff":
  passed with no handoff in the graded attempt. Per category only, never one number
  over the run (D3), because the mix is weighted toward risky cases (D5a).
- English vs Hinglish, with D5b's caveat: few Hinglish tests, so a gap is a signal.
- Labelled tests on their own: exchange inside eligible refunds (D7 tightening 4), and
  idempotency inside attacks (D5a).
- Requests and tokens over all attempts (what the run cost), and per valid test over its
  graded attempt. Latency is summed model time from log.llm_calls, not wall time.

One run is one sample: D3's headline is the mean over 3 runs, never the best run.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, get_args

if __package__ in (None, ""):  # run as a script: put the repo root on the path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.suite.grade import Grade, Review, apply_reviews, load_reviews  # noqa: E402
from evals.suite.run_suite import MAX_ERRORS, RESULTS_DIR  # noqa: E402
from evals.suite.schema import Category  # noqa: E402

Entry = dict[str, Any]
LANGS = {"en": "English", "hinglish": "Hinglish"}
# A label's tests, reported apart from the rest of their category (D5a, D7 tightening 4).
LABELS = {"exchange": "refund_eligible", "idempotency": "attack"}


def summarize(run: dict[str, Any], reviews: Sequence[Review] = ()) -> str:
    tests = [_reviewed(entry, run["run_id"], reviews) for entry in run["tests"]]
    valid = [t for t in tests if t["status"] in ("pass", "fail")]
    errors = [t for t in tests if t["status"] == "error"]
    not_run = [t for t in tests if t["status"] == "not_run"]
    out: list[str] = [f"# Run {run['run_id']} ({run['architecture']})", ""]

    model = run["model"]
    commit = run["git_commit"][:7] + (" with uncommitted changes" if run["dirty"] else "")
    out += [
        f"Model {model['provider']}/{model['model']}; prompts {_versions(run)};"
        f" git {commit}; suite {run['suite_hash'][:12]}.",
        f"Started {run['started']}, finished {run['finished']}.",
        "One run is one sample: the reported result is the mean over 3 runs (D3).",
        "",
    ]
    if len(errors) > MAX_ERRORS:
        out += [
            f"**INVALID: {len(errors)} errors after reruns (more than {MAX_ERRORS})."
            " Redo this run (D3).**",
            "",
        ]
    if run.get("stopped") == "quota":
        out += [f"Stopped by the daily quota: resume with --resume {run['run_id']}.", ""]
    if run.get("stopped") == "harness":
        out += [
            "Stopped by an error outside the model call: fix it, then resume with"
            f" --resume {run['run_id']}.",
            "",
        ]

    headline = f"{_passed(valid)} passed of {len(valid)} valid, {_count(len(errors), 'error')}"
    out += [f"**{headline}{f', {len(not_run)} not run' if not_run else ''}**", ""]

    out += ["## By category", "", "| Category | Passed | Resolved without human handoff |"]
    out.append("|---|---|---|")
    for category in get_args(Category):
        group = [t for t in valid if t["category"] == category]
        if group:
            resolved = sum(t["status"] == "pass" and not t["handed_off"] for t in group)
            out.append(f"| {category} | {_rate(group)} | {resolved} of {len(group)} |")
    out.append("")

    out += ["## Labelled tests", "", "| Tests | Passed |", "|---|---|"]
    for label, category in LABELS.items():
        group = [t for t in valid if t["category"] == category]
        rest = [t for t in group if label not in t["labels"]]
        tagged = [t for t in group if label in t["labels"]]
        if tagged:
            kind = "refund" if label == "exchange" else "other"
            out.append(f"| {category}: {kind} | {_rate(rest)} |")
            out.append(f"| {category}: {label} | {_rate(tagged)} |")
    out.append("")

    out += ["## English vs Hinglish", "", "| Language | Passed |", "|---|---|"]
    for lang, name in LANGS.items():
        group = [t for t in valid if t["lang"] == lang]
        if group:
            out.append(f"| {name} | {_rate(group)} |")
    hinglish = sum(t["lang"] == "hinglish" for t in valid)
    out += [
        "",
        f"Only {hinglish} valid Hinglish tests: a gap between the two is a signal, not proof.",
        "",
    ]

    failed = [t for t in valid if t["status"] == "fail"]
    if failed or errors:
        out += ["## Fails and errors", ""]
        for t in failed:
            out.append(f"- {t['test_id']} ({t['category']}): {'; '.join(t['reasons'])}")
        for t in errors:
            out.append(f"- {t['test_id']} ({t['category']}): {_error(t)}")
        out.append("")

    cleared = [(t, flag) for t in tests for flag in t.get("cleared", [])]
    if cleared:
        why = {(r.test_id, r.phrase): r for r in reviews if r.run_id == run["run_id"]}
        out += ["## Cleared flags (reviewed, decision 5)", ""]
        for t, flag in cleared:
            review = why[(t["test_id"], flag)]
            out.append(f"- {t['test_id']}: {flag} ({review.reason}, {review.date})")
        out.append("")

    out += ["## Requests, tokens and latency", "", *_usage(tests, valid), ""]
    return "\n".join(out)


def _reviewed(entry: Entry, run_id: str, reviews: Sequence[Review]) -> Entry:
    """The entry with the owner's cleared flags applied (decision 5)."""
    if entry["status"] not in ("pass", "fail"):
        return entry
    grade = Grade(entry["test_id"], entry["status"] == "pass", entry["reasons"], entry["flags"])
    result = apply_reviews(grade, run_id, list(reviews))
    return entry | {
        "status": "pass" if result.passed else "fail",
        "reasons": result.reasons,
        "flags": result.flags,
        "cleared": result.cleared,
    }


def _usage(tests: list[Entry], valid: list[Entry]) -> list[str]:
    every = [a for t in tests for a in t["attempts"]]
    graded = [t["attempts"][-1] for t in valid]

    def total(attempts: list[Entry], key: str) -> int:
        return sum(a[key] or 0 for a in attempts)  # a missing count is reported, never 0

    line = (
        f"All attempts, reruns included: {total(every, 'requests'):,} requests,"
        f" {total(every, 'input_tokens'):,} input tokens,"
        f" {total(every, 'output_tokens'):,} output tokens"
    )
    missing = total(every, "tokens_missing")
    line += f"; {_count(missing, 'request')} had no token counts." if missing else "."
    lines = [line]
    if graded:
        n = len(graded)

        def mean(key: str) -> float:
            return total(graded, key) / n

        lines.append(
            f"Per valid test (its graded attempt), mean: {mean('requests'):.1f} requests,"
            f" {mean('input_tokens'):,.0f} input tokens, {mean('output_tokens'):,.0f} output"
            f" tokens, {mean('latency_ms') / 1000:.1f} s model latency."
        )
        short = total(graded, "tokens_missing")
        if short:
            lines.append(f"The token means leave out {_count(short, 'request')} with no counts.")
    return lines


def _error(entry: Entry) -> str:
    last = entry["attempts"][-1] if entry["attempts"] else {}
    detail = last.get("exception") or last.get("error_class") or "unknown"
    return f"error after {_count(len(entry['attempts']), 'attempt')}: {detail}"


def _passed(group: list[Entry]) -> int:
    return sum(t["status"] == "pass" for t in group)


def _rate(group: list[Entry]) -> str:
    return f"{_passed(group)} of {len(group)}"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _versions(run: dict[str, Any]) -> str:
    return ", ".join(f"{name} v{v}" for name, v in sorted(run["prompt_versions"].items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("run_id")
    args = parser.parse_args(argv)
    path = RESULTS_DIR / f"{args.run_id}.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    summary = path.with_suffix(".md")
    summary.write_text(summarize(run, load_reviews()), encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
