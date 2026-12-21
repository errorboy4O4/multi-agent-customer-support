"""Bearer tokens, for staff (D22) and for customer sessions (audit, 21 Dec 2026).

A token is random and given to the browser once. Only its SHA-256 is stored, so a copy
of the database can't be used to sign in or to take over a chat.
"""

import hashlib
import secrets


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
