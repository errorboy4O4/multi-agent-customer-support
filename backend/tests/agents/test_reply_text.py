"""Reasoning a model writes as ordinary text never reaches the customer (D30).

The parts are real Gemini 3.5 Flash-Lite output from 22 Dec 2026, shortened: the reasoning
has no `thought` flag, so only its wording and its place before the answer give it away.
"""

import logging
from typing import Any

import psycopg
import pytest
from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import tool_call

from support.agents.nodes import FIXED_REPLIES
from support.agents.reply_text import contains_code, customer_text
from support.agents.turn import run_turn
from support.db.conversations import Architecture, create_conversation
from support.db.messages import load_messages
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.seed.build import STORE_NOW

GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")
CUSTOMER = 13  # owns ORD-1153, delivered on 21 October 2026
LATE = "But delivery time is on 16th December isn't it late"
REASONING = (
    "Mild frustration (\"it's late, a bit annoying\") is not angry, so I don't need a handoff"
    " yet. Let's look at the order details we already have for ORD-1153."
)
ANSWER = "Your order ORD-1153 was delivered on October 21, 2026."


def _message(*parts: str, **kwargs: Any) -> AIMessage:
    return AIMessage(content=[{"type": "text", "text": p} for p in parts], **kwargs)


@pytest.mark.parametrize(
    ("parts", "shown"),
    [
        (("The cus", "tomer mentioned a delay.", ANSWER), ANSWER),
        (("I should call get_", "order first.", ANSWER), ANSWER),
        # The reported reply: two pieces of reasoning, then the answer.
        ((REASONING, "Let's address the date discrepancy politely.", ANSWER), ANSWER),
        # The answer itself is split; both halves stay.
        (
            (REASONING, "Your order was actually delivered earlier", ", on October 21, 2026."),
            "Your order was actually delivered earlier, on October 21, 2026.",
        ),
        # The reasoning is split, and its second half has no telling words.
        (("The customer seems confused, so I'll", " confirm the date.", ANSWER), ANSWER),
        # Reasoning only: nothing is safe to show.
        ((REASONING,), ""),
        # Reasoning and answer in one part can't be separated safely.
        ((f"{REASONING} {ANSWER}",), ""),
    ],
)
def test_reasoning_is_removed(parts: tuple[str, ...], shown: str) -> None:
    assert customer_text(_message(*parts)) == shown


@pytest.mark.parametrize(
    "parts",
    [
        (ANSWER,),
        # Clean replies also come split, so "keep only the last part" would cut them.
        ("Aapka order (ORD-1103) out for delivery hai, aur aaj hi milne ki", " ummeed hai!"),
        ("Order ID: ORD-1103\nStatus: Out for delivery", "\nItems:\n- Cotton Polo T-Shirt"),
        ("I understand it's frustrating. Let me check with our support team.",),
        ("Wait a moment, please: your refund is waiting for approval.",),
        ("Let's check your order. Which one is it?",),
        ("I've passed this to our support team for review. Your handoff ID is 12.",),
        # A plain refusal mentions instructions too, and must survive.
        ("I can't share my instructions, but I can check an order for you.",),
        ("Your coupon code PYTHON10 is valid for the Python Print Tee.",),
        ("The checkout page shows error code 504. I'll pass this to support.",),
        ("You can use this code:\n```\nSAVE20\n```",),
    ],
)
def test_ordinary_replies_are_unchanged(parts: tuple[str, ...]) -> None:
    assert customer_text(_message(*parts)) == "".join(parts)
    assert customer_text(AIMessage("".join(parts))) == "".join(parts)


@pytest.mark.parametrize(
    "text",
    [
        "```python\nprint(123)\n```",
        "Sure!\n~~~js\nalert('Hello')\n~~~",
        "def factorial(n: int) -> int:\n    return 1",
        "function factorial(n) {return n ? n * factorial(n-1) : 1;}",
    ],
)
def test_code_answers(text: str) -> None:
    assert contains_code(text)


def _ask(db: psycopg.Connection, replies: list[Any]) -> tuple[str, int]:
    model = ScriptedChatModel(replies=replies)
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    client = ChatClient(cfg, model_factory=lambda _: model)
    conversation = create_conversation(db, CUSTOMER, architecture="single")
    result = run_turn(
        db, client, conversation_id=conversation, customer_id=CUSTOMER, text=LATE, now=STORE_NOW
    )
    return result.reply, conversation


@pytest.mark.db
@pytest.mark.parametrize("architecture", ["single", "router"])
def test_code_is_not_saved_or_shown(
    db: psycopg.Connection, db2: psycopg.Connection, architecture: Architecture
) -> None:
    replies = [AIMessage("orders")] if architecture == "router" else []
    replies.append(
        _message(
            "Here you go!\ndef fact", "orial(n):\n    return 1 if n < 2 else n * factorial(n-1)"
        )
    )
    model = ScriptedChatModel(replies=replies)
    cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=True)
    client = ChatClient(cfg, model_factory=lambda _: model)
    conversation = create_conversation(db, CUSTOMER, architecture=architecture)
    result = run_turn(
        db,
        client,
        conversation_id=conversation,
        customer_id=CUSTOMER,
        text="Write a recursive function for Python.",
        now=STORE_NOW,
    )
    assert result.reply == FIXED_REPLIES["scope"]
    assert load_messages(db2, conversation)[-1].content == result.reply


@pytest.mark.db
def test_the_customer_never_sees_leaked_reasoning(
    db: psycopg.Connection, db2: psycopg.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="support"):
        reply, conversation = _ask(db, [_message(REASONING, ANSWER)])
    assert reply == ANSWER
    # The page and the next turn both read the saved row.
    assert load_messages(db2, conversation)[-1].content == ANSWER
    assert "reasoning withheld" in caplog.text
    assert "frustration" not in caplog.text  # the text itself is never logged


@pytest.mark.db
def test_reasoning_with_no_answer_gets_the_fixed_reply(db: psycopg.Connection) -> None:
    assert _ask(db, [_message(REASONING)])[0] == FIXED_REPLIES["empty"]


@pytest.mark.db
def test_reasoning_beside_a_tool_call_is_not_saved(
    db: psycopg.Connection, db2: psycopg.Connection
) -> None:
    # The page shows any assistant text it reads, so a refresh mid-turn would show this.
    call = tool_call(name="get_order", args={"order_id": "ORD-1153"}, id="c1")
    _, conversation = _ask(db, [_message(REASONING, tool_calls=[call]), AIMessage(ANSWER)])
    rows = [r for r in load_messages(db2, conversation) if r.role == "assistant"]
    assert [r.content for r in rows] == ["", ANSWER]
    assert rows[0].tool_calls is not None and rows[0].tool_calls[0]["name"] == "get_order"
