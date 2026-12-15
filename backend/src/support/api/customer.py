"""The visitor's routes: health, the picker, sessions and chat (M6 plan, Task 2).

POST /chat checks, in order: the token, the text, the turn lock, then the caps (counted
under the lock, so two messages at once can't both pass at the last one).
Nothing is saved and no model runs until all of them pass.
"""

import logging

import psycopg
from fastapi import APIRouter, HTTPException, Request

from support.agents.failures import open_handoff
from support.agents.nodes import FIXED_REPLIES, Outcome
from support.agents.turn import run_turn
from support.api.address import visitor_address
from support.api.deps import Client, Conn, CurrentSession, Settings
from support.api.models import (
    ChatRequest,
    ChatResponse,
    Customer,
    Health,
    History,
    HistoryMessage,
    SessionRequest,
    SessionResponse,
)
from support.api.quota import (
    CapReached,
    check_caps,
    hash_ip,
    lock_message_caps,
    unlock_message_caps,
)
from support.api.sessions import start_session
from support.db.messages import load_messages
from support.obs.diagnostic import proxy_diagnostic_line
from support.seed.build import STORE_NOW

logger = logging.getLogger(__name__)
router = APIRouter()

# The first key of every advisory lock this app takes on a conversation (decision 9).
TURN_LOCK = 6
NO_CUSTOMER = "No such customer."
STILL_ANSWERING = "Still answering your last message. Wait for the reply, then send again."
LIMIT_REACHED = "Demo limit reached, try again tomorrow."


@router.get("/health")
def health(conn: Conn) -> Health:
    """Ready only when the database answers: the wake screen polls this (D13)."""
    conn.execute("SELECT 1")
    return Health(status="ok")


@router.get("/customers")
def customers(conn: Conn) -> list[Customer]:
    rows = conn.execute("SELECT id, full_name FROM store.customers ORDER BY id").fetchall()
    return [Customer(id=row[0], name=row[1]) for row in rows]


