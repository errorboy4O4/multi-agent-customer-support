"""The API on the test database, with a scripted model (M6 plan, Task 2).

CI never calls an LLM (D12): every test scripts the model's replies.
"""

from collections.abc import Iterator

import psycopg
import pytest
from api_helpers import chat_client, settings_for
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from google_keys import FakeGoogleKeys

from support.api.app import create_app


@pytest.fixture
def model() -> ScriptedChatModel:
    """Tests add replies with `model.replies.extend(...)` before each message."""
    return ScriptedChatModel(replies=[])


@pytest.fixture(scope="session")
def google() -> FakeGoogleKeys:
    """Plays Google: signs ID tokens, and serves the key that checks them (M8 Task 2)."""
    return FakeGoogleKeys()


@pytest.fixture
def api(
    db: psycopg.Connection, fresh_db: str, model: ScriptedChatModel, google: FakeGoogleKeys
) -> Iterator[TestClient]:
    # `db` resets the store before and after, so every test starts from the seed.
    # It keeps the log, and the message and session caps count log rows: without this, enough
    # messages in earlier test files would use up the demo's caps here.
    db.execute("TRUNCATE log.llm_calls, log.tool_calls, log.messages, log.conversations CASCADE")
    app = create_app(settings_for(fresh_db), chat_client(model), google_keys=google.lookup)
    with TestClient(app) as client:
        yield client
