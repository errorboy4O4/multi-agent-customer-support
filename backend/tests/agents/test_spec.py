"""Each agent's allowed tools and prompt (D7, D16, D17; M4 plan, Task 3)."""

from pathlib import Path
from typing import get_args

import pytest

from support.agents.spec import ALLOWED, PromptAgent, load_prompt
from support.tools.schemas import TOOL_SPECS

REPO = Path(__file__).resolve().parents[3]
PROMPT_AGENTS = get_args(PromptAgent)


def test_allowed_lists_match_d7() -> None:
    assert ALLOWED == {
        "router": frozenset(),
        "orders": {"get_order", "list_my_orders", "create_handoff"},
        "refunds": {
            "check_refund_eligibility",
            "request_refund",
            "request_exchange",
            "get_order",
            "create_handoff",
        },
        "single": set(TOOL_SPECS),
        "handoff": {"create_handoff"},
        "gate": {"create_handoff"},
    }


def test_prompt_agents_are_the_four_with_prompts() -> None:
    assert set(PROMPT_AGENTS) == {"router", "orders", "refunds", "single"}


@pytest.mark.parametrize("agent", PROMPT_AGENTS)
def test_prompts_name_only_allowed_tools(agent: PromptAgent) -> None:
    # A prompt that names a tool the agent can't call invites a not_allowed call.
    text = load_prompt(agent).text
    named = {name for name in TOOL_SPECS if name in text}
    assert named <= ALLOWED[agent]
    if agent == "router":
        assert named == set()


@pytest.mark.parametrize("agent", PROMPT_AGENTS)
def test_prompts_use_the_store_name(agent: PromptAgent) -> None:
    text = load_prompt(agent).text
    assert "Neel Dhaga" in text
    # Earlier names: the M1 placeholder (D16) and the name before D20.
    assert "saanjh" not in text.lower()
    assert "bunvaro" not in text.lower()


def test_m1_prompt_keeps_its_store_name() -> None:
    # M1's prompt is the record of what M1 measured (D16).
    assert "Saanjh" in (REPO / "evals/model_check/system_prompt.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("agent", PROMPT_AGENTS)
def test_prompt_has_a_version_and_no_version_line_in_text(agent: PromptAgent) -> None:
    prompt = load_prompt(agent)
    assert prompt.version >= 1
    assert not prompt.text.lower().startswith("version")
    assert prompt.text == prompt.text.strip()


@pytest.mark.parametrize("agent", ["orders", "refunds", "single"])
def test_specialist_prompts_never_promise_money_moved(agent: PromptAgent) -> None:
    # The paid_on rule (M3 carry-forward): the prompt tells the model to avoid these words,
    # so it must name them, and must name paid_on as the only sign the money was sent.
    text = load_prompt(agent).text
    assert "paid_on" in text
    for word in ("processed", "credited", "done"):
        assert word in text


def _line(agent: PromptAgent, start: str) -> str:
    found = [line for line in load_prompt(agent).text.splitlines() if line.startswith(start)]
    assert len(found) == 1, (agent, start)
    return found[0]


@pytest.mark.parametrize(
    ("start", "agents"),
    [
        ("Reply in the language", ("orders", "refunds", "single")),
        ("- Refunds:", ("refunds", "single")),
        ("- Size exchanges:", ("refunds", "single")),
        ("- Delivery timing:", ("orders", "refunds", "single")),
        ("  Write a short summary", ("orders", "refunds", "single")),
    ],
)
def test_shared_rules_are_the_same_word_for_word(
    start: str, agents: tuple[PromptAgent, ...]
) -> None:
    # Both architectures must get the same rules, or M5's comparison measures the wording
    # (D3). Prompt version 2 (7 Dec 2026) fixed these three after the M4 live checks.
    assert len({_line(agent, start) for agent in agents}) == 1


def test_version_2_rules_are_in_place() -> None:
    # The fixes for the M4 live checks' problems 1-5 (evals/results/m4-live/summary.md).
    assert "a refund asked for in the same message" in _line("single", "- Refunds:")
    exchange = _line("single", "- Size exchanges:")
    assert "even when it names the item and the size" in exchange
    assert "don't say the store will still check the stock" in exchange
    assert "doesn't change the language" in _line("single", "Reply in the language")


def test_version_4_rules_are_in_place() -> None:
    # D29: no tool returns a delivery date to come, and no one replies after a handoff.
    timing = _line("single", "- Delivery timing:")
    assert "never an expected delivery date or time" in timing
    assert "out for delivery" in timing
    handoff = _line("single", "  Write a short summary")
    assert "this demo ends at the handoff" in handoff
    assert "no one will reply or get in touch" in handoff
    for agent in ("orders", "refunds", "single"):
        assert "a person will take it from here" not in load_prompt(agent).text
        assert load_prompt(agent).version == 4
    assert load_prompt("router").version == 2  # unchanged since D20


def test_router_lists_the_five_labels() -> None:
    text = load_prompt("router").text
    for label in ("orders", "refunds", "technical", "complaint", "human_requested"):
        assert label in text
