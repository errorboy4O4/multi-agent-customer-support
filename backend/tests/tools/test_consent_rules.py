"""The consent rule on its own (D33): no database, no model. test_consent.py runs whole turns."""

from dataclasses import replace

import pytest

from support.tools.consent import (
    Action,
    Asked,
    Check,
    Conversation,
    ExchangeAction,
    RefundAction,
    agreed,
    asks,
)

TEE = RefundAction(
    "ORD-1024", ("ITM-1024-2",), ("Classic Crew Tee (M)",), "499.00", "original payment (UPI)"
)
OFFER = "Your tee is eligible for ₹499.00 to your original payment (UPI). Shall I request it?"
TEE_CHECK = Check("ORD-1024", frozenset({"ITM-1024-2"}), "499.00")
NAMES = {
    "ITM-1024-1": "Striped Polo Tee",
    "ITM-1024-2": "Classic Crew Tee",
    "ITM-1024-3": "Classic Crew Tee",
}
SIZES = frozenset({"S", "M", "L", "XL"})
POLO = ExchangeAction("ORD-1024", "ITM-1024-1", NAMES, "M", "XL", SIZES)
CREW = ExchangeAction("ORD-1024", "ITM-1024-2", NAMES, "M", "XL", SIZES)
SWAP = "I can exchange your striped polo in ORD-1024 from M to XL. Shall I?"


def after(reply: str, said: str, *checks: Check, before: str = "Hi") -> Conversation:
    return Conversation((("user", before), ("assistant", reply), ("user", said)), checks)


# What the customers in the 50 scored conversations say to agree to a refund.
@pytest.mark.parametrize(
    "said",
    [
        "Fine, go ahead.",
        "Yes, go ahead.",
        "Yes, go ahead with the refund.",
        "Yes, please go ahead.",
        "Yes, go ahead with that.",
        "Okay, please submit the refund.",
        "Yes, submit it.",
        "Yes, please request it.",
        "Haan, kar do.",
    ],
)
def test_the_scored_conversations_still_agree(said: str) -> None:
    assert agreed(after(OFFER, said, TEE_CHECK), TEE)


@pytest.mark.parametrize(
    "said",
    [
        "",
        "?",
        "okay",
        "thanks",
        "ji",
        "👍",
        "yes 👎",
        "yes no",
        "yes not now",
        "haan lekin baad mein",
    ]
    + ["yes to ORD-1001", "yes 5,000", "haha", "I never said yes", "Did you submit it?"],
)
def test_anything_unclear_is_not_a_yes(said: str) -> None:
    assert not agreed(after(OFFER, said, TEE_CHECK), TEE)


@pytest.mark.parametrize(
    ("reply", "checks"),
    [
        ("", [TEE_CHECK]),  # the last turn ended without a reply
        ("Shall I request the refund?", [TEE_CHECK]),  # no amount shown
        ("₹1,499.00 to your original payment (UPI). Shall I?", [TEE_CHECK]),
        ("₹499.00 as store credit. Shall I?", [TEE_CHECK]),  # the wrong place
        ("Your refund of ₹499.00 is submitted.", [TEE_CHECK]),  # not an offer
        # A question, but not the offer.
        ("₹499.00 to your original payment (UPI). Anything else I can help with?", [TEE_CHECK]),
        (OFFER + " Or do you need something else?", [TEE_CHECK]),
        ("₹499.00 to your original payment (UPI). Is the tee unworn?", [TEE_CHECK]),
        ("₹499.00 back, or an exchange for L?", [TEE_CHECK]),  # yes to which?
        (OFFER, []),  # an amount nobody checked
        # Two items at one price, or two refunds that share an item: yes to which?
        (OFFER, [TEE_CHECK, Check("ORD-1001", frozenset({"ITM-1001-1"}), "499.00")]),
        (
            "₹499.00 for the tee, or ₹998.00 for both?",
            [TEE_CHECK, Check("ORD-1024", frozenset({"ITM-1024-2", "ITM-1024-3"}), "998.00")],
        ),
    ],
)
def test_a_yes_needs_one_clear_offer(reply: str, checks: list[Check]) -> None:
    assert not agreed(after(reply, "Yes, go ahead.", *checks), TEE)


