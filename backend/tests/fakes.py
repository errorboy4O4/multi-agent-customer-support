"""A scripted chat model for tests that must not touch the network (D12).

LangChain's GenericFakeChatModel can't bind tools (its bind_tools raises
NotImplementedError, checked 6 Dec 2026), so the client and graph tests use this one.
It returns or raises its scripted replies in order, and records what each call was
given: the messages, the names of the bound tools and the tool choice.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field


@dataclass(frozen=True)
class Call:
    messages: list[BaseMessage]
    tools: list[str]
    tool_choice: str | None


class ScriptedChatModel(BaseChatModel):
    # Each item is an AIMessage to return or an exception to raise, used in order.
    replies: list[Any]
    calls: list[Call] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[Any, AIMessage]:
        names = [convert_to_openai_tool(t)["function"]["name"] for t in tools]
        return self.bind(bound_tools=names, tool_choice=tool_choice, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls.append(
            Call(list(messages), list(kwargs.get("bound_tools", [])), kwargs.get("tool_choice"))
        )
        if not self.replies:
            raise AssertionError("the scripted model ran out of replies")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=reply)])


def said_yes(*_: object) -> bool:
    """For ToolContext.agreed, in tests of what happens once the customer has agreed (D33)."""
    return True
