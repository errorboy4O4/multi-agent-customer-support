"""run_tool: argument checks, the allowed list, and one log row per call (D7, D14).

These tests use small stand-in tools under the real tool names. They read results
through `db2`, a second connection, so they see only what was really committed. The log
is never reset, so each test reads only its own conversation's rows.
"""

import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from typing import Any

import psycopg
import pytest
from concurrency import default_isolation, set_default_isolation
from psycopg import errors

from support.db.connection import connect
from support.db.conversations import create_conversation
from support.db.messages import MessageRow, append_message
from support.seed.build import STORE_NOW
from support.tools.context import ToolContext, ToolError
from support.tools.dispatch import run_tool
from support.tools.schemas import TOOL_SPECS, HandoffReason

ALL_TOOLS = frozenset(TOOL_SPECS)
HANDOFF_ARGS = {"reason": "angry", "summary": "Wants a person"}


@pytest.fixture
def ctx(db: psycopg.Connection) -> ToolContext:
    return ToolContext(db, 1, create_conversation(db, 1), turn=3, now=STORE_NOW)


def _rows(conn: psycopg.Connection, ctx: ToolContext) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT turn, tool_name, args, result, error_class FROM log.tool_calls"
        " WHERE conversation_id = %s ORDER BY id",
        (ctx.conversation_id,),
    ).fetchall()


def _handoffs(conn: psycopg.Connection, ctx: ToolContext) -> int:
    row = conn.execute(
        "SELECT count(*) FROM store.handoffs WHERE conversation_id = %s", (ctx.conversation_id,)
    ).fetchone()
    assert row is not None
    return int(row[0])


def _insert_handoff(ctx: ToolContext) -> None:
    ctx.conn.execute(
        "INSERT INTO store.handoffs (customer_id, reason, summary, conversation_id, created_at)"
        " VALUES (%s, 'angry', 'x', %s, %s)",
        (ctx.customer_id, ctx.conversation_id, ctx.now),
    )


def _must_not_run(_ctx: ToolContext, **_kwargs: Any) -> dict[str, Any]:
    raise AssertionError("the tool must not run")


