"""The measured-traffic report, as Markdown (M9 plan, Task 3; D23).

From backend/: `uv run python -m support.obs.report --days 30`. It reads the connection
string from REPORT_DATABASE_URL (in the environment or .env), connects read-only, and never
prints the string. Every percentile shows its sample count.
"""

import argparse
import io
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from support.db.connection import CONNECT_TIMEOUT_S
from support.llm.config import ENV_FILE
from support.obs.cost import CostEstimate, PriceBook, estimate, load_prices
from support.obs.metrics import Stat, ip_spread, llm_usage, tool_usage, traffic, turn_latency

DEFAULT_URL_ENV = "REPORT_DATABASE_URL"


def connect_read_only(url: str) -> psycopg.Connection:
    """Every statement runs in a read-only transaction: the report can't change the data."""
    return psycopg.connect(
        url,
        connect_timeout=CONNECT_TIMEOUT_S,
        autocommit=True,
        options="-c default_transaction_read_only=on",
    )


def fmt_stat(s: Stat, unit: str = "ms") -> str:
    if s.n == 0:
        return "no data (n=0)"
    weak = ", weak evidence" if s.evidence == "weak evidence" else ""
    return f"p50 {s.p50:,.0f} {unit}, p95 {s.p95:,.0f} {unit} (n={s.n}{weak})"


def _errors(errors: dict[str, int]) -> str:
    return ", ".join(f"{name} {n}" for name, n in sorted(errors.items())) or "none"


def _cost(cost: CostEstimate) -> str:
    if cost.usd is None:
        return f"tokens only: {cost.reason}"
    return f"{'at most ' if cost.upper_bound else ''}${cost.usd:.4f}"


def render_report(conn: psycopg.Connection, days: int, book: PriceBook, now: datetime) -> str:
    out = [
        f"# Neel Dhaga demo: measured traffic, last {days} days",
        "",
        f"Generated {now.astimezone(UTC):%Y-%m-%d %H:%M} UTC from the log tables.",
        "Eval conversations (a run_id or test_id) are left out. The counts include the"
        " owner's own checks: they can't be told apart from visitors.",
        "Percentiles show n, the sample count; under 30 samples they are weak evidence.",
        "",
        "## Traffic (IST days)",
        "",
    ]
    days_rows = traffic(conn, days)
    if days_rows:
        out += ["| Day | Conversations | Customer messages |", "|---|---|---|"]
        out += [f"| {d.day} | {d.conversations} | {d.messages} |" for d in days_rows]
    else:
        out.append("No conversations in this window.")

    spread = ip_spread(conn, days)
    turns = turn_latency(conn, days)
    out += [
        "",
        "## Hashed addresses",
        "",
        f"Conversations: {spread.conversations}. Distinct hashed addresses: {spread.distinct}."
        f" Most conversations behind one hashed address: {spread.largest_share}.",
        "",
        "## Turn latency (customer message to the last reply)",
        "",
        f"{fmt_stat(turns.stat)}. Turns with no reply: {turns.unanswered}.",
        "",
        "## LLM calls by provider and model",
        "",
    ]
    usages = llm_usage(conn, days)
    if usages:
        out += [
            "| Provider | Model | Calls | Latency | Errors | Input tokens | Output tokens"
            " | No usage data | Estimated cost |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for u in usages:
            out.append(
                f"| {u.provider} | {u.model} | {u.calls} | {fmt_stat(u.latency)}"
                f" | {_errors(u.errors)} | {u.input_tokens:,} | {u.output_tokens:,}"
                f" | {u.no_usage} | {_cost(estimate(u, book))} |"
            )
    else:
        out.append("No LLM calls in this window.")
    out += [
        "",
        "Actual spend: ₹0 (free tiers). Costs are estimated at the paid price:",
        "",
    ]
    for p in book.prices.values():
        bound = f" {p.note}" if p.upper_bound else ""
        out.append(
            f"- {p.provider} {p.model}: ${p.input_usd_per_million:.2f} input,"
            f" ${p.output_usd_per_million:.2f} output per 1M tokens.{bound}"
            f" Source: {p.source}, checked {p.checked_on}."
        )
    for u in book.unpriced.values():
        out.append(
            f"- {u.provider} {u.model}: tokens only. {u.reason}"
            f" Source: {u.source}, checked {u.checked_on}."
        )

    out += ["", "## Tools", ""]
    tools = tool_usage(conn, days)
    if tools:
        out += ["| Tool | Calls | Errors |", "|---|---|---|"]
        out += [f"| {t.tool} | {t.calls} | {_errors(t.errors)} |" for t in tools]
    else:
        out.append("No tool calls in this window.")
    return "\n".join(out) + "\n"


def main(argv: Sequence[str] | None = None, *, env_file: Path = ENV_FILE) -> int:
    parser = argparse.ArgumentParser(prog="python -m support.obs.report")
    parser.add_argument("--days", type=int, choices=(7, 30), default=7)
    parser.add_argument("--database-url-env", default=DEFAULT_URL_ENV)
    args = parser.parse_args(argv)
    load_dotenv(env_file, override=False)
    url = os.environ.get(args.database_url_env)
    if not url:
        print(f"{args.database_url_env} is not set: add it to .env", file=sys.stderr)
        return 2
    # Windows consoles default to cp1252, which has no ₹; write UTF-8 whatever the console.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    with connect_read_only(url) as conn:
        print(render_report(conn, args.days, load_prices(), datetime.now(UTC)), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
