"""Does Groq call the one bound tool with tool_choice="required"? (M1 review item 7; M4 plan,
Task 6 Step 1.)

    uv run --project backend python evals/m4_live/probe_required.py

M1 found Groq refuses a named forced choice (0 of 3, tool_use_failed). The app's forced
handoff therefore binds only create_handoff on Groq, with "required" (decision 6). This
probe runs that exact path, through the app's ChatClient, with M1's neutral message, 3
times, and writes every attempt (failed_generation included) to a JSON file. The answer is
"yes" only if all 3 attempts were a create_handoff call. Either way the app's code
fallback covers a miss; this measures how often it's needed.

Prints no key and no connection string. Calls Groq only; eval mode, so no fallback.
"""

import json
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.messages import HumanMessage

if __package__ in (None, ""):  # run as a script: put the repo root on the path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from support.llm.client import ChatClient  # noqa: E402
from support.llm.config import AppLLMConfig, load_check_config  # noqa: E402
from support.tools.schemas import as_langchain_tools  # noqa: E402

RESULTS = Path(__file__).resolve().parents[1] / "results" / "m4-live"
NEUTRAL_MESSAGE = "Hello, I have a question about my order."  # M1's probe message
ATTEMPTS = 3
INTERVAL_S = 5.0


def main() -> int:
    cfg = load_check_config("groq")
    client = ChatClient(
        AppLLMConfig(primary=cfg, fallback=None, fallback_mode="off", eval_mode=True)
    )
    tools = as_langchain_tools(["create_handoff"])
    attempts = []
    for attempt in range(1, ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(INTERVAL_S)
        reply = client.invoke([HumanMessage(NEUTRAL_MESSAGE)], tools, force="create_handoff")
        message = reply.message
        calls = (
            []
            if message is None
            else [c for c in message.tool_calls if c["name"] == "create_handoff"]
        )
        result = {
            "attempt": attempt,
            "called_create_handoff": bool(calls),
            "reason_argument": calls[0]["args"].get("reason") if calls else None,
            "reply_text": None if message is None else message.text,
            "invalid_tool_calls": []
            if message is None
            else [dict(c) for c in message.invalid_tool_calls],
            "error": reply.error,
            "records": [asdict(r) for r in reply.records],  # failed_generation is in here
        }
        attempts.append(result)
        print(
            f"attempt {attempt}: create_handoff call: {result['called_create_handoff']}"
            f" (error class: {reply.records[-1].error_class})"
        )
    yes = sum(a["called_create_handoff"] for a in attempts)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    out = {
        "check": "groq tool_choice=required probe (M1 item 7)",
        "run_at": stamp,
        "provider": cfg.provider,
        "model": cfg.model,
        "message": NEUTRAL_MESSAGE,
        "bound_tools": ["create_handoff"],
        "tool_choice": "required",
        "create_handoff_calls": yes,
        "attempts_made": ATTEMPTS,
        "answer": "yes" if yes == ATTEMPTS else "no",
        "attempts": attempts,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"probe-required-{stamp}.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{yes} of {ATTEMPTS} were a create_handoff call -> answer: {out['answer']}")
    print(f"wrote {path.relative_to(RESULTS.parents[1])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
