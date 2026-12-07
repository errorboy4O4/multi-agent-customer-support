"""Chat with the support agent in a terminal (M4 plan, Task 6).

    uv run python -m support.agents.cli --customer 1 --architecture router

Runs against the dev database (DATABASE_URL) in live mode, so LLM_PRIMARY and
LLM_FALLBACK_MODE apply, with the store's fixed clock (STORE_NOW). Each run starts a new
conversation. Prints each reply and its outcome; never a key or a connection string.
Type an empty line, or press Ctrl+Z/Ctrl+D, to stop.
"""

import argparse
import sys

from support.agents.turn import run_turn
from support.db.connection import connect, database_url, describe_target
from support.db.conversations import create_conversation
from support.llm.client import ChatClient
from support.llm.config import load_app_config
from support.seed.build import STORE_NOW


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chat with the support agent in a terminal.")
    parser.add_argument("--customer", type=int, required=True)
    parser.add_argument("--architecture", choices=["router", "single"], required=True)
    args = parser.parse_args(argv)

    cfg = load_app_config(eval_mode=False)
    client = ChatClient(cfg)  # run_turn writes every request to log.llm_calls
    url = database_url()
    with connect(url) as conn:
        conn.autocommit = True  # run_tool opens its own transactions
        conversation = create_conversation(conn, args.customer, architecture=args.architecture)
        fallback = cfg.fallback.provider if cfg.fallback else "none"
        print(
            f"conversation {conversation} on {describe_target(url)}; customer {args.customer},"
            f" {args.architecture}; {cfg.primary.provider} `{cfg.primary.model}`,"
            f" fallback {fallback} ({cfg.fallback_mode})"
        )
        for line in sys.stdin if not sys.stdin.isatty() else iter(_prompt, None):
            text = line.rstrip("\n")
            if not text.strip():
                break
            result = run_turn(
                conn,
                client,
                conversation_id=conversation,
                customer_id=args.customer,
                text=text,
                now=STORE_NOW,
            )
            print(f"bot> {result.reply}")
            print(f"     [turn {result.turn}: {result.outcome}, by {result.agent}]")
    return 0


def _prompt() -> str | None:
    try:
        return input("you> ")
    except EOFError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
