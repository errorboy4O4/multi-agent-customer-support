"""The part of a model's reply that a customer may see (D30).

Gemini 3.5 Flash-Lite sometimes sends its thinking as ordinary text parts in front of the
answer: no `thought` flag, no thinking tokens counted, whatever include_thoughts says
(checked 22 Dec 2026). The thought signature can't separate them: it marks the last part,
and a clean answer can be split over several. So the reasoning is found by its wording,
which talks about the customer, the instructions or the tools instead of to the customer.
"""

import re
from bisect import bisect_left
from itertools import accumulate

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

# Code a store never writes: a fenced block marked as a language, or a Python or JavaScript
# function. It looks at the reply, never at the customer's words, so a coupon code, a
# Python-print shirt or a checkout error is fine (D32).
_CODE = re.compile(
    r"(?:`{3}|~{3})[ \t]*(?:python\d*|py|javascript|js|typescript|ts|cpp|java|sql|bash)\b"
    r"|\bdef\s+\w+\s*\([^)]*\)\s*(?:->[^\n:]+)?:"
    r"|\bfunction\s+\w+\s*\([^)]*\)\s*\{",
    re.IGNORECASE,
)


def contains_code(text: str) -> bool:
    """Whether a reply holds program code in one of the common shapes above.

    A backstop for a model that ignores its scope rule (D30), not a topic check: other
    languages, loose snippets and off-topic prose get past it.
    """
    return _CODE.search(text) is not None


def customer_text(message: AIMessage) -> str:
    """The reply without leaked reasoning; "" when nothing is safe to show.

    Everything up to the last part that reads as reasoning is dropped, with any part that
    carries on its sentence. Reasoning and answer in one part can't be told apart, so that
    part is dropped whole: the caller's fixed reply is better than a leak.
    """
    parts = _text_parts(message)
    start = max((i + 1 for i, part in enumerate(parts) if _REASONING.search(part)), default=0)
    # Gemini can cut a reply mid-word, so a phrase can be split over two parts: look for it in
    # the joined text too, and drop up to the part it ends in (D32).
    ends = list(accumulate(map(len, parts)))
    for match in _REASONING.finditer("".join(parts)):
        start = max(start, bisect_left(ends, match.end()) + 1)
    if not start:
        return message.text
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
