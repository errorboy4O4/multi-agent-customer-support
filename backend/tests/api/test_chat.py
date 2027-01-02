"""Health, the picker, sessions and chat (M6 plan, Task 2; Review Focus 1-3)."""

import json
from collections.abc import Iterator

import psycopg
import pytest
from api_helpers import IP_KEY, ORIGIN, chat_client, settings_for, start
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import tool_call

from support.agents.nodes import FIXED_REPLIES
from support.api.app import MAX_BODY_BYTES, create_app
from support.api.models import MAX_MESSAGE_LENGTH
from support.api.quota import hash_ip
from support.auth.tokens import token_hash
from support.db.reset import reset_store

pytestmark = pytest.mark.db


def _conversation(db: psycopg.Connection, headers: dict[str, str]) -> int:
    row = db.execute(
        "SELECT conversation_id FROM store.sessions WHERE token_hash = %s",
        (token_hash(headers["X-Session-Token"]),),
    ).fetchone()
    assert row is not None and row[0] is not None
    return int(row[0])


def _message_count(db: psycopg.Connection) -> int:
    row = db.execute("SELECT count(*) FROM log.messages").fetchone()
    assert row is not None
    return int(row[0])


def _say(api: TestClient, headers: dict[str, str], text: str) -> dict:
    response = api.post("/api/chat", headers=headers, json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def test_health_checks_the_database(api: TestClient, model: ScriptedChatModel) -> None:
    assert api.get("/api/health").json() == {"status": "ok"}
    # Port 1 refuses at once: the database is down, so the API isn't ready either.
    down = settings_for("postgresql://support:support@127.0.0.1:1/support_test")
    with TestClient(create_app(down, chat_client(model))) as client:
        response = client.get("/api/health")
    assert response.status_code == 503
    assert "127.0.0.1" not in response.text  # never the connection string


def test_customers_lists_every_seeded_customer(api: TestClient, db: psycopg.Connection) -> None:
    rows = db.execute("SELECT id, full_name FROM store.customers ORDER BY id").fetchall()
    assert api.get("/api/customers").json() == [{"id": i, "name": n} for i, n in rows]


def test_session_then_chat_runs_a_turn_for_that_customer(
    api: TestClient, db: psycopg.Connection, model: ScriptedChatModel
) -> None:
    response = api.post("/api/sessions", json={"customer_id": 2})
    assert response.status_code == 200
    name = db.execute("SELECT full_name FROM store.customers WHERE id = 2").fetchone()
    assert name is not None and response.json()["customer_name"] == name[0]
    headers = {"X-Session-Token": response.json()["token"]}
    model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
    body = _say(api, headers, "Hello")
    assert isinstance(body.pop("reply_id"), int)
    assert body == {"reply": "Hi.", "outcome": "replied", "handoff_id": None, "closed": False}
    conversation = _conversation(db, headers)
    row = db.execute(
        "SELECT customer_id, architecture, ip_hash, run_id, test_id FROM log.conversations"
        " WHERE id = %s",
        (conversation,),
    ).fetchone()
    assert row == (2, "router", hash_ip("testclient", IP_KEY), None, None)


def test_raw_address_is_never_stored(
    api: TestClient, db: psycopg.Connection, model: ScriptedChatModel
) -> None:
    headers = start(api)
    model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
    _say(api, headers, "Hello")
    for table in ("log.conversations", "log.messages", "store.sessions"):
        rows = db.execute(f"SELECT row_to_json(t)::text FROM {table} t").fetchall()  # type: ignore[arg-type]
        assert rows and not any("testclient" in r[0] for r in rows), table


def test_chat_without_a_token_is_401(api: TestClient, model: ScriptedChatModel) -> None:
    assert api.post("/api/chat", json={"text": "Hello"}).status_code == 401
    bad = {"X-Session-Token": "not-a-token"}
    assert api.post("/api/chat", headers=bad, json={"text": "Hello"}).status_code == 401
    assert api.get("/api/chat", headers=bad).status_code == 401
    assert model.calls == []


def test_token_from_before_a_reset_is_401(
    api: TestClient, db: psycopg.Connection, model: ScriptedChatModel
) -> None:
    headers = start(api)
    reset_store(db)  # the demo was reseeded while the tab stayed open
    response = api.post("/api/chat", headers=headers, json={"text": "Hello"})
    assert response.status_code == 401
    assert api.get("/api/chat", headers=headers).status_code == 401
    assert model.calls == []


def test_unknown_customer_is_404(api: TestClient, db: psycopg.Connection) -> None:
    assert api.post("/api/sessions", json={"customer_id": 9999}).status_code == 404
    rows = db.execute("SELECT count(*) FROM store.sessions").fetchone()
    assert rows == (0,)


@pytest.mark.parametrize("text", ["a\x00b", "\ud800", "x" * 1001, "   \n"])
def test_unstorable_or_long_text_is_422_and_saves_nothing(
    api: TestClient, db: psycopg.Connection, model: ScriptedChatModel, text: str
) -> None:
    headers = start(api)
    before = _message_count(db)
    # ensure_ascii writes the NUL and the lone surrogate as \u escapes, as a browser would.
    body = json.dumps({"text": text}, ensure_ascii=True)
    response = api.post(
        "/api/chat", headers={**headers, "Content-Type": "application/json"}, content=body
    )
    assert response.status_code == 422
    assert '"input"' not in response.text  # the text never comes back
    assert model.calls == []
    assert _message_count(db) == before


def test_a_thousand_characters_is_allowed(api: TestClient, model: ScriptedChatModel) -> None:
    headers = start(api)
    model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
    assert _say(api, headers, "x" * 1000)["reply"] == "Hi."


def test_second_message_during_a_turn_is_409(
    api: TestClient, db: psycopg.Connection, db2: psycopg.Connection, model: ScriptedChatModel
) -> None:
    headers = start(api)
    conversation = _conversation(db, headers)
    before = _message_count(db)
    db2.execute("SELECT pg_advisory_lock(6, %s::int)", (conversation,))  # a turn is running
    try:
        response = api.post("/api/chat", headers=headers, json={"text": "Hello"})
    finally:
        db2.execute("SELECT pg_advisory_unlock(6, %s::int)", (conversation,))
    assert response.status_code == 409
    assert model.calls == []
    assert _message_count(db) == before
    model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
    assert _say(api, headers, "Hello")["reply"] == "Hi."  # the lock was released


@pytest.mark.parametrize("error", [RuntimeError, psycopg.OperationalError])
def test_failed_save_returns_an_error_and_the_same_message_can_be_retried(
    api: TestClient,
    model: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
    error: type[Exception],
) -> None:
    headers = start(api)
    body = {"text": "Hello", "message_id": "7754c558-9556-40af-a402-0715a64d01cb"}

    def fail_save(*args: object, **kwargs: object) -> None:
        raise error("private database details")

    with monkeypatch.context() as patch:
        patch.setattr("support.agents.turn.append_message", fail_save)
        failed = api.post("/api/chat", headers=headers, json=body)
    assert failed.status_code == 503
    assert "private database details" not in failed.text
    assert model.calls == []
    history = api.get("/api/chat", headers=headers).json()
    assert history["messages"] == [] and not history["answering"]

    model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
    retry = api.post("/api/chat", headers=headers, json=body)
    assert retry.status_code == 200 and retry.json()["reply"] == "Hi."
    messages = api.get("/api/chat", headers=headers).json()["messages"]
    assert [m["message_id"] for m in messages] == [body["message_id"], None]


def test_run_turn_exception_becomes_the_fixed_reply(
    api: TestClient, model: ScriptedChatModel
) -> None:
    headers = start(api)
    model.replies.append(ValueError("not a provider error"))
    body = _say(api, headers, "Hello")
    assert (body["outcome"], body["reply"]) == ("provider_error", FIXED_REPLIES["provider_error"])
    assert "not a provider error" not in json.dumps(body)


def test_history_shows_each_turns_last_reply(api: TestClient, model: ScriptedChatModel) -> None:
    headers = start(api)
    # A model may write text alongside its tool call: only the turn's last reply is shown.
    lookup = AIMessage(
        content="Let me check that.",
        tool_calls=[tool_call(name="get_order", args={"order_id": "ORD-1001"}, id="c1")],
    )
    model.replies.extend([AIMessage("orders"), lookup, AIMessage("It's on its way.")])
    _say(api, headers, "Where is ORD-1001?")
    model.replies.extend([AIMessage("orders"), AIMessage("Anything else?")])
    _say(api, headers, "Thanks")
    history = api.get("/api/chat", headers=headers).json()
    assert [type(m.pop("reply_id")) for m in history["messages"]] == [type(None), int] * 2
    assert history == {
        "messages": [
            {"role": "customer", "text": "Where is ORD-1001?", "message_id": None},
            {"role": "agent", "text": "It's on its way.", "message_id": None},
            {"role": "customer", "text": "Thanks", "message_id": None},
            {"role": "agent", "text": "Anything else?", "message_id": None},
        ],
        "answering": False,
        "handoff_id": None,
        "closed": False,
    }


def test_after_a_handoff_the_chat_is_closed(api: TestClient, model: ScriptedChatModel) -> None:
    headers = start(api)
    model.replies.append(AIMessage("human_requested"))
    body = _say(api, headers, "I want a person")
    assert (body["outcome"], body["handoff_id"], body["closed"]) == ("handoff", "HO-1", True)
    history = api.get("/api/chat", headers=headers).json()
    assert (history["handoff_id"], history["closed"]) == ("HO-1", True)
    after = _say(api, headers, "Hello?")  # no model call: the agent has stopped
    assert (after["outcome"], after["closed"]) == ("closed", True)
    assert len(model.calls) == 1


def test_a_customer_id_in_the_chat_body_is_refused(
    api: TestClient, model: ScriptedChatModel
) -> None:
    # The customer comes only from the token (D11 tightening 1): a body can't name one.
    headers = start(api, customer_id=1)
    response = api.post("/api/chat", headers=headers, json={"text": "Hi", "customer_id": 2})
    assert response.status_code == 422
    assert model.calls == []


def test_cors_allows_only_the_frontend_origin(api: TestClient) -> None:
    def preflight(origin: str) -> dict[str, str]:
        response = api.options(
            "/api/chat",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-session-token",
            },
        )
        return dict(response.headers)

    assert preflight(ORIGIN).get("access-control-allow-origin") == ORIGIN
    assert "access-control-allow-origin" not in preflight("https://elsewhere.example.test")


@pytest.mark.parametrize("path", ["/api/sessions", "/api/chat", "/api/staff/login"])
@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "streamed"])
def test_a_body_over_the_limit_is_refused(api: TestClient, path: str, declared: bool) -> None:
    # No token: anyone can send this, and the free server has 512 MB of memory.
    def chunks() -> Iterator[bytes]:  # no Content-Length, so the server has to count
        yield b"a" * MAX_BODY_BYTES
        yield b"a"

    headers = {"Content-Type": "application/json"}
    body = b"a" * (MAX_BODY_BYTES + 1) if declared else chunks()
    response = api.post(path, content=body, headers=headers)
    assert response.status_code == 413


def test_the_longest_allowed_message_fits_the_body_limit(
    api: TestClient, model: ScriptedChatModel
) -> None:
    headers = start(api)
    model.replies.extend([AIMessage("orders"), AIMessage("Thanks.")])
    # json.dumps escapes each emoji to 12 bytes, the largest a character can be.
    body = json.dumps({"text": "\U0001f600" * MAX_MESSAGE_LENGTH})
    response = api.post(
        "/api/chat", content=body, headers={**headers, "Content-Type": "application/json"}
    )
    assert response.status_code == 200
