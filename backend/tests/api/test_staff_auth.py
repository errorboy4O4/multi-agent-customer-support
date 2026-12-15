"""Staff sign-in: the login, me and logout routes (M8 plan, Task 2; D22)."""

import hashlib
from collections.abc import Iterator

import psycopg
import pytest
from api_helpers import STAFF_EMAIL, chat_client, settings_for, staff_login, start
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from google_keys import FakeCertsEndpoint, FakeGoogleKeys

from support.api.app import create_app
from support.api.deps import STAFF_SIGNED_OUT
from support.api.staff_auth import GOOGLE_UNAVAILABLE, NOT_A_GOOGLE_TOKEN, NOT_STAFF
from support.auth.google import KeysUnavailable, google_keys


def sessions(db: psycopg.Connection) -> list[tuple[str, str]]:
    return db.execute("SELECT token_hash, email FROM auth.staff_sessions").fetchall()


@pytest.fixture(autouse=True)
def no_staff_sessions(db: psycopg.Connection) -> Iterator[None]:
    # auth.staff_sessions survives the store reset on purpose, so tests clear it themselves.
    db.execute("DELETE FROM auth.staff_sessions")
    yield
    db.execute("DELETE FROM auth.staff_sessions")


def login(api: TestClient, credential: str):  # noqa: ANN201 (a TestClient response)
    return api.post("/api/staff/login", json={"credential": credential})


def test_login_with_an_allowlisted_account_gives_a_staff_token(
    api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection
) -> None:
    response = login(api, google.token(STAFF_EMAIL))
    assert response.status_code == 200
    token = response.json()["token"]
    assert response.json()["email"] == STAFF_EMAIL
    # Only the token's hash is stored: a copy of the database can't be used to sign in.
    assert sessions(db) == [(hashlib.sha256(token.encode()).hexdigest(), STAFF_EMAIL)]
    assert db.execute(
        "SELECT count(*) FROM auth.staff_sessions WHERE token_hash = %s", (token,)
    ).fetchone() == (0,)


def test_login_matches_the_allowlist_ignoring_case(api: TestClient, google: FakeGoogleKeys) -> None:
    response = login(api, google.token("Staff@Example.COM"))
    assert response.status_code == 200
    assert response.json()["email"] == STAFF_EMAIL


def test_login_with_another_google_account_is_403(
    api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection
) -> None:
    response = login(api, google.token("someone@gmail.com"))
    assert (response.status_code, response.json()["detail"]) == (403, NOT_STAFF)
    assert sessions(db) == []


def test_login_with_an_unverified_email_is_403(
    api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection
) -> None:
    response = login(api, google.token(STAFF_EMAIL, email_verified=False))
    assert (response.status_code, response.json()["detail"]) == (403, NOT_STAFF)
    assert sessions(db) == []


def test_login_with_a_token_for_another_client_is_401(
    api: TestClient, google: FakeGoogleKeys
) -> None:
    response = login(api, google.token(STAFF_EMAIL, aud="other.apps.googleusercontent.com"))
    assert (response.status_code, response.json()["detail"]) == (401, NOT_A_GOOGLE_TOKEN)


def test_login_when_google_keys_are_unreachable_is_503(
    db: psycopg.Connection, fresh_db: str, google: FakeGoogleKeys
) -> None:
    def unreachable(token: str) -> object:
        raise KeysUnavailable("Google's keys couldn't be fetched")

    app = create_app(
        settings_for(fresh_db), chat_client(ScriptedChatModel(replies=[])), google_keys=unreachable
    )
    with TestClient(app) as client:
        response = login(client, google.token(STAFF_EMAIL))
    assert (response.status_code, response.json()["detail"]) == (503, GOOGLE_UNAVAILABLE)


def test_login_when_google_serves_an_unusable_key_set_is_503(
    fresh_db: str, google: FakeGoogleKeys, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real key lookup, with only its HTTP fetch replaced: a captive-portal page.
    certs = FakeCertsEndpoint(monkeypatch)
    certs.body = b"<html>Sign in to this Wi-Fi network</html>"
    app = create_app(
        settings_for(fresh_db),
        chat_client(ScriptedChatModel(replies=[])),
        google_keys=google_keys(),
    )
    with TestClient(app) as client:
        response = login(client, google.token(STAFF_EMAIL))
    assert (response.status_code, response.json()["detail"]) == (503, GOOGLE_UNAVAILABLE)


def test_login_credential_over_4096_characters_is_422(api: TestClient) -> None:
    assert login(api, "x" * 4097).status_code == 422


def test_me_returns_the_signed_in_email(api: TestClient, google: FakeGoogleKeys) -> None:
    response = api.get("/api/staff/me", headers=staff_login(api, google))
    assert response.json() == {"email": STAFF_EMAIL}


def test_logout_ends_the_session(
    api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection
) -> None:
    headers = staff_login(api, google)
    assert api.post("/api/staff/logout", headers=headers).status_code == 200
    response = api.get("/api/staff/me", headers=headers)
    assert (response.status_code, response.json()["detail"]) == (401, STAFF_SIGNED_OUT)
    assert sessions(db) == []


def test_expired_staff_session_is_401(
    api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection
) -> None:
    headers = staff_login(api, google)
    db.execute("UPDATE auth.staff_sessions SET expires_at = now() - interval '1 second'")
    assert api.get("/api/staff/me", headers=headers).status_code == 401


def test_removed_from_allowlist_is_signed_out(
    api: TestClient, google: FakeGoogleKeys, db: psycopg.Connection, fresh_db: str
) -> None:
    headers = staff_login(api, google)
    # The same database after a redeploy with STAFF_EMAILS changed.
    app = create_app(
        settings_for(fresh_db, staff=frozenset({"other@example.com"})),
        chat_client(ScriptedChatModel(replies=[])),
        google_keys=google.lookup,
    )
    with TestClient(app) as client:
        assert client.get("/api/staff/me", headers=headers).status_code == 401
    assert sessions(db) == []


def test_customer_token_is_not_a_staff_token(api: TestClient) -> None:
    customer = start(api)["X-Session-Token"]
    response = api.get("/api/staff/me", headers={"X-Staff-Token": customer})
    assert response.status_code == 401


def test_missing_staff_token_is_401(api: TestClient) -> None:
    response = api.get("/api/staff/me")
    assert (response.status_code, response.json()["detail"]) == (401, STAFF_SIGNED_OUT)
