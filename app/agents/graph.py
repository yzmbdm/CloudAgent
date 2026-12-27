# -*- coding: utf-8 -*-
"""构建 LangGraph 状态机：load_memory → route → 业务 Agent(pending 队列) → compose。"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agents.nodes import AgentNodes
from app.agents.state import AgentState

ROUTE_NODE = {
    "product": "product_agent",
    "recommend": "recommend_agent",
    "billing": "billing_agent",
    "finops": "finops_agent",
    "memory": "memory_ack",
    "chitchat": "chitchat",
    "blocked": "blocked",
}


def _first_node(state: dict) -> str:
    routes = state.get("route") or []
    if not routes:
        return "compose"
    return ROUTE_NODE.get(routes[0], "compose")


def _next_node(state: dict) -> str:
    pending = state.get("pending") or []
    if pending:
        return ROUTE_NODE.get(pending[0], "compose")
    return "compose"


def compile_graph(nodes: AgentNodes):
    graph = StateGraph(AgentState)
    graph.add_node("load_memory", nodes.load_memory)
    graph.add_node("route", nodes.route)
    graph.add_node("product_agent", nodes.product_agent)
    graph.add_node("recommend_agent", nodes.recommend_agent)
    graph.add_node("billing_agent", nodes.billing_agent)
    graph.add_node("finops_agent", nodes.finops_agent)
    graph.add_node("memory_ack", nodes.memory_ack)
    graph.add_node("chitchat", nodes.chitchat)
    graph.add_node("blocked", nodes.blocked)
    graph.add_node("compose", nodes.compose)

    graph.add_edge(START, "load_memory")
    graph.add_edge("load_memory", "route")
    route_targets = {name: name for name in ROUTE_NODE.values()}
    route_targets["compose"] = "compose"
    graph.add_conditional_edges("route", _first_node, route_targets)

    for agent_node in ("product_agent", "recommend_agent", "billing_agent", "finops_agent", "memory_ack"):
        graph.add_conditional_edges(agent_node, _next_node, {**{name: name for name in ROUTE_NODE.values()}, "compose": "compose"})

    graph.add_edge("chitchat", "compose")
    graph.add_edge("blocked", "compose")
    graph.add_edge("compose", END)
    return graph.compile()
