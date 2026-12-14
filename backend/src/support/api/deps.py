"""What every request runs with: one autocommit connection, the settings, the model
client, and the session from the X-Session-Token header (M6 plan, decision 4)."""

from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import Depends, Header, HTTPException, Request

from support.api.sessions import session_conversation
from support.api.settings import ApiSettings
from support.auth.staff import end_staff_session, is_staff, staff_session_email
from support.db.connection import connect
from support.llm.client import ChatClient
from support.tools.context import SessionError

SESSION_LOST = "The demo was reset. Pick a customer to start again."
STAFF_SIGNED_OUT = "Sign in as staff to continue."


def _connection(request: Request) -> Iterator[psycopg.Connection]:
    """Autocommit, as run_turn and the tools require; closed when the response is done."""
    with connect(request.app.state.settings.database_url) as conn:
        conn.autocommit = True
        yield conn


def _settings(request: Request) -> ApiSettings:
    return request.app.state.settings


def _client(request: Request) -> ChatClient:
    return request.app.state.client


Conn = Annotated[psycopg.Connection, Depends(_connection)]
Settings = Annotated[ApiSettings, Depends(_settings)]
Client = Annotated[ChatClient, Depends(_client)]


def _session(
    conn: Conn, x_session_token: Annotated[str | None, Header()] = None
) -> tuple[int, int]:
    """(customer_id, conversation_id): the only source of either (D11 tightening 1)."""
    if not x_session_token:
        raise HTTPException(401, SESSION_LOST)
    try:
        return session_conversation(conn, x_session_token)
    except SessionError:
        raise HTTPException(401, SESSION_LOST) from None


CurrentSession = Annotated[tuple[int, int], Depends(_session)]


def require_staff(
    conn: Conn, settings: Settings, x_staff_token: Annotated[str | None, Header()] = None
) -> str:
    """The signed-in staff email (M8; D22). The allowlist is checked on every request, so
    an email removed from STAFF_EMAILS is signed out at its next request."""
    if not x_staff_token:
        raise HTTPException(401, STAFF_SIGNED_OUT)
    email = staff_session_email(conn, x_staff_token)
    if email is None:
        raise HTTPException(401, STAFF_SIGNED_OUT)
    if not is_staff(email, settings.staff_emails):
        end_staff_session(conn, x_staff_token)
        raise HTTPException(401, STAFF_SIGNED_OUT)
    return email


StaffEmail = Annotated[str, Depends(require_staff)]
