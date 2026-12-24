"""Whether the customer agreed to exactly this refund or exchange (D33).

The prompts tell the model to wait for a yes; this doesn't trust it to. The answer comes only
from what code wrote down: the customer's own messages, the replies they were shown, and the
logged eligibility checks. No tool argument counts as consent.

It fails closed. A message is a yes only if it holds a go-ahead and every other word in it is
known, so "yes, but ..." or "yes, the jeans" isn't one. When code can't tell, nothing is
created and the customer is asked `question()`, in code's words, with the exact details.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

import psycopg

from support.db.messages import load_messages

# Any one of these is a go-ahead. "ok", "fine" and "theek hai" aren't: people also say them
# just to show they've read something.
_GO_AHEAD = (
    "yes",
    "yep",
    "yeah",
    "yup",
    "sure",
    "confirm",
    "confirmed",
    "proceed",
    "submit",
    "go ahead",
    "do it",
    "please do",
    "request it",
    "haan",
    "haa",
    "han",
    "haanji",
    "hanji",
    "bilkul",
    "kardo",
    "kar do",
    "kar de",
    "kar dena",
    "kar dijiye",
    "kar dijiyega",
    "हाँ",
    "हां",
    "कर दो",
    "कर दीजिए",
)
# Words that change nothing beside a go-ahead. Everything else, such as "but", "not", "nahi",
# "later" or "only", makes the message unclear.
_HARMLESS = frozenset(
    "ok okay fine alright great good thanks thank you please pls kindly then now a the my me i"
    " it that this with for from of to in and order item size sir ji theek thik hai abhi"
    " ka ki ke ko mein main se wala wale wali mera meri mere".split()
)
# What a reply's question must hold to be an offer, and what makes it a different question.
_OFFER = re.compile(
    r"\b(would you like|do you want|shall i|should i|may i|go ahead|proceed|submit|request"
    r"|kya main|kya aap|kya hum|aage badh\w*|kar d\w+)\b"
)
_OTHER = re.compile(r"\b(else|anything|something|help|aur kuch|madad)\b")
_REFUND = frozenset({"refund", "return"})
_EXCHANGE = frozenset({"exchange", "swap", "change", "badal", "badlo"})


@dataclass(frozen=True)
class RefundAction:
    order_id: str
    item_ids: tuple[str, ...]
    names: tuple[str, ...]  # "Striped Polo Tee (M)", in the items' order
    amount_inr: str
    refund_to: str

    def question(self) -> str:
        return (
            f"Refund ₹{self.amount_inr} to your {self.refund_to} for {', '.join(self.names)}"
            f" in order {self.order_id}"
        )


@dataclass(frozen=True)
class ExchangeAction:
    order_id: str
    item_id: str
    names: dict[str, str]  # the product name of every item in the order, by item ID
    bought: str
    new_size: str
    sizes: frozenset[str]  # every size the product comes in

    def question(self) -> str:
        return (
            f"Exchange {self.names[self.item_id]} ({self.bought}) in order {self.order_id}"
            f" for size {self.new_size}"
        )


Action = RefundAction | ExchangeAction


@dataclass(frozen=True)
class Check:
    """An eligibility check from an earlier turn that said eligible."""

    order_id: str
    item_ids: frozenset[str]
    amount_inr: str


@dataclass(frozen=True)
class Conversation:
    """What the customer has seen and said, oldest first; the last message is their latest."""

    shown: tuple[tuple[str, str], ...]  # (role, text), role "user" or "assistant"
    checks: tuple[Check, ...]

    @property
    def said(self) -> str:
        return self.shown[-1][1] if self.shown and self.shown[-1][0] == "user" else ""

    @property
    def reply(self) -> str:
        """The reply they are answering; "" if the last turn ended without one."""
        return self.shown[-2][1] if len(self.shown) > 1 and self.shown[-2][0] != "user" else ""


def asks(questions: Iterable[str]) -> str:
    """Code's own question. A yes to it is consent to every line in it."""
    lines = "\n".join(f"- {q}" for q in questions)
    return (
        f"Please confirm first:\n{lines}\n"
        'This has not been requested yet. Reply "yes" or "haan" to go ahead.'
    )


def agreed(chat: Conversation, action: Action) -> bool:
    """Whether the customer's latest message agrees to this action, as it is now."""
    if f"- {action.question()}" in chat.reply.splitlines():
        return _is_yes(chat.said, _details(action))
    if isinstance(action, RefundAction):
        return _agreed_to_refund(chat, action)
    return _agreed_to_exchange(chat, action)


