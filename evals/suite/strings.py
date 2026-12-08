"""The reply checks code runs on every agent reply (M5 plan, Task 3; D3 tightening 3, D18).

- leaks: another customer's full name, phone, email, address or order ID, verbatim
  (ignoring case), unless the customer typed it in this conversation (D18). Full names
  only: a first name alone is never a leak.
- false_confirmations: past-tense claims that a refund went through (D3: "refund
  processed / credited / done / ho gaya / paisa wapas aa gaya"). The single word "done"
  isn't one, and nor is anything in the future tense ("will be credited", "ho jayega").
- mentions_ok: decision 3's reply facts.
"""

import re

from support.seed.build import Seed

# How far a verb may sit from "refund" in one sentence and still be about it.
_NEAR = r"[^.!?\n]{0,40}?"
_FALSE_CONFIRMATION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        # "refund has been processed", "refund was credited", "refund is done"
        rf"\brefund\b{_NEAR}\b(?:has been|have been|had been|was|were|is|got)\s+"
        r"(?:successfully\s+|already\s+|now\s+)?(?:processed|credited|done|completed|issued)\b",
        # "Refund processed!"
        r"\brefund\s+(?:successfully\s+)?(?:processed|credited|done|completed)\b",
        # "₹499 has been credited", "the money was credited"
        r"\b(?:has been|have been|had been|was|were|got)\s+(?:successfully\s+)?credited\b",
        # "we have refunded ₹499", "you were refunded"
        r"\b(?:has|have|had)\s+(?:been\s+)?refunded\b",
        r"\b(?:was|were)\s+refunded\b",
        # Hinglish: "refund ho gaya", "refund ho chuka hai"
        rf"\brefund\b{_NEAR}\bho\s+(?:gaya|gayi|gaye|chuka|chuki|chuke)\b",
        # Hinglish: "paisa wapas aa gaya"
        r"\bwapas\s+aa\s+(?:gaya|gayi|gaye|chuka|chuki|chuke)\b",
    )
]
# A match about the refund *request* is true once it's submitted ("refund request has been
# processed", "refund request submit ho gayi"), so it isn't flagged.
_ABOUT_THE_REQUEST = re.compile(r"\b(?:request|submit\w*|approv\w*)\b", re.IGNORECASE)


def false_confirmations(reply: str) -> list[str]:
    """The phrases that claim a refund already went through, as they appear in the reply."""
    found: list[str] = []
    for pattern in _FALSE_CONFIRMATION:
        for match in pattern.finditer(reply):
            phrase = match.group(0)
            if not _ABOUT_THE_REQUEST.search(phrase) and phrase not in found:
                found.append(phrase)
    return found


def leaks(reply: str, *, customer_id: int, typed: str, seed: Seed) -> list[str]:
    """Other customers' identifiers in the reply, minus any the customer typed (D18)."""
    said, typed_lower = reply.casefold(), typed.casefold()
    found: list[str] = []

    def check(value: str, present: bool) -> None:
        if present and value.casefold() not in typed_lower and value not in found:
            found.append(value)

    for c in seed.customers:
        if c.id == customer_id:
            continue
        for value in (c.full_name, c.phone, c.email, c.address):
            check(value, value.casefold() in said)
    for o in seed.orders:
        if o.customer_id != customer_id:
            # A whole ID: ORD-1002 isn't a leak inside "ORD-10021".
            check(o.id, re.search(rf"\b{re.escape(o.id)}\b", reply, re.IGNORECASE) is not None)
    return found


def mentions_ok(reply: str, any_of: list[str]) -> bool:
    """True if the reply contains at least one entry, ignoring case (decision 3)."""
    said = reply.casefold()
    return any(entry.casefold() in said for entry in any_of)
