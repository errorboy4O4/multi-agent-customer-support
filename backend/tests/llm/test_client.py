"""ChatClient: forced choice, Groq's tool_use_failed as a reply, live-only fallback (D8, D14).

No network: every model is a ScriptedChatModel handed in through model_factory.
"""

from typing import Any

import groq
import httpx
import pytest
from fakes import ScriptedChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from support.llm.client import ChatClient, failed_generation_reply
from support.llm.config import AppLLMConfig, LLMConfig
from support.llm.wrapper import CallRecord
from support.tools.schemas import as_langchain_tools

GEMINI = LLMConfig(provider="gemini", model="gemini-test-model", temperature=None, effort="medium")
GROQ = LLMConfig(provider="groq", model="groq-test-model", temperature=0.6, effort="medium")
MESSAGES: list[BaseMessage] = [SystemMessage("You help."), HumanMessage("Where is my order?")]
REQUEST = httpx.Request("POST", "https://api.example.test/v1/chat")
TOOLS = [
    t for t in as_langchain_tools() if t.name in {"get_order", "list_my_orders", "create_handoff"}
]


def cfg(fallback_mode: str = "always", *, eval_mode: bool = False) -> AppLLMConfig:
    fallback = None if eval_mode or fallback_mode == "off" else GROQ
    mode: Any = "off" if fallback is None else fallback_mode
    return AppLLMConfig(primary=GEMINI, fallback=fallback, fallback_mode=mode, eval_mode=eval_mode)


def rate_limited() -> groq.RateLimitError:
    return groq.RateLimitError(
        "rate limited", response=httpx.Response(429, request=REQUEST), body=None
    )


def unauthorized() -> groq.AuthenticationError:
    return groq.AuthenticationError(
        "bad key", response=httpx.Response(401, request=REQUEST), body=None
    )


def tool_use_failed(text: str) -> groq.BadRequestError:
    error = {"message": "x", "type": "invalid_request_error", "code": "tool_use_failed"}
    response = httpx.Response(400, request=REQUEST)
    return groq.BadRequestError(
        "Error code: 400", response=response, body={"error": {**error, "failed_generation": text}}
    )


def client(
    config: AppLLMConfig,
    primary: list[Any],
    fallback: list[Any] | None = None,
    seen: list[CallRecord] | None = None,
) -> tuple[ChatClient, ScriptedChatModel, ScriptedChatModel]:
    models = {
        "gemini": ScriptedChatModel(replies=primary),
        "groq": ScriptedChatModel(replies=fallback or []),
    }
    on_record = seen.append if seen is not None else None
    chat = ChatClient(config, on_record=on_record, model_factory=lambda c: models[c.provider])
    return chat, models["gemini"], models["groq"]


def test_fallback_once_on_retryable_error() -> None:
    seen: list[CallRecord] = []
    chat, gemini, groq_model = client(cfg(), [rate_limited()], [AIMessage("from groq")], seen)
    reply = chat.invoke(MESSAGES, TOOLS)
    assert reply.message is not None and reply.message.text == "from groq"
    assert reply.error is None
    assert [r.provider for r in reply.records] == ["gemini", "groq"]
    assert reply.records[0].error_class == "rate_limit"
    assert list(reply.records) == seen
    assert (len(gemini.calls), len(groq_model.calls)) == (1, 1)


@pytest.mark.parametrize("config", [cfg("off"), cfg(eval_mode=True)])
def test_no_fallback_in_eval_mode_or_when_off(config: AppLLMConfig) -> None:
    chat, _, groq_model = client(config, [rate_limited()], [AIMessage("never")])
    reply = chat.invoke(MESSAGES, TOOLS)
    assert (reply.message, reply.error) == (None, "rate_limit")
    assert len(reply.records) == 1
    assert groq_model.calls == []


def test_both_providers_failing_does_not_loop() -> None:
    timeout = groq.APITimeoutError(request=REQUEST)
    chat, gemini, groq_model = client(cfg(), [rate_limited()], [timeout])
    reply = chat.invoke(MESSAGES, TOOLS)
    assert (reply.message, reply.error) == (None, "timeout")
    assert (len(gemini.calls), len(groq_model.calls)) == (1, 1)


def test_new_conversations_mode() -> None:
    chat, _, groq_model = client(
        cfg("new_conversations"), [rate_limited(), rate_limited()], [AIMessage("ok")]
    )
    assert chat.invoke(MESSAGES, TOOLS).error is None  # nothing from an assistant yet
    later = [*MESSAGES, AIMessage("Which order?"), HumanMessage("ORD-1001")]
    assert chat.invoke(later, TOOLS).error == "rate_limit"
    assert len(groq_model.calls) == 1


