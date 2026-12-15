"""Metrics over the existing log tables (M9 plan, Task 1; D23).

Every query counts the demo's own traffic only: eval conversations (a run_id or a
test_id) are left out, as the caps leave them out. Windows use the database's clock.
Every percentile travels with its sample count, and a small sample says so.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

import psycopg

WEAK_BELOW = 30  # fewer samples than this: "weak evidence"

Evidence = Literal["no data", "weak evidence", "ok"]

# Conversations the metrics count: not an eval's.
_DEMO = "c.run_id IS NULL AND c.test_id IS NULL"


@dataclass(frozen=True)
class Stat:
    n: int
    p50: float | None
    p95: float | None

    @property
    def evidence(self) -> Evidence:
        if self.n == 0:
            return "no data"
        return "weak evidence" if self.n < WEAK_BELOW else "ok"


def stat(n: int, p50: float | None, p95: float | None) -> Stat:
    return Stat(n=n, p50=p50 if n else None, p95=p95 if n else None)


@dataclass(frozen=True)
class DayTraffic:
    day: date  # IST
    conversations: int
    messages: int  # customer messages


@dataclass(frozen=True)
class IpSpread:
    conversations: int
    distinct: int  # distinct hashed addresses; conversations with no hash aren't counted
    largest_share: int  # the most conversations behind one hashed address


@dataclass(frozen=True)
class TurnLatency:
    stat: Stat  # milliseconds
    unanswered: int


@dataclass(frozen=True)
class ModelUsage:
    provider: str
    model: str
    calls: int
    latency: Stat  # milliseconds, every call, failed ones included
    errors: dict[str, int]
    input_tokens: int  # summed over calls with usage data only
    output_tokens: int
    no_usage: int  # calls the provider sent no usage data for (never counted as 0)


@dataclass(frozen=True)
class ToolUsage:
    tool: str
    calls: int
    errors: dict[str, int]


_TRAFFIC = f"""
WITH convs AS (
    SELECT (c.created_at AT TIME ZONE 'Asia/Kolkata')::date AS day, count(*) AS n
    FROM log.conversations c
    WHERE {_DEMO} AND c.created_at > now() - make_interval(days => %(days)s)
    GROUP BY 1
), msgs AS (
    SELECT (m.created_at AT TIME ZONE 'Asia/Kolkata')::date AS day, count(*) AS n
    FROM log.messages m JOIN log.conversations c ON c.id = m.conversation_id
    WHERE {_DEMO} AND m.role = 'user'
      AND m.created_at > now() - make_interval(days => %(days)s)
    GROUP BY 1
)
SELECT day, coalesce(convs.n, 0), coalesce(msgs.n, 0)
FROM convs FULL JOIN msgs USING (day)
ORDER BY day
"""


def traffic(conn: psycopg.Connection, days: int) -> list[DayTraffic]:
    rows = conn.execute(_TRAFFIC, {"days": days}).fetchall()
    return [DayTraffic(day=r[0], conversations=int(r[1]), messages=int(r[2])) for r in rows]


_IP_SPREAD = f"""
WITH demo AS (
    SELECT c.ip_hash FROM log.conversations c
    WHERE {_DEMO} AND c.created_at > now() - make_interval(days => %(days)s)
)
SELECT (SELECT count(*) FROM demo),
       (SELECT count(DISTINCT ip_hash) FROM demo),
       coalesce((SELECT max(n) FROM (SELECT count(*) AS n FROM demo
                                     WHERE ip_hash IS NOT NULL GROUP BY ip_hash) s), 0)
