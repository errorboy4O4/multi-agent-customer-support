"""Verifying a Google ID token ourselves (M8 plan, Task 1; D22).

The browser gets the token from Google Identity Services and sends it once, to log in.
Nothing in it is believed until the signature checks out against Google's published
keys and the claims say it was issued by Google, for this app's client ID, and hasn't
expired. Whether the email is verified is returned, not enforced: the login route
decides what an unverified email means.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt

GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
LEEWAY_S = 60  # tolerated clock difference between Google and this server

# Given the raw token, the public key that should have signed it.
KeyLookup = Callable[[str], Any]


class TokenError(Exception):
    """The token can't be trusted (401). The message never contains the token."""


class KeysUnavailable(Exception):
    """Google's keys couldn't be fetched, so no token can be checked (503)."""


@dataclass(frozen=True)
class GoogleIdentity:
    email: str
    email_verified: bool
    sub: str  # Google's stable account ID


def google_keys() -> KeyLookup:
    """Google's keys, fetched on first use and cached by PyJWT. A network failure is
    KeysUnavailable; a key ID Google doesn't publish is a bad token."""
    client = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_keys=True, timeout=5)

    def lookup(token: str) -> Any:
        try:
            return client.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError:
            raise KeysUnavailable("Google's keys couldn't be fetched") from None
        except jwt.PyJWKClientError:
            raise TokenError("the token's key isn't one of Google's") from None
        except jwt.PyJWTError:
            raise TokenError("not a valid token") from None

    return lookup


def verify_id_token(token: str, *, client_id: str, key_for: KeyLookup) -> GoogleIdentity:
    try:
        claims = jwt.decode(
            token,
            key_for(token),
            algorithms=["RS256"],
            audience=client_id,
            issuer=list(GOOGLE_ISSUERS),
            leeway=LEEWAY_S,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "email"]},
        )
    except jwt.PyJWTError:
        raise TokenError("not a valid Google ID token for this app") from None
    return GoogleIdentity(
        email=str(claims["email"]),
        email_verified=claims.get("email_verified") is True,
        sub=str(claims["sub"]),
    )
