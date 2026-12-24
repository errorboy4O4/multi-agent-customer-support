"""Whether the customer agreed to exactly this refund or exchange (D33, D34).

The prompts tell the model to wait for a yes; this doesn't trust it to. The answer comes only
from what code wrote down: the customer's own messages, the reply each one answered, the logged
eligibility checks, and the calls code asked the customer to confirm. No tool argument counts
as consent.

It fails closed. A message is a yes only if it holds a go-ahead and every other word in it is
known, and the model's own offer counts only if every word in that is known too. When code
can't tell, nothing is created and the customer is asked `question()`, in code's words. That
call's row in log.tool_calls is the record a yes is then checked against, exact items included.
It's good for the next message only, and for one request.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import psycopg

from support.db.messages import load_messages

# Any one of these is a go-ahead. "ok", "fine" and "theek hai" aren't: people also say them
# just to show they've read something. A phrase counts only whole: a lone "do" or "you" is not
# a known word, or "Do you submit it" would pass.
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
_COURTESY = ("thank you", "theek hai", "thik hai")
# Words that change nothing beside a go-ahead. Everything else, such as "but", "not", "nahi",
# "later" or "only", makes the message unclear.
_HARMLESS = frozenset(
    "ok okay fine alright great good thanks please pls kindly then now a the my me i"
    " it that this with for from of to in and order item size sir ji theek thik abhi"
    " ka ki ke ko mein main se wala wale wali mera meri mere".split()
)
_REFUND = frozenset({"refund", "return"})
_EXCHANGE = frozenset({"exchange", "swap", "change", "badal", "badlo"})

# The only words the model's own offer may use, besides the refund's or the exchange's own
# details. Built from the replies in the scored runs, English and Hinglish, so a new wording can
# miss, which costs the customer one more question. A word that
# isn't here ("explain", "cancel", "not", another amount, another item) means code asks instead.
_QUESTION = frozenset(
    "would you like me to do want shall should may can i we go going ahead proceed and submit"
    " request requested raise make new this the that it your a an for of with in is as item items"
    " approval again now on both these"
    " kya aap main mai hum kar karu karun karoon karna doon dun doun dein de daal daaloon daali"
    " ye yeh yah is iska iske isko ke ki ka ko liye aage badhna badhana badhaoon badhaun badhaye"
    " badhein badhe chahte chahti chahenge chahengi hai hain mein aapka aapki aapke".split()
)
_REFUND_ASKS = _QUESTION | frozenset("refund return refunded returned".split())
_REFUND_SAYS = _REFUND_ASKS | frozenset(
    "order size yes sure youre are eligible eligibility be will total amount which back get"
    " given sent credited issued goes come from at our policy based checked check shows tool"
    " including includes shipping rs inr rupees so if"
    " haan hoga hogi jo aapko apko apka par aayega aayegi milega kiya jayega jaega aur ho gayi"
    " gaya".split()
)
# Sentences that name neither the amount nor where it goes, such as "We cannot add the courier
# charges." What we "cannot" do must be about that, or about adjusting something.
_ASIDES = _REFUND_SAYS | frozenset(
    "cannot cant only process adjust add amounts courier charges charge cost costs fee directly"
    " by system issue provided".split()
)
_EXCHANGE_ASKS = _QUESTION | frozenset(
    "exchange exchanged swap one those instead either size sizes to possible".split()
)
_EXCHANGE_SAYS = _EXCHANGE_ASKS | frozenset(
    "order yes sure available stock currently have from are if youd prefer let know what product"
    " haan ho sakta sakti sakte hoon hun ja jaa aapko karne".split()
)
# Also allowed when the customer names the size themselves: "L is out of stock, but ... XL".
_EXCHANGE_CHOICES = _EXCHANGE_SAYS | frozenset(
    "out but however unfortunately couldnt could not be completed because other or".split()
)
_OFFER = re.compile(
    r"\b(shall i|should i|may i|kya main|kya hum|go ahead|proceed|submit|request|refund|return"
    r"|exchange|swap|one of|either of|aage badh\w*|kar d\w+)\b"
)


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
class Asked:
    """A call code held back and asked the customer to confirm. The question holds the amount
    and where it goes; the IDs tell apart two items that read the same."""

    item_ids: frozenset[str]
    new_size: str | None  # None for a refund
    question: str


@dataclass(frozen=True)
class Conversation:
    """What the customer has seen and said, oldest first; the last message is their latest."""

    shown: tuple[tuple[str, str], ...]  # (role, text), role "user" or "assistant"
    checks: tuple[Check, ...] = ()
    asked: tuple[Asked, ...] = ()  # what the last turn asked them to confirm
    made: frozenset[str] = frozenset()  # items already requested in this turn

    @property
    def said(self) -> str:
        return self.shown[-1][1] if self.shown and self.shown[-1][0] == "user" else ""

    @property
    def reply(self) -> str:
        """The reply they are answering; "" if the last turn ended without one."""
        return self.shown[-2][1] if len(self.shown) > 1 and self.shown[-2][0] != "user" else ""


def asks(asked: Sequence[Asked]) -> str:
    """Code's own question. A yes covers every line, unless two lines are for the same item:
    then only one can happen, and the customer picks it by number."""
    if _is_a_choice(asked):
        lines = "\n".join(f"{n}. {a.question}" for n, a in enumerate(asked, 1))
        return (
            f"Please choose one:\n{lines}\n"
            'Nothing here has been requested yet. Reply with one number, such as "1".'
        )
    lines = "\n".join(f"- {a.question}" for a in asked)
    return (
        f"Please confirm first:\n{lines}\n"
        'This has not been requested yet. Reply "yes" or "haan" to go ahead.'
    )


def _is_a_choice(asked: Sequence[Asked]) -> bool:
    return len(frozenset[str]().union(*(a.item_ids for a in asked))) < sum(
        len(a.item_ids) for a in asked
    )


def agreed(chat: Conversation, action: Action) -> bool:
    """Whether the customer's latest message agrees to this action, as it is now."""
    if chat.made & _items(action):  # one yes, one request
        return False
    if isinstance(action, ExchangeAction) and _asked_outright(chat, action):
        return True
    if chat.asked and chat.reply.endswith(asks(chat.asked)):
        return _agreed_to_record(chat, action)
    if isinstance(action, RefundAction):
        return _agreed_to_refund(chat, action)
    return _agreed_to_exchange(chat, action)


