"""The proxy-chain diagnostic (M9 plan, Task 3; D23): off by default, never an address."""

import logging

import psycopg
import pytest
from api_helpers import IP_KEY, chat_client, settings_for
from fakes import ScriptedChatModel
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from support.api.app import create_app
from support.api.quota import hash_ip
from support.obs import hash_prefix
from support.obs.diagnostic import proxy_diagnostic_line

KEY = "k" * 32
VISITOR = "203.0.113.7"
EDGE = "198.51.100.2"


def p(address: str, key: str = KEY) -> str:
    return hash_ip(address, key)[:8]


def test_diagnostic_line_has_no_raw_address() -> None:
    headers = Headers(
        headers={"X-Forwarded-For": f"{VISITOR}, {EDGE}", "CF-Connecting-IP": VISITOR}
    )
    line = proxy_diagnostic_line(
        headers, "10.0.0.5", KEY, chosen_hash=hash_ip(EDGE, KEY), source="hops"
    )
    assert VISITOR not in line and EDGE not in line and "10.0.0.5" not in line
    assert "xff_headers=1 xff_entries=2" in line
    assert f"xff=[{p(VISITOR)},{p(EDGE)}]" in line
    assert f"cf_connecting_ip=yes cf={p(VISITOR)}" in line
    assert "true_client_ip=no x_real_ip=no forwarded=no" in line
    assert f"peer={p('10.0.0.5')}" in line
    assert f"source=hops chosen={p(EDGE)}" in line


def test_diagnostic_line_with_no_proxy_headers() -> None:
    line = proxy_diagnostic_line(
        Headers(headers={}), "", KEY, chosen_hash=hash_ip("", KEY), source="unidentified"
    )
    assert "xff_headers=0 xff_entries=0 xff=[] cf_connecting_ip=no cf=-" in line
    assert "peer=-" in line
    assert "source=unidentified" in line


def test_hash_prefix_matches_the_diagnostic_and_never_echoes_the_address(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hash_prefix.getpass, "getpass", lambda prompt: KEY)
    answers = iter([VISITOR, ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert hash_prefix.main() == 0
    out = capsys.readouterr().out
    assert p(VISITOR) in out
    assert VISITOR not in out
    assert KEY not in out


def _session(api: TestClient) -> None:
    response = api.post(
        "/api/sessions", json={"customer_id": 1}, headers={"X-Forwarded-For": VISITOR}
    )
    assert response.status_code == 200, response.text


def _app(fresh_db: str, model: ScriptedChatModel, *, diagnostic: bool):
    settings = settings_for(fresh_db, proxy_hops=1, proxy_diagnostic=diagnostic)
    return create_app(settings, chat_client(model))


@pytest.mark.db
def test_diagnostic_is_off_by_default(
    db: psycopg.Connection,
    fresh_db: str,
    model: ScriptedChatModel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="support")
    with TestClient(create_app(settings_for(fresh_db, proxy_hops=1), chat_client(model))) as api:
        _session(api)
    assert "proxy diagnostic" not in caplog.text


@pytest.mark.db
def test_diagnostic_on_logs_one_line_and_changes_nothing(
    db: psycopg.Connection,
    fresh_db: str,
    model: ScriptedChatModel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="support")
    for diagnostic in (False, True):
        with TestClient(_app(fresh_db, model, diagnostic=diagnostic)) as api:
            _session(api)
    lines = [r.getMessage() for r in caplog.records if "proxy diagnostic" in r.getMessage()]
    assert len(lines) == 1
    assert VISITOR not in lines[0]
    assert f"chosen={p(VISITOR, IP_KEY)}" in lines[0]
    hashes = [
        row[0]
        for row in db.execute(
            "SELECT ip_hash FROM log.conversations ORDER BY id DESC LIMIT 2"
        ).fetchall()
    ]
    assert hashes == [hash_ip(VISITOR, IP_KEY)] * 2


def test_hash_prefix_prints_the_raw_and_the_cap_key_prefix(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The window compares `cf` with raw= and `chosen` with key= (D24); for IPv6 the key
    # is the /64, so the owner never has to work it out by hand.
    monkeypatch.setattr(hash_prefix.getpass, "getpass", lambda prompt: KEY)
    answers = iter(["2001:db8:1:2::1", VISITOR, ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert hash_prefix.main() == 0
    out = capsys.readouterr().out
    assert f"address 1: raw={p('2001:db8:1:2::1')} key={p('2001:db8:1:2::/64')}" in out
    assert f"address 2: raw={p(VISITOR)} key={p(VISITOR)}" in out
    assert "2001:db8" not in out and VISITOR not in out


@pytest.mark.db
def test_diagnostic_with_cf_trusted_shows_source_cf(
    db: psycopg.Connection,
    fresh_db: str,
    model: ScriptedChatModel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="support")
    settings = settings_for(fresh_db, proxy_hops=1, proxy_diagnostic=True, trust_cf=True)
    with TestClient(create_app(settings, chat_client(model))) as api:
        response = api.post(
            "/api/sessions",
            json={"customer_id": 1},
            headers={"CF-Connecting-IP": VISITOR, "X-Forwarded-For": f"192.0.2.1, {VISITOR}"},
        )
        assert response.status_code == 200, response.text
    lines = [r.getMessage() for r in caplog.records if "proxy diagnostic" in r.getMessage()]
    assert len(lines) == 1
    assert f"source=cf chosen={p(VISITOR, IP_KEY)}" in lines[0]
    assert VISITOR not in lines[0] and "192.0.2.1" not in lines[0]
