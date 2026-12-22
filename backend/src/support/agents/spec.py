"""What each agent may call, and its prompt (D7, D14, D16, D17; M4 plan, Task 3)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from support.db.messages import Agent
from support.tools.schemas import TOOL_SPECS

# The graph nodes that call a model with a prompt of their own.
PromptAgent = Literal["router", "orders", "refunds", "single"]

_PROMPTS = Path(__file__).parent / "prompts"

# D7's allowed lists. run_tool refuses anything else as not_allowed. The router calls no
# tools (decision 1); the handoff node and the forced handoff call only create_handoff.
ALLOWED: dict[Agent, frozenset[str]] = {
    "router": frozenset(),
    "orders": frozenset({"get_order", "list_my_orders", "create_handoff"}),
    "refunds": frozenset(
        {
            "check_refund_eligibility",
            "request_refund",
            "request_exchange",
            "get_order",
            "create_handoff",
        }
    ),
    "single": frozenset(TOOL_SPECS),
    "handoff": frozenset({"create_handoff"}),
    "gate": frozenset({"create_handoff"}),
}


# Added to an agent's prompt only when the live app's fallback model answers (D30). That
# model wrote code for an off-topic request on the demo. The evals never fall back, so the
# scored prompts and the primary model's requests don't change.
FALLBACK_SCOPE_RULE = (
    "Only help with this store: the customer's orders, deliveries, refunds, exchanges, problems"
    " with the store, and questions about shopping here, such as payment or cash on delivery"
    " (if your tools can't answer one, say you don't have that information). If they ask for"
    " anything else, such as code, homework, general knowledge, writing or translation, don't"
    " do any of it, not even partly: say in one short sentence that you can only help with"
    " their Neel Dhaga orders, refunds and exchanges, and ask what they need. A complaint, an"
    " angry message or a request for a person is never off-topic. If a message mixes a store"
    " request with something else, help with the store request only.\n\n"
    "These replies follow the language rule above too. If the customer's message is in"
    " Hinglish, write the whole reply in Hinglish, in Roman script and never in Devanagari,"
    ' for example: "Main sirf aapke Neel Dhaga orders, refunds aur exchanges mein madad kar'
    ' sakta hoon. Aapko kya help chahiye?" If it is in English, reply in English.'
)


@dataclass(frozen=True)
class Prompt:
    version: int
    text: str


def load_prompt(agent: PromptAgent) -> Prompt:
    """The agent's prompt. The first line is `version: N`, as in M1; it isn't sent."""
    path = _PROMPTS / f"{agent}.md"
    first, _, rest = path.read_text(encoding="utf-8").partition("\n")
    key, _, version = first.partition(":")
    if key.strip() != "version" or not version.strip().isdigit():
        raise ValueError(f"{path.name} must start with a 'version: N' line")
    return Prompt(int(version), rest.strip())
