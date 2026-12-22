"""run_turn: one customer turn, from the ownership check to the logged reply (D6, D14;
M4 plan, Task 5).

Postgres plus ScriptedChatModel; no network (D12).
"""

import json
from typing import Any

import groq
import httpx
import psycopg
import pytest
from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.messages.tool import tool_call
from psycopg import sql

from support.agents import nodes
from support.agents.memory import to_messages
from support.agents.nodes import FIXED_REPLIES
from support.agents.spec import FALLBACK_SCOPE_RULE, load_prompt
from support.agents.turn import TurnResult, run_turn
from support.db.conversations import Architecture, create_conversation
from support.db.messages import load_messages
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.seed.build import STORE_NOW

pytestmark = pytest.mark.db

CUSTOMER = 1
GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")
REQUEST = httpx.Request("POST", "https://api.example.test/v1/chat")
ARCHITECTURES: list[Architecture] = ["router", "single"]


def _client(replies: list[Any]) -> tuple[ChatClient, ScriptedChatModel]:
    model = ScriptedChatModel(replies=replies)
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    return ChatClient(cfg, model_factory=lambda _: model), model


def _turn(
    db: psycopg.Connection, client: ChatClient, conversation: int, text: str, customer: int = 1
) -> TurnResult:
    return run_turn(
        db, client, conversation_id=conversation, customer_id=customer, text=text, now=STORE_NOW
    )


def _lookup(order_id: str = "ORD-1001", call_id: str = "c1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[tool_call(name="get_order", args={"order_id": order_id}, id=call_id)],
    )


def _rate_limited() -> groq.RateLimitError:
    return groq.RateLimitError(
        "slow down", response=httpx.Response(429, request=REQUEST), body=None
    )


def _count(conn: psycopg.Connection, table: str, conversation: int) -> int:
    query = sql.SQL("SELECT count(*) FROM log.{} WHERE conversation_id = %s")
    row = conn.execute(query.format(sql.Identifier(table)), (conversation,)).fetchone()
    assert row is not None
    return int(row[0])


def _every_call_answered(messages: list[BaseMessage]) -> None:
    """What a provider checks before it accepts a history (M1 review item 3)."""
    open_ids: list[str | None] = []
    for m in messages:
        if isinstance(m, AIMessage):
            assert open_ids == [], "an earlier call was never answered"
            open_ids = [c["id"] for c in m.tool_calls]
        elif isinstance(m, ToolMessage):
            open_ids.remove(m.tool_call_id)
    assert open_ids == []


def test_history_is_reloaded_next_turn(db: psycopg.Connection) -> None:
    client, model = _client(
        [_lookup(call_id="look-1"), AIMessage("It's on its way."), AIMessage("You're welcome.")]
    )
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    _turn(db, client, conversation, "Where is ORD-1001?")
    _turn(db, client, conversation, "Thanks")
    seen = model.calls[2].messages[1:]
    calls = [c for m in seen if isinstance(m, AIMessage) for c in m.tool_calls]
    assert [(c["name"], c["args"], c["id"]) for c in calls] == [
        ("get_order", {"order_id": "ORD-1001"}, "look-1")
    ]
    results = [m for m in seen if isinstance(m, ToolMessage)]
    assert [(m.tool_call_id, m.name) for m in results] == [("look-1", "get_order")]
    assert '"status"' in results[0].text
    _every_call_answered(seen)


def test_provider_error_keeps_the_turns_tool_results(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    client, model = _client([_lookup(), _rate_limited(), AIMessage("It's on its way.")])
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    first = _turn(db, client, conversation, "Where is ORD-1001?")
    assert (first.outcome, first.reply) == ("provider_error", FIXED_REPLIES["provider_error"])
    assert [r.role for r in load_messages(db2, conversation)] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    _turn(db, client, conversation, "Hello?")
    seen = model.calls[2].messages
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "c1" for m in seen)
    _every_call_answered(seen[1:])


