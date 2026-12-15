"""Google ID tokens signed with a local test key (M8 plan, Task 1).

The verification code runs for real against these tokens: only the key differs from
Google's, so nothing about Google is mocked except where its public keys come from.
"""

import io
import json
import time
import urllib.request
from collections.abc import Callable
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

TEST_CLIENT_ID = "test-client.apps.googleusercontent.com"
KID = "test-key-1"


def new_private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeGoogleKeys:
    """One key pair. `lookup` plays Google's key endpoint; `token` plays Google."""

    def __init__(self) -> None:
        self.private_key = new_private_key()

    def lookup(self, token: str) -> Any:
        return self.private_key.public_key()

    def token(
        self,
        email: str | None = "staff@example.com",
        *,
        email_verified: bool = True,
        aud: str = TEST_CLIENT_ID,
        iss: str = "https://accounts.google.com",
        exp_in: int = 3600,
        sub: str | None = "1001",
        key: rsa.RSAPrivateKey | None = None,
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": iss,
            "aud": aud,
            "iat": now - 10,
            "exp": now + exp_in,
            "email_verified": email_verified,
        }
        if email is not None:
            claims["email"] = email
        if sub is not None:
            claims["sub"] = sub
        return jwt.encode(claims, key or self.private_key, algorithm="RS256", headers={"kid": KID})

    def jwks(self, kid: str = KID) -> bytes:
        """The key set Google's certs endpoint would serve, holding this key under `kid`."""
        jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(self.private_key.public_key()))
        jwk.update(kid=kid, alg="RS256", use="sig")
        return json.dumps({"keys": [jwk]}).encode()


class _Response(io.BytesIO):
    """A urllib response: a readable body, optionally failing partway through."""

    def __init__(self, body: bytes, fail_with: BaseException | None) -> None:
        super().__init__(body)
        self.fail_with = fail_with

    def read(self, size: int | None = -1) -> bytes:
        if self.fail_with is not None:
            raise self.fail_with
        return super().read(size)


class FakeCertsEndpoint:
    """Replaces only the HTTP fetch behind PyJWT's key client (M8 final review).

    PyJWT builds a urllib opener and calls `json.load` on its response. Patching
    `urllib.request.build_opener` leaves PyJWT's own parsing, key-set and caching code
    running for real. Set `body`, `refuse` (opening fails) or `fail_mid_body`.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.body = b""
        self.refuse: BaseException | None = None
        self.fail_mid_body: BaseException | None = None
        self.fetches = 0
        monkeypatch.setattr(urllib.request, "build_opener", self._build_opener)

    def _build_opener(self, *handlers: Any) -> Any:
        endpoint = self

        class Opener:
            def open(self, request: Any, timeout: float | None = None) -> _Response:
                endpoint.fetches += 1
                if endpoint.refuse is not None:
                    raise endpoint.refuse
                return _Response(endpoint.body, endpoint.fail_mid_body)

        return Opener()


Failure = Callable[[FakeCertsEndpoint], None]
