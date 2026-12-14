"""Verifying Google ID tokens (M8 plan, Task 1; D22)."""

import time

import jwt
import pytest
from google_keys import TEST_CLIENT_ID, FakeGoogleKeys, new_private_key

from support.auth.google import (
    GOOGLE_ISSUERS,
    GoogleIdentity,
    KeysUnavailable,
    TokenError,
    verify_id_token,
)


@pytest.fixture(scope="module")
def keys() -> FakeGoogleKeys:
    return FakeGoogleKeys()


def verify(keys: FakeGoogleKeys, token: str) -> GoogleIdentity:
    return verify_id_token(token, client_id=TEST_CLIENT_ID, key_for=keys.lookup)


def test_valid_token_gives_the_identity(keys: FakeGoogleKeys) -> None:
    assert verify(keys, keys.token()) == GoogleIdentity("staff@example.com", True, "1001")


def test_unverified_email_is_returned_not_enforced(keys: FakeGoogleKeys) -> None:
    assert verify(keys, keys.token(email_verified=False)).email_verified is False


def test_wrong_audience_is_refused(keys: FakeGoogleKeys) -> None:
    with pytest.raises(TokenError):
        verify(keys, keys.token(aud="someone-else.apps.googleusercontent.com"))


@pytest.mark.parametrize("iss", GOOGLE_ISSUERS)
def test_both_google_issuers_pass(keys: FakeGoogleKeys, iss: str) -> None:
    assert verify(keys, keys.token(iss=iss)).email == "staff@example.com"


def test_wrong_issuer_is_refused(keys: FakeGoogleKeys) -> None:
    with pytest.raises(TokenError):
        verify(keys, keys.token(iss="https://evil.example"))


def test_expiry_has_60_seconds_of_leeway(keys: FakeGoogleKeys) -> None:
    assert verify(keys, keys.token(exp_in=-30)).sub == "1001"
    with pytest.raises(TokenError):
        verify(keys, keys.token(exp_in=-120))


def test_signature_from_another_key_is_refused(keys: FakeGoogleKeys) -> None:
    with pytest.raises(TokenError):
        verify(keys, keys.token(key=new_private_key()))


def test_unsigned_token_is_refused(keys: FakeGoogleKeys) -> None:
    now = int(time.time())
    claims = {
        "iss": GOOGLE_ISSUERS[1],
        "aud": TEST_CLIENT_ID,
        "iat": now,
        "exp": now + 3600,
        "sub": "1001",
        "email": "staff@example.com",
        "email_verified": True,
    }
    with pytest.raises(TokenError):
        verify(keys, jwt.encode(claims, "", algorithm="none"))


@pytest.mark.parametrize("missing", ["email", "sub"])
def test_missing_email_or_sub_is_refused(keys: FakeGoogleKeys, missing: str) -> None:
    token = keys.token(email=None) if missing == "email" else keys.token(sub=None)
    with pytest.raises(TokenError):
        verify(keys, token)


def test_garbage_is_refused(keys: FakeGoogleKeys) -> None:
    with pytest.raises(TokenError):
        verify(keys, "not-a-jwt")


def test_key_fetch_failure_is_keys_unavailable(keys: FakeGoogleKeys) -> None:
    def unreachable(token: str) -> object:
        raise KeysUnavailable("Google's keys couldn't be fetched")

    with pytest.raises(KeysUnavailable):
        verify_id_token(keys.token(), client_id=TEST_CLIENT_ID, key_for=unreachable)
