"""The API contract the frontend's types come from (M6 plan, decision 11)."""

import json
from pathlib import Path

from api_helpers import chat_client, settings_for
from fakes import ScriptedChatModel

from support.api.app import create_app

SCHEMA = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


def test_committed_schema_matches_the_app() -> None:
    app = create_app(
        settings_for("postgresql://unused/x_test"), chat_client(ScriptedChatModel(replies=[]))
    )
    committed = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert committed == app.openapi(), (
        "frontend/openapi.json is out of date: from backend/, run"
        " `uv run python -m support.api.openapi`, then regenerate the frontend's types"
    )