def _agreed_to_record(chat: Conversation, action: Action) -> bool:
    """An answer to code's own question: for these items and this size, at this amount."""
    size = action.new_size if isinstance(action, ExchangeAction) else None
    record = Asked(_items(action), size, action.question())
    if record not in chat.asked:
        return False
    if not _is_a_choice(chat.asked):
        if len(chat.asked) == 1:
            return _is_yes(chat.said, _details(action)) and _names_all_of_it(chat.said, action)
        # Several requests: a detail would leave it open which of them the yes is for.
        return _is_yes(chat.said, _REFUND if size is None else _EXCHANGE)
    numbers = {str(n) for n in range(1, len(chat.asked) + 1)}
    known = _details(action) | {"option", "number"} | numbers
    if not _only_known_words(chat.said, known) or not _names_all_of_it(chat.said, action):
        return False
    if picked := [w for w in _words(chat.said) if w in numbers]:
        return picked == [str(chat.asked.index(record) + 1)]
    # Or by size, if the sizes are all there is to choose between.
    by_size = [a for a in chat.asked if a.new_size == size]
    return (
        isinstance(action, ExchangeAction)
        and all(a.new_size is not None for a in chat.asked)
        and by_size == [record]
        and bool(_sizes_named(chat.said, action))
    )


def _agreed_to_refund(chat: Conversation, refund: RefundAction) -> bool:
    """A yes to the model's own offer. The reply must show this amount and where it goes, say
    nothing code doesn't know, and end by asking. Of the checks made so far, that amount must
    fit this refund only."""
    amount = refund.amount_inr
    known = _details(refund) | {i.casefold() for i in refund.item_ids}
    offered = {
        (c.order_id, c.item_ids) for c in chat.checks if _shows_amount(chat.reply, c.amount_inr)
    }

    def allowed(sentence: str) -> frozenset[str]:
        words = set(_words(sentence))
        aside = not _shows_amount(sentence, amount) and not _names_destination(sentence, refund)
        if aside and (not words & {"cannot", "cant"} or words & {"add", "adjust", "courier"}):
            return known | _ASIDES
        return known | _REFUND_SAYS

    return (
        _is_offer(chat.reply, known | _REFUND_ASKS)
        and all(set(_words(s)) <= allowed(s) for s in _sentences(chat.reply))
        and _shows_amount(chat.reply, amount)
        and _names_destination(chat.reply, refund)
        and offered == {(refund.order_id, frozenset(refund.item_ids))}
        and _names_all_of_it(chat.reply, refund)
        and _names_all_of_it(chat.said, refund)
        and _is_yes(chat.said, _details(refund))
    )