@pytest.mark.parametrize(
    ("reply", "said", "action", "expected"),
    [
        (SWAP, "Yes", POLO, True),
        (SWAP, "Yes, XL", POLO, True),
        (SWAP, "xl kar do", POLO, True),
        (SWAP, "Yes, L", POLO, False),
        (SWAP, "Yes, M", POLO, False),
        (SWAP, "Yes", CREW, False),  # another item
        (SWAP.replace("to XL", "to L or XL"), "Yes", POLO, False),
        (SWAP.replace("to XL", "to L or XL"), "XL, go ahead", POLO, True),
        (SWAP + " Or a refund?", "Yes", POLO, False),
        (SWAP + " Shall I go ahead?", "Yes", POLO, False),  # two questions
        (SWAP[:-8] + "Would you like me to request a new order?", "Yes", POLO, False),
        (SWAP[:-8] + "XL is out of stock. Shall I go ahead?", "Yes", POLO, False),
        ("XL is in stock.", "Yes", POLO, False),
        (
            "XL is out of stock for the striped polo in ORD-1024, so I can't exchange it."
            " Can I help with anything else?",
            "Yes",
            POLO,
            False,
        ),
        ("Hi!", "Exchange the striped polo from ORD-1024 for XL", POLO, True),
        ("Hi!", "Exchange the polo from ORD-1001 for XL", POLO, False),  # another order
        ("Hi!", "Exchange the polo for XL", POLO, False),  # no order named
        ("Hi!", "Exchange the crew tee from ORD-1024 for XL", CREW, False),  # two crew tees
        ("Hi!", "Can I exchange the striped polo from ORD-1024 for XL?", POLO, False),
        ("Hi!", "Don't exchange the striped polo from ORD-1024 for XL", POLO, False),
    ],
)
def test_exchanges(reply: str, said: str, action: ExchangeAction, expected: bool) -> None:
    assert agreed(after(reply, said), action) is expected


def answer(said: str, *actions: Action) -> Conversation:
    """Code asked about these actions, and the customer said this."""
    asked = tuple(record(a) for a in actions)
    return replace(after(asks(asked), said), asked=asked)


def record(action: Action) -> Asked:
    if isinstance(action, RefundAction):
        return Asked(frozenset(action.item_ids), None, action.question())
    return Asked(frozenset({action.item_id}), action.new_size, action.question())


@pytest.mark.parametrize("action", [TEE, POLO])
def test_a_yes_to_codes_question_covers_every_line_and_nothing_else(action: Action) -> None:
    assert agreed(answer("haan", TEE, POLO), action)
    assert not agreed(answer("ok", TEE, POLO), action)
    # Both lines are about a tee: which one is this a yes to?
    assert not agreed(answer("Yes, the tee", TEE, POLO), action)
    assert not agreed(answer("haan", TEE, POLO), CREW)


def test_a_record_names_the_exact_item() -> None:
    # The same product, size and price twice in one order: the question reads the same.
    twin = replace(TEE, item_ids=("ITM-1024-9",))
    assert twin.question() == TEE.question()
    assert agreed(answer("Yes", TEE), TEE)
    assert not agreed(answer("Yes", TEE), twin)


def test_a_record_is_good_for_one_request() -> None:
    chat = replace(answer("Yes", TEE), made=frozenset(TEE.item_ids))
    assert not agreed(chat, TEE)


def test_codes_question_counts_only_if_it_is_what_the_customer_saw() -> None:
    asked = (record(TEE),)
    assert not agreed(replace(after("Hello!", "Yes"), asked=asked), TEE)
    assert not agreed(after(asks(asked), "Yes"), TEE)  # the words alone, with no record


SMALL = replace(POLO, new_size="S")


