import json
import re

import pytest

from support.tools.schemas import (
    MODEL_TOOL_SPECS,
    TOOL_DESCRIPTIONS,
    TOOL_SPECS,
    HandoffReason,
    ModelHandoffReason,
    as_langchain_tools,
)

SIX_TOOLS = {
    "get_order",
    "list_my_orders",
    "check_refund_eligibility",
    "request_refund",
    "create_handoff",
    "request_exchange",
}


def test_exactly_the_six_d7_tools() -> None:
    assert set(TOOL_SPECS) == SIX_TOOLS
    assert set(TOOL_DESCRIPTIONS) == SIX_TOOLS


def test_no_tool_takes_customer_id() -> None:
    for model in TOOL_SPECS.values():
        assert "customer_id" not in model.model_fields


def test_handoff_reasons_are_the_seven_codes_in_order() -> None:
    assert [r.value for r in HandoffReason] == [
        "angry",
        "two_failed",
        "damaged",
        "technical",
        "complaint",
        "cancellation",
        "human_requested",
    ]


@pytest.mark.parametrize("name", sorted(SIX_TOOLS))
def test_each_description_is_set_and_says_customer_is_known(name: str) -> None:
    description = TOOL_DESCRIPTIONS[name]
    assert description.strip()
    assert "session" in description


@pytest.mark.parametrize("name", sorted(SIX_TOOLS))
def test_arg_models_refuse_unknown_fields(name: str) -> None:
    assert TOOL_SPECS[name].model_config.get("extra") == "forbid"


@pytest.mark.parametrize("name", sorted(SIX_TOOLS))
def test_schema_sent_to_model_has_no_internal_notes(name: str) -> None:
    # Everything in the JSON schema reaches the model's prompt; decision IDs must not.
    schema = json.dumps(MODEL_TOOL_SPECS[name].model_json_schema())
    assert not re.search(r"\bD\d+\b", schema)


def test_model_reasons_are_the_seven_without_two_failed() -> None:
    # D17: the model is offered six codes, in the same order; only code sets two_failed.
    assert [r.value for r in ModelHandoffReason] == [
        r.value for r in HandoffReason if r is not HandoffReason.TWO_FAILED
    ]


def test_model_tools_have_six_reasons() -> None:
    assert set(MODEL_TOOL_SPECS) == SIX_TOOLS
    handoff = MODEL_TOOL_SPECS["create_handoff"]
    schema = handoff.model_json_schema()
    reason = schema["$defs"][schema["properties"]["reason"]["$ref"].split("/")[-1]]
    assert reason["enum"] == [
        "angry",
        "damaged",
        "technical",
        "complaint",
        "cancellation",
        "human_requested",
    ]
    assert handoff.model_config.get("extra") == "forbid"
    for name in SIX_TOOLS - {"create_handoff"}:
        assert MODEL_TOOL_SPECS[name] is TOOL_SPECS[name]  # D9: no other schema changes


def test_langchain_tools_match_specs_and_are_stubs() -> None:
    tools = {t.name: t for t in as_langchain_tools()}
    assert set(tools) == SIX_TOOLS
    for name, tool in tools.items():
        assert tool.args_schema is MODEL_TOOL_SPECS[name]
        assert tool.description == TOOL_DESCRIPTIONS[name]
    with pytest.raises(NotImplementedError):
        tools["get_order"].invoke({"order_id": "ORD-1001"})


def test_langchain_tools_can_be_a_subset_in_spec_order() -> None:
    names = ["create_handoff", "get_order"]  # deliberately not in TOOL_SPECS order
    assert [t.name for t in as_langchain_tools(names)] == ["get_order", "create_handoff"]
    assert [t.name for t in as_langchain_tools([])] == []


def test_langchain_tools_refuse_an_unknown_name() -> None:
    with pytest.raises(ValueError, match="cancel_order"):
        as_langchain_tools(["get_order", "cancel_order"])