def _agreed_to_exchange(chat: Conversation, exchange: ExchangeAction) -> bool:
    """A yes to the model's offer. There is no check to look up, so the order, the item and the
    size must all be in the chat. The customer may pick the size from several offered."""
    known = _details(exchange) | {exchange.item_id.casefold()}
    known |= {s.casefold() for s in exchange.sizes}
    in_reply = {s for s in exchange.sizes if s.casefold() in _words(chat.reply)}
    if _sizes_named(chat.said, exchange):
        says = _EXCHANGE_CHOICES
        offered = exchange.new_size in in_reply and (
            "?" not in chat.reply or _is_offer(chat.reply, known | says)
        )
    else:
        says = _EXCHANGE_SAYS
        offered = (
            _is_offer(chat.reply, known | _EXCHANGE_ASKS)
            and bool(_EXCHANGE & set(_words(chat.reply)))
            and in_reply - {exchange.bought} == {exchange.new_size}
        )
    return (
        offered
        and set(_words(chat.reply)) <= known | says
        and _is_yes(chat.said, _details(exchange))
        and _names_all_of_it(chat.said, exchange)
        and _is_the_order(chat, exchange.order_id)
        and _is_the_item(chat, exchange)
    )


def _asked_outright(chat: Conversation, exchange: ExchangeAction) -> bool:
    """The customer telling us to make this exchange, not asking about it: "Please exchange ..."
    or "... exchange kar do"."""
    words = _words(chat.said)
    while words and words[0] in {"please", "pls", "kindly", "ok", "okay", "yes", "haan"}:
        words = words[1:]
    told = bool(words) and (words[0] in _EXCHANGE or _has_go_ahead(chat.said))
    return (
        told
        and bool(_EXCHANGE & set(words))
        and _only_known_words(chat.said, _details(exchange))
        and bool(_sizes_named(chat.said, exchange))
        and _names_all_of_it(chat.said, exchange)
        and _is_the_order(chat, exchange.order_id)
        and _is_the_item(chat, exchange)
    )


def _is_offer(reply: str, known: frozenset[str]) -> bool:
    """Whether the reply asks one thing, at its end, and that is to go ahead."""
    sentences = _sentences(reply)
    asking = [s for s in sentences if "?" in s]
    return (
        len(asking) == 1
        and asking == sentences[-1:]
        and bool(_OFFER.search(asking[0].casefold()))
        and set(_words(asking[0])) <= known
    )


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if _words(s)]


def _shows_amount(text: str, amount_inr: str) -> bool:
    return bool({amount_inr, amount_inr.removesuffix(".00")} & set(_words(text)))


def _names_destination(text: str, refund: RefundAction) -> bool:
    return refund.refund_to.split(" (")[0] in " ".join(_words(text))


def _is_the_order(chat: Conversation, order_id: str) -> bool:
    """The last message that names any order names this one only."""
    for _, text in reversed(chat.shown):
        if ids := set(re.findall(r"ORD-\d+", text.upper())):
            return ids == {order_id}
    return False


def _is_the_item(chat: Conversation, exchange: ExchangeAction) -> bool:
    """The last of the recent messages that names an item of the order names this one only.
    A word that two of the order's items share names neither."""
    own = _own_words(exchange.names)
    for _, text in reversed(chat.shown[-3:]):
        if found := {item for item, words in own.items() if words & set(_words(text))}:
            return found == {exchange.item_id}
    return len(own) == 1


def _names_all_of_it(text: str, action: Action) -> bool:
    """Whether the text, if it names any detail, names no less and nothing else: "yes, the tee"
    isn't a yes to a tee and joggers, and "yes, size M" isn't one to swapping an M for an XL."""
    if isinstance(action, ExchangeAction):
        words = _words(text)
        sizes = [s for s in dict.fromkeys(words) if s in {x.casefold() for x in action.sizes}]
        new = action.new_size.casefold()
        return sizes in ([], [new], [action.bought.casefold(), new])
    own = _own_words(dict(enumerate(action.names)))
    any_name = set(_words(" ".join(action.names))) - _HARMLESS
    said = set(_words(text))
    return len(own) == 1 or not said & any_name or all(words & said for words in own.values())


def _sizes_named(text: str, exchange: ExchangeAction) -> bool:
    return exchange.new_size.casefold() in _words(text)


def _own_words[K](names: dict[K, str]) -> dict[K, set[str]]:
    """For each name, the words no other name here has."""
    words = {key: set(_words(name)) - _HARMLESS for key, name in names.items()}
    return {
        key: own - set[str]().union(*(w for k, w in words.items() if k != key))
        for key, own in words.items()
    }


def _items(action: Action) -> frozenset[str]:
    return frozenset(action.item_ids if isinstance(action, RefundAction) else [action.item_id])


