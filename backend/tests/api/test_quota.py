"""IP hashing (M6 plan, decision 8). Task 3 adds the caps."""

from support.api.quota import hash_ip


def test_hash_ip_is_keyed() -> None:
    first = hash_ip("203.0.113.7", "key-one")
    assert first == hash_ip("203.0.113.7", "key-one")
    assert first != hash_ip("203.0.113.7", "key-two")
    assert first != hash_ip("203.0.113.8", "key-one")
    assert "203.0.113.7" not in first and len(first) == 64  # hex SHA-256
