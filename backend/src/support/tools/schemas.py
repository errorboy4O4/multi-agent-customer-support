"""Argument schemas and descriptions for the six D7 tools.

The customer always comes from the session, so no tool takes a customer_id (D3, D7).
Every argument model refuses unknown fields, so an LLM-invented argument is a malformed
call, never silently dropped. The M1 model check measured these schemas and descriptions,
so they stay as they are, with one recorded change: the model is offered six handoff
reasons, without two_failed (D17), through MODEL_TOOL_SPECS. The tools themselves are in
support.tools.impl, and run only through support.tools.dispatch.run_tool.
"""

from collections.abc import Collection
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from langchain_core.tools import StructuredTool


class HandoffReason(StrEnum):
    # The fixed reason codes (D7 tightening 2; D14 adds human_requested). A comment, not a
    # docstring: Pydantic would send a docstring to the model as the field's description.
    ANGRY = "angry"
    TWO_FAILED = "two_failed"
    DAMAGED = "damaged"
    TECHNICAL = "technical"
    COMPLAINT = "complaint"
    CANCELLATION = "cancellation"
    HUMAN_REQUESTED = "human_requested"


class ModelHandoffReason(StrEnum):
    # The codes the model is offered: all but two_failed, which only code sets (D17).
    ANGRY = "angry"
    DAMAGED = "damaged"
    TECHNICAL = "technical"
    COMPLAINT = "complaint"
    CANCELLATION = "cancellation"
    HUMAN_REQUESTED = "human_requested"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetOrderArgs(_Args):
    order_id: str


class ListMyOrdersArgs(_Args):
    pass


class CheckRefundEligibilityArgs(_Args):
    order_id: str
    item_ids: list[str]


class RequestRefundArgs(_Args):
    order_id: str
    item_ids: list[str]
    reason: str


class CreateHandoffArgs(_Args):
    reason: HandoffReason
    summary: str


class ModelCreateHandoffArgs(_Args):
    reason: ModelHandoffReason
    summary: str


class RequestExchangeArgs(_Args):
    order_id: str
    item_id: str
    new_size: str


TOOL_SPECS: dict[str, type[BaseModel]] = {
    "get_order": GetOrderArgs,
    "list_my_orders": ListMyOrdersArgs,
    "check_refund_eligibility": CheckRefundEligibilityArgs,
    "request_refund": RequestRefundArgs,
    "create_handoff": CreateHandoffArgs,
    "request_exchange": RequestExchangeArgs,
}

# What the model is shown and its calls are checked against: TOOL_SPECS, except that
# create_handoff offers six reasons (D17). Code-made calls use TOOL_SPECS.
MODEL_TOOL_SPECS: dict[str, type[BaseModel]] = {
    **TOOL_SPECS,
    "create_handoff": ModelCreateHandoffArgs,
}

TOOL_DESCRIPTIONS: dict[str, str] = {
    "get_order": (
        "Look up one order by its ID: shipment status, items, and any refund or exchange "
        "request with its approval state. The customer is already known from the session."
    ),
    "list_my_orders": (
        "List the customer's orders with their IDs, for when they don't give an order ID. "
        "The customer is already known from the session."
    ),
    "check_refund_eligibility": (
        "Check whether items of an order can be refunded under store policy, and the amount "
        "the store would refund; it moves no money. Use it before any refund request; the "
        "customer is already known from the session."
    ),
    "request_refund": (
        "Request a refund only after check_refund_eligibility said the items are eligible and "
        "the customer confirmed. It creates a request for human approval and moves no money "
        "yet; the customer is already known from the session."
    ),
    "create_handoff": (
        "Hand the conversation to a human with a reason code and a short summary of what the "
        "customer needs, e.g. when they are angry, ask for a person, report a damaged item or "
        "want to cancel. The customer is already known from the session."
    ),
    "request_exchange": (
        "Exchange one item of an order for another size; the store checks the exchange window, "
        "stock and the once-per-item rule. The customer is already known from the session."
    ),
}


def _schema_only(**_: Any) -> Any:
    # These objects only carry schemas to bind_tools(); nothing executes them.
    raise NotImplementedError("Schema only: call tools through support.tools.dispatch.run_tool")


def as_langchain_tools(names: Collection[str] | None = None) -> "list[StructuredTool]":
    """The tools in the form bind_tools() takes, built from MODEL_TOOL_SPECS.

    `names` picks an agent's tools (all six if None); they come back in TOOL_SPECS order, so
    every agent sees its tools in the same order. An unknown name is a bug: ValueError.
    """
    # Imported here, so run_tool can use TOOL_SPECS without loading LangChain (D6).
    from langchain_core.tools import StructuredTool

    wanted = set(MODEL_TOOL_SPECS if names is None else names)
    unknown = wanted - MODEL_TOOL_SPECS.keys()
    if unknown:
        raise ValueError(f"no such tools: {sorted(unknown)}")
    return [
        StructuredTool.from_function(
            func=_schema_only,
            name=name,
            description=TOOL_DESCRIPTIONS[name],
            args_schema=spec,
        )
        for name, spec in MODEL_TOOL_SPECS.items()
        if name in wanted
    ]
