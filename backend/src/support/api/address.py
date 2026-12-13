"""The visitor's address behind a proxy (M7 plan, decision 4; D13).

Render's proxy appends the address it saw to X-Forwarded-For and keeps whatever the
visitor sent before it, so only the entries the trusted proxies added can be believed.
With `trusted_hops` proxies in front, the visitor is the entry that many places from
the right. uvicorn's `--forwarded-allow-ips '*'` takes the leftmost entry instead, which
the visitor chooses (uvicorn 0.56.0, checked in M7 Task 3).
"""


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
