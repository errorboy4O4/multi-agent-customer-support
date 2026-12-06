"""The failed-turn count and the open handoff, read at the start of each turn (D14; M4 plan,
decisions 5 and 9)."""

import psycopg

# A turn fails if at least one call returned not_found or invalid_argument and no call
# succeeded. Success: no error class and no logged exception (M3 Minor 1). not_allowed is
# neither, and a policy refusal is a success: it's a correct answer (D14). bool_or skips
# NULLs, so a turn of calls with no error class never counts as failed.
_FAILED_TURNS = """
SELECT count(*) FROM (
    SELECT turn FROM log.tool_calls
    WHERE conversation_id = %s
    GROUP BY turn
    HAVING bool_or(error_class IN ('not_found', 'invalid_argument'))
       AND NOT coalesce(
           bool_or(error_class IS NULL AND NOT coalesce(result ? 'exception', false)), false)
) AS failed
"""


def failed_turns(conn: psycopg.Connection, conversation_id: int) -> int:
    """How many of the conversation's customer turns failed (D14). Counted, never reset."""
    row = conn.execute(_FAILED_TURNS, (conversation_id,)).fetchone()
    assert row is not None
    return int(row[0])


def open_handoff(conn: psycopg.Connection, conversation_id: int) -> str | None:
    """The conversation's handoff as "HO-<id>", or None. After one, the agent stops (decision 9)."""
    row = conn.execute(
        "SELECT id FROM store.handoffs WHERE conversation_id = %s ORDER BY id LIMIT 1",
        (conversation_id,),
    ).fetchone()
    return None if row is None else f"HO-{row[0]}"