def _details(action: Action) -> frozenset[str]:
    """The words of the action itself, which a yes may repeat."""
    if isinstance(action, RefundAction):
        whole = action.amount_inr.removesuffix(".00")
        text = " ".join([*action.names, action.order_id, action.amount_inr, whole])
        return _REFUND | set(_words(f"{text} {action.refund_to} rs rupees"))
    text = f"{action.names[action.item_id]} {action.order_id} {action.bought} {action.new_size}"
    return _EXCHANGE | set(_words(text))


def _words(text: str) -> list[str]:
    text = re.sub(r"['’]|(?<=\d),(?=\d)", "", unicodedata.normalize("NFKC", text).casefold())
    split = (w.strip(".-–—") for w in re.split(r'[\s,!?;:()/*"“”₹]+', text))
    return [w for w in split if w]


def _without(text: str, phrases: Iterable[str]) -> list[str]:
    """The words left once every whole phrase is taken out."""
    spaced = f" {' '.join(_words(text))} "
    for phrase in phrases:
        spaced = spaced.replace(f" {phrase} ", "  ")
    return spaced.split()


def _has_go_ahead(text: str) -> bool:
    spaced = f" {' '.join(_words(text))} "
    return any(f" {go} " in spaced for go in _GO_AHEAD)


def _is_yes(text: str, details: frozenset[str]) -> bool:
    return _has_go_ahead(text) and _only_known_words(text, details)


def _only_known_words(text: str, details: frozenset[str]) -> bool:
    left = _without(text, (*_GO_AHEAD, *_COURTESY))
    return "?" not in text and set(left) <= _HARMLESS | details


def load_conversation(conn: psycopg.Connection, conversation_id: int, turn: int) -> Conversation:
    shown: list[tuple[str, str]] = []
    reply_id: int | None = None  # the reply just before the latest message
    current = True
    for row in load_messages(conn, conversation_id):
        if row.role == "user":
            # A message from the page says which reply was on screen. If that isn't the one just
            # before it (a Retry after the chat moved on, a second tab), it answers neither (D34).
            from_page = row.client_message_id is not None or row.in_reply_to is not None
            current = not from_page or row.in_reply_to == reply_id
            reply_id = None
            shown.append(("user", row.content))
        elif row.role == "assistant" and row.content.strip() and shown:
            if shown[-1][0] == "assistant":  # the page shows a turn's last reply only
                shown.pop()
            shown.append(("assistant", row.content))
            reply_id = row.id
    made = _created_items(conn, conversation_id, turn)
    if not current:  # its own words still count: "Please exchange ..." with every detail
        return Conversation(tuple(shown[-1:]), made=made)
    checks = conn.execute(
        "SELECT args->>'order_id', args->'item_ids', result->>'amount_inr' FROM log.tool_calls"
        " WHERE conversation_id = %s AND turn < %s AND tool_name = 'check_refund_eligibility'"
        " AND result->>'eligible' = 'true' ORDER BY id",
        (conversation_id, turn),
    ).fetchall()
    return Conversation(
        tuple(shown),
        tuple(Check(o, frozenset(i), a) for o, i, a in checks),
        held_back(conn, conversation_id, turn - 1),
        made,
    )


def held_back(conn: psycopg.Connection, conversation_id: int, turn: int) -> tuple[Asked, ...]:
    """The calls this turn that wait for the customer's yes, once each and in order. A call for
    an item that was requested in the same turn is dropped: it can't happen any more."""
    rows = conn.execute(
        "SELECT args, result->>'needs_confirmation' FROM log.tool_calls WHERE conversation_id = %s"
        " AND turn = %s AND result->>'needs_confirmation' IS NOT NULL ORDER BY id",
        (conversation_id, turn),
    ).fetchall()
    made = _created_items(conn, conversation_id, turn)
    asked = [Asked(_items_of(args), args.get("new_size"), question) for args, question in rows]
    return tuple(dict.fromkeys(a for a in asked if not a.item_ids & made))


def _created_items(conn: psycopg.Connection, conversation_id: int, turn: int) -> frozenset[str]:
    rows = conn.execute(
        "SELECT args FROM log.tool_calls WHERE conversation_id = %s AND turn = %s"
        " AND result->>'created' = 'true'",
        (conversation_id, turn),
    ).fetchall()
    return frozenset[str]().union(*(_items_of(args) for (args,) in rows))


def _items_of(args: dict[str, object]) -> frozenset[str]:
    """The items of a logged request_refund or request_exchange call that got past its checks."""
    items = args.get("item_ids") or [args["item_id"]]
    assert isinstance(items, list)
    return frozenset(str(i) for i in items)


def customer_agreed(
    conn: psycopg.Connection, conversation_id: int, turn: int, action: Action
) -> bool:
    return agreed(load_conversation(conn, conversation_id, turn), action)