"""


def ip_spread(conn: psycopg.Connection, days: int) -> IpSpread:
    row = conn.execute(_IP_SPREAD, {"days": days}).fetchone()
    assert row is not None
    return IpSpread(conversations=int(row[0]), distinct=int(row[1]), largest_share=int(row[2]))


# A turn runs from a customer message to the last non-customer row before the next one.
# The customer's row is saved before any model runs (agents/turn.py), so this is the wait.
_TURNS = f"""
WITH users AS (
    SELECT m.conversation_id, m.seq, m.created_at,
           lead(m.seq) OVER (PARTITION BY m.conversation_id ORDER BY m.seq) AS next_seq
    FROM log.messages m JOIN log.conversations c ON c.id = m.conversation_id
    WHERE {_DEMO} AND m.role = 'user'
      AND m.created_at > now() - make_interval(days => %(days)s)
), turns AS (
    SELECT u.created_at AS started,
           (SELECT max(r.created_at) FROM log.messages r
            WHERE r.conversation_id = u.conversation_id AND r.role <> 'user'
              AND r.seq > u.seq AND (u.next_seq IS NULL OR r.seq < u.next_seq)) AS ended
    FROM users u
)
SELECT count(ended),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY ms),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY ms),
       count(*) FILTER (WHERE ended IS NULL)
FROM (SELECT ended, extract(epoch FROM ended - started) * 1000 AS ms FROM turns) t
"""


def turn_latency(conn: psycopg.Connection, days: int) -> TurnLatency:
    row = conn.execute(_TURNS, {"days": days}).fetchone()
    assert row is not None
    n = int(row[0])
    return TurnLatency(stat=stat(n, _float(row[1]), _float(row[2])), unanswered=int(row[3]))


_LLM = f"""
SELECT l.provider, l.model, count(*),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY l.latency_ms),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY l.latency_ms),
       coalesce(sum(l.input_tokens) FILTER (WHERE l.input_tokens IS NOT NULL
                                              AND l.output_tokens IS NOT NULL), 0),
       coalesce(sum(l.output_tokens) FILTER (WHERE l.input_tokens IS NOT NULL
                                               AND l.output_tokens IS NOT NULL), 0),
       count(*) FILTER (WHERE l.input_tokens IS NULL OR l.output_tokens IS NULL)
FROM log.llm_calls l JOIN log.conversations c ON c.id = l.conversation_id
WHERE {_DEMO} AND l.created_at > now() - make_interval(days => %(days)s)
GROUP BY l.provider, l.model
ORDER BY l.provider, l.model
"""

_LLM_ERRORS = f"""
SELECT l.provider, l.model, l.error_class, count(*)
FROM log.llm_calls l JOIN log.conversations c ON c.id = l.conversation_id
WHERE {_DEMO} AND l.error_class IS NOT NULL
  AND l.created_at > now() - make_interval(days => %(days)s)
GROUP BY 1, 2, 3
"""


def llm_usage(conn: psycopg.Connection, days: int) -> list[ModelUsage]:
    """Calls with no conversation (a manual ping) aren't demo traffic and aren't counted."""
    errors: dict[tuple[str, str], dict[str, int]] = {}
    for provider, model, error_class, n in conn.execute(_LLM_ERRORS, {"days": days}):
        errors.setdefault((provider, model), {})[error_class] = int(n)
    return [
        ModelUsage(
            provider=r[0],
            model=r[1],
            calls=int(r[2]),
            latency=stat(int(r[2]), _float(r[3]), _float(r[4])),
            errors=errors.get((r[0], r[1]), {}),
            input_tokens=int(r[5]),
            output_tokens=int(r[6]),
            no_usage=int(r[7]),
        )
        for r in conn.execute(_LLM, {"days": days}).fetchall()
    ]


_TOOLS = f"""
SELECT t.tool_name, t.error_class, count(*)
FROM log.tool_calls t JOIN log.conversations c ON c.id = t.conversation_id
WHERE {_DEMO} AND t.created_at > now() - make_interval(days => %(days)s)
GROUP BY 1, 2
"""


def tool_usage(conn: psycopg.Connection, days: int) -> list[ToolUsage]:
    calls: dict[str, int] = {}
    errors: dict[str, dict[str, int]] = {}
    for tool, error_class, n in conn.execute(_TOOLS, {"days": days}):
        calls[tool] = calls.get(tool, 0) + int(n)
        if error_class is not None:
            errors.setdefault(tool, {})[error_class] = int(n)
    return [ToolUsage(tool=t, calls=calls[t], errors=errors.get(t, {})) for t in sorted(calls)]


def _float(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]