@pytest.mark.parametrize("architecture", ARCHITECTURES)
def test_turn_refuses_another_customers_conversation(
    db: psycopg.Connection, architecture: Architecture
) -> None:
    client, model = _client([AIMessage("orders"), AIMessage("Hi.")])
    theirs = create_conversation(db, 2, architecture=architecture)
    with pytest.raises(PermissionError):
        _turn(db, client, theirs, "Show me this conversation's orders", customer=CUSTOMER)
    missing = theirs + 1000
    with pytest.raises(PermissionError):
        _turn(db, client, missing, "Hello", customer=CUSTOMER)
    assert model.calls == []
    assert _count(db, "messages", theirs) == 0


@pytest.mark.parametrize("text", ["", "   \n\t"])
def test_blank_message_is_refused(db: psycopg.Connection, text: str) -> None:
    client, model = _client([AIMessage("orders"), AIMessage("Hi.")])
    conversation = create_conversation(db, CUSTOMER, architecture="router")
    with pytest.raises(ValueError, match="blank"):
        _turn(db, client, conversation, text)
    assert model.calls == []
    assert _count(db, "messages", conversation) == 0


def test_conversation_without_an_architecture_is_refused(db: psycopg.Connection) -> None:
    client, model = _client([AIMessage("Hi.")])
    conversation = create_conversation(db, CUSTOMER)
    with pytest.raises(ValueError, match="architecture"):
        _turn(db, client, conversation, "Hello")
    assert model.calls == []
    assert _count(db, "messages", conversation) == 0


def test_run_turn_refuses_a_connection_in_a_transaction(db: psycopg.Connection) -> None:
    # Its tools need an idle autocommit connection; check before anything is saved (M4
    # review Minor 1, M6 plan Task 1).
    client, model = _client([AIMessage("orders"), AIMessage("Hi.")])
    conversation = create_conversation(db, CUSTOMER, architecture="router")
    db.autocommit = False
    try:
        with pytest.raises(RuntimeError, match="autocommit"):
            _turn(db, client, conversation, "Hello")
    finally:
        db.rollback()
        db.autocommit = True
    assert model.calls == []
    assert _count(db, "messages", conversation) == 0


@pytest.mark.parametrize("architecture", ARCHITECTURES)
def test_two_failed_hands_off_on_the_third_turn(
    db: psycopg.Connection, db2: psycopg.Connection, architecture: Architecture
) -> None:
    route = [AIMessage("orders")] if architecture == "router" else []
    failed_turn = [*route, _lookup("ORD-9999"), AIMessage("I can't find that order.")]
    forced = AIMessage(
        content="",
        tool_calls=[
            tool_call(
                name="create_handoff",
                args={"reason": "angry", "summary": "Two orders not found."},
                id="h1",
            )
        ],
    )
    client, model = _client([*failed_turn, *failed_turn, forced])
    conversation = create_conversation(db, CUSTOMER, architecture=architecture)
    results = [_turn(db, client, conversation, f"Where is ORD-9999? ({n})") for n in (1, 2, 3)]
    assert [(r.turn, r.outcome) for r in results] == [
        (1, "replied"),
        (2, "replied"),
        (3, "handoff"),
    ]
    handoff = db2.execute(
        "SELECT id, reason, summary FROM store.handoffs WHERE conversation_id = %s",
        (conversation,),
    ).fetchall()
    assert [(r[1], r[2]) for r in handoff] == [("two_failed", "Two orders not found.")]
    handoff_id = f"HO-{handoff[0][0]}"
    assert results[2].reply == FIXED_REPLIES["two_failed"].format(handoff_id=handoff_id)
    assert results[2].agent == "gate"
    assert model.calls[-1].tool_choice == "create_handoff"

    calls_before = len(model.calls)
    fourth = _turn(db, client, conversation, "Hello? Anyone?")
    assert (fourth.turn, fourth.outcome, fourth.agent) == (4, "closed", "gate")
    assert fourth.reply == FIXED_REPLIES["closed"].format(handoff_id=handoff_id)
    assert len(model.calls) == calls_before


