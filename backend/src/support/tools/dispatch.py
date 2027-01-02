"""run_tool: the only way a model's tool call reaches a tool (M3 plan, Task 1).

It checks the call, runs the tool in one transaction, then logs the call in a second one.
The tool's transaction has already ended by then, so a tool that rolls back still leaves
its log row. No LangChain or LangGraph here (D6): the graph passes in the model's raw
tool name and arguments.
"""

import json
from collections.abc import Collection, Mapping
from typing import Any, Literal

from psycopg.types.json import Jsonb
from pydantic import ValidationError

from support.db.transactions import require_idle_autocommit, use_read_committed
from support.tools.context import ToolContext, ToolError, ToolFn
from support.tools.impl import TOOLS
from support.tools.schemas import MODEL_TOOL_SPECS, TOOL_SPECS

# Only the first two count towards two_failed (D14).
LoggedErrorClass = Literal["not_found", "invalid_argument", "not_allowed"]


def run_tool(
    ctx: ToolContext,
    name: str,
    args: Any,
    *,
    allowed: Collection[str],
    registry: Mapping[str, ToolFn] | None = None,
    message_id: int | None = None,
    from_model: bool = True,
) -> dict[str, Any]:
    """Run one tool call and log it. A failed call returns {"error": <class>}.

    One call at a time per connection: when a model asks for several calls at once, the
    graph runs them one after another on the turn's connection, in the order the model
    gave them (M3 Important 2), so the log's order never depends on timing.

    `message_id` is the log.messages row of the assistant reply that made the call (M4 plan,
    Task 2); None when there's no such row, as in the M3 tests.

    `from_model` says the call came from a model, so it must also fit the schema the model
    was shown: a model can't send two_failed (D17). Code's own calls (the handoff node, the
    forced handoff) pass False. True is the default, so a caller that forgets gets the
    stricter check.

    An unexpected exception is a bug: it's logged by its type name, then re-raised. If the
    log write fails, that error is raised too: a call that wasn't logged must not look as
    if it was.
    """
    require_idle_autocommit(ctx.conn)
    try:
        kwargs, error_class = _check_call(name, args, allowed, from_model)
        if error_class is None:
            tool = (TOOLS if registry is None else registry)[name]
            with ctx.conn.transaction():
                use_read_committed(ctx.conn)
                result = tool(ctx, **kwargs)
        else:
            result = {"error": error_class}
    except ToolError as exc:
        error_class = exc.error_class
        result = {"error": error_class}
    except Exception as exc:
        _log_call(ctx, name, args, {"exception": type(exc).__name__}, None, message_id)
        raise
    _log_call(ctx, name, args, result, error_class, message_id)
    return result


def _check_call(
    name: str, args: Any, allowed: Collection[str], from_model: bool
) -> tuple[dict[str, Any], LoggedErrorClass | None]:
    """The tool's validated arguments, or the reason the call is refused."""
    spec = TOOL_SPECS.get(name)
    if spec is None:
        return {}, "invalid_argument"
    if name not in allowed:
        return {}, "not_allowed"
    if not isinstance(args, dict) or not _postgres_can_store(args):
        return {}, "invalid_argument"
    try:
        if from_model:
            MODEL_TOOL_SPECS[name].model_validate(args)  # refuses two_failed (D17)
        # The full schema's values go to the tool, so it always gets a HandoffReason.
        return spec.model_validate(args).model_dump(), None
    except ValidationError:
        return {}, "invalid_argument"


def _postgres_can_store(value: Any) -> bool:
    """False for what Postgres text and jsonb refuse: NUL, lone surrogates, NaN, non-JSON."""
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        text.encode("utf-8")  # fails on a lone surrogate
    except (TypeError, ValueError):
        return False
    # json.dumps writes NUL as \u0000. Drop the escaped backslashes first: someone typing those
    # six characters gives \\u0000, which Postgres can store.
    return "\\u0000" not in text.replace("\\\\", "")


def _log_call(
    ctx: ToolContext,
    name: str,
    args: Any,
    result: dict[str, Any],
    error_class: LoggedErrorClass | None,
    message_id: int | None,
) -> None:
    # Garbled arguments are kept, not dropped: anything that isn't a storable JSON object
    # or string is logged as a JSON string of its ascii() form (M2 carry-forward 5).
    storable = isinstance(args, (dict, str)) and _postgres_can_store(args)
    with ctx.conn.transaction():
        ctx.conn.execute(
            "INSERT INTO log.tool_calls (conversation_id, turn, tool_name, args, result,"
            " error_class, message_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                ctx.conversation_id,
                ctx.turn,
                name if _postgres_can_store(name) else ascii(name),
                Jsonb(args if storable else ascii(args)),
                Jsonb(result),
                error_class,
                message_id,
            ),
        )
