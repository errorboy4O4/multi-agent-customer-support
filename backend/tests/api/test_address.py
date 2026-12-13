"""The visitor's address behind a proxy (M7 plan, decision 4; D13)."""

from support.api.address import client_address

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
