"""Google ID tokens signed with a local test key (M8 plan, Task 1).

The verification code runs for real against these tokens: only the key differs from
Google's, so nothing about Google is mocked except where its public keys come from.
"""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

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
