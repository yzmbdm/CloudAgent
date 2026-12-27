# -*- coding: utf-8 -*-
"""LangGraph 编排状态 AgentState。"""
from __future__ import annotations

from typing import Annotated, Any, TypedDict


def extend_list(left: list, right: list) -> list:
    return (left or []) + (right or [])


class AgentState(TypedDict, total=False):
    # 请求上下文
    query: str
    user_id: str
    session_id: str
    request_id: str
    new_preferences: list[dict]
    # 记忆与安全
    memory: dict[str, Any]
    security: dict[str, Any]
    # 路由
    route: list[str]
    tasks: list[str]
    pending: list[str]
    current_agent: str
    # 运行产物（追加型使用 reducer，SSE 可直接消费每次增量）
    events: Annotated[list[dict], extend_list]
    evidence: Annotated[list[dict], extend_list]
    tool_calls: Annotated[list[dict], extend_list]
    agent_outputs: Annotated[list[dict], extend_list]
    flags: Annotated[list[str], extend_list]
    # 普通覆盖型
    sources: list[dict]
    answer: str
