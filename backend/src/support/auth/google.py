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
    """Google's keys, fetched on first use; PyJWT caches the key set for 5 minutes.

    Three steps, so each failure has one meaning (M8 final review):
    1. Read the token's key ID. A token that can't be read is a bad token.
    2. Get Google's key set. Anything that stops that (no connection, an error page,
       a cut-off or non-JSON body, an empty set) means sign-in can't be checked
       right now: KeysUnavailable, the 503. PyJWT wraps only some of these, so
       every exception is caught here.
    3. Find the key ID in the set. A key ID Google doesn't publish is a bad token.
    """
    client = jwt.PyJWKClient(GOOGLE_CERTS_URL, timeout=5)

    def lookup(token: str) -> Any:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError:
            raise TokenError("not a valid token") from None
        if not isinstance(kid, str):
            raise TokenError("the token names no key")
        try:
            signing_keys = client.get_signing_keys()
        except Exception:  # noqa: BLE001 (see step 2 above)
            raise KeysUnavailable("Google's keys couldn't be fetched") from None
        key = client.match_kid(signing_keys, kid)
        if key is None:
            raise TokenError("the token's key isn't one of Google's")
        return key.key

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