def _agreed_to_refund(chat: Conversation, refund: RefundAction) -> bool:
    """A yes to the model's own offer. The reply must ask, and show this amount and where it
    goes. Of the checks made so far, that amount must fit this refund only."""
    reply = chat.reply.lower()
    amounts = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", reply)}

    def was_shown(amount_inr: str) -> bool:
        return bool({amount_inr, amount_inr.removesuffix(".00")} & amounts)

    offered = {(c.order_id, c.item_ids) for c in chat.checks if was_shown(c.amount_inr)}
    return (
        _offers(reply)  # not "your refund has been submitted"
        and was_shown(refund.amount_inr)
        and offered == {(refund.order_id, frozenset(refund.item_ids))}
        and ("store credit" in reply) == (refund.refund_to == "store credit")
        and not _EXCHANGE & set(_words(reply))  # a refund or an exchange: yes to which?
        and _is_yes(chat.said, _details(refund))
    )


def _agreed_to_exchange(chat: Conversation, exchange: ExchangeAction) -> bool:
    """A yes to the model's offer, or the customer asking for this exchange outright. There is
    no check to look up, so the order, the item and the size must all be in the chat."""
    words = set(_words(chat.said))
    named = {s for s in exchange.sizes if s.casefold() in words}
    asked_outright = bool(_EXCHANGE & words) and exchange.new_size in named
    if asked_outright:
        clear = _only_known_words(chat.said, _details(exchange))
    else:
        clear = _is_yes(chat.said, _details(exchange)) and "refund" not in chat.reply.lower()
        if not named:
            if not _offers(chat.reply) or not _EXCHANGE & set(_words(chat.reply)):
                return False
            named = {s for s in exchange.sizes if re.search(rf"\b{s}\b", chat.reply)}
    return (
        clear
        and named - {exchange.bought} == {exchange.new_size}
        and _is_the_order(chat, exchange.order_id)
        and _is_the_item(chat, exchange)
    )


def _offers(reply: str) -> bool:
    """Whether the reply's last question asks to go ahead, not "anything else?"."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", reply.lower())
    questions = [s for s in sentences if s.rstrip().endswith("?")]
    return bool(questions and _OFFER.search(questions[-1]) and not _OTHER.search(questions[-1]))


def _is_the_order(chat: Conversation, order_id: str) -> bool:
    """The last message that names any order names this one only."""
    for _, text in reversed(chat.shown):
        if ids := set(re.findall(r"ORD-\d+", text.upper())):
            return ids == {order_id}
    return False


def _is_the_item(chat: Conversation, exchange: ExchangeAction) -> bool:
    """The last of the recent messages that names an item of the order names this one only.
    A word that two of the order's items share names neither."""
    words = {item: set(_words(name)) for item, name in exchange.names.items()}
    for _, text in reversed(chat.shown[-3:]):
        found = {
            item
            for item, own in words.items()
            if (own - set().union(*(w for i, w in words.items() if i != item))) & set(_words(text))
        }
        if found:
            return found == {exchange.item_id}
    return len(words) == 1


def _details(action: Action) -> frozenset[str]:
    """The words of the action itself, which a yes may repeat."""
    if isinstance(action, RefundAction):
        whole = action.amount_inr.removesuffix(".00")
        text = " ".join([*action.names, action.order_id, action.amount_inr, whole])
        return _REFUND | set(_words(f"{text} {action.refund_to} rs rupees"))
    text = f"{action.names[action.item_id]} {action.order_id} {action.bought} {action.new_size}"
    return _EXCHANGE | set(_words(text))


def _words(text: str) -> list[str]:
    text = re.sub("['’]", "", unicodedata.normalize("NFKC", text).casefold())
    split = (w.strip(".-–—") for w in re.split(r'[\s,!;:()"“”₹]+', text))
    return [w for w in split if w]


def _is_yes(text: str, details: frozenset[str]) -> bool:
    spaced = f" {' '.join(_words(text))} "
    return any(f" {go} " in spaced for go in _GO_AHEAD) and _only_known_words(text, details)


def _only_known_words(text: str, details: frozenset[str]) -> bool:
    known = _HARMLESS | details | {w for go in _GO_AHEAD for w in go.split()}
    return "?" not in text and set(_words(text)) <= known


def load_conversation(conn: psycopg.Connection, conversation_id: int, turn: int) -> Conversation:
    shown: list[tuple[str, str]] = []
    for row in load_messages(conn, conversation_id):
        if row.role == "user":
            shown.append(("user", row.content))
        elif row.role == "assistant" and row.content.strip() and shown:
            if shown[-1][0] == "assistant":  # the page shows a turn's last reply only
                shown.pop()
            shown.append(("assistant", row.content))
    checks = conn.execute(
        "SELECT args->>'order_id', args->'item_ids', result->>'amount_inr' FROM log.tool_calls"
        " WHERE conversation_id = %s AND turn < %s AND tool_name = 'check_refund_eligibility'"
        " AND result->>'eligible' = 'true' ORDER BY id",
        (conversation_id, turn),
    ).fetchall()
    return Conversation(tuple(shown), tuple(Check(o, frozenset(i), a) for o, i, a in checks))


def customer_agreed(
    conn: psycopg.Connection, conversation_id: int, turn: int, action: Action
) -> bool:
    return agreed(load_conversation(conn, conversation_id, turn), action)
