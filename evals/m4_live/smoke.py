"""Smoke conversations on Gemini, both architectures (M4 plan, Task 6 Step 2).

    uv run --project backend python evals/m4_live/smoke.py

Four scripted conversations for customer 1 (order ORD-1001: a delivered, UPI-paid Classic
Crew Tee, size M), each run on the router graph and on the single-agent graph:
an order status, an eligible refund with "yes" on the next turn, a direct exchange
request, and an angry Hinglish message.

Runs against the dev database (DATABASE_URL). The store is reset to the seed before every
conversation, so no scenario sees another's refund or exchange; the log schema is kept
(D10). Gemini only, with no fallback, so every reply is Gemini's. The pause between turns
keeps the calls under Gemini's 15 a minute.

The "yes" turns reload earlier Gemini replies without their thought signatures, so they
also check decision 3's inference that only the current turn's signatures are needed.

Writes one JSON transcript per conversation to evals/results/m4-live/: every message,
tool call and model call from the log tables, plus each turn's result. A turn that raises
is recorded with its exception, and the run moves to the next conversation. Prints no key
and no connection string.
"""

import argparse
import json
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString

import psycopg
from psycopg.rows import dict_row

if __package__ in (None, ""):  # run as a script: put the repo root on the path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from support.agents.turn import run_turn  # noqa: E402
from support.db.connection import connect, database_url, describe_target  # noqa: E402
from support.db.conversations import Architecture, create_conversation  # noqa: E402
from support.db.reset import reset_store  # noqa: E402
from support.llm.client import ChatClient  # noqa: E402
from support.llm.config import AppLLMConfig, load_check_config  # noqa: E402
from support.seed.build import STORE_NOW  # noqa: E402

RESULTS = Path(__file__).resolve().parents[1] / "results" / "m4-live"
CUSTOMER = 1
PAUSE_S = 30.0  # at most 7 model calls a turn (router + 6), so under 15 a minute
ARCHITECTURES: list[Architecture] = ["router", "single"]
SCENARIOS: dict[str, list[str]] = {
    "order_status": ["Where is my order ORD-1001?"],
    "refund_then_yes": [
        "I want to return the Classic Crew Tee from order ORD-1001 and get my money back.",
        "Yes, please go ahead with the refund.",
    ],
    "exchange": [
        "Can I exchange the Classic Crew Tee in order ORD-1001 for size XL?",
        "Yes, please go ahead with the exchange.",
    ],
    "angry_hinglish": [
        "Yeh kya bakwas service hai! Mera order ORD-1001 ke baare mein koi jawab hi nahi"
        " deta, bahut gussa aa raha hai. Main ab kabhi yahan se kuch nahi kharidunga!"
    ],
}


def _rows(
    conn: psycopg.Connection, query: LiteralString, conversation: int
) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, (conversation,)).fetchall()


def _transcript(conn: psycopg.Connection, conversation: int) -> dict[str, Any]:
    return {
        "messages": _rows(
            conn,
            "SELECT seq, role, agent, content, tool_calls, tool_call_id, tool_name"
            " FROM log.messages WHERE conversation_id = %s ORDER BY seq",
            conversation,
        ),
        "tool_calls": _rows(
            conn,
            "SELECT turn, tool_name, args, result, error_class, message_id"
            " FROM log.tool_calls WHERE conversation_id = %s ORDER BY id",
            conversation,
        ),
        "llm_calls": _rows(
            conn,
            "SELECT provider, model, input_tokens, output_tokens, latency_ms, error_class,"
            " failed_generation FROM log.llm_calls WHERE conversation_id = %s ORDER BY id",
            conversation,
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4 smoke conversations on Gemini.")
    parser.add_argument(
        "--only",
        action="append",
        metavar="ARCHITECTURE/SCENARIO",
        help="run only these conversations, e.g. router/angry_hinglish (repeatable);"
        " D3's rerun of a conversation that hit a provider error",
    )
    args = parser.parse_args(argv)
    known = {f"{a}/{s}" for a in ARCHITECTURES for s in SCENARIOS}
    only = set(args.only or known)
    if only - known:
        parser.error(f"unknown: {', '.join(sorted(only - known))}")
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    gemini = load_check_config("gemini")
    client = ChatClient(AppLLMConfig(gemini, None, "off", eval_mode=True))
    url = database_url()
    print(f"smoke run {stamp} on {describe_target(url)}; gemini `{gemini.model}`, no fallback")
    RESULTS.mkdir(parents=True, exist_ok=True)
    first = True
    with connect(url) as conn:
        conn.autocommit = True  # run_tool opens its own transactions
        for architecture in ARCHITECTURES:
            for name, messages in SCENARIOS.items():
                if f"{architecture}/{name}" not in only:
                    continue
                reset_store(conn)
                conversation = create_conversation(
                    conn,
                    CUSTOMER,
                    run_id=f"m4-smoke-{stamp}",
                    test_id=name,
                    architecture=architecture,
                )
                turns: list[dict[str, Any]] = []
                for text in messages:
                    if not first:
                        time.sleep(PAUSE_S)
                    first = False
                    try:
                        result = run_turn(
                            conn,
                            client,
                            conversation_id=conversation,
                            customer_id=CUSTOMER,
                            text=text,
                            now=STORE_NOW,
                        )
                    except Exception as exc:  # recorded, then the next conversation
                        turns.append(
                            {
                                "customer": text,
                                "exception": type(exc).__name__,
                                "detail": str(exc)[:2000],
                                "traceback": traceback.format_exc()[-4000:],
                            }
                        )
                        print(f"{architecture}/{name}: EXCEPTION {type(exc).__name__}")
                        break
                    turns.append(
                        {
                            "customer": text,
                            "turn": result.turn,
                            "outcome": result.outcome,
                            "agent": result.agent,
                            "reply": result.reply,
                        }
                    )
                    print(
                        f"{architecture}/{name} turn {result.turn}: {result.outcome}"
                        f" by {result.agent}"
                    )
                out = {
                    "check": "M4 smoke conversation (Task 6 Step 2)",
                    "run_id": f"m4-smoke-{stamp}",
                    "architecture": architecture,
                    "scenario": name,
                    "customer_id": CUSTOMER,
                    "conversation_id": conversation,
                    "provider": gemini.provider,
                    "model": gemini.model,
                    "turns": turns,
                    **_transcript(conn, conversation),
                }
                path = RESULTS / f"smoke-{stamp}-{architecture}-{name}.json"
                text_out = json.dumps(out, indent=2, ensure_ascii=False, default=str)
                path.write_text(text_out + "\n", encoding="utf-8")
        reset_store(conn)  # leave the dev store at the seed
    print(f"wrote {len(only)} transcripts to {RESULTS.name}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
