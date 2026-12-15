"""The API's settings (M6 plan, Task 2; decisions 6-8). No test reads the real .env."""

from pathlib import Path

import pytest

from support.api.settings import Caps, load_api_settings
from support.auth.staff import parse_allowlist
from support.llm.config import ConfigError

KEY = "k" * 32


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for var in (
        "DATABASE_URL",
        "FRONTEND_ORIGIN",
        "DEMO_ARCHITECTURE",
        "IP_HASH_KEY",
        "DEMO_RESEED",
        "TRUSTED_PROXY_HOPS",
        "GOOGLE_CLIENT_ID",
        "STAFF_EMAILS",
        "PROXY_DIAGNOSTIC",
        "TRUST_CF_CONNECTING_IP",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@localhost/support_dev")
    monkeypatch.setenv("IP_HASH_KEY", KEY)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client.apps.googleusercontent.com")
    monkeypatch.setenv("STAFF_EMAILS", "staff@example.com")
    return tmp_path / "missing.env"  # no file: only the variables set here count


def test_defaults_are_the_router_and_the_planned_caps(env: Path) -> None:
    settings = load_api_settings(env_file=env)
    assert settings.architecture == "router"
    assert settings.frontend_origin == "http://localhost:5173"
    assert settings.caps == Caps(per_session=20, per_ip=40, total=120)
    assert settings.ip_hash_key == KEY


def test_variables_override_the_defaults(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ARCHITECTURE", "single")
    monkeypatch.setenv("FRONTEND_ORIGIN", "https://demo.example.test")
    settings = load_api_settings(env_file=env)
    assert (settings.architecture, settings.frontend_origin) == (
        "single",
        "https://demo.example.test",
    )


def test_unknown_architecture_is_refused(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ARCHITECTURE", "both")
    with pytest.raises(ConfigError, match="DEMO_ARCHITECTURE"):
        load_api_settings(env_file=env)


@pytest.mark.parametrize("key", [None, "", "abc123"])
def test_a_missing_or_short_ip_hash_key_is_refused(
    env: Path, monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    # A short key could be guessed, and then every stored hash could be reversed (D13).
    if key is None:
        monkeypatch.delenv("IP_HASH_KEY")
    else:
        monkeypatch.setenv("IP_HASH_KEY", key)
    with pytest.raises(ConfigError, match="IP_HASH_KEY") as caught:
        load_api_settings(env_file=env)
    assert "abc123" not in str(caught.value)  # never echo the key


@pytest.mark.parametrize(
    ("value", "on"), [(None, False), ("", False), ("0", False), ("true", False), ("1", True)]
)
def test_reseed_flag_is_on_only_for_1(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str | None, on: bool
) -> None:
    # Only the demo sets it, to exactly 1, so a stray value never wipes local data (D13).
    if value is not None:
        monkeypatch.setenv("DEMO_RESEED", value)
    assert load_api_settings(env_file=env).reseed_on_startup is on


def test_proxy_hops_default_to_0_and_can_be_set(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_api_settings(env_file=env).trusted_proxy_hops == 0
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    assert load_api_settings(env_file=env).trusted_proxy_hops == 1


@pytest.mark.parametrize("value", ["-1", "one", "1.5"])
def test_negative_proxy_hops_is_a_config_error(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", value)
    with pytest.raises(ConfigError, match="TRUSTED_PROXY_HOPS"):
        load_api_settings(env_file=env)


def test_session_caps_default_to_the_planned_numbers(env: Path) -> None:
    caps = load_api_settings(env_file=env).caps
    assert (caps.sessions_per_ip, caps.sessions_total) == (20, 300)  # M7 decision 5


def test_allowlist_ignores_case_and_spaces() -> None:
    assert parse_allowlist(" Staff@Example.com , ,b@x.in ") == frozenset(
        {"staff@example.com", "b@x.in"}
    )


def test_staff_settings_are_read(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STAFF_EMAILS", "A@x.in, b@x.in")
    settings = load_api_settings(env_file=env)
    assert settings.google_client_id == "client.apps.googleusercontent.com"
    assert settings.staff_emails == frozenset({"a@x.in", "b@x.in"})


def test_google_client_id_is_required(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    with pytest.raises(ConfigError, match="GOOGLE_CLIENT_ID"):
        load_api_settings(env_file=env)


@pytest.mark.parametrize("value", [None, " , "])
def test_staff_emails_are_required(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("STAFF_EMAILS")
    else:
        monkeypatch.setenv("STAFF_EMAILS", value)
    with pytest.raises(ConfigError, match="STAFF_EMAILS"):
        load_api_settings(env_file=env)


@pytest.mark.parametrize(
    ("value", "on"), [(None, False), ("1", True), ("0", False), ("yes", False)]
)
def test_proxy_diagnostic_is_on_only_for_1(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str | None, on: bool
) -> None:
    # Off by default; on only for one short checking window (D23).
    if value is not None:
        monkeypatch.setenv("PROXY_DIAGNOSTIC", value)
    assert load_api_settings(env_file=env).proxy_diagnostic is on


@pytest.mark.parametrize(("value", "on"), [(None, False), ("", False), ("0", False), ("1", True)])
def test_trust_cf_connecting_ip_is_off_unless_1(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str | None, on: bool
) -> None:
    # On only where Cloudflare is always in front: render.yaml (D24).
    if value is not None:
        monkeypatch.setenv("TRUST_CF_CONNECTING_IP", value)
    assert load_api_settings(env_file=env).trust_cf_connecting_ip is on


@pytest.mark.parametrize("value", ["true", "yes", "2", " 1"])
def test_trust_cf_connecting_ip_typo_is_a_config_error(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # A typo must not leave the caps silently counting proxy hops.
    monkeypatch.setenv("TRUST_CF_CONNECTING_IP", value)
    with pytest.raises(ConfigError, match="TRUST_CF_CONNECTING_IP must be 0 or 1"):
        load_api_settings(env_file=env)