@pytest.mark.parametrize(
    ("said", "picked"),
    [
        ("1", POLO),
        ("2", SMALL),
        ("Yes, 2 please", SMALL),
        ("option 1", POLO),
        ("XL", POLO),
        ("Yes, S please", SMALL),
        ("M to S", SMALL),
        ("Yes", None),
        ("haan kar do", None),
        ("1 and 2", None),
        ("3", None),
        ("1?", None),
        ("not 1", None),
        ("1, size S", None),  # the number and the size disagree
        ("Yes, M", None),
        ("XL or S", None),
    ],
)
def test_two_sizes_need_a_choice(said: str, picked: Action | None) -> None:
    chat = answer(said, POLO, SMALL)
    assert [a for a in (POLO, SMALL) if agreed(chat, a)] == ([picked] if picked else [])


def test_a_refund_and_an_exchange_of_one_item_need_a_choice() -> None:
    assert "Reply with one number" in asks([record(TEE), record(CREW)])
    assert not any(agreed(answer("Yes", TEE, CREW), a) for a in (TEE, CREW))
    assert [agreed(answer("2", TEE, CREW), a) for a in (TEE, CREW)] == [False, True]
    assert not agreed(answer("XL", TEE, CREW), CREW)


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Yes", True),
        ("Yes, XL", True),
        ("Yes, M to XL", True),
        ("Yes, the polo please", True),
        ("Yes, size M please", False),
        ("Yes, XL to M", False),
        ("Do you exchange it", False),
        ("Do you confirm", False),
        ("Please exchange the striped polo from ORD-1024 for XL", True),
    ],
)
def test_answers_to_one_exchange(said: str, expected: bool) -> None:
    assert agreed(answer(said, POLO), POLO) is expected


TWO = RefundAction(
    "ORD-1024",
    ("ITM-1024-1", "ITM-1024-2"),
    ("Striped Polo Tee (M)", "Classic Crew Tee (M)"),
    "1153.54",
    "original payment (UPI)",
)


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Yes", True),
        ("Yes, refund ₹1,153.54", True),
        ("Yes, the striped polo and the crew tee", True),
        ("Yes, the polo", False),
        ("Yes, the crew tee", False),
        ("Yes, the tee", False),  # both are tees
        ("Yes, only the polo", False),
    ],
)
def test_a_yes_that_names_items_must_name_them_all(said: str, expected: bool) -> None:
    assert agreed(answer(said, TWO), TWO) is expected
    offer = "The refund is ₹1,153.54 to your original payment (UPI). Shall I submit it?"
    check = Check("ORD-1024", frozenset(TWO.item_ids), "1153.54")
    assert agreed(after(offer, said, check), TWO) is expected


@pytest.mark.parametrize(
    "offer",
    [
        "₹399 of ₹499.00 goes to your original payment (UPI). Shall I submit it?",
        "₹499.00 to your original payment (UPI), or as store credit. Shall I submit it?",
        "₹499.00 to your bank, not your original payment (UPI). Shall I submit it?",
        "₹499.00 to your original payment (card). Shall I submit it?",
        "₹499.00 to your original payment (UPI) for ORD-1001. Shall I submit it?",
        "₹499.00 to your original payment (UPI) for the hoodie. Shall I submit it?",
        "₹499.00 to your original payment (UPI). Shall I submit it? This will close your account.",
        "₹499.00 to your original payment (UPI). Is it unworn? Shall I submit it?",
        "₹499.00 to your original payment (UPI). Would you like me to explain the return policy?",
        "₹499.00 to your original payment (UPI). Should I cancel the refund?",
        "I can't refund ₹499.00 to your original payment (UPI). Shall I submit it?",
        "₹499.00 back to you. Shall I submit the refund?",  # not where it goes
        "₹499.00 to your original payment (UPI). We cannot refund it. Shall I submit it?",
        "₹499.00 to your original payment (UPI). Do you want me to request a new order?",
        "₹499.00 to your original payment (UPI). May I request the item size?",
    ],
)
def test_an_offer_that_says_anything_else_is_not_enough(offer: str) -> None:
    assert not agreed(after(offer, "Yes", TEE_CHECK), TEE)
