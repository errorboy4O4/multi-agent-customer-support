"""LangChain messages to log.messages rows and back (D6 tightening 3; M4 plan, decision 3).

The whole history is reloaded, tool calls and results included, so a refund can span turns.
Only text is stored: a reloaded Gemini reply has lost its thought signatures. The M1 notes
infer that only the current turn's calls are checked, and the current turn's messages stay
in memory unchanged. M4 Task 6's live smoke test checks that inference.
"""

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import tool_call

from support.db.messages import Agent, MessageRow

__all__ = ["Agent", "to_messages", "to_row"]


def to_row(msg: BaseMessage, agent: Agent | None) -> MessageRow:
    if isinstance(msg, HumanMessage):
        return MessageRow("user", msg.text, agent=agent)
    if isinstance(msg, AIMessage):
        calls: list[dict[str, Any]] = [
            *(dict(c) for c in msg.tool_calls),
            *(dict(c) for c in msg.invalid_tool_calls),
        ]
        return MessageRow("assistant", msg.text, tool_calls=calls or None, agent=agent)
    if isinstance(msg, ToolMessage):
        return MessageRow(
            "tool", msg.text, tool_call_id=msg.tool_call_id, tool_name=msg.name, agent=agent
        )
    if isinstance(msg, SystemMessage):
        return MessageRow("system", msg.text, agent=agent)
    raise TypeError(f"can't store a {type(msg).__name__}")


def to_messages(rows: Sequence[MessageRow]) -> list[BaseMessage]:
    """The history to send to a model. System rows (the router's raw label) are log only.

    Invalid tool calls stay in the log but aren't reloaded: they have no usable ID, and a
    provider would refuse a reply that doesn't answer every call (M1 review item 3). The
    graph sends the model valid-shaped stand-ins for them instead (M4 plan, Task 4).
    """
    messages: list[BaseMessage] = []
    for row in rows:
        if row.role == "user":
            messages.append(HumanMessage(row.content))
        elif row.role == "assistant":
            calls = [
                tool_call(name=c["name"], args=c["args"], id=c["id"])
                for c in row.tool_calls or []
                if c.get("type") == "tool_call"
            ]
            messages.append(AIMessage(content=row.content, tool_calls=calls))
        elif row.role == "tool":
            assert row.tool_call_id is not None  # the CHECK requires it
            messages.append(
                ToolMessage(row.content, tool_call_id=row.tool_call_id, name=row.tool_name)
            )
    return messages
