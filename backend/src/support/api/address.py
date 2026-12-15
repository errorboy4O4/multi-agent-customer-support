"""The visitor's address behind a proxy (M7 plan, decision 4; D13; D24).

Render's proxy appends the address it saw to X-Forwarded-For and keeps whatever the
visitor sent before it, so only the entries the trusted proxies added can be believed.
With `trusted_hops` proxies in front, the visitor is the entry that many places from
the right. uvicorn's `--forwarded-allow-ips '*'` takes the leftmost entry instead, which
the visitor chooses (uvicorn 0.56.0, checked in M7 Task 3).

On Render that rightmost entry turned out to be an infrastructure hop (M9 checkpoint A),
so D24 uses Cloudflare's CF-Connecting-IP there: Cloudflare sets it and refuses a request
whose client sent one. If it is missing or invalid, every such visitor shares one count.
"""

import ipaddress
from typing import Literal

from starlette.datastructures import Headers

UNIDENTIFIED = "unidentified"  # never parses as an address, so it can't collide with one
Source = Literal["cf", "hops", "unidentified"]


def client_address(forwarded_for: str | None, peer: str, trusted_hops: int) -> str:
    """The address to hash for the per-IP caps. With no trusted proxy (local runs), or
    fewer entries than proxies, it's the socket's address: the stricter outcome, since
    every such visitor then shares one count."""
    if trusted_hops <= 0 or not forwarded_for:
        return peer
    entries = [e.strip() for e in forwarded_for.split(",") if e.strip()]
    if len(entries) < trusted_hops:
        return peer
    return entries[-trusted_hops]


def cap_key(value: str) -> str | None:
    """The form the caps count, or None unless `value` is exactly one IP address. IPv6
    is grouped by its /64, since one device can rotate through all of it; IPv4-mapped
    IPv6 becomes the IPv4 address."""
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None:
            return None
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def visitor_address(
    headers: Headers, peer: str, *, trust_cf: bool, trusted_hops: int
) -> tuple[str, Source]:
    """The address to hash for the per-IP caps, and where it came from. With `trust_cf`
    (Render only), it is CF-Connecting-IP's single value or the shared UNIDENTIFIED;
    X-Forwarded-For and the peer, which the visitor can influence, are never used."""
    if not trust_cf:
        return client_address(headers.get("x-forwarded-for"), peer, trusted_hops), "hops"
    values = headers.getlist("cf-connecting-ip")
    key = cap_key(values[0]) if len(values) == 1 else None
    if key is None:
        return UNIDENTIFIED, "unidentified"
    return key, "cf"
