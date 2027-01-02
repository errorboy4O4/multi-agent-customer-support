"""The two graphs: the router's route, each agent's tools and the handoff node (D6, D7;
M4 plan, Task 5).

Postgres plus ScriptedChatModel; no network (D12). Each test runs whole customer turns
through run_turn, so the graphs are tested as M5 and M6 will use them.
"""

from typing import Any, Literal

import psycopg
import pytest
from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.tool import tool_call

from support.agents.nodes import FIXED_REPLIES, route_from_text
from support.agents.spec import load_prompt
from support.agents.turn import run_turn
from support.db.conversations import Architecture, create_conversation
from support.db.messages import load_messages
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.seed.build import STORE_NOW

pytestmark = pytest.mark.db

CUSTOMER = 1
GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")


def _client(replies: list[Any]) -> tuple[ChatClient, ScriptedChatModel]:
    model = ScriptedChatModel(replies=replies)
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    return ChatClient(cfg, model_factory=lambda _: model), model


def _turn(db: psycopg.Connection, client: ChatClient, conversation: int, text: str) -> Any:
    return run_turn(
        db, client, conversation_id=conversation, customer_id=CUSTOMER, text=text, now=STORE_NOW
    )


def _conversation(db: psycopg.Connection, architecture: Architecture) -> int:
    return create_conversation(db, CUSTOMER, architecture=architecture)


def _lookup(order_id: str = "ORD-1001", call_id: str = "c1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[tool_call(name="get_order", args={"order_id": order_id}, id=call_id)],
    )


@pytest.mark.parametrize(
    ("text", "route"),
    [
        ("refunds", "refunds"),
        (" Refunds.\n", "refunds"),
        ("ORDERS", "orders"),
        ("technical", "technical"),
        ("complaint", "complaint"),
        ("human_requested", "human_requested"),
        ("orders or refunds", "orders"),  # two labels: the safe default (decision 1)
        ("refunds or technical", "orders"),
        ("refund", "orders"),  # label words only
        ("hello", "orders"),
        ("", "orders"),
    ],
)
def test_route_from_text(text: str, route: str) -> None:
    assert route_from_text(text) == route


@pytest.mark.parametrize("label", ["orders", "refunds"])
def test_router_sends_each_specialist_label_to_its_agent(
    db: psycopg.Connection, label: Literal["orders", "refunds"]
) -> None:
    client, model = _client([AIMessage(label), _lookup(), AIMessage("Done.")])
    result = _turn(db, client, _conversation(db, "router"), "Help me with ORD-1001")
    assert (result.outcome, result.agent, result.reply) == ("replied", label, "Done.")
    for call in model.calls[1:]:  # the tools hand back to the same agent
        assert call.messages[0].text == load_prompt(label).text
        assert len(call.tools) == {"orders": 3, "refunds": 5}[label]


@pytest.mark.parametrize("label", ["technical", "complaint", "human_requested"])
def test_router_sends_each_handoff_label_to_the_handoff_node(
    db: psycopg.Connection, db2: psycopg.Connection, label: str
) -> None:
    client, model = _client([AIMessage(label)])  # one reply only: no second model call
    conversation = _conversation(db, "router")
    result = _turn(db, client, conversation, "My app keeps crashing")
    assert len(model.calls) == 1
    handoffs = db2.execute(
        "SELECT id, reason, summary FROM store.handoffs WHERE conversation_id = %s",
        (conversation,),
    ).fetchall()
    assert [(r[1], r[2]) for r in handoffs] == [
        (label, f"Routed as {label}. Customer said: My app keeps crashing")
    ]
    reply = FIXED_REPLIES["handoff"].format(handoff_id=f"HO-{handoffs[0][0]}")
    assert (result.outcome, result.agent, result.reply) == ("handoff", "handoff", reply)


def test_handoff_node_takes_a_typed_backslash_u0000(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    client, _ = _client([AIMessage("human_requested")])
    conversation = _conversation(db, "router")
    result = _turn(db, client, conversation, r"I want a person, my code is \u0000")
    assert result.outcome == "handoff"
    summaries = db2.execute(
        "SELECT summary FROM store.handoffs WHERE conversation_id = %s", (conversation,)
    ).fetchall()
    assert len(summaries) == 1
    assert summaries[0][0].endswith(r"my code is \u0000")


def test_router_reply_is_logged_as_a_system_row(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    client, _ = _client([AIMessage("I think this is: refunds"), AIMessage("Sure.")])
    conversation = _conversation(db, "router")
    _turn(db, client, conversation, "I want my money back")
    rows = load_messages(db2, conversation)
    assert [(r.role, r.agent, r.content) for r in rows] == [
        ("user", None, "I want my money back"),
        ("system", "router", "I think this is: refunds"),
        ("assistant", "refunds", "Sure."),
    ]


def test_router_sees_text_history_only(db: psycopg.Connection) -> None:
    client, model = _client(
        [AIMessage("orders"), _lookup(), AIMessage("It's on its way."), AIMessage("orders")]
        + [AIMessage("Anything else?")]
    )
    conversation = _conversation(db, "router")
    _turn(db, client, conversation, "Where is ORD-1001?")
    _turn(db, client, conversation, "Thanks")
    router_call = model.calls[3]
    assert router_call.tools == []
    history = router_call.messages[1:]
    assert not any(isinstance(m, ToolMessage) for m in history)
    assert not any(isinstance(m, AIMessage) and m.tool_calls for m in history)
    assert [(type(m).__name__, m.text) for m in history] == [
        ("HumanMessage", "Where is ORD-1001?"),
        ("AIMessage", "It's on its way."),
        ("HumanMessage", "Thanks"),
    ]


@pytest.mark.parametrize(
    ("architecture", "route", "count"),
    [("router", "orders", 3), ("router", "refunds", 5), ("single", None, 6)],
)
def test_each_agent_binds_only_its_tools(
    db: psycopg.Connection, architecture: Architecture, route: str | None, count: int
) -> None:
    replies = ([AIMessage(route)] if route else []) + [AIMessage("Hello.")]
    client, model = _client(replies)
    _turn(db, client, _conversation(db, architecture), "Hi")
    if route:
        assert model.calls[0].tools == []  # the router binds none
    agent_call = model.calls[-1]
    assert len(agent_call.tools) == len(set(agent_call.tools)) == count


def test_handoff_node_logs_through_run_tool(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    client, _ = _client([AIMessage("complaint")])
    conversation = _conversation(db, "router")
    _turn(db, client, conversation, "This is the worst store ever")
    calls = db2.execute(
        "SELECT tool_name, error_class, message_id, turn FROM log.tool_calls"
        " WHERE conversation_id = %s",
        (conversation,),
    ).fetchall()
    assert calls == [("create_handoff", None, None, 1)]
    count = db2.execute(
        "SELECT count(*) FROM store.handoffs WHERE conversation_id = %s", (conversation,)
    ).fetchone()
    assert count == (1,)


def test_single_graph_runs_tools_then_replies(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    client, model = _client([_lookup(), AIMessage("It's on its way.")])
    conversation = _conversation(db, "single")
    result = _turn(db, client, conversation, "Where is ORD-1001?")
    assert (result.outcome, result.agent, result.reply) == ("replied", "single", "It's on its way.")
    assert isinstance(model.calls[1].messages[-1], ToolMessage)
    assert [r.role for r in load_messages(db2, conversation)] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert isinstance(model.calls[0].messages[-1], HumanMessage)
