import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest
from langchain_core.exceptions import (
    ModelAPIError,
    ModelConnectionError,
    ModelRateLimitError,
    ModelTimeoutError,
)
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableLambda
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import GoogleRateLimitError
from langchain_groq import ChatGroq

from support.llm.config import ConfigError, LLMConfig
from support.llm.wrapper import (
    RETRYABLE,
    CallRecord,
    classify_error,
    get_chat_model,
    invoke_with_record,
)

GEMINI = LLMConfig(provider="gemini", model="gemini-test-model", temperature=1.0, effort="low")
MESSAGES: list[BaseMessage] = [HumanMessage("Where is my order?")]
REQUEST = httpx.Request("POST", "https://api.example.test/v1/chat")


class StatusError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


def raising(exc: BaseException) -> RunnableLambda[Any, Any]:
    def _raise(_: Any) -> Any:
        raise exc

    return RunnableLambda(_raise)


def wrapped(outer: BaseException, cause: BaseException) -> BaseException:
    """Return `outer` raised `from cause`, the way the provider wrappers re-raise."""
    try:
        raise outer from cause
    except BaseException as e:
        return e


# --- classify_error -------------------------------------------------------------


def test_classify_error() -> None:
    assert classify_error(StatusError(429)) == "rate_limit"
    assert classify_error(StatusError(503)) == "server"
    assert classify_error(TimeoutError()) == "timeout"
    assert classify_error(ValueError()) is None


def test_classify_error_reads_code_and_response() -> None:
    with_code = Exception("x")
    with_code.code = 429  # type: ignore[attr-defined]
    assert classify_error(with_code) == "rate_limit"
    with_response = Exception("x")
    with_response.response = SimpleNamespace(status_code=500)  # type: ignore[attr-defined]
    assert classify_error(with_response) == "server"


def test_client_errors_are_not_retryable() -> None:
    # 400/401/404 mean our request is wrong; rerunning would hide a bug.
    for status in (400, 401, 403, 404):
        assert classify_error(StatusError(status)) is None


def test_classify_real_groq_errors() -> None:
    rate = groq.RateLimitError(
        "rate limited", response=httpx.Response(429, request=REQUEST), body=None
    )
    assert classify_error(rate) == "rate_limit"
    assert classify_error(groq.APITimeoutError(request=REQUEST)) == "timeout"


def test_classify_real_gemini_rate_limit() -> None:
    # langchain-google-genai re-raises a 429 as GoogleRateLimitError(msg): no status
    # attribute of its own, but it subclasses LangChain's ModelRateLimitError.
    assert classify_error(GoogleRateLimitError("Error calling model")) == "rate_limit"


def test_classify_langchain_model_errors() -> None:
    assert classify_error(ModelRateLimitError("x")) == "rate_limit"
    assert classify_error(ModelAPIError("x")) == "server"


def test_model_timeout_and_connection_errors_are_classified() -> None:
    # Neither is a ModelAPIError subclass (M1 review, item 10), and neither has an httpx
    # exception in its chain here.
    assert classify_error(ModelTimeoutError("slow")) == "timeout"
    assert classify_error(ModelConnectionError("unreachable")) == "connection"
    assert classify_error(wrapped(RuntimeError("outer"), ModelConnectionError("x"))) == "connection"


def test_raw_connection_errors_are_classified() -> None:
    assert classify_error(groq.APIConnectionError(request=REQUEST)) == "connection"
    assert classify_error(httpx.ConnectError("refused")) == "connection"
    # A timeout is still a timeout, though the SDK subclasses it from its connection error.
    assert classify_error(groq.APITimeoutError(request=REQUEST)) == "timeout"
    assert classify_error(httpx.ConnectTimeout("slow")) == "timeout"
    # A bad URL is our bug, not the provider's: never retried.
    assert classify_error(httpx.UnsupportedProtocol("ftp://x")) is None


def test_connection_is_retryable() -> None:
    assert "connection" in RETRYABLE


def test_classify_follows_the_cause_chain() -> None:
    assert classify_error(wrapped(RuntimeError("outer"), StatusError(503))) == "server"
    assert classify_error(wrapped(RuntimeError("outer"), httpx.ReadTimeout("slow"))) == "timeout"


