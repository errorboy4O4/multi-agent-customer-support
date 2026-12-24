"""The guided demo's suggested questions still fit the seed (22 Dec 2026 review; D27).

frontend/src/demo/guided.json names one customer and the questions the chat offers. This
checks, with the real tools and no model, that each question's order says what the demo
expects after a reseed, and still gives a sound answer after earlier visitors went through
with every offer (an exchange, a refund request, a handoff). The live demo reseeds on every
start (D13), so it goes back to the first state after it sleeps.
"""

import json
import re
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fakes import said_yes

from support.db.conversations import create_conversation
from support.seed.build import STORE_NOW
from support.tools.context import ToolContext
from support.tools.impl import (
    check_refund_eligibility,
    create_handoff,
    get_order,
    request_exchange,
    request_refund,
)
from support.tools.schemas import HandoffReason

pytestmark = pytest.mark.db

GUIDED = Path(__file__).resolve().parents[3] / "frontend" / "src" / "demo" / "guided.json"
DEMO: dict[str, Any] = json.loads(GUIDED.read_text(encoding="utf-8"))
CUSTOMER: int = DEMO["customer"]["id"]
TEXTS: list[str] = [s["text"] for s in DEMO["suggestions"]]


def _ctx(db: psycopg.Connection) -> ToolContext:
    return ToolContext(
        db, CUSTOMER, create_conversation(db, CUSTOMER), turn=1, now=STORE_NOW, agreed=said_yes
    )


def _in_transaction(db: psycopg.Connection, tool: Any, *args: Any) -> Any:
    """The tools that lock the order run inside a transaction, as run_tool runs them."""
    with db.transaction():
        return tool(*args)


def _stock(db: psycopg.Connection, size: str) -> int:
    row = db.execute(
        "SELECT v.stock FROM store.product_variants v JOIN store.products p"
        " ON p.id = v.product_id WHERE p.name = 'Striped Polo Tee' AND v.size = %s",
        (size,),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _answers(db: psycopg.Connection) -> dict[str, Any]:
    """What the tools say to each suggested question's order."""
    ctx = _ctx(db)
    return {
        "track": get_order(ctx, "ORD-1064")["status"],
        "hinglish": get_order(ctx, "ORD-1144")["status"],
        "exchange": _in_transaction(db, request_exchange, ctx, "ORD-1022", "ITM-1022-1", "L"),
        "refund": check_refund_eligibility(ctx, "ORD-1002", ["ITM-1002-1"]),
    }


def test_the_featured_customer_is_who_the_page_says(db: psycopg.Connection) -> None:
    names = [
        r[0] for r in db.execute("SELECT full_name FROM store.customers WHERE id = %s", (CUSTOMER,))
    ]
    assert names == [DEMO["customer"]["name"]]
    # The chat shows the suggestions by the session's customer name, so it must be unique.
    same = db.execute(
        "SELECT count(*) FROM store.customers WHERE full_name = %s", (DEMO["customer"]["name"],)
    ).fetchone()
    assert same == (1,)


def test_every_suggested_order_is_the_featured_customers(db: psycopg.Connection) -> None:
    named = sorted({o for text in TEXTS for o in re.findall(r"ORD-\d+", text)})
    assert named == ["ORD-1002", "ORD-1022", "ORD-1064", "ORD-1144"]
    owners = db.execute(
        "SELECT DISTINCT customer_id FROM store.orders WHERE id = ANY(%s)", (named,)
    ).fetchall()
    assert owners == [(CUSTOMER,)]


def test_after_a_reseed(db: psycopg.Connection) -> None:
    answers = _answers(db)
    assert answers["track"] == "shipped"
    assert answers["hinglish"] == "out_for_delivery"
    # L has no stock and stock only ever goes down, so this question can never book an
    # exchange: the customer has to say yes to another size first.
    assert answers["exchange"] == {
        "created": False,
        "verdict": "out_of_stock",
        "available_sizes": ["S", "XL"],
    }
    assert _stock(db, "L") == 0
    # Read-only: the amount is shown, and nothing is requested until the customer says so.
    assert answers["refund"]["eligible"] is True
    assert answers["refund"]["amount_inr"] == "629.03"
    assert answers["refund"]["refund_to"] == "store credit"
    assert db.execute(
        "SELECT count(*) FROM store.exchanges WHERE order_id = 'ORD-1022'"
    ).fetchone() == (0,)


def test_after_visitors_went_through_with_every_offer(db: psycopg.Connection) -> None:
    ctx = _ctx(db)
    _in_transaction(db, request_exchange, ctx, "ORD-1022", "ITM-1022-1", "XL")
    first = _in_transaction(db, request_refund, ctx, "ORD-1002", ["ITM-1002-1"], "doesn't fit")
    create_handoff(ctx, HandoffReason.HUMAN_REQUESTED, "Wants a person.")
    xl, requests = (
        _stock(db, "XL"),
        db.execute("SELECT count(*) FROM store.refund_requests").fetchone(),
    )

    answers = _answers(db)
    assert (answers["track"], answers["hinglish"]) == ("shipped", "out_for_delivery")
    # Truthful answers about what an earlier visitor did, and nothing new is created.
    assert answers["exchange"] == {"created": False, "verdict": "already_exchanged"}
    assert answers["refund"]["eligible"] is False
    assert set(answers["refund"]["items"].values()) == {"already_requested"}
    # A second yes to the same refund gets the first request back (D10 rule a).
    again = _in_transaction(db, request_refund, _ctx(db), "ORD-1002", ["ITM-1002-1"], "no")
    assert again["created"] is False and again["request_id"] == first["request_id"]
    assert _stock(db, "XL") == xl
    assert db.execute("SELECT count(*) FROM store.refund_requests").fetchone() == requests