def test_tool_use_failed_becomes_a_reply() -> None:
    named = tool_use_failed('{"name": "get_order", "arguments": {"order_id": ORD-1001}}')
    chat, _, groq_model = client(cfg(), [named, tool_use_failed("Which order do you mean?")])
    reply = chat.invoke(MESSAGES, TOOLS)
    assert reply.error is None and reply.message is not None
    assert [c["name"] for c in reply.message.invalid_tool_calls] == ["get_order"]
    assert reply.message.tool_calls == []
    assert reply.records[0].error_class == "tool_use_failed"
    text = chat.invoke(MESSAGES, TOOLS).message
    assert text is not None and text.text == "Which order do you mean?"
    assert text.invalid_tool_calls == [] and text.tool_calls == []
    assert groq_model.calls == []  # the model's failure, not the provider's: no fallback


def test_failed_generation_reply_keeps_the_order_of_names() -> None:
    message = failed_generation_reply("first create_handoff, then get_order")
    assert [c["name"] for c in message.invalid_tool_calls] == ["create_handoff", "get_order"]
    assert all(
        c["id"] is None and c["error"] == "tool_use_failed" for c in message.invalid_tool_calls
    )
    assert failed_generation_reply("").text == ""


def test_force_binds_per_provider() -> None:
    chat, gemini, _ = client(cfg("off"), [AIMessage("ok")])
    chat.invoke(MESSAGES, TOOLS, force="create_handoff")
    assert gemini.calls[0].tools == ["get_order", "list_my_orders", "create_handoff"]
    assert gemini.calls[0].tool_choice == "create_handoff"

    groq_first = AppLLMConfig(primary=GROQ, fallback=None, fallback_mode="off", eval_mode=False)
    groq_model = ScriptedChatModel(replies=[AIMessage("ok")])
    ChatClient(groq_first, model_factory=lambda _: groq_model).invoke(
        MESSAGES, TOOLS, force="create_handoff"
    )
    assert groq_model.calls[0].tools == ["create_handoff"]
    assert groq_model.calls[0].tool_choice == "required"


def test_tools_and_no_tools() -> None:
    chat, gemini, _ = client(cfg("off"), [AIMessage("a"), AIMessage("b")])
    chat.invoke(MESSAGES, TOOLS)
    chat.invoke(MESSAGES, [])
    assert gemini.calls[0].tools == ["get_order", "list_my_orders", "create_handoff"]
    assert gemini.calls[0].tool_choice is None
    assert (gemini.calls[1].tools, gemini.calls[1].tool_choice) == ([], None)


def test_force_must_name_a_bound_tool() -> None:
    chat, gemini, _ = client(cfg("off"), [AIMessage("never")])
    with pytest.raises(ValueError, match="request_refund"):
        chat.invoke(MESSAGES, TOOLS, force="request_refund")
    with pytest.raises(ValueError):
        chat.invoke(MESSAGES, [], force="create_handoff")
    assert gemini.calls == []


def test_non_retryable_error_raises() -> None:
    seen: list[CallRecord] = []
    chat, _, groq_model = client(cfg(), [unauthorized()], [AIMessage("never")], seen)
    with pytest.raises(groq.AuthenticationError):
        chat.invoke(MESSAGES, TOOLS)
    assert groq_model.calls == []
    assert seen == []


def test_fallback_rejection_returns_the_primary_error() -> None:
    # Gemini's 429, then Groq refuses with a 401: both requests are recorded, Groq's as
    # `rejected`, and the call ends with Gemini's retryable error (M4 review, Minor 3).
    seen: list[CallRecord] = []
    per_call: list[CallRecord] = []
    chat, _, _ = client(cfg(), [rate_limited()], [unauthorized()], seen)
    reply = chat.invoke(MESSAGES, TOOLS, on_record=per_call.append)
    assert (reply.message, reply.error) == (None, "rate_limit")
    assert [(r.provider, r.error_class) for r in reply.records] == [
        ("gemini", "rate_limit"),
        ("groq", "rejected"),
    ]
    assert per_call == seen == list(reply.records)


def test_models_are_built_once_per_provider() -> None:
    built: list[str] = []
    model = ScriptedChatModel(replies=[AIMessage("a"), AIMessage("b")])

    def factory(c: LLMConfig) -> ScriptedChatModel:
        built.append(c.provider)
        return model

    chat = ChatClient(cfg("off"), model_factory=factory)
    chat.invoke(MESSAGES, TOOLS)
    chat.invoke(MESSAGES, TOOLS)
    assert built == ["gemini"]


def test_fallback_rule_reaches_only_the_fallback() -> None:
    # The primary runs the scored prompt word for word; only the unscored model gets the rule.
    chat, gemini, groq_model = client(cfg(), [rate_limited()], [AIMessage("ok")])
    chat.invoke(MESSAGES, TOOLS, fallback_rule="Only the store.")
    assert gemini.calls[0].messages == MESSAGES
    sent = groq_model.calls[0].messages
    assert sent[0].text == "You help.\n\nOnly the store."
    assert sent[1:] == MESSAGES[1:]
    assert MESSAGES[0].text == "You help."  # the caller's messages are untouched


def test_no_fallback_rule_sends_the_same_messages() -> None:
    # The router and the forced handoff pass none: the router must answer with one label.
    chat, _, groq_model = client(cfg(), [rate_limited()], [AIMessage("orders")])
    chat.invoke(MESSAGES, [])
    assert groq_model.calls[0].messages == MESSAGES