@pytest.mark.db
def test_valid_call_is_committed_and_logged(
    db: psycopg.Connection, db2: psycopg.Connection, ctx: ToolContext
) -> None:
    seen: dict[str, Any] = {}

    def handoff(ctx: ToolContext, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        _insert_handoff(ctx)
        return {"handoff_id": "HO-1"}

    result = run_tool(
        ctx, "create_handoff", HANDOFF_ARGS, allowed=ALL_TOOLS, registry={"create_handoff": handoff}
    )
    assert result == {"handoff_id": "HO-1"}
    # The tool gets the validated values, not the raw strings.
    assert seen == {"reason": HandoffReason.ANGRY, "summary": "Wants a person"}
    assert seen["reason"] is HandoffReason.ANGRY
    assert _handoffs(db2, ctx) == 1
    assert _rows(db2, ctx) == [(3, "create_handoff", HANDOFF_ARGS, {"handoff_id": "HO-1"}, None)]


@pytest.mark.db
def test_log_rows_use_real_time(db: psycopg.Connection) -> None:
    # The store clock is for store tables only; the log records when things really ran.
    before = db.execute("SELECT clock_timestamp()").fetchone()
    ctx = ToolContext(db, 1, create_conversation(db, 1), turn=1, now=STORE_NOW)
    run_tool(ctx, "list_my_orders", {}, allowed=ALL_TOOLS, registry={"list_my_orders": _empty})
    after = db.execute("SELECT clock_timestamp()").fetchone()
    times = db.execute(
        "SELECT c.created_at, t.created_at FROM log.conversations c"
        " JOIN log.tool_calls t ON t.conversation_id = c.id WHERE c.id = %s",
        (ctx.conversation_id,),
    ).fetchone()
    assert before is not None and after is not None and times is not None
    assert before[0] <= times[0] <= times[1] <= after[0]


def _isolation(ctx: ToolContext) -> dict[str, Any]:
    row = ctx.conn.execute("SHOW transaction_isolation").fetchone()
    assert row is not None
    return {"isolation": row[0]}


@pytest.mark.db
@pytest.mark.parametrize("default", ["read committed", "repeatable read", "serializable"])
def test_tool_runs_at_read_committed(ctx: ToolContext, default: str) -> None:
    # The order lock protects the facts read after it only if each statement sees what was
    # committed before it began. Under a stricter default, the facts would come from a
    # snapshot taken before the lock wait (M3 decision 2; final review, Important 1).
    set_default_isolation(ctx.conn, default)
    registry = {"list_my_orders": _isolation}
    result = run_tool(ctx, "list_my_orders", {}, allowed=ALL_TOOLS, registry=registry)
    assert result == {"isolation": "read committed"}
    # Only that transaction: the caller's connection keeps its own default.
    assert default_isolation(ctx.conn) == default


def _empty(_ctx: ToolContext) -> dict[str, Any]:
    return {"orders": []}


@pytest.mark.db
def test_conversation_keeps_its_eval_labels(db: psycopg.Connection) -> None:
    conversation_id = create_conversation(
        db, 2, run_id="run-1", test_id="T01", architecture="router"
    )
    row = db.execute(
        "SELECT customer_id, run_id, test_id, architecture FROM log.conversations WHERE id = %s",
        (conversation_id,),
    ).fetchone()
    assert row == (2, "run-1", "T01", "router")


@pytest.mark.db
@pytest.mark.parametrize(
    "args",
    [
        {},
        {"order_id": "ORD-1001", "customer_id": 2},  # an invented argument (D3)
        {"order_id": 1001},
    ],
    ids=["missing", "extra", "wrong type"],
)
def test_invalid_arguments(db2: psycopg.Connection, ctx: ToolContext, args: dict[str, Any]) -> None:
    result = run_tool(
        ctx, "get_order", args, allowed=ALL_TOOLS, registry={"get_order": _must_not_run}
    )
    assert result == {"error": "invalid_argument"}
    assert _rows(db2, ctx) == [(3, "get_order", args, result, "invalid_argument")]


@pytest.mark.db
def test_unknown_tool_is_invalid_argument(db2: psycopg.Connection, ctx: ToolContext) -> None:
    # Unknown wins over the allowed list: the model made up a tool (M1 counts it this way).
    result = run_tool(ctx, "cancel_order", {}, allowed=frozenset(), registry={})
    assert result == {"error": "invalid_argument"}
    assert _rows(db2, ctx) == [(3, "cancel_order", {}, result, "invalid_argument")]


@pytest.mark.db
def test_tool_outside_allowed_list_is_not_allowed(
    db2: psycopg.Connection, ctx: ToolContext
) -> None:
    # Checked before the arguments: a disallowed call never counts towards two_failed (D14).
    for args in (HANDOFF_ARGS, {}):
        result = run_tool(
            ctx,
            "create_handoff",
            args,
            allowed={"get_order"},
            registry={"create_handoff": _must_not_run},
        )
        assert result == {"error": "not_allowed"}
    assert [(row[2], row[4]) for row in _rows(db2, ctx)] == [
        (HANDOFF_ARGS, "not_allowed"),
        ({}, "not_allowed"),
    ]


@pytest.mark.db
def test_tool_error_is_logged_after_rollback(db2: psycopg.Connection, ctx: ToolContext) -> None:
    def handoff(ctx: ToolContext, **_kwargs: Any) -> dict[str, Any]:
        _insert_handoff(ctx)
        raise ToolError("not_found")

    result = run_tool(
        ctx, "create_handoff", HANDOFF_ARGS, allowed=ALL_TOOLS, registry={"create_handoff": handoff}
    )
    assert result == {"error": "not_found"}
    assert _handoffs(db2, ctx) == 0
    assert _rows(db2, ctx) == [(3, "create_handoff", HANDOFF_ARGS, result, "not_found")]


@pytest.mark.db
def test_unexpected_exception_is_logged_then_raised(
    db2: psycopg.Connection, ctx: ToolContext
) -> None:
    def handoff(ctx: ToolContext, **_kwargs: Any) -> dict[str, Any]:
        _insert_handoff(ctx)
        raise RuntimeError("internal detail")

    with pytest.raises(RuntimeError, match="internal detail"):
        run_tool(
            ctx,
            "create_handoff",
            HANDOFF_ARGS,
            allowed=ALL_TOOLS,
            registry={"create_handoff": handoff},
        )
    assert _handoffs(db2, ctx) == 0
    # Only the type name: the message could hold anything.
    logged = {"exception": "RuntimeError"}
    assert _rows(db2, ctx) == [(3, "create_handoff", HANDOFF_ARGS, logged, None)]


@pytest.mark.db
def test_log_write_failure_propagates(ctx: ToolContext) -> None:
    # A call that wasn't logged must not look as if it was.
    broken = replace(ctx, conversation_id=-1)
    with pytest.raises(errors.ForeignKeyViolation):
        run_tool(
            broken, "list_my_orders", {}, allowed=ALL_TOOLS, registry={"list_my_orders": _empty}
        )


@pytest.mark.db
def test_run_tool_refuses_a_connection_it_cannot_commit_on(
    db: psycopg.Connection, db2: psycopg.Connection, ctx: ToolContext, fresh_db: str
) -> None:
    registry = {"list_my_orders": _must_not_run}
    with db.transaction():
        with pytest.raises(RuntimeError, match="open transaction"):
            run_tool(ctx, "list_my_orders", {}, allowed=ALL_TOOLS, registry=registry)
    with connect(fresh_db) as no_autocommit:
        other = replace(ctx, conn=no_autocommit)
        with pytest.raises(RuntimeError, match="autocommit"):
            run_tool(other, "list_my_orders", {}, allowed=ALL_TOOLS, registry=registry)
    assert _rows(db2, ctx) == []


@pytest.mark.db
@pytest.mark.parametrize(
    ("args", "stored"),
    [
        ('{"order_id": "ORD-1001"', '{"order_id": "ORD-1001"'),
        (["ORD-1001"], "['ORD-1001']"),
        (None, "None"),
    ],
    ids=["broken JSON", "list", "none"],
)
def test_garbled_args_stored_as_json_string(
    db2: psycopg.Connection, ctx: ToolContext, args: Any, stored: str
) -> None:
    result = run_tool(
        ctx, "get_order", args, allowed=ALL_TOOLS, registry={"get_order": _must_not_run}
    )
    assert result == {"error": "invalid_argument"}
    assert _rows(db2, ctx) == [(3, "get_order", stored, result, "invalid_argument")]


@pytest.mark.db
@pytest.mark.parametrize(
    "bad", ["ORD-\x00", "ORD-\ud800", float("nan")], ids=["NUL", "lone surrogate", "NaN"]
)
def test_values_postgres_cannot_store_are_invalid_and_logged(
    db2: psycopg.Connection, ctx: ToolContext, bad: Any
) -> None:
    # Postgres refuses these, so without a check both the tool and its log row would fail.
    args = {"order_id": bad}
    result = run_tool(
        ctx, "get_order", args, allowed=ALL_TOOLS, registry={"get_order": _must_not_run}
    )
    assert result == {"error": "invalid_argument"}
    assert _rows(db2, ctx) == [(3, "get_order", ascii(args), result, "invalid_argument")]


@pytest.mark.db
def test_a_typed_backslash_u0000_is_ordinary_text(
    db2: psycopg.Connection, ctx: ToolContext
) -> None:
    # Six typed characters, not a NUL: Postgres stores them, so the call must go through.
    args = {"reason": "human_requested", "summary": r"Customer said: my code is \u0000"}
    result = run_tool(ctx, "create_handoff", args, allowed=ALL_TOOLS)
    assert "error" not in result
    assert _rows(db2, ctx) == [(3, "create_handoff", args, result, None)]


@pytest.mark.db
def test_garbled_tool_name_is_still_logged(db2: psycopg.Connection, ctx: ToolContext) -> None:
    # M1: Gemini's tool name came back garbled in 3 of 59 scored cases.
    result = run_tool(ctx, "get_order\x00", {}, allowed=ALL_TOOLS, registry={})
    assert result == {"error": "invalid_argument"}
    assert _rows(db2, ctx) == [(3, "'get_order\\x00'", {}, result, "invalid_argument")]


def test_naive_now_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        ToolContext(
            conn=None,  # type: ignore[arg-type]
            customer_id=1,
            conversation_id=1,
            turn=1,
            now=datetime(2026, 12, 1, 12, 0),
        )


def test_dispatch_imports_no_llm_code() -> None:
    # A fresh interpreter: this test process has already imported LangChain (D6).
    code = (
        "import sys, support.tools.dispatch\n"
        "print(','.join(sorted(m for m in sys.modules"
        " if m.startswith(('langchain', 'langgraph', 'support.llm')))))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""


def test_message_id_is_logged(db2: psycopg.Connection, ctx: ToolContext) -> None:
    # A model's call links to the assistant message that made it; a call code made has none
    # (M4 plan, Task 2).
    message = append_message(
        ctx.conn, ctx.conversation_id, MessageRow("assistant", "", agent="orders")
    )
    registry = {"list_my_orders": _empty}
    run_tool(ctx, "list_my_orders", {}, allowed=ALL_TOOLS, registry=registry, message_id=message)
    run_tool(ctx, "list_my_orders", {}, allowed=ALL_TOOLS, registry=registry)
    rows = db2.execute(
        "SELECT message_id FROM log.tool_calls WHERE conversation_id = %s ORDER BY id",
        (ctx.conversation_id,),
    ).fetchall()
    assert rows == [(message,), (None,)]


@pytest.mark.db
def test_model_sent_two_failed_is_invalid_argument(
    db2: psycopg.Connection, ctx: ToolContext
) -> None:
    # D17: only code sets two_failed. A model call is checked against the six-code schema,
    # and that is the default, so a caller that forgets the flag gets the stricter check.
    args = {"reason": "two_failed", "summary": "Two lookups failed"}
    for flags in ({}, {"from_model": True}):
        result = run_tool(
            ctx,
            "create_handoff",
            args,
            allowed=ALL_TOOLS,
            registry={"create_handoff": _must_not_run},
            **flags,
        )
        assert result == {"error": "invalid_argument"}
    assert _rows(db2, ctx) == [(3, "create_handoff", args, result, "invalid_argument")] * 2


@pytest.mark.db
def test_code_can_hand_off_two_failed(db2: psycopg.Connection, ctx: ToolContext) -> None:
    seen: dict[str, Any] = {}

    def handoff(ctx: ToolContext, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"handoff_id": "HO-1"}

    args = {"reason": "two_failed", "summary": "Routed as two_failed."}
    result = run_tool(
        ctx,
        "create_handoff",
        args,
        allowed={"create_handoff"},
        registry={"create_handoff": handoff},
        from_model=False,
    )
    assert result == {"handoff_id": "HO-1"}
    assert seen["reason"] is HandoffReason.TWO_FAILED
    assert _rows(db2, ctx) == [(3, "create_handoff", args, result, None)]
