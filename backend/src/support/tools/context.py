"""What every tool call runs with, and where its customer comes from (M3 plan, Task 1).

The customer is always looked up from the session token on the server, never taken from
an LLM argument or a request body (D3, D7, D11).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import psycopg

from support.auth.tokens import new_token, token_hash
from support.tools.consent import Action, customer_agreed

# A tool takes the context, then its validated arguments by keyword, and returns a dict
# that can be stored as JSON.
ToolFn = Callable[..., dict[str, Any]]

ToolErrorClass = Literal["not_found", "invalid_argument"]


class SessionError(Exception):
    """The session token is unknown, for example because a reset cleared it."""


class ToolError(Exception):
    """A failed call that counts towards two_failed (D14). run_tool turns it into a result.

    A policy refusal is not a ToolError: it's a correct answer, returned as a result.
    """

    def __init__(self, error_class: ToolErrorClass) -> None:
        super().__init__(error_class)
        self.error_class: ToolErrorClass = error_class


def _require_aware(now: datetime) -> None:
    if now.utcoffset() is None:
        raise ValueError("naive datetime: pass a timezone-aware datetime")


@dataclass(frozen=True)
class ToolContext:
    conn: psycopg.Connection
    customer_id: int  # from customer_for_session, never from the model
    conversation_id: int
    turn: int
    now: datetime  # the store clock: every store timestamp a tool writes (M3 decision 1)
    # Whether the customer agreed to a refund or an exchange (D33). Only tests of what happens
    # after a yes replace it.
    agreed: Callable[[psycopg.Connection, int, int, Action], bool] = customer_agreed

    def __post_init__(self) -> None:
        _require_aware(self.now)


def create_session(conn: psycopg.Connection, customer_id: int, now: datetime) -> str:
    """Store a new random token for this customer and return it (D11 tightening 1). Only
    its SHA-256 is stored (audit, 21 Dec 2026)."""
    _require_aware(now)
    token = new_token()
    conn.execute(
        "INSERT INTO store.sessions (token_hash, customer_id, created_at) VALUES (%s, %s, %s)",
        (token_hash(token), customer_id, now),
    )
    return token


def customer_for_session(conn: psycopg.Connection, token: str) -> int:
    row = conn.execute(
        "SELECT customer_id FROM store.sessions WHERE token_hash = %s", (token_hash(token),)
    ).fetchone()
    if row is None:
        raise SessionError("unknown session token")  # never the token itself: it's a secret
    return int(row[0])
