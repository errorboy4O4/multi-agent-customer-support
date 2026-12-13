"""The demo's reseed on startup (D13; M7 plan, Task 3, Review Focus 4)."""

import psycopg
import pytest
from api_helpers import chat_client, settings_for
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient

from support.api.app import create_app
from support.db.reset import table_hashes

CHANGED = "Startup Test Name"


def _change_the_store(db: psycopg.Connection) -> None:
    db.execute("UPDATE store.customers SET full_name = %s WHERE id = 1", (CHANGED,))


def _name(db: psycopg.Connection) -> str:
    row = db.execute("SELECT full_name FROM store.customers WHERE id = 1").fetchone()
    assert row is not None
    return str(row[0])


@pytest.mark.db
def test_startup_reseeds_with_the_flag(db: psycopg.Connection, fresh_db: str) -> None:
    seed = table_hashes(db)  # the db fixture has just reset the store
    _change_the_store(db)
    app = create_app(
        settings_for(fresh_db, reseed=True), chat_client(ScriptedChatModel(replies=[]))
    )
    with TestClient(app):  # entering runs the startup
        pass
    assert table_hashes(db) == seed


@pytest.mark.db
def test_startup_leaves_the_store_alone_without_the_flag(
    db: psycopg.Connection, fresh_db: str
) -> None:
    _change_the_store(db)
    app = create_app(settings_for(fresh_db), chat_client(ScriptedChatModel(replies=[])))
    with TestClient(app):
        pass
    assert _name(db) == CHANGED
