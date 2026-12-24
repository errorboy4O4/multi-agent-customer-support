"""A resent message is saved and answered once, and the page can tell a reply that is still
being written from one that never came (22 Dec 2026 re-review; D28)."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import psycopg
import pytest
from api_helpers import chat_client, settings_for, start
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import tool_call

from support.api.app import create_app
from support.api.customer import ALREADY_RECEIVED
from support.api.settings import Caps
from support.auth.tokens import token_hash
from support.db.conversations import Architecture
from support.db.messages import MessageRow, append_message

pytestmark = pytest.mark.db
# Its own hash key, so these sessions don't use up the per-IP caps the other files count.
KEY = "message-id-tests"


@pytest.fixture
def api(db: psycopg.Connection, fresh_db: str, model: ScriptedChatModel) -> Iterator[TestClient]:
    with TestClient(create_app(settings_for(fresh_db, ip_key=KEY), chat_client(model))) as client:
        yield client


def _conversation(db: psycopg.Connection, headers: dict[str, str]) -> int:
    row = db.execute(
        "SELECT conversation_id FROM store.sessions WHERE token_hash = %s",
        (token_hash(headers["X-Session-Token"]),),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _send(api: TestClient, headers: dict[str, str], text: str, message_id: str):
    return api.post("/api/chat", headers=headers, json={"text": text, "message_id": message_id})


def _history(api: TestClient, headers: dict[str, str]) -> dict:
    response = api.get("/api/chat", headers=headers)
    assert response.status_code == 200
    return response.json()


def test_a_retry_after_the_original_arrived_late_is_not_sent_again(
    api: TestClient, model: ScriptedChatModel
) -> None:
    # The re-review's sequence. The customer sends and the connection fails; the page reads
    # the conversation and finds nothing; then the original arrives; then Retry sends it again.
    headers = start(api)
    message_id = str(uuid.uuid4())
    assert _history(api, headers)["messages"] == []
    model.replies.extend([AIMessage("refunds"), AIMessage("Submitted for approval.")])
    late = _send(api, headers, "yes", message_id)  # the original
    assert late.status_code == 200
    reply = late.json()
    calls = len(model.calls)
    retry = _send(api, headers, "yes", message_id)
    assert (retry.status_code, retry.json()["detail"]) == (409, ALREADY_RECEIVED)
    assert len(model.calls) == calls  # no second turn, so no tool runs twice
    assert _history(api, headers)["messages"] == [
        {"role": "customer", "text": "yes", "message_id": message_id, "reply_id": None},
        {
            "role": "agent",
            "text": reply["reply"],
            "message_id": None,
            "reply_id": reply["reply_id"],
        },
    ]


def test_the_same_words_with_a_new_id_are_a_new_message(
    api: TestClient, model: ScriptedChatModel
) -> None:
    headers = start(api)
    for _ in range(2):
        model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
        assert _send(api, headers, "yes", str(uuid.uuid4())).status_code == 200
    assert len(_history(api, headers)["messages"]) == 4


def test_an_id_counts_only_in_its_own_conversation(
    api: TestClient, model: ScriptedChatModel
) -> None:
    message_id = str(uuid.uuid4())
    for customer in (1, 2):
        model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
        assert _send(api, start(api, customer), "Hello", message_id).status_code == 200


def test_a_resend_at_the_cap_is_already_received_not_refused(
    db: psycopg.Connection, fresh_db: str, model: ScriptedChatModel
) -> None:
    # "Demo limit reached" would say the message wasn't taken, but it was.
    message_id = str(uuid.uuid4())
    settings = settings_for(fresh_db, Caps(per_session=1), KEY)
    with TestClient(create_app(settings, chat_client(model))) as api:
        headers = start(api)
        model.replies.extend([AIMessage("orders"), AIMessage("Hi.")])
        assert _send(api, headers, "Hello", message_id).status_code == 200
        assert _send(api, headers, "Hello", str(uuid.uuid4())).status_code == 429
        assert _send(api, headers, "Hello", message_id).status_code == 409


def test_a_malformed_id_is_422(api: TestClient, model: ScriptedChatModel) -> None:
    assert _send(api, start(api), "Hello", "not-a-uuid").status_code == 422
    assert model.calls == []


def test_the_database_refuses_a_second_row_with_the_same_id(
    api: TestClient, db: psycopg.Connection
) -> None:
    conversation = _conversation(db, start(api))
    row = MessageRow("user", "Hello", client_message_id=uuid.uuid4())
    append_message(db, conversation, row)
    with pytest.raises(psycopg.errors.UniqueViolation):
        append_message(db, conversation, row)


def test_history_says_a_reply_is_being_written_only_while_a_turn_runs(
    api: TestClient, db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    headers = start(api)
    conversation = _conversation(db, headers)
    append_message(db, conversation, MessageRow("user", "Hello"))
    db2.execute("SELECT pg_advisory_lock(6, %s::int)", (conversation,))  # its turn is running
    try:
        during = _history(api, headers)
    finally:
        db2.execute("SELECT pg_advisory_unlock(6, %s::int)", (conversation,))
    assert (during["answering"], during["messages"][-1]["role"]) == (True, "customer")
    assert _history(api, headers)["answering"] is False


def test_another_conversations_turn_is_not_this_ones(
    api: TestClient, db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    mine, other = start(api), _conversation(db, start(api))
    db2.execute("SELECT pg_advisory_lock(6, %s::int)", (other,))
    try:
        assert _history(api, mine)["answering"] is False
    finally:
        db2.execute("SELECT pg_advisory_unlock(6, %s::int)", (other,))


def test_a_turn_that_crashed_is_not_still_being_answered(
    api: TestClient, model: ScriptedChatModel
) -> None:
    # The customer's message is saved but no reply is, so waiting would never help.
    headers = start(api)
    model.replies.append(ValueError("not a provider error"))
    assert _send(api, headers, "Hello", str(uuid.uuid4())).status_code == 200
    history = _history(api, headers)
    assert (history["messages"][-1]["role"], history["answering"]) == ("customer", False)


# --- a yes answers the reply that was on screen when it was written (D34) --------------------

TEE = {"order_id": "ORD-1002", "item_ids": ["ITM-1002-1"]}
POLO = {"order_id": "ORD-1022", "item_id": "ITM-1022-1", "new_size": "XL"}


def _call(name: str, args: dict[str, Any]) -> AIMessage:
    return AIMessage("", tool_calls=[tool_call(name=name, args=args, id=None)])


class Page:
    """The chat page: it sends each message with the last reply it shows, and keeps a message
    that failed, so Retry sends the same one."""

    def __init__(self, api: TestClient, model: ScriptedChatModel, architecture: str) -> None:
        self.api, self.model, self.router = api, model, architecture == "router"
        self.headers = start(api, 2)
        self.last_reply: int | None = None

    def write(self, text: str) -> dict[str, Any]:
        return {"text": text, "message_id": str(uuid.uuid4()), "in_reply_to": self.last_reply}

    def deliver(self, message: dict[str, Any], *replies: AIMessage) -> str:
        first = [AIMessage("refunds")] if self.router else []
        self.model.replies[:] = [*first, *replies]
        answer = self.api.post("/api/chat", headers=self.headers, json=message)
        assert answer.status_code == 200, answer.text
        self.last_reply = answer.json()["reply_id"]
        return answer.json()["reply"]


@pytest.fixture(params=["single", "router"])
def page(
    request: pytest.FixtureRequest,
    db: psycopg.Connection,
    fresh_db: str,
    model: ScriptedChatModel,
) -> Iterator[Page]:
    architecture: Architecture = request.param
    settings = replace(settings_for(fresh_db, ip_key=KEY), architecture=architecture)
    with TestClient(create_app(settings, chat_client(model))) as client:
        yield Page(client, model, architecture)


def _made(db: psycopg.Connection) -> tuple[int, int]:
    row = db.execute(
        "SELECT (SELECT count(*) FROM store.refund_requests WHERE order_id = 'ORD-1002'),"
        " (SELECT count(*) FROM store.exchanges WHERE order_id = 'ORD-1022')"
    ).fetchone()
    assert row is not None
    return row[0], row[1]


def test_retrying_an_old_yes_does_not_answer_a_newer_question(
    page: Page, db: psycopg.Connection
) -> None:
    refund, exchange = (
        _call("request_refund", TEE | {"reason": "x"}),
        _call("request_exchange", POLO),
    )
    page.deliver(page.write("Refund the tee from ORD-1002"), refund)
    lost = page.write("Yes")  # the connection fails, so the server never sees this one
    asked = page.deliver(page.write("Can I swap the striped polo from ORD-1022 for XL?"), exchange)
    assert "Exchange Striped Polo Tee (M)" in asked
    again = page.deliver(lost, exchange, AIMessage("Booked!"))  # Retry
    assert again == asked  # asked again, as nothing was agreed to
    assert _made(db) == (0, 0)
    page.deliver(page.write("Yes"), exchange, AIMessage("Booked!"))
    assert _made(db) == (0, 1)


def test_a_yes_from_a_page_that_names_no_reply_is_not_consent(
    page: Page, db: psycopg.Connection
) -> None:
    exchange = _call("request_exchange", POLO)
    page.deliver(page.write("Can I swap the striped polo from ORD-1022 for XL?"), exchange)
    unbound = page.write("Yes")
    del unbound["in_reply_to"]
    page.deliver(unbound, exchange, AIMessage("Booked!"))
    assert _made(db) == (0, 0)


def test_a_direct_request_needs_no_earlier_reply(page: Page, db: psycopg.Connection) -> None:
    exchange = _call("request_exchange", POLO)
    direct = page.write("Please exchange the striped polo from ORD-1022 for size XL.")
    page.deliver(page.write("Hi"), AIMessage("Hello!"))
    page.deliver(direct, exchange, AIMessage("Booked!"))  # a Retry, after another message
    assert _made(db) == (0, 1)


def test_a_reply_id_that_postgres_cannot_hold_is_422(
    api: TestClient, model: ScriptedChatModel
) -> None:
    body = {"text": "Hello", "in_reply_to": 2**63}
    assert api.post("/api/chat", headers=start(api), json=body).status_code == 422
    assert model.calls == []


def test_the_reply_id_in_the_answer_is_the_one_in_the_history(page: Page) -> None:
    page.deliver(page.write("Hi"), AIMessage("Hello!"))
    assert _history(page.api, page.headers)["messages"][-1]["reply_id"] == page.last_reply
