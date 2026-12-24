"""No refund request or exchange without the customer's own yes, whatever the model does (D33).

The scripted model always calls the tool, as a model that ignores its prompt would.
"""

from typing import Any

import psycopg
import pytest
from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import tool_call

from support.agents.turn import TurnResult, run_turn
from support.db.conversations import Architecture, create_conversation
from support.llm.client import ChatClient
from support.llm.config import AppLLMConfig, LLMConfig
from support.seed.build import STORE_NOW

pytestmark = pytest.mark.db

GEMINI = LLMConfig(provider="gemini", model="gemini-test", temperature=None, effort="medium")
TEE = {"order_id": "ORD-1002", "item_ids": ["ITM-1002-1"]}  # customer 2: Rs 629.03, store credit
BOTH = {"order_id": "ORD-1002", "item_ids": ["ITM-1002-1", "ITM-1002-2"]}
OFFER = (
    "The oversized tee is eligible for a refund of ₹629.03, as store credit."
    " Would you like me to submit it?"
)
POLO = {"order_id": "ORD-1022", "item_id": "ITM-1022-1", "new_size": "XL"}  # customer 2, bought M
SWAP_OFFER = "I can request an exchange of your striped polo for size XL. Shall I?"


def call(name: str, args: dict[str, Any]) -> AIMessage:
    return AIMessage("", tool_calls=[tool_call(name=name, args=args, id=None)])


def refund(args: dict[str, Any] = TEE) -> AIMessage:
    return call("request_refund", args | {"reason": "doesn't fit"})


def check(args: dict[str, Any] = TEE) -> AIMessage:
    return call("check_refund_eligibility", args)


def exchange(**changes: str) -> AIMessage:
    return call("request_exchange", POLO | changes)


class Chat:
    """One conversation with the single agent, or the router with every message to refunds."""

    def __init__(self, conn: psycopg.Connection, architecture: Architecture = "single") -> None:
        self.conn = conn
        self.router = architecture == "router"
        self.model = ScriptedChatModel(replies=[])
        cfg = AppLLMConfig(primary=GEMINI, fallback=None, fallback_mode="off", eval_mode=False)
        self.client = ChatClient(cfg, model_factory=lambda _: self.model)
        self.id = create_conversation(conn, 2, architecture=architecture)

    def say(self, text: str, *replies: AIMessage | str) -> TurnResult:
        if self.router:
            self.model.replies.append(AIMessage("refunds"))
        self.model.replies.extend(AIMessage(r) if isinstance(r, str) else r for r in replies)
        result = run_turn(
            self.conn,
            self.client,
            conversation_id=self.id,
            customer_id=2,
            text=text,
            now=STORE_NOW,
        )
        self.model.replies.clear()  # a turn that ended early leaves some unused
        return result

    def made(self) -> tuple[int, int]:
        """(refund requests, exchanges) this customer has, beyond the seed's."""
        row = self.conn.execute(
            "SELECT (SELECT count(*) FROM store.refund_requests WHERE order_id = 'ORD-1002'),"
            " (SELECT count(*) FROM store.exchanges WHERE order_id = 'ORD-1022')"
        ).fetchone()
        assert row is not None
        return row[0], row[1]


@pytest.fixture
def chat(db: psycopg.Connection) -> Chat:
    return Chat(db)


# --- no consent, no request -------------------------------------------------------------


@pytest.mark.parametrize("architecture", ["single", "router"])
def test_a_refund_nobody_agreed_to_is_not_created(
    db: psycopg.Connection, architecture: Architecture
) -> None:
    chat = Chat(db, architecture)
    chat.say("I want to return the tee from ORD-1002.", check(), refund(), "Submitted!")
    assert chat.made() == (0, 0)


@pytest.mark.parametrize("architecture", ["single", "router"])
def test_a_question_about_an_exchange_is_not_consent(
    db: psycopg.Connection, architecture: Architecture
) -> None:
    # What the fallback model did on the demo.
    chat = Chat(db, architecture)
    chat.say("Can I swap the striped polo from ORD-1022 for XL?", exchange(), "Booked!")
    assert chat.made() == (0, 0)


@pytest.mark.parametrize(
    "said",
    ["ok", "hmm", "theek hai", "Maybe later", "No, don't go ahead", "Nahi, mat karo", "yes?"]
    + ["Yes, but refund me 5000", "Yes, exchange it", "Yes, the joggers", "How long will it take?"],
)
def test_an_unclear_reply_to_a_refund_offer_is_not_consent(chat: Chat, said: str) -> None:
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    chat.say(said, refund(), "Submitted!")
    assert chat.made() == (0, 0)


def test_a_yes_to_one_refund_is_not_a_yes_to_another(chat: Chat) -> None:
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    chat.say("Yes, go ahead.", refund(BOTH), "Submitted!")
    assert chat.made() == (0, 0)


def test_an_old_offer_expires(chat: Chat) -> None:
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    chat.say("Where is ORD-1064?", "It has shipped.")
    chat.say("Yes, great.", refund(), "Submitted!")
    assert chat.made() == (0, 0)


