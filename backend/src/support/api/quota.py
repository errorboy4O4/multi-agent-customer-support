"""Hashing visitors' addresses (M6 plan, decision 8). Task 3 adds the caps (D13)."""

import hashlib
import hmac


def hash_ip(address: str, key: str) -> str:
    """HMAC-SHA256 of the address, as hex. Without the key it can't be reversed by trying
    every IPv4 address, as a plain hash could."""
    return hmac.new(key.encode(), address.encode(), hashlib.sha256).hexdigest()