def test_classify_survives_a_cyclic_chain() -> None:
    a, b = RuntimeError("a"), RuntimeError("b")
    a.__cause__, b.__cause__ = b, a
    assert classify_error(a) is None


# --- invoke_with_record ---------------------------------------------------------


def test_record_reads_usage_metadata() -> None:
    reply = AIMessage(
        content="ok", usage_metadata={"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
    )
    message, record = invoke_with_record(
        GenericFakeChatModel(messages=iter([reply])), MESSAGES, GEMINI
    )
    assert message is not None and message.content == "ok"
    assert (record.provider, record.model) == ("gemini", "gemini-test-model")
    assert (record.input_tokens, record.output_tokens) == (12, 3)
    assert record.latency_ms >= 0
    assert record.error_class is None


def test_record_without_usage_is_none() -> None:
    model = GenericFakeChatModel(messages=iter([AIMessage(content="ok")]))
    _, record = invoke_with_record(model, MESSAGES, GEMINI)
    assert record.input_tokens is None
    assert record.output_tokens is None


def test_provider_error_returns_none_message() -> None:
    message, record = invoke_with_record(raising(StatusError(429)), MESSAGES, GEMINI)
    assert message is None
    assert record.error_class == "rate_limit"
    assert record.input_tokens is None
    assert record.latency_ms >= 0


def test_unclassified_error_propagates() -> None:
    with pytest.raises(ValueError):
        invoke_with_record(raising(ValueError("bug")), MESSAGES, GEMINI)


# --- on_record: the hook the M4 graph uses to write log.llm_calls (M2 plan, Task 6) ---


def test_on_record_called_for_success_and_retryable_error() -> None:
    seen: list[CallRecord] = []
    model = GenericFakeChatModel(messages=iter([AIMessage(content="ok")]))
    _, ok = invoke_with_record(model, MESSAGES, GEMINI, on_record=seen.append)
    assert seen == [ok]
    _, limited = invoke_with_record(
        raising(StatusError(429)), MESSAGES, GEMINI, on_record=seen.append
    )
    assert seen == [ok, limited] and limited.error_class == "rate_limit"
    _, failed = invoke_with_record(
        raising(groq_400("tool_use_failed")), MESSAGES, GROQ, on_record=seen.append
    )
    assert seen == [ok, limited, failed] and failed.error_class == "tool_use_failed"
    # An unclassified error has no record, so nothing is logged and the error propagates.
    with pytest.raises(ValueError):
        invoke_with_record(raising(ValueError("bug")), MESSAGES, GEMINI, on_record=seen.append)
    assert len(seen) == 3


def test_on_record_error_propagates() -> None:
    # A call that wasn't logged must not look as if it was (D4 needs complete token counts).
    def broken_log(_: CallRecord) -> None:
        raise RuntimeError("log write failed")

    model = GenericFakeChatModel(messages=iter([AIMessage(content="ok")]))
    with pytest.raises(RuntimeError, match="log write failed"):
        invoke_with_record(model, MESSAGES, GEMINI, on_record=broken_log)
    with pytest.raises(RuntimeError, match="log write failed"):
        invoke_with_record(raising(StatusError(503)), MESSAGES, GEMINI, on_record=broken_log)


def test_rejection_is_recorded_only_when_asked() -> None:
    # The live app's fallback request records a non-retryable error as `rejected` (D8
    # addition 2; M4 review, Minor 3). By default it still raises with no record (M1).
    with pytest.raises(StatusError):
        invoke_with_record(raising(StatusError(401)), MESSAGES, GROQ)
    seen: list[CallRecord] = []
    message, record = invoke_with_record(
        raising(StatusError(401)), MESSAGES, GROQ, on_record=seen.append, record_rejections=True
    )
    assert message is None
    assert (record.provider, record.error_class, record.input_tokens) == ("groq", "rejected", None)
    assert seen == [record]


def test_rejected_is_not_retryable() -> None:
    assert "rejected" not in RETRYABLE


def test_on_record_error_propagates_for_a_rejection_too() -> None:
    def broken_log(_: CallRecord) -> None:
        raise RuntimeError("log write failed")

    with pytest.raises(RuntimeError, match="log write failed"):
        invoke_with_record(
            raising(StatusError(401)), MESSAGES, GROQ, on_record=broken_log, record_rejections=True
        )


def test_wrapper_does_not_import_db() -> None:
    # A fresh interpreter: this test process may already have imported support.db.
    code = (
        "import sys, support.llm.wrapper\n"
        "print(','.join(m for m in ('support.db', 'psycopg') if m in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""


# --- get_chat_model (offline: builds the client, makes no request) ----------------


def test_gemini_model_has_retries_off_and_pinned_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-test-key")
    model = get_chat_model(GEMINI)
    assert isinstance(model, ChatGoogleGenerativeAI)
    assert model.model == "gemini-test-model"
    assert model.max_retries == 1  # one attempt: this SDK reads 0 as "use the default"
    assert model.temperature == 1.0  # pinned, never LangChain's 0.7
    assert model.reasoning_effort == "low"


def test_groq_model_has_retries_off_and_pinned_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "fake-test-key")
    cfg = LLMConfig(provider="groq", model="groq-test-model", temperature=0.5, effort="medium")
    model = get_chat_model(cfg)
    assert isinstance(model, ChatGroq)
    assert model.model_name == "groq-test-model"
    assert model.max_retries == 0
    assert model.temperature == 0.5
    assert model.reasoning_effort == "medium"


def test_no_effort_setting_sends_none(monkeypatch: pytest.MonkeyPatch) -> None:
    # effort=None means "this model has no effort setting": nothing is sent for it.
    monkeypatch.setenv("GROQ_API_KEY", "fake-test-key")
    cfg = LLMConfig(provider="groq", model="groq-test-model", temperature=0.5, effort=None)
    model = get_chat_model(cfg)
    assert isinstance(model, ChatGroq)
    assert model.reasoning_effort is None


def test_gemini_null_temperature_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    # Gemini 3.5 ignores temperature and Google says to remove it from requests.
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-test-key")
    cfg = LLMConfig(provider="gemini", model="gemini-test-model", temperature=None, effort="medium")
    model = get_chat_model(cfg)
    assert isinstance(model, ChatGoogleGenerativeAI)
    assert "temperature" not in model._build_base_generation_config(None)  # pyright: ignore[reportPrivateUsage]


def test_groq_null_temperature_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # ChatGroq cannot omit temperature; its fallback would be LangChain's 0.7 (breaks D3).
    monkeypatch.setenv("GROQ_API_KEY", "fake-test-key")
    cfg = LLMConfig(provider="groq", model="groq-test-model", temperature=None, effort="medium")
    with pytest.raises(ConfigError, match="temperature"):
        get_chat_model(cfg)


# --- Groq's 400 tool_use_failed: the model's failure, not the provider's (26 Nov 2026) ---


def groq_400(code: str, failed_generation: str | None = "Sure! What's your order number?") -> Any:
    error: dict[str, Any] = {"message": "x", "type": "invalid_request_error", "code": code}
    if failed_generation is not None:
        error["failed_generation"] = failed_generation
    response = httpx.Response(400, request=REQUEST)
    return groq.BadRequestError("Error code: 400", response=response, body={"error": error})


GROQ = LLMConfig(provider="groq", model="groq-test-model", temperature=0.6, effort="medium")


def test_groq_tool_use_failed_is_recorded_not_raised() -> None:
    reply, record = invoke_with_record(raising(groq_400("tool_use_failed")), MESSAGES, GROQ)
    assert reply is None
    assert record.error_class == "tool_use_failed"
    assert record.failed_generation == "Sure! What's your order number?"
    assert (record.input_tokens, record.output_tokens) == (None, None)


def test_groq_tool_use_failed_found_through_the_cause_chain() -> None:
    exc = wrapped(RuntimeError("langchain wrapper"), groq_400("tool_use_failed", None))
    _, record = invoke_with_record(raising(exc), MESSAGES, GROQ)
    assert (record.error_class, record.failed_generation) == ("tool_use_failed", "")


def test_other_groq_400_still_raises() -> None:
    with pytest.raises(groq.BadRequestError):
        invoke_with_record(raising(groq_400("invalid_request")), MESSAGES, GROQ)


def test_tool_use_failed_is_not_a_retryable_class() -> None:
    assert classify_error(groq_400("tool_use_failed")) is None
