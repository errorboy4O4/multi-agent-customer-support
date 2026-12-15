"""The visitor's address behind a proxy (M7 plan, decision 4; D13)."""

import pytest
from starlette.datastructures import Headers

from support.api.address import UNIDENTIFIED, cap_key, client_address, visitor_address

PEER = "10.0.0.1"  # the socket's address: the proxy, when there is one


def test_without_trusted_hops_the_header_is_ignored() -> None:
    # Locally there is no proxy, so anyone could send the header.
    assert client_address("6.6.6.6", PEER, 0) == PEER


def test_one_hop_takes_the_entry_the_proxy_added() -> None:
    # The proxy appends the address it saw; anything to its left came from the visitor.
    assert client_address("6.6.6.6, 203.0.113.9", PEER, 1) == "203.0.113.9"
    assert client_address("203.0.113.9", PEER, 1) == "203.0.113.9"
    assert client_address(" 6.6.6.6 ,203.0.113.9 ", PEER, 1) == "203.0.113.9"


def test_two_hops_skip_the_last_proxy() -> None:
    assert client_address("6.6.6.6, 203.0.113.9, 10.1.1.1", PEER, 2) == "203.0.113.9"


def test_fewer_entries_than_hops_falls_back_to_the_peer() -> None:
    # The stricter outcome: every such visitor shares one per-IP count.
    assert client_address(None, PEER, 1) == PEER
    assert client_address("", PEER, 1) == PEER
    assert client_address("203.0.113.9", PEER, 2) == PEER


# D24: on Render, the visitor's address is Cloudflare's CF-Connecting-IP.


def h(*, cf: str | None = None, xff: str | None = None) -> Headers:
    raw: list[tuple[bytes, bytes]] = []
    if cf is not None:
        raw.append((b"cf-connecting-ip", cf.encode()))
    if xff is not None:
        raw.append((b"x-forwarded-for", xff.encode()))
    return Headers(raw=raw)


def test_cf_header_is_the_address_when_trusted() -> None:
    headers = h(cf="203.0.113.7", xff="192.0.2.1, 203.0.113.7, 10.0.0.2")
    assert visitor_address(headers, PEER, trust_cf=True, trusted_hops=1) == ("203.0.113.7", "cf")


def test_cf_header_is_stripped() -> None:
    headers = h(cf=" 203.0.113.7 ")
    assert visitor_address(headers, PEER, trust_cf=True, trusted_hops=1) == ("203.0.113.7", "cf")


def test_ipv6_is_grouped_by_its_64() -> None:
    # One device can rotate through a whole /64; written differently, it's one key.
    a = visitor_address(h(cf="2001:DB8:0001:0002:0:0:0:1"), PEER, trust_cf=True, trusted_hops=1)
    b = visitor_address(h(cf="2001:db8:1:2::abcd"), PEER, trust_cf=True, trusted_hops=1)
    assert a == b == ("2001:db8:1:2::/64", "cf")


def test_ipv4_mapped_ipv6_becomes_ipv4() -> None:
    assert cap_key("::ffff:203.0.113.7") == "203.0.113.7"


def test_cap_key_rejects_what_is_not_one_address() -> None:
    for value in ["", "not-an-ip", "203.0.113.7, 192.0.2.1", "fe80::1%eth0", "203.0.113.0/24"]:
        assert cap_key(value) is None, value


@pytest.mark.parametrize(
    "values",
    [
        [],
        [b""],
        [b"not-an-ip"],
        [b"203.0.113.7, 192.0.2.1"],
        [b"fe80::1%eth0"],
        [b"203.0.113.7", b"203.0.113.8"],
    ],
    ids=["missing", "empty", "not-an-ip", "a-list", "scope-id", "sent-twice"],
)
def test_trusted_but_missing_or_invalid_is_unidentified_never_xff_or_peer(
    values: list[bytes],
) -> None:
    # Fail closed (D24): the forged X-Forwarded-For and the visitor-chosen peer are never used.
    raw = [(b"cf-connecting-ip", v) for v in values] + [(b"x-forwarded-for", b"192.0.2.1")]
    got = visitor_address(Headers(raw=raw), "192.0.2.1", trust_cf=True, trusted_hops=1)
    assert got == (UNIDENTIFIED, "unidentified")


def test_untrusted_cf_header_is_ignored() -> None:
    # Off (local runs, tests): exactly the M7 behaviour; anyone could send the header.
    headers = h(cf="203.0.113.7", xff="6.6.6.6, 203.0.113.9")
    assert visitor_address(headers, PEER, trust_cf=False, trusted_hops=1) == ("203.0.113.9", "hops")
