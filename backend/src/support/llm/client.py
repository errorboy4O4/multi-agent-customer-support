"""The chat client the graph uses: the only code that knows providers (D6, D8; M4 plan, Task 1).

One `invoke` is one model call as the graph sees it. Inside, it is one request to the
primary provider, plus at most one to the fallback in live mode (D8 tightening 2). Every
request becomes a CallRecord passed to `on_record`, so a fallback is logged too.

Groq's 400 `tool_use_failed` is the model's failure, not the provider's (M1, 26 Nov 2026):
it comes back as an ordinary reply, never as an error and never a reason to fall back.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.messages.tool import invalid_tool_call
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool

from support.llm.config import AppLLMConfig, LLMConfig, Provider
from support.llm.wrapper import CallRecord, ErrorClass, get_chat_model, invoke_with_record
from support.tools.schemas import TOOL_SPECS

# How each provider is made to call one tool (D14). Gemini takes the tool's name (3 of 3
# in M1). Groq refused a named choice in M1 (0 of 3), so it gets only that tool, with
# "required"; M4 Task 6 probes this live (M1 review, item 7).
_FORCE_STYLE: dict[Provider, Literal["named", "required"]] = {
    "gemini": "named",
    "groq": "required",
}


@dataclass(frozen=True)
class Reply:
    message: AIMessage | None  # None only when `error` is set
    # A retryable provider error the fallback didn't fix (D3: "error, rerun"). Never
    # tool_use_failed (turned into `message`), and never rejected: a fallback that is
    # rejected leaves the primary's error here.
    error: ErrorClass | None
    records: tuple[CallRecord, ...]


def failed_generation_reply(text: str) -> AIMessage:
    """Groq's tool_use_failed as a reply: each tool named in the text is an invalid call.

    With no tool named, the text stands as the reply (M1's conversation rule). The graph
    sends each invalid call to run_tool, so it is logged and counted (D3, D14).
    """
    found = sorted((text.find(name), name) for name in TOOL_SPECS if name in text)
    if not found:
        return AIMessage(content=text)
    calls = [
        invalid_tool_call(name=name, args=text, id=None, error="tool_use_failed")
        for _, name in found
    ]
    return AIMessage(content="", invalid_tool_calls=calls)


def _with_rule(messages: Sequence[BaseMessage], rule: str | None) -> Sequence[BaseMessage]:
    """The messages with the rule at the end of the system prompt; the originals are kept."""
    if rule is None or not messages or not isinstance(messages[0], SystemMessage):
        return messages
    return [SystemMessage(f"{messages[0].text}\n\n{rule}"), *messages[1:]]


class ChatClient:
    def __init__(
        self,
        cfg: AppLLMConfig,
        *,
        on_record: Callable[[CallRecord], None] | None = None,
        model_factory: Callable[[LLMConfig], BaseChatModel] = get_chat_model,
    ) -> None:
        self._cfg = cfg
        self._on_record = on_record
        self._factory = model_factory
        self._models: dict[Provider, BaseChatModel] = {}

    def invoke(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        *,
        force: str | None = None,
        fallback_rule: str | None = None,
        on_record: Callable[[CallRecord], None] | None = None,
    ) -> Reply:
        """One model call with these tools bound; `force` names the one it must call.

        `fallback_rule` is added to the system prompt of the fallback's request only (D30):
        the primary always gets the prompt the evals scored.

        A primary error that isn't retryable (a bad key, a bad request) raises. The
        fallback's doesn't: it is recorded as `rejected` and the primary's error is kept,
        so the customer gets the fixed reply and both requests are logged. Each
        request's record goes to the client's `on_record`, then to this call's, as soon as
        the request ends: a record made before a later request raises is still handed over.
        """
        if force is not None and force not in {t.name for t in tools}:
            raise ValueError(f"force names a tool that isn't bound: {force}")
        records: list[CallRecord] = []

        def hand_over(record: CallRecord) -> None:
            records.append(record)
            if self._on_record is not None:
                self._on_record(record)
            if on_record is not None:
                on_record(record)

        message, error = self._call(self._cfg.primary, messages, tools, force, hand_over)
        fallback = self._cfg.fallback
        if error is not None and fallback is not None and self._may_fall_back(messages):
            message, fallback_error = self._call(
                fallback,
                _with_rule(messages, fallback_rule),
                tools,
                force,
                hand_over,
                record_rejections=True,
            )
            if fallback_error != "rejected":
                error = fallback_error
        return Reply(message, error, tuple(records))

    def _may_fall_back(self, messages: Sequence[BaseMessage]) -> bool:
        if self._cfg.eval_mode or self._cfg.fallback_mode == "off":
            return False
        if self._cfg.fallback_mode == "always":
            return True
        return not any(isinstance(m, AIMessage) for m in messages)  # new_conversations

    def _call(
        self,
        llm: LLMConfig,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        force: str | None,
        on_record: Callable[[CallRecord], None],
        *,
        record_rejections: bool = False,
    ) -> tuple[AIMessage | None, ErrorClass | None]:
        model = self._bound(llm, tools, force)
        message, record = invoke_with_record(
            model, list(messages), llm, on_record=on_record, record_rejections=record_rejections
        )
        if record.error_class == "tool_use_failed":
            return failed_generation_reply(record.failed_generation or ""), None
        if message is None:
            return None, record.error_class
        return message, None

    def _bound(
        self, llm: LLMConfig, tools: Sequence[BaseTool], force: str | None
    ) -> Runnable[Any, Any]:
        model = self._models.get(llm.provider)
        if model is None:
            model = self._models[llm.provider] = self._factory(llm)
        if not tools:
            return model
        if force is None:
            return model.bind_tools(list(tools))
        if _FORCE_STYLE[llm.provider] == "named":
            return model.bind_tools(list(tools), tool_choice=force)
        return model.bind_tools([t for t in tools if t.name == force], tool_choice="required")
