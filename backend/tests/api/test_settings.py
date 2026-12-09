"""The API's settings (M6 plan, Task 2; decisions 6-8). No test reads the real .env."""

from pathlib import Path

import pytest

from support.api.settings import Caps, load_api_settings
from support.llm.config import ConfigError

KEY = "k" * 32


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for var in ("DATABASE_URL", "FRONTEND_ORIGIN", "DEMO_ARCHITECTURE", "IP_HASH_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@localhost/support_dev")
    monkeypatch.setenv("IP_HASH_KEY", KEY)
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
