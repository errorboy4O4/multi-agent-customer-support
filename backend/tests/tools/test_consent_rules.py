"""The consent rule on its own (D33): no database, no model. test_consent.py runs whole turns."""

import pytest

from support.tools.consent import (
    Action,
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


@pytest.mark.parametrize("action", [TEE, POLO, CREW])
def test_a_yes_to_codes_question_covers_every_line_and_nothing_else(action: Action) -> None:
    question = asks(a.question() for a in (TEE, POLO, CREW))
    assert agreed(after(question, "haan"), action)
    assert not agreed(after(question, "ok"), action)
    # The two crew tees make the same line but for their size, so L isn't covered.
    large = ExchangeAction("ORD-1024", "ITM-1024-3", NAMES, "L", "XL", SIZES)
    assert not agreed(after(question, "haan"), large)
