"""The interactive API docs: on locally, off on the deployed demo (audit, 21 Dec 2026).

DEMO_RESEED=1 is set only on the deployed demo (D13), so it also turns the docs off there.
The TestClients below are not entered, so startup (and its reseed) never runs.
"""

import pytest
from api_helpers import chat_client, settings_for
from fakes import ScriptedChatModel
from fastapi import FastAPI
from fastapi.testclient import TestClient

from support.api.app import create_app

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


def _app(*, reseed: bool) -> FastAPI:
    settings = settings_for("postgresql://unused/x_test", reseed=reseed)
    return create_app(settings, chat_client(ScriptedChatModel(replies=[])))


def _client(*, reseed: bool) -> TestClient:
    return TestClient(_app(reseed=reseed))


@pytest.mark.parametrize("path", DOC_PATHS)
def test_docs_are_served_locally(path: str) -> None:
    assert _client(reseed=False).get(path).status_code == 200


@pytest.mark.parametrize("path", DOC_PATHS)
def test_docs_are_off_on_the_deployed_demo(path: str) -> None:
    assert _client(reseed=True).get(path).status_code == 404


def test_the_schema_is_still_built_on_the_deployed_demo() -> None:
    """frontend/openapi.json comes from app.openapi(), which doesn't need the route."""
    assert _app(reseed=True).openapi() == _app(reseed=False).openapi()
