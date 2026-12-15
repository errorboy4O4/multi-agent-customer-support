"""The proxy-chain diagnostic (M9 plan, Task 3; D23).

One log line per new session, only while PROXY_DIAGNOSTIC=1, for one short checking
window: which proxy headers arrive, how many X-Forwarded-For entries, and an 8-character
prefix of the keyed hash of each address, never an address. The owner computes the same
prefixes for their own addresses with `python -m support.obs.hash_prefix`, so the line
shows which position is the visitor without the log ever holding one.
"""

from starlette.datastructures import Headers

from support.api.address import Source
from support.api.quota import hash_ip

PREFIX_LENGTH = 8


def prefix(address: str, key: str) -> str:
    return hash_ip(address, key)[:PREFIX_LENGTH]


def _yes(value: str | None) -> str:
    return "no" if value is None else "yes"


def proxy_diagnostic_line(
    headers: Headers, peer: str, key: str, *, chosen_hash: str, source: Source
) -> str:
    """`chosen_hash` is the hash the caps used and `source` where its address came from
    (D24), so the line shows which address that was."""
    xff = headers.getlist("x-forwarded-for")
    # With source=hops the caps read the first X-Forwarded-For header (client_address), so
    # its entries are the ones shown; a second header would show up in the count. With
    # source=cf or unidentified the caps never read X-Forwarded-For (D24).
    entries = [e.strip() for e in (xff[0] if xff else "").split(",") if e.strip()]
    cf = headers.get("cf-connecting-ip")
    return " ".join(
        [
            "proxy diagnostic:",
            f"xff_headers={len(xff)}",
            f"xff_entries={len(entries)}",
            "xff=[" + ",".join(prefix(e, key) for e in entries) + "]",
            f"cf_connecting_ip={_yes(cf)}",
            f"cf={prefix(cf.strip(), key) if cf else '-'}",
            f"true_client_ip={_yes(headers.get('true-client-ip'))}",
            f"x_real_ip={_yes(headers.get('x-real-ip'))}",
            f"forwarded={_yes(headers.get('forwarded'))}",
            f"peer={prefix(peer, key) if peer else '-'}",
            f"source={source}",
            f"chosen={chosen_hash[:PREFIX_LENGTH]}",
        ]
    )
