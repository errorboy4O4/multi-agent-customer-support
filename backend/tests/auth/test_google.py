"""Verifying Google ID tokens (M8 plan, Task 1; D22)."""

import ssl
import time
from email.message import Message
from urllib.error import HTTPError, URLError

import jwt
import pytest
from google_keys import TEST_CLIENT_ID, Failure, FakeCertsEndpoint, FakeGoogleKeys, new_private_key

from support.auth.google import (
    GOOGLE_CERTS_URL,
    GOOGLE_ISSUERS,
    GoogleIdentity,
    KeysUnavailable,
    TokenError,
    google_keys,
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


# The real google_keys() wrapper, with only the HTTP fetch replaced (M8 final review).
# Anything that stops us getting Google's key set means sign-in can't be checked right
# now (503); only a token whose key ID Google doesn't publish is a bad token (401).


@pytest.fixture
def certs(monkeypatch: pytest.MonkeyPatch) -> FakeCertsEndpoint:
    return FakeCertsEndpoint(monkeypatch)


def test_real_lookup_verifies_a_token_with_googles_published_key(
    keys: FakeGoogleKeys, certs: FakeCertsEndpoint
) -> None:
    certs.body = keys.jwks()
    identity = verify_id_token(keys.token(), client_id=TEST_CLIENT_ID, key_for=google_keys())
    assert identity.sub == "1001"


def _refused(certs: FakeCertsEndpoint) -> None:
    certs.refuse = URLError(ConnectionRefusedError("refused"))


def _http_500(certs: FakeCertsEndpoint) -> None:
    certs.refuse = HTTPError(GOOGLE_CERTS_URL, 500, "Server Error", Message(), None)


def _timeout(certs: FakeCertsEndpoint) -> None:
    certs.refuse = TimeoutError("timed out")


def _not_json(certs: FakeCertsEndpoint) -> None:
    certs.body = b"<html>Sign in to this Wi-Fi network</html>"


def _reset_mid_body(certs: FakeCertsEndpoint) -> None:
    certs.fail_mid_body = ConnectionResetError("reset by peer")


def _tls_error_mid_body(certs: FakeCertsEndpoint) -> None:
    certs.fail_mid_body = ssl.SSLError("decryption failed")


def _empty_key_set(certs: FakeCertsEndpoint) -> None:
    certs.body = b'{"keys": []}'


def _json_list(certs: FakeCertsEndpoint) -> None:
    certs.body = b"[]"


@pytest.mark.parametrize(
    "failure",
    [
        _refused,
        _http_500,
        _timeout,
        _not_json,
        _reset_mid_body,
        _tls_error_mid_body,
        _empty_key_set,
        _json_list,
    ],
)
def test_real_lookup_maps_every_fetch_failure_to_keys_unavailable(
    keys: FakeGoogleKeys, certs: FakeCertsEndpoint, failure: Failure
) -> None:
    failure(certs)
    with pytest.raises(KeysUnavailable):
        google_keys()(keys.token())


def test_real_lookup_key_id_google_does_not_publish_is_a_bad_token(
    keys: FakeGoogleKeys, certs: FakeCertsEndpoint
) -> None:
    certs.body = keys.jwks(kid="another-key")
    with pytest.raises(TokenError):
        google_keys()(keys.token())


def test_real_lookup_refuses_garbage_without_fetching(certs: FakeCertsEndpoint) -> None:
    with pytest.raises(TokenError):
        google_keys()("not-a-jwt")
    assert certs.fetches == 0


def test_real_lookup_refuses_a_token_without_a_key_id_without_fetching(
    keys: FakeGoogleKeys, certs: FakeCertsEndpoint
) -> None:
    certs.body = keys.jwks()
    no_kid = jwt.encode({"sub": "1001"}, keys.private_key, algorithm="RS256")
    with pytest.raises(TokenError):
        google_keys()(no_kid)
    assert certs.fetches == 0
