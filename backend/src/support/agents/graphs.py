"""The two graphs, built from the nodes (D6, D7; M4 plan, Task 5).

Router: gate -> router -> orders | refunds | handoff; each specialist runs agent <-> tools
until it sets a reply. Single (the baseline, D3): gate -> single <-> tools. One graph run
is one customer turn. The edges are our own (D6 tightening 2): a turn ends when a node
sets `reply`. No checkpointer: memory is log.messages (D6 tightening 3).
"""

from collections.abc import Callable
from typing import Any, Protocol

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from support.agents.nodes import (
    Specialist,
    TurnDeps,
    TurnState,
    agent_step,
    gate,
    handoff_step,
    router_step,
    run_tools,
)
from support.db.conversations import Architecture


class Node(Protocol):
    """A node as LangGraph calls it: the state, by the name `state`."""

    def __call__(self, state: TurnState) -> dict[str, Any]: ...


def build_graph(architecture: Architecture, deps: TurnDeps) -> CompiledStateGraph:
    graph = StateGraph(TurnState)
    first = "router" if architecture == "router" else "single"
    specialists: list[Specialist] = (
        ["orders", "refunds"] if architecture == "router" else ["single"]
    )

    graph.add_node("gate", _bind(gate, deps))
    graph.add_edge(START, "gate")
    graph.add_conditional_edges("gate", lambda s: _end_or(s, first), [first, END])

    for agent in specialists:
        graph.add_node(agent, _agent(deps, agent))
        graph.add_conditional_edges(agent, lambda s: _end_or(s, "tools"), ["tools", END])
    graph.add_node("tools", _bind(run_tools, deps))
    graph.add_conditional_edges("tools", _back_to_agent, [*specialists, END])

    if architecture == "router":
        graph.add_node("router", _bind(router_step, deps))
        graph.add_conditional_edges("router", _after_router, ["orders", "refunds", "handoff", END])
        graph.add_node("handoff", _bind(handoff_step, deps))
        graph.add_edge("handoff", END)
    return graph.compile()


def _bind(step: Callable[[TurnDeps, TurnState], dict[str, Any]], deps: TurnDeps) -> Node:
    def node(state: TurnState) -> dict[str, Any]:
        return step(deps, state)

    return node


def _agent(deps: TurnDeps, agent: Specialist) -> Node:
    def node(state: TurnState) -> dict[str, Any]:
        return agent_step(deps, state, agent)

    return node


def _end_or(state: TurnState, then: str) -> str:
    return END if state["reply"] is not None else then


def _back_to_agent(state: TurnState) -> str:
    if state["reply"] is not None:  # code asked the customer to confirm (D33)
        return END
    agent = state["agent"]
    assert agent is not None, "tools run only after an agent step"
    return agent


def _after_router(state: TurnState) -> str:
    if state["reply"] is not None:  # the router's provider error
        return END
    route = state["route"]
    if route in ("orders", "refunds"):
        return route
    return "handoff"
