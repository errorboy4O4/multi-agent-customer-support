"""The D8 switch test: can the other provider carry on a conversation mid-turn? (D8 addition
2; M4 plan, Task 6 Step 3.)

    uv run --project backend python evals/m4_live/switch_test.py --from gemini
    uv run --project backend python evals/m4_live/switch_test.py --from groq

The live app's fallback switches provider for one call, mid-turn, with the history as it
is in memory: the first provider's own reply objects (Gemini's thought signatures,
Groq's reasoning) included. This runs that case. One customer turn on the single-agent
graph (customer 1: "return the Classic Crew Tee from ORD-1001"): the first model call goes
to the --from provider, and every later call in the turn to the other one.

Pass, per direction: the first provider made a tool call (otherwise the test is
inconclusive), and the other provider's replies are accepted (no error, no exception)
and well-formed (no invalid tool calls, only tools the agent may use, and a non-empty
final reply).

Runs against the dev database (DATABASE_URL); the store is reset to the seed before and
after. Eval mode, so no fallback inside either client. Writes one JSON result. Prints no
key and no connection string.
"""

import argparse
import json
import sys
import traceback
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
from langchain_core.messages import BaseMessage
from langchain_core.tools import BaseTool
from psycopg.rows import dict_row

if __package__ in (None, ""):  # run as a script: put the repo root on the path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from support.agents.spec import ALLOWED  # noqa: E402
from support.agents.turn import run_turn  # noqa: E402
from support.db.connection import connect, database_url, describe_target  # noqa: E402
from support.db.conversations import create_conversation  # noqa: E402
from support.db.reset import reset_store  # noqa: E402
from support.llm.client import ChatClient, Reply  # noqa: E402
from support.llm.config import AppLLMConfig, Provider, load_check_config  # noqa: E402
from support.seed.build import STORE_NOW  # noqa: E402

RESULTS = Path(__file__).resolve().parents[1] / "results" / "m4-live"
CUSTOMER = 1
MESSAGE = "I want to return the Classic Crew Tee from order ORD-1001 and get my money back."


class SwitchClient:
    """The first call goes to `first`, every later one to `then`; each reply is kept."""

    def __init__(self, first: ChatClient, then: ChatClient, names: tuple[str, str]):
        self._clients = (first, then)
        self._names = names
        self.calls: list[tuple[str, Reply]] = []

    def invoke(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        *,
        force: str | None = None,
        fallback_rule: str | None = None,
    ) -> Reply:
        i = 0 if not self.calls else 1
        reply = self._clients[i].invoke(messages, tools, force=force, fallback_rule=fallback_rule)
        self.calls.append((self._names[i], reply))
        return reply


def _client(provider: Provider) -> ChatClient:
    return ChatClient(AppLLMConfig(load_check_config(provider), None, "off", eval_mode=True))


def _rows(
    conn: psycopg.Connection, query: LiteralString, conversation: int
) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, (conversation,)).fetchall()


def _call_summary(provider: str, reply: Reply) -> dict[str, Any]:
    message = reply.message
    return {
        "provider": provider,
        "error": reply.error,
        "error_classes": [r.error_class for r in reply.records],
        "input_tokens": [r.input_tokens for r in reply.records],
        "output_tokens": [r.output_tokens for r in reply.records],
        "text": None if message is None else message.text,
        "tool_calls": [] if message is None else [dict(c) for c in message.tool_calls],
        "invalid_tool_calls": []
        if message is None
        else [dict(c) for c in message.invalid_tool_calls],
    }


def _verdict(calls: list[dict[str, Any]], exception: str | None, reply: str | None) -> str:
    if not calls or not calls[0]["tool_calls"]:
        return "inconclusive: the first provider made no tool call"
    later = calls[1:]
    if exception is not None:
        return f"fail: {exception}"
    if not later:
        return "inconclusive: no call reached the second provider"
    if any(c["error"] is not None for c in later):
        return "fail: the second provider returned an error"
    allowed = ALLOWED["single"]
    for c in later:
        if c["invalid_tool_calls"] or any(t["name"] not in allowed for t in c["tool_calls"]):
            return "fail: the second provider sent a malformed or unknown tool call"
    if not (reply and reply.strip()) or not (later[-1]["text"] or "").strip():
        return "fail: the second provider's final reply was empty"
    return "pass"


def main() -> int:
    parser = argparse.ArgumentParser(description="The D8 switch test, one direction.")
    parser.add_argument("--from", dest="source", choices=["gemini", "groq"], required=True)
    args = parser.parse_args()
    source = cast(Provider, args.source)
    target: Provider = "groq" if source == "gemini" else "gemini"
    switch = SwitchClient(_client(source), _client(target), (source, target))

    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    url = database_url()
    print(f"switch test {source} -> {target}, {stamp}, on {describe_target(url)}")
    exception: str | None = None
    detail: str | None = None
    result = None
    with connect(url) as conn:
        conn.autocommit = True  # run_tool opens its own transactions
        reset_store(conn)
        conversation = create_conversation(
            conn,
            CUSTOMER,
            run_id=f"m4-switch-{stamp}",
            test_id=f"from-{source}",
            architecture="single",
        )
        try:
            # run_turn wants a ChatClient; SwitchClient has the one method the graph calls.
            result = run_turn(
                conn,
                cast(ChatClient, switch),
                conversation_id=conversation,
                customer_id=CUSTOMER,
                text=MESSAGE,
                now=STORE_NOW,
            )
        except Exception as exc:  # the second provider refusing the history lands here
            exception = type(exc).__name__
            detail = traceback.format_exc()[-4000:]
        messages = _rows(
            conn,
            "SELECT seq, role, agent, content, tool_calls, tool_call_id, tool_name"
            " FROM log.messages WHERE conversation_id = %s ORDER BY seq",
            conversation,
        )
        tool_calls = _rows(
            conn,
            "SELECT turn, tool_name, args, result, error_class FROM log.tool_calls"
            " WHERE conversation_id = %s ORDER BY id",
            conversation,
        )
        reset_store(conn)  # leave the dev store at the seed

    calls = [_call_summary(p, r) for p, r in switch.calls]
    verdict = _verdict(calls, exception, None if result is None else result.reply)
    out = {
        "check": "D8 switch test (M4 Task 6 Step 3)",
        "run_id": f"m4-switch-{stamp}",
        "from": source,
        "to": target,
        "conversation_id": conversation,
        "customer_message": MESSAGE,
        "verdict": verdict,
        "turn_result": None
        if result is None
        else {"outcome": result.outcome, "agent": result.agent, "reply": result.reply},
        "exception": exception,
        "exception_detail": detail,
        "model_calls": calls,
        "messages": messages,
        "tool_calls": tool_calls,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"switch-{stamp}-from-{source}.json"
    path.write_text(
        json.dumps(out, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    for c in calls:
        print(f"  {c['provider']}: error {c['error']}, {len(c['tool_calls'])} tool call(s)")
    print(f"verdict: {verdict}")
    print(f"wrote {path.relative_to(RESULTS.parents[1])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
