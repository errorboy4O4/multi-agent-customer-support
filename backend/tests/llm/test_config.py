from pathlib import Path

import pytest

from support.llm import config
from support.llm.config import (
    AppLLMConfig,
    ConfigError,
    LLMConfig,
    load_app_config,
    load_check_config,
)

KEY_VARS = ["GOOGLE_API_KEY", "GROQ_API_KEY"]

VALID = """\
gemini:
  model: gemini-test-model
  temperature: 1.0
  effort: low
groq:
  model: groq-test-model
  temperature: 0.5
  effort: null
"""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Never read the developer's real .env in tests, and start from a clean slate.
    monkeypatch.setattr(config, "load_dotenv", lambda *_args, **_kwargs: False)
    for name in KEY_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-test-key")
    monkeypatch.setenv("GROQ_API_KEY", "fake-test-key")


def settings(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "models.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_default_settings_file_is_the_committed_one() -> None:
    assert config.MODELS_FILE.parts[-3:] == ("evals", "model_check", "models.yaml")


@pytest.mark.usefixtures("keys")
def test_loads_pinned_settings(tmp_path: Path) -> None:
    path = settings(tmp_path, VALID)
    assert load_check_config("gemini", path) == LLMConfig(
        provider="gemini", model="gemini-test-model", temperature=1.0, effort="low"
    )
    assert load_check_config("groq", path) == LLMConfig(
        provider="groq", model="groq-test-model", temperature=0.5, effort=None
    )


@pytest.mark.usefixtures("keys")
def test_missing_settings_file_names_it(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="models.yaml"):
        load_check_config("gemini", tmp_path / "models.yaml")


@pytest.mark.usefixtures("keys")
def test_missing_provider_section_names_it(tmp_path: Path) -> None:
    path = settings(tmp_path, VALID.split("groq:")[0])
    assert load_check_config("gemini", path).model == "gemini-test-model"
    with pytest.raises(ConfigError, match="groq"):
        load_check_config("groq", path)


@pytest.mark.usefixtures("keys")
@pytest.mark.parametrize(
    ("bad", "named"),
    [
        ("  effort: low\n", "temperature"),  # temperature left out
        ("  temperature: 1.0\n", "effort"),  # effort left out: null must be written explicitly
        ("  temperature: 1.0\n  effort: turbo\n", "effort"),  # not an effort level
        ("  temperature: 3.0\n  effort: low\n", "temperature"),  # outside [0, 2]
        ("  temprature: 1.0\n  temperature: 1.0\n  effort: low\n", "temprature"),  # typo
    ],
)
def test_invalid_settings_name_the_field(tmp_path: Path, bad: str, named: str) -> None:
    path = settings(tmp_path, "gemini:\n  model: gemini-test-model\n" + bad)
    with pytest.raises(ConfigError, match=named):
        load_check_config("gemini", path)


@pytest.mark.usefixtures("keys")
def test_null_temperature_means_send_none(tmp_path: Path) -> None:
    # Written out explicitly: the provider has no settable temperature (e.g. Gemini 3.5).
    path = settings(tmp_path, "gemini:\n  model: m\n  temperature: null\n  effort: medium\n")
    assert load_check_config("gemini", path).temperature is None


@pytest.mark.usefixtures("keys")
def test_empty_model_id_is_refused(tmp_path: Path) -> None:
    path = settings(tmp_path, "gemini:\n  model: ' '\n  temperature: 1.0\n  effort: low\n")
    with pytest.raises(ConfigError, match="model"):
        load_check_config("gemini", path)


def test_missing_key_raises_without_value(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as err:
        load_check_config("gemini", settings(tmp_path, VALID))
    assert "GOOGLE_API_KEY" in str(err.value)


def test_empty_key_counts_as_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # .env.example ships with empty values; a copied-but-unfilled .env must fail clearly.
    monkeypatch.setenv("GROQ_API_KEY", "  ")
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        load_check_config("groq", settings(tmp_path, VALID))


def test_settings_error_never_shows_the_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "sk-SECRET-value-123")
    with pytest.raises(ConfigError) as err:
        load_check_config("gemini", settings(tmp_path, "gemini:\n  model: x\n"))
    assert "SECRET" not in str(err.value)


# --- load_app_config: the live app and the evals (M4 plan, Task 1; D8) ----------


@pytest.fixture
def app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_PRIMARY", "LLM_FALLBACK_MODE"):
        monkeypatch.delenv(name, raising=False)


GEMINI_CFG = LLMConfig(provider="gemini", model="gemini-test-model", temperature=1.0, effort="low")
GROQ_CFG = LLMConfig(provider="groq", model="groq-test-model", temperature=0.5, effort=None)


@pytest.mark.usefixtures("keys", "app_env")
def test_app_config_defaults_to_gemini_without_fallback(tmp_path: Path) -> None:
    got = load_app_config(eval_mode=False, settings_file=settings(tmp_path, VALID))
    assert got == AppLLMConfig(GEMINI_CFG, None, "off", eval_mode=False)


@pytest.mark.usefixtures("keys", "app_env")
def test_app_config_fallback_is_the_other_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = settings(tmp_path, VALID)
    monkeypatch.setenv("LLM_FALLBACK_MODE", "always")
    assert load_app_config(eval_mode=False, settings_file=path) == AppLLMConfig(
        GEMINI_CFG, GROQ_CFG, "always", eval_mode=False
    )
    monkeypatch.setenv("LLM_PRIMARY", "groq")
    monkeypatch.setenv("LLM_FALLBACK_MODE", "new_conversations")
    assert load_app_config(eval_mode=False, settings_file=path) == AppLLMConfig(
        GROQ_CFG, GEMINI_CFG, "new_conversations", eval_mode=False
    )


@pytest.mark.usefixtures("keys", "app_env")
def test_eval_mode_never_falls_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LLM_FALLBACK_MODE", "always")
    got = load_app_config(eval_mode=True, settings_file=settings(tmp_path, VALID))
    assert got == AppLLMConfig(GEMINI_CFG, None, "off", eval_mode=True)


@pytest.mark.usefixtures("keys", "app_env")
@pytest.mark.parametrize(("var", "value"), [("LLM_PRIMARY", "claude"), ("LLM_FALLBACK_MODE", "on")])
def test_bad_app_setting_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, var: str, value: str
) -> None:
    monkeypatch.setenv(var, value)
    with pytest.raises(ConfigError, match=var):
        load_app_config(eval_mode=False, settings_file=settings(tmp_path, VALID))


@pytest.mark.usefixtures("app_env")
def test_fallback_key_only_needed_when_used(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = settings(tmp_path, VALID)
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-test-key")  # no Groq key
    assert load_app_config(eval_mode=False, settings_file=path).fallback is None
    assert load_app_config(eval_mode=True, settings_file=path).fallback is None
    monkeypatch.setenv("LLM_FALLBACK_MODE", "always")
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        load_app_config(eval_mode=False, settings_file=path)
