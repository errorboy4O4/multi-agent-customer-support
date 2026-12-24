"""A yes counts only for the exact operation it answers (D34).

Each test starts from a failure an external review reported on df500f7. As in test_consent.py,
the scripted model calls the tool whatever the customer said.
"""

import psycopg
import pytest
from langchain_core.messages import AIMessage
from test_consent import BOTH, OFFER, SWAP_OFFER, Chat, check, exchange, refund

from support.agents.nodes import NOTHING_REQUESTED
from support.db.conversations import Architecture

pytestmark = pytest.mark.db

BOTH_ARCHITECTURES = pytest.mark.parametrize("architecture", ["single", "router"])
QUESTION = "Can I swap the striped polo from ORD-1022 for XL?"


def two_sizes(first: str, second: str) -> AIMessage:
    calls = [*exchange(new_size=first).tool_calls, *exchange(new_size=second).tool_calls]
    return AIMessage("", tool_calls=calls)


@BOTH_ARCHITECTURES
def test_a_yes_that_names_the_old_size_does_not_book_the_new_one(
    db: psycopg.Connection, architecture: Architecture
) -> None:
    chat = Chat(db, architecture)
    asked = chat.say(QUESTION, exchange())
    assert "Exchange Striped Polo Tee (M) in order ORD-1022 for size XL" in asked.reply
    chat.say("Yes, size M please", exchange(), "Booked!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize(
    "said", ["Yes, the tee", "Yes, only the tee", "Yes, L", "Yes, the joggers"]
)
def test_a_yes_to_one_item_does_not_refund_both(
    db: psycopg.Connection, architecture: Architecture, said: str
) -> None:
    chat = Chat(db, architecture)
    asked = chat.say("Refund everything in ORD-1002", refund(BOTH))
    assert "Cotton Joggers (M)" in asked.reply
    chat.say(said, refund(BOTH), "Submitted!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize("order", [("XL", "S"), ("S", "XL")])
def test_a_plain_yes_does_not_choose_between_two_sizes(
    db: psycopg.Connection, architecture: Architecture, order: tuple[str, str]
) -> None:
    chat = Chat(db, architecture)
    chat.say("Can I swap the striped polo from ORD-1022?", two_sizes("XL", "S"))
    chat.say("Yes", two_sizes(*order), "Booked!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize(
    "said",
    [
        "Do you exchange the striped polo from ORD-1022 for XL",
        "do you swap the striped polo from ORD-1022 for XL",
        "My exchange of the striped polo from ORD-1022 for XL",
    ],
)
def test_a_question_without_a_question_mark_is_not_a_request(
    db: psycopg.Connection, architecture: Architecture, said: str
) -> None:
    chat = Chat(db, architecture)
    chat.say(said, exchange(), "Booked!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize(
    "offer",
    [
        "The tee costs ₹629.03 and your refund is ₹399, as store credit. Shall I submit it?",
        "₹629.03 goes to your bank, excluding store credit. Shall I submit the refund?",
        "₹629.03, but not as store credit. Shall I submit the refund?",
        "The joggers are eligible for ₹629.03 as store credit. Shall I submit the refund?",
        "The tee is eligible for ₹629.03 as store credit."
        " Would you like me to explain the return policy?",
        "The tee is eligible for ₹629.03 as store credit. Should I cancel the refund request?",
    ],
)
def test_a_refund_offer_that_says_something_else_is_not_agreed_to(
    db: psycopg.Connection, architecture: Architecture, offer: str
) -> None:
    chat = Chat(db, architecture)
    chat.say("I want to return the tee from ORD-1002.", check(), offer)
    chat.say("Yes", refund(), "Submitted!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize(
    "offer",
    [
        "I can exchange the striped polo for XL. Would you like me to explain the return policy?",
        "Your polo exchange for XL is ready. Should I cancel the exchange?",
        "I'll cancel your exchange of the striped polo for XL. Shall I go ahead with the exchange?",
    ],
)
def test_an_exchange_offer_that_asks_something_else_is_not_agreed_to(
    db: psycopg.Connection, architecture: Architecture, offer: str
) -> None:
    chat = Chat(db, architecture)
    chat.say(QUESTION, offer)
    chat.say("Yes", exchange(), "Booked!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize(("said", "size"), [("1", "XL"), ("2", "S"), ("S please", "S")])
@pytest.mark.parametrize("order", [("XL", "S"), ("S", "XL")])
def test_the_customer_chooses_the_size_not_the_order_of_the_calls(
    db: psycopg.Connection,
    architecture: Architecture,
    said: str,
    size: str,
    order: tuple[str, str],
) -> None:
    chat = Chat(db, architecture)
    asked = chat.say("Can I swap the striped polo from ORD-1022?", two_sizes("XL", "S"))
    assert asked.reply == (
        "Please choose one:\n"
        "1. Exchange Striped Polo Tee (M) in order ORD-1022 for size XL\n"
        "2. Exchange Striped Polo Tee (M) in order ORD-1022 for size S\n"
        'Nothing here has been requested yet. Reply with one number, such as "1".'
    )
    # The model calls both again. The other size is refused, and isn't asked about any more.
    result = chat.say(said, two_sizes(*order), f"It's booked for {size}.")
    assert result.reply == f"It's booked for {size}."
    booked = db.execute(
        "SELECT v.size FROM store.exchanges e JOIN store.product_variants v"
        " ON v.id = e.new_variant_id WHERE e.order_id = 'ORD-1022'"
    ).fetchall()
    assert booked == [(size,)]


def test_a_yes_to_codes_question_expires_after_one_message(db: psycopg.Connection) -> None:
    chat = Chat(db)
    chat.say(QUESTION, exchange())
    chat.say("Where is ORD-1064?", "It has shipped.")
    chat.say("Yes", exchange(), "Booked!")
    assert chat.made() == (0, 0)


@BOTH_ARCHITECTURES
@pytest.mark.parametrize(
    "claim",
    [
        "Your refund request has been submitted for approval.",
        "Your exchange is booked for XL.",
        "Aapka refund submit ho gaya hai.",
    ],
)
def test_a_claim_with_no_request_behind_it_is_corrected(
    db: psycopg.Connection, architecture: Architecture, claim: str
) -> None:
    chat = Chat(db, architecture)
    result = chat.say("I want to return the tee from ORD-1002.", claim)
    assert result.reply == f"{claim}\n\n{NOTHING_REQUESTED}"
    assert chat.made() == (0, 0)


def test_a_true_claim_is_left_alone(db: psycopg.Connection) -> None:
    chat = Chat(db)
    claim = "It's submitted for approval."
    chat.say("I want to return the tee from ORD-1002.", check(), OFFER)
    assert chat.say("Yes", refund(), claim).reply == claim
    assert chat.say("Are you sure?", claim).reply == claim  # and in a later turn


def test_an_exchange_offer_still_works(db: psycopg.Connection) -> None:
    chat = Chat(db)
    chat.say(QUESTION, SWAP_OFFER)
    chat.say("Yes please", exchange(), "Booked!")
    assert chat.made() == (0, 1)
