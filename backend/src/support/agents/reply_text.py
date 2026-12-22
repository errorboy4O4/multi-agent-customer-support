"""The part of a model's reply that a customer may see (D30).

Gemini 3.5 Flash-Lite sometimes sends its thinking as ordinary text parts in front of the
answer: no `thought` flag, no thinking tokens counted, whatever include_thoughts says
(checked 22 Dec 2026). The thought signature can't separate them: it marks the last part,
and a clean answer can be split over several. So the reasoning is found by its wording,
which talks about the customer, the instructions or the tools instead of to the customer.
"""

import re

from langchain_core.messages import AIMessage

from support.tools.schemas import TOOL_SPECS

_REASONING = re.compile(
    r"\bthe (?:customer|user)\b"
    r"|\bmild frustration\b|\bnot angry\b|\bkeep helping\b|\bcheck instructions\b"
    r"|\bthe tool\b|\btool (?:output|data|says|returned)\b"
    r"|\bpolitely\b|\blet['’]s (?:address|answer|explain|inform|let|reply|respond|tell)\b"
    r"|\bWait, (?:the|let)\b"
    r"|\b(?:delivered|placed|paid|shipped)_on\b"
    rf"|\b(?:{'|'.join(TOOL_SPECS)})\b",
    re.IGNORECASE,
)
# A part that starts like this carries on the sentence of the part before it.
_CONTINUES = re.compile(r"[\s,.;:)\]a-z]")


def customer_text(message: AIMessage) -> str:
    """The reply without leaked reasoning; "" when nothing is safe to show.

    Everything up to the last part that reads as reasoning is dropped, with any part that
    carries on its sentence. Reasoning and answer in one part can't be told apart, so that
    part is dropped whole: the caller's fixed reply is better than a leak.
    """
    parts = _text_parts(message)
    marked = [i for i, part in enumerate(parts) if _REASONING.search(part)]
    if not marked:
        return message.text
    start = marked[-1] + 1
    while start < len(parts) and _CONTINUES.match(parts[start]):
        start += 1
    return "".join(parts[start:])


def _text_parts(message: AIMessage) -> list[str]:
    """The same text blocks `message.text` joins."""
    if isinstance(message.content, str):
        return [message.content]
    parts: list[str] = []
    for block in message.content:
        if isinstance(block, str):
            parts.append(block)
        elif block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return parts