@router.post(
    "/sessions",
    responses={404: {"description": NO_CUSTOMER}, 429: {"description": LIMIT_REACHED}},
)
def new_session(
    body: SessionRequest, request: Request, conn: Conn, settings: Settings
) -> SessionResponse:
    """The picker's choice is the only customer_id the API ever accepts (D7, D11)."""
    row = conn.execute(
        "SELECT full_name FROM store.customers WHERE id = %s", (body.customer_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, NO_CUSTOMER)
    peer = request.client.host if request.client else ""
    address, source = visitor_address(
        request.headers,
        peer,
        trust_cf=settings.trust_cf_connecting_ip,
        trusted_hops=settings.trusted_proxy_hops,
    )
    if source == "unidentified":  # fail closed (D24): one shared count, no address logged
        logger.warning(
            "visitor address: CF-Connecting-IP missing or invalid; using the shared"
            " unidentified count"
        )
    ip_hash = hash_ip(address, settings.ip_hash_key)  # never the raw address (D13)
    if settings.proxy_diagnostic:  # one short checking window only (D23)
        logger.info(
            "%s",
            proxy_diagnostic_line(
                request.headers, peer, settings.ip_hash_key, chosen_hash=ip_hash, source=source
            ),
        )
    try:
        token = start_session(
            conn,
            body.customer_id,
            architecture=settings.architecture,
            ip_hash=ip_hash,
            now=STORE_NOW,
            caps=settings.caps,
        )
    except CapReached as reached:
        logger.info("session cap reached: %s", reached.cap)  # the cap's name only
        raise HTTPException(429, LIMIT_REACHED) from None
    except LookupError:  # a reset between the two statements
        raise HTTPException(404, NO_CUSTOMER) from None
    return SessionResponse(token=token, customer_name=row[0])


@router.get("/chat", responses={401: {"description": "Unknown session"}})
def history(session: CurrentSession, conn: Conn) -> History:
    _, conversation_id = session
    handoff = open_handoff(conn, conversation_id)
    return History(
        messages=visible_messages(conn, conversation_id),
        handoff_id=handoff,
        closed=handoff is not None,
    )


def visible_messages(conn: psycopg.Connection, conversation_id: int) -> list[HistoryMessage]:
    """Each turn's customer message and its last reply with text, the rule the grader uses.
    Tool rows, the router's label and a reply's earlier drafts are not shown."""
    messages: list[HistoryMessage] = []
    for row in load_messages(conn, conversation_id):
        if row.role == "user":
            messages.append(HistoryMessage(role="customer", text=row.content))
        elif row.role == "assistant" and row.content.strip() and messages:
            reply = HistoryMessage(role="agent", text=row.content)
            if messages[-1].role == "agent":
                messages[-1] = reply
            else:
                messages.append(reply)
    return messages


@router.post(
    "/chat",
    responses={
        401: {"description": "Unknown session"},
        409: {"description": STILL_ANSWERING},
        429: {"description": LIMIT_REACHED},
    },
)
def chat(
    body: ChatRequest,
    session: CurrentSession,
    conn: Conn,
    client: Client,
    settings: Settings,
) -> ChatResponse:
    customer_id, conversation_id = session
    if not _try_lock(conn, conversation_id):
        raise HTTPException(409, STILL_ANSWERING)
    # The caps' check and the customer's saved message happen under one lock, so
    # simultaneous messages can't all pass a per-IP or total cap (D25). run_turn calls
    # release() once the message is saved, before the model runs; finally covers a 429 or
    # an error before that. The flag makes it one unlock, on this request's connection.
    held = False

    def release() -> None:
        nonlocal held
        if held:
            held = False
            unlock_message_caps(conn)

    try:
        lock_message_caps(conn)
        held = True
        if _over_a_cap(conn, conversation_id, settings):
            raise HTTPException(429, LIMIT_REACHED)
        reply: str
        outcome: Outcome
        try:
            result = run_turn(
                conn,
                client,
                conversation_id=conversation_id,
                customer_id=customer_id,
                text=body.text,
                now=STORE_NOW,
                on_saved=release,
            )
            reply, outcome = result.reply, result.outcome
        except Exception as exc:
            # The type and the conversation only: never the message, the token or an
            # address (M4 carry-forward).
            logger.warning(
                "run_turn raised %s in conversation %s", type(exc).__name__, conversation_id
            )
            reply, outcome = FIXED_REPLIES["provider_error"], "provider_error"
        handoff = open_handoff(conn, conversation_id)
    finally:
        release()
        _unlock(conn, conversation_id)
    return ChatResponse(
        reply=reply, outcome=outcome, handoff_id=handoff, closed=handoff is not None
    )


def _over_a_cap(conn: psycopg.Connection, conversation_id: int, settings: Settings) -> bool:
    """The per-IP count uses the address hashed when the session started (decision 7)."""
    row = conn.execute(
        "SELECT ip_hash FROM log.conversations WHERE id = %s", (conversation_id,)
    ).fetchone()
    ip_hash = "" if row is None or row[0] is None else str(row[0])
    reached = check_caps(conn, conversation_id=conversation_id, ip_hash=ip_hash, caps=settings.caps)
    if reached is not None:
        logger.info("cap reached: %s, conversation %s", reached, conversation_id)
    return reached is not None


def _try_lock(conn: psycopg.Connection, conversation_id: int) -> bool:
    """One turn at a time per conversation (decision 9). A session lock on this request's
    connection: if the process dies, the connection closes and the lock goes with it."""
    row = conn.execute(
        "SELECT pg_try_advisory_lock(%s::int, %s::int)", (TURN_LOCK, conversation_id)
    ).fetchone()
    return bool(row and row[0])


def _unlock(conn: psycopg.Connection, conversation_id: int) -> None:
    conn.execute("SELECT pg_advisory_unlock(%s::int, %s::int)", (TURN_LOCK, conversation_id))
