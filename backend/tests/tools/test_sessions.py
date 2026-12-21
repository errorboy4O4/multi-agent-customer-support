"""Session tokens: the customer is always looked up on the server (D11 tightening 1).
Only a token's SHA-256 is stored, like a staff token's (audit, 21 Dec 2026)."""

import hashlib
from datetime import datetime

import psycopg
import pytest

from support.db.reset import reset_store
from support.seed.build import STORE_NOW
from support.tools.context import SessionError, create_session, customer_for_session

pytestmark = pytest.mark.db


def test_session_round_trip(db: psycopg.Connection) -> None:
    first, second = create_session(db, 1, STORE_NOW), create_session(db, 2, STORE_NOW)
    assert (customer_for_session(db, first), customer_for_session(db, second)) == (1, 2)
    # The store clock, not the database's now() (M3 decision 1).
    created = db.execute("SELECT created_at FROM store.sessions").fetchall()
    assert created == [(STORE_NOW,), (STORE_NOW,)]


def test_tokens_are_random(db: psycopg.Connection) -> None:
    first, second = create_session(db, 1, STORE_NOW), create_session(db, 1, STORE_NOW)
    assert first != second
    assert min(len(first), len(second)) >= 40


def test_unknown_token_is_refused(db: psycopg.Connection) -> None:
    with pytest.raises(SessionError) as caught:
        customer_for_session(db, "no-such-token")
    assert "no-such-token" not in str(caught.value)  # a token is a secret: never in an error


def test_token_cleared_by_reset_is_refused(db: psycopg.Connection) -> None:
    token = create_session(db, 1, STORE_NOW)
    reset_store(db)
    with pytest.raises(SessionError):
        customer_for_session(db, token)


def test_session_refuses_naive_now(db: psycopg.Connection) -> None:
    with pytest.raises(ValueError, match="naive"):
        create_session(db, 1, datetime(2026, 12, 1, 12, 0))


def test_only_the_token_hash_is_stored(db: psycopg.Connection) -> None:
    token = create_session(db, 1, STORE_NOW)
    stored = db.execute("SELECT token_hash FROM store.sessions").fetchall()
    assert stored == [(hashlib.sha256(token.encode()).hexdigest(),)]
    assert token not in str(stored)


def test_a_stored_value_does_not_sign_in(db: psycopg.Connection) -> None:
    # A copy of the table, or a plain token left from before the hashing, is no token.
    db.execute("INSERT INTO store.sessions (token_hash, customer_id) VALUES ('plain-old', 1)")
    with pytest.raises(SessionError):
        customer_for_session(db, "plain-old")
