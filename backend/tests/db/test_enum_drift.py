"""The Python value lists and the SQL CHECK lists name the same values (M2 plan, Tasks 3, 6;
M3 plan, Task 1).

Both directions: a Python value the CHECK lacks would fail only at insert time, and a
CHECK value Python lacks would be a status the code can't represent.
"""

import re
from enum import StrEnum
from typing import get_args

import psycopg
import pytest

from support.db.conversations import Architecture
from support.db.messages import Agent, Role
from support.domain import Category, OrderStatus, PaymentMethod, RefundMethod
from support.llm.wrapper import ErrorClass
from support.tools.dispatch import LoggedErrorClass
from support.tools.schemas import HandoffReason

pytestmark = pytest.mark.db


def _values(enum: type[StrEnum]) -> set[str]:
    return {e.value for e in enum}


# (schema, constraint name) -> the values the Python code uses.
CHECKS: dict[tuple[str, str], set[str]] = {
    ("store", "orders_status_check"): _values(OrderStatus),
    ("store", "orders_payment_method_check"): _values(PaymentMethod),
    ("store", "refund_requests_refund_method_check"): _values(RefundMethod),
    ("store", "products_category_check"): _values(Category),
    ("store", "handoffs_reason_check"): _values(HandoffReason),
    ("log", "llm_calls_error_class_check"): set(get_args(ErrorClass)),
    ("log", "tool_calls_error_class_check"): set(get_args(LoggedErrorClass)),
    ("log", "conversations_architecture_check"): set(get_args(Architecture)),
    ("log", "messages_role_check"): set(get_args(Role)),
    ("log", "messages_agent_check"): set(get_args(Agent)),
}


def _check_values(conn: psycopg.Connection, schema: str, name: str) -> set[str]:
    row = conn.execute(
        "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
        " JOIN pg_namespace n ON n.oid = c.connamespace"
        " WHERE n.nspname = %s AND c.conname = %s",
        (schema, name),
    ).fetchone()
    assert row is not None, f"no CHECK constraint named {schema}.{name}"
    # Postgres shows IN (...) as = ANY (ARRAY['a'::text, 'b'::text]).
    return set(re.findall(r"'([^']*)'", row[0]))


def test_enums_match_check_constraints(conn: psycopg.Connection) -> None:
    for (schema, name), values in CHECKS.items():
        assert _check_values(conn, schema, name) == values, name