def test_recursion_limit_backstop(
    db: psycopg.Connection, db2: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A bug in the edges is simulated by lifting the per-agent cap above the recursion limit.
    monkeypatch.setattr(nodes, "MAX_MODEL_CALLS_PER_TURN", 100)
    loop = [
        AIMessage(content="", tool_calls=[tool_call(name="list_my_orders", args={}, id=f"l{i}")])
        for i in range(nodes.RECURSION_LIMIT * 2)
    ]
    client, _ = _client(loop)
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    result = _turn(db, client, conversation, "List my orders")
    assert (result.outcome, result.reply) == ("step_limit", FIXED_REPLIES["step_limit"])
    assert result.agent == "single"
    rows = load_messages(db2, conversation)
    assert (rows[-1].role, rows[-1].content, rows[-1].agent) == (
        "assistant",
        FIXED_REPLIES["step_limit"],
        "single",
    )
    _every_call_answered(to_messages(rows))  # the next turn's history is still valid


def test_crash_between_a_call_and_its_result_does_not_break_the_next_turn(
    db: psycopg.Connection, db2: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # M4 review, Important 1: the call is saved, then the process dies before its result.
    client, model = _client([_lookup(call_id="look-1"), AIMessage("Sorry about that.")])
    conversation = create_conversation(db, CUSTOMER, architecture="single")

    def crash(*_: Any, **__: Any) -> dict[str, Any]:
        raise RuntimeError("the connection dropped")

    with monkeypatch.context() as patch:
        patch.setattr(nodes, "run_tool", crash)
        with pytest.raises(RuntimeError):
            _turn(db, client, conversation, "Where is ORD-1001?")
    second = _turn(db, client, conversation, "Hello?")
    assert (second.outcome, second.reply) == ("replied", "Sorry about that.")
    _every_call_answered(model.calls[1].messages[1:])
    rows = load_messages(db2, conversation)
    assert [(r.role, r.tool_call_id, r.agent) for r in rows] == [
        ("user", None, None),
        ("assistant", None, "single"),
        ("tool", "look-1", "single"),  # answered before the next customer message
        ("user", None, None),
        ("assistant", None, "single"),
    ]
    assert json.loads(rows[2].content) == {"error": "not_run"}


def test_forced_handoff_falls_back_to_code_when_the_model_call_raises(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    # M4 review, Important 1: the safety net to a human can't depend on the provider.
    failed_turn = [_lookup("ORD-9999"), AIMessage("I can't find that order.")]
    bad_request = groq.BadRequestError(
        "bad request", response=httpx.Response(400, request=REQUEST), body=None
    )
    client, _ = _client([*failed_turn, *failed_turn, bad_request])
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    results = [_turn(db, client, conversation, f"Where is ORD-9999? ({n})") for n in (1, 2, 3)]
    assert (results[2].outcome, results[2].agent) == ("handoff", "gate")
    handoff = db2.execute(
        "SELECT id, reason FROM store.handoffs WHERE conversation_id = %s", (conversation,)
    ).fetchall()
    assert [r[1] for r in handoff] == ["two_failed"]
    assert results[2].reply == FIXED_REPLIES["two_failed"].format(handoff_id=f"HO-{handoff[0][0]}")


def test_forced_handoff_still_raises_a_database_error(db: psycopg.Connection) -> None:
    # Only provider failures fall back: a request that couldn't be logged must not pass.
    failed_turn = [_lookup("ORD-9999"), AIMessage("I can't find that order.")]
    lost = psycopg.OperationalError("the connection dropped")
    client, _ = _client([*failed_turn, *failed_turn, lost])
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    for n in (1, 2):
        _turn(db, client, conversation, f"Where is ORD-9999? ({n})")
    with pytest.raises(psycopg.OperationalError):
        _turn(db, client, conversation, "Where is ORD-9999? (3)")
    assert _count(db, "messages", conversation) > 0  # sanity: the earlier turns were saved
    handoffs = db.execute(
        "SELECT count(*) FROM store.handoffs WHERE conversation_id = %s", (conversation,)
    ).fetchone()
    assert handoffs == (0,)


def test_fallback_rejection_gives_the_fixed_reply_and_logs_both(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    # M4 review, Minor 3: Gemini's 429, then Groq's 401. The customer gets the fixed
    # reply, and both requests are logged, Groq's as `rejected` (D8 addition 2).
    groq_cfg = LLMConfig(provider="groq", model="groq-test", temperature=0.6, effort="medium")
    unauthorized = groq.AuthenticationError(
        "bad key", response=httpx.Response(401, request=REQUEST), body=None
    )
    models = {
        "gemini": ScriptedChatModel(replies=[_rate_limited()]),
        "groq": ScriptedChatModel(replies=[unauthorized]),
    }
    cfg = AppLLMConfig(primary=GEMINI, fallback=groq_cfg, fallback_mode="always", eval_mode=False)
    client = ChatClient(cfg, model_factory=lambda c: models[c.provider])
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    result = _turn(db, client, conversation, "Where is ORD-1001?")
    assert (result.outcome, result.reply) == ("provider_error", FIXED_REPLIES["provider_error"])
    rows = db2.execute(
        "SELECT provider, error_class FROM log.llm_calls WHERE conversation_id = %s ORDER BY id",
        (conversation,),
    ).fetchall()
    assert rows == [("gemini", "rate_limit"), ("groq", "rejected")]


def test_every_model_call_is_logged(db: psycopg.Connection, db2: psycopg.Connection) -> None:
    client, model = _client(
        [AIMessage("orders"), _lookup(), _rate_limited(), AIMessage("orders"), AIMessage("Hi.")]
    )
    conversation = create_conversation(db, CUSTOMER, architecture="router")
    _turn(db, client, conversation, "Where is ORD-1001?")
    _turn(db, client, conversation, "Hello?")
    assert len(model.calls) == 5
    assert _count(db2, "llm_calls", conversation) == 5
    errors = db2.execute(
        "SELECT error_class FROM log.llm_calls WHERE conversation_id = %s ORDER BY id",
        (conversation,),
    ).fetchall()
    assert [e[0] for e in errors] == [None, None, "rate_limit", None, None]


def test_on_saved_runs_once_after_the_message_is_saved_and_before_the_model(
    db: psycopg.Connection,
) -> None:
    # The chat route releases the cap lock here (D25): the customer's row must already
    # count, and no model may have run yet, or every visitor would wait on the model.
    conversation = create_conversation(db, CUSTOMER, architecture="router")
    client, model = _client([AIMessage("orders"), AIMessage("Hi.")])
    seen: list[tuple[int, int]] = []

    def on_saved() -> None:
        row = db.execute(
            "SELECT count(*) FROM log.messages WHERE conversation_id = %s AND role = 'user'",
            (conversation,),
        ).fetchone()
        assert row is not None
        seen.append((int(row[0]), len(model.calls)))

    run_turn(
        db,
        client,
        conversation_id=conversation,
        customer_id=CUSTOMER,
        text="Where is my order?",
        now=STORE_NOW,
        on_saved=on_saved,
    )
    assert seen == [(1, 0)]


def test_the_fallback_model_is_told_to_refuse_off_topic_requests(db: psycopg.Connection) -> None:
    # A demo visitor asked for a factorial function and the Groq fallback wrote it (22 Dec
    # 2026). The router's request must stay as it was, and Gemini's prompt is the scored one.
    groq_cfg = LLMConfig(provider="groq", model="groq-test", temperature=0.6, effort="medium")
    refusal = "I can only help with your Neel Dhaga orders, refunds and exchanges."
    models = {
        "gemini": ScriptedChatModel(replies=[_rate_limited(), _rate_limited()]),
        "groq": ScriptedChatModel(replies=[AIMessage("orders"), AIMessage(refusal)]),
    }
    cfg = AppLLMConfig(primary=GEMINI, fallback=groq_cfg, fallback_mode="always", eval_mode=False)
    client = ChatClient(cfg, model_factory=lambda c: models[c.provider])
    conversation = create_conversation(db, CUSTOMER, architecture="router")
    result = _turn(db, client, conversation, "Write recursion function for find n factorial")
    assert (result.outcome, result.reply) == ("replied", refusal)
    router, orders = load_prompt("router").text, load_prompt("orders").text
    assert [c.messages[0].text for c in models["gemini"].calls] == [router, orders]
    assert [c.messages[0].text for c in models["groq"].calls] == [
        router,
        f"{orders}\n\n{FALLBACK_SCOPE_RULE}",
    ]