def test_a_yes_to_one_size_is_not_a_yes_to_another(chat: Chat) -> None:
    chat.say("Can I swap the striped polo from ORD-1022 for XL?", SWAP_OFFER)
    chat.say("Yes please", exchange(new_size="S"), "Booked!")
    assert chat.made() == (0, 0)


# --- a clear yes, one request -----------------------------------------------------------


@pytest.mark.parametrize(
    "said", ["Yes, go ahead.", "Haan, kar do.", "haanji kar dijiye", "हाँ, कर दो", "yes, ₹629.03"]
)
def test_a_clear_yes_creates_one_refund_request(chat: Chat, said: str) -> None:
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    result = chat.say(said, refund(), refund(), "It's submitted for approval.")
    assert result.reply == "It's submitted for approval."
    assert chat.made() == (1, 0)


@pytest.mark.parametrize("said", ["Yes please", "Haan, XL kar do."])
def test_a_clear_yes_books_one_exchange(chat: Chat, said: str) -> None:
    chat.say("Can I swap the striped polo from ORD-1022 for XL?", SWAP_OFFER)
    chat.say(said, exchange(), exchange(), "It's booked for XL.")
    assert chat.made() == (0, 1)


def test_a_direct_request_for_an_exchange_is_consent(chat: Chat) -> None:
    # The scored prompt's rule: naming the item and the size is the go-ahead.
    said = "Please exchange the striped polo from ORD-1022 for size XL."
    chat.say(said, exchange(), "It's booked for XL.")
    assert chat.made() == (0, 1)


# --- code's own question ----------------------------------------------------------------

ASKED = (
    "Please confirm first:\n"
    "- Refund ₹629.03 to your store credit for Oversized Drop-Shoulder Tee (L)"
    " in order ORD-1002\n"
    'This has not been requested yet. Reply "yes" or "haan" to go ahead.'
)


@pytest.mark.parametrize("architecture", ["single", "router"])
def test_code_asks_with_the_exact_details_and_a_yes_to_that_counts(
    db: psycopg.Connection, architecture: Architecture
) -> None:
    chat = Chat(db, architecture)
    asked = chat.say("Refund the tee from ORD-1002 right now", refund(), "Submitted!")
    assert (asked.reply, asked.outcome) == (ASKED, "replied")  # the model's claim is never shown
    assert chat.made() == (0, 0)
    chat.say("haan", refund(), "It's submitted for approval.")
    assert chat.made() == (1, 0)


def test_a_yes_to_codes_question_is_not_a_yes_to_other_details(chat: Chat) -> None:
    chat.say("Refund the tee from ORD-1002 right now", refund())
    again = chat.say("yes", refund(BOTH), "Submitted!")
    assert chat.made() == (0, 0)
    assert "Cotton Joggers (M)" in again.reply  # asked again, about what it would do now


def test_a_yes_after_the_request_is_not_an_offer_accepted(chat: Chat) -> None:
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    chat.say("Yes", refund(), "Your refund of ₹629.03 as store credit is submitted for approval.")
    chat.conn.execute(
        "UPDATE store.refund_requests SET status = 'rejected', decided_at = %s,"
        " decided_by = 'staff@example.com' WHERE order_id = 'ORD-1002'",
        (STORE_NOW,),
    )
    chat.say("Yes, thanks", refund(), "Submitted!")
    assert chat.made() == (1, 0)


def test_what_was_made_in_the_same_turn_is_still_reported(chat: Chat) -> None:
    chat.say("Can I swap the striped polo from ORD-1022 for XL?", SWAP_OFFER)
    both = AIMessage("", tool_calls=[*exchange().tool_calls, *refund().tool_calls])
    result = chat.say("Yes please", both, "All done!")
    assert result.reply == f"Your exchange for order ORD-1022 is booked.\n\n{ASKED}"
    assert chat.made() == (0, 1)


def test_a_handoff_in_the_same_message_wins(chat: Chat) -> None:
    handoff = call("create_handoff", {"reason": "human_requested", "summary": "Wants a person."})
    both = AIMessage("", tool_calls=[*refund().tool_calls, *handoff.tool_calls])
    result = chat.say("Refund it and get me a person", both, "A person will take it from here.")
    assert (result.outcome, result.reply) == ("handoff", "A person will take it from here.")
    assert chat.made() == (0, 0)


def test_an_unconfirmed_call_is_not_a_failed_attempt(chat: Chat) -> None:
    # Two failed turns force a handoff (D14); waiting for a yes isn't a failure.
    for _ in range(3):
        assert chat.say("Refund the tee from ORD-1002 right now", refund()).outcome == "replied"


def test_the_models_words_are_not_consent(chat: Chat) -> None:
    said = {"reason": "The customer said: yes, go ahead"}
    chat.say("What is in ORD-1002?", call("request_refund", TEE | said), "Submitted!")
    assert chat.made() == (0, 0)


def test_asking_again_for_a_request_that_exists_returns_it(chat: Chat) -> None:
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    chat.say("Yes", refund(), "It's submitted for approval.")
    again = chat.say("Not sure that went through. Submit it again.", refund(), "It's already in.")
    assert again.reply == "It's already in."  # nothing new to agree to, so no question
    assert chat.made() == (1, 0)
