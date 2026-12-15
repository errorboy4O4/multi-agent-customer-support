"""The metric queries over the existing log tables (M9 plan, Task 1; D23).

Each test empties the log tables inside the `conn` fixture's transaction, which is always
rolled back, so other tests' committed rows can't leak into the counts.
"""

from collections.abc import Iterator
from datetime import timedelta

import psycopg
import pytest

from support.obs.metrics import (
    WEAK_BELOW,
    ip_spread,
    llm_usage,
    stat,
    tool_usage,
    traffic,
    turn_latency,
)

pytestmark = pytest.mark.db


@pytest.fixture
def log(conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    conn.execute("TRUNCATE log.llm_calls, log.tool_calls, log.messages, log.conversations CASCADE")
    yield conn


def conversation(
    conn: psycopg.Connection,
    *,
    ip_hash: str | None = "a" * 64,
    run_id: str | None = None,
    test_id: str | None = None,
    age: timedelta = timedelta(hours=1),
) -> int:
    row = conn.execute(
        "INSERT INTO log.conversations (customer_id, run_id, test_id, architecture, ip_hash,"
        " created_at) VALUES (1, %s, %s, 'router', %s, now() - %s) RETURNING id",
        (run_id, test_id, ip_hash, age),
    ).fetchone()
    assert row is not None
    return int(row[0])


def message(
    conn: psycopg.Connection, conversation_id: int, seq: int, role: str, at: timedelta
) -> None:
    """`at` is the time before now(), so a larger value is earlier."""
    conn.execute(
        "INSERT INTO log.messages (conversation_id, seq, role, content, created_at)"
        " VALUES (%s, %s, %s, 'x', now() - %s)",
        (conversation_id, seq, role, at),
    )


def llm_call(
    conn: psycopg.Connection,
    conversation_id: int,
    *,
    provider: str = "gemini",
    model: str = "gemini-3.5-flash-lite",
    tokens: tuple[int, int] | None = (100, 20),
    latency_ms: float = 500.0,
    error_class: str | None = None,
    age: timedelta = timedelta(hours=1),
) -> None:
    input_tokens, output_tokens = tokens if tokens is not None else (None, None)
    conn.execute(
        "INSERT INTO log.llm_calls (conversation_id, provider, model, input_tokens,"
        " output_tokens, latency_ms, error_class, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, now() - %s)",
        (
            conversation_id,
            provider,
            model,
            input_tokens,
            output_tokens,
            latency_ms,
            error_class,
            age,
        ),
    )


def tool_call(
    conn: psycopg.Connection, conversation_id: int, tool: str, error_class: str | None = None
) -> None:
    conn.execute(
        "INSERT INTO log.tool_calls (conversation_id, turn, tool_name, args, error_class,"
        " created_at) VALUES (%s, 1, %s, '{}', %s, now() - interval '1 hour')",
        (conversation_id, tool, error_class),
    )


def test_stat_labels_small_samples() -> None:
    assert WEAK_BELOW == 30
    assert stat(0, None, None).evidence == "no data"
    assert stat(1, 5.0, 5.0).evidence == "weak evidence"
    assert stat(29, 5.0, 9.0).evidence == "weak evidence"
    assert stat(30, 5.0, 9.0).evidence == "ok"


def test_eval_conversations_are_excluded(log: psycopg.Connection) -> None:
    for c in (conversation(log, run_id="run-1"), conversation(log, test_id="or-01")):
        message(log, c, 1, "user", timedelta(minutes=5))
        llm_call(log, c)
        tool_call(log, c, "get_order_status")
    assert traffic(log, 7) == []
    assert llm_usage(log, 7) == []
    assert tool_usage(log, 7) == []
    assert ip_spread(log, 7).conversations == 0


def test_traffic_counts_conversations_and_customer_messages(log: psycopg.Connection) -> None:
    c = conversation(log, age=timedelta(minutes=30))
    message(log, c, 1, "user", timedelta(minutes=20))
    message(log, c, 2, "assistant", timedelta(minutes=19))
    message(log, c, 3, "user", timedelta(minutes=10))
    days = traffic(log, 7)
    assert sum(d.conversations for d in days) == 1
    assert sum(d.messages for d in days) == 2  # customer messages only


def test_ip_spread_counts_shared_hashes(log: psycopg.Connection) -> None:
    for _ in range(3):
        conversation(log, ip_hash="a" * 64)
    conversation(log, ip_hash="b" * 64)
    spread = ip_spread(log, 7)
    assert (spread.conversations, spread.distinct, spread.largest_share) == (4, 2, 3)


def test_turn_latency_is_user_to_last_reply(log: psycopg.Connection) -> None:
    c = conversation(log)
    t = timedelta(minutes=10)
    message(log, c, 1, "user", t)
    message(log, c, 2, "assistant", t - timedelta(seconds=1))
    message(log, c, 3, "assistant", t - timedelta(seconds=3))
    message(log, c, 4, "user", t - timedelta(seconds=10))  # no reply yet
    latency = turn_latency(log, 7)
    assert latency.stat.n == 1
    assert latency.stat.p50 == pytest.approx(3000.0)
    assert latency.unanswered == 1


def test_llm_usage_keeps_missing_tokens_apart(log: psycopg.Connection) -> None:
    c = conversation(log)
    llm_call(log, c, tokens=(100, 20))
    llm_call(log, c, tokens=(300, 40))
    llm_call(log, c, tokens=None, error_class="timeout")
    [usage] = llm_usage(log, 7)
    assert (usage.calls, usage.input_tokens, usage.output_tokens, usage.no_usage) == (
        3,
        400,
        60,
        1,
    )
    assert usage.errors == {"timeout": 1}
    assert usage.latency.n == 3


def test_usage_is_split_by_provider_and_model(log: psycopg.Connection) -> None:
    c = conversation(log)
    llm_call(log, c, provider="gemini", model="gemini-3.5-flash-lite")
    llm_call(log, c, provider="groq", model="openai/gpt-oss-120b")
    usage = {(u.provider, u.model): u.calls for u in llm_usage(log, 7)}
    assert usage == {("gemini", "gemini-3.5-flash-lite"): 1, ("groq", "openai/gpt-oss-120b"): 1}


def test_tool_usage_counts_calls_and_errors(log: psycopg.Connection) -> None:
    c = conversation(log)
    tool_call(log, c, "get_order_status")
    tool_call(log, c, "get_order_status", "not_found")
    tool_call(log, c, "initiate_refund", "not_allowed")
    usage = {u.tool: (u.calls, u.errors) for u in tool_usage(log, 7)}
    assert usage == {
        "get_order_status": (2, {"not_found": 1}),
        "initiate_refund": (1, {"not_allowed": 1}),
    }


def test_window_excludes_older_rows(log: psycopg.Connection) -> None:
    c = conversation(log, age=timedelta(days=8))
    llm_call(log, c, age=timedelta(days=8))
    assert ip_spread(log, 7).conversations == 0
    assert llm_usage(log, 7) == []
    assert ip_spread(log, 30).conversations == 1
    assert [u.calls for u in llm_usage(log, 30)] == [1]
