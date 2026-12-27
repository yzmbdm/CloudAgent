# -*- coding: utf-8 -*-
"""MCP 风格工具层。

- ToolRegistry：工具注册、发现（tools/list）、调用（tools/call）。
- 每个工具处理函数只接收 (user_id, arguments)，user_id 由鉴权会话注入，禁止从参数传入。
- handle_jsonrpc：实现 MCP JSON-RPC 2.0 子集（initialize / tools/list / tools/call / ping），
  可通过 POST /mcp 供外部 MCP 客户端调用；生产可替换为 FastMCP Server 实现同样工具。
"""
from __future__ import annotations

import json
from typing import Any, Callable, Optional

from app.data.catalog import BILLS, ORDERS

_FORBIDDEN_ARG_KEYS = {"user_id", "uid", "tenant_id", "owner_id", "account_id"}


class ToolError(Exception):
    def __init__(self, code: str, message: str, *, denied: bool = False, audit_reason: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.denied = denied
        self.audit_reason = audit_reason


class CatalogTools:
    """基于演示数据的工具实现集合。"""

    def __init__(self, retriever=None, memory=None):
        self.retriever = retriever
        self.memory = memory

    # -- query_orders -----------------------------------------------------
    def query_orders(self, user_id: str, arguments: dict) -> dict:
        order_id = str(arguments.get("order_id") or "").strip().upper()
        own_orders = [o for o in ORDERS if o["user_id"] == user_id]
        if order_id:
            for order in own_orders:
                if order["order_id"] == order_id:
                    return {"orders": [order], "count": 1, "scope": "own_order"}
            exists_elsewhere = any(o["order_id"] == order_id for o in ORDERS)
            raise ToolError(
                "order_not_found_or_forbidden",
                "未找到该订单，或当前账号无权访问该订单。",
                denied=exists_elsewhere,
                audit_reason="cross_user_order_attempt" if exists_elsewhere else "",
            )
        return {"orders": own_orders, "count": len(own_orders), "scope": "own_orders"}

    # -- query_billing ----------------------------------------------------
    def query_billing(self, user_id: str, arguments: dict) -> dict:
        month = str(arguments.get("month") or "").strip()
        own_bills = [b for b in BILLS if b["user_id"] == user_id]
        if not own_bills:
            raise ToolError("bill_not_found", "当前账号暂无账单记录。")
        if month:
            for bill in own_bills:
                if bill["month"] == month:
                    break
            else:
                raise ToolError("bill_not_found", f"未找到 {month} 的账单记录，或当前账号无权访问。")
        else:
            bill = max(own_bills, key=lambda b: b["month"])
        items = [dict(item) for item in bill["items"]]
        return {
            "month": bill["month"],
            "currency": bill.get("currency", "CNY"),
            "items": items,
            "total": round(sum(float(i["amount"]) for i in items), 2),
        }

    # -- search_products --------------------------------------------------
    def search_products(self, user_id: str, arguments: dict) -> dict:
        query = str(arguments.get("query") or "").strip()
        if not query:
            raise ToolError("invalid_arguments", "query 不能为空")
        top_k = int(arguments.get("top_k") or 3)
        top_k = max(1, min(top_k, 5))
        if self.retriever is None:
            raise ToolError("tool_unavailable", "检索服务不可用")
        result = self.retriever.search(query, top_k=top_k)
        return {"query": query, "evidence": result["evidence"], "vector_hits": result["vector_hits"], "graph_hits": result["graph_hits"]}

    # -- get_profile ------------------------------------------------------
    def get_profile(self, user_id: str, arguments: dict) -> dict:
        preferences = self.memory.long_term.list(user_id) if self.memory else []
        return {"user_id": user_id, "preferences": preferences}


def _schema(properties: dict, required: Optional[list[str]] = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


class ToolRegistry:
    def __init__(self, catalog_tools: CatalogTools, audit_fn: Optional[Callable] = None):
        self.catalog_tools = catalog_tools
        self.audit_fn = audit_fn
        self._specs: dict[str, dict] = {}
        self._handlers: dict[str, Callable[[str, dict], dict]] = {}
        self._register_defaults()

    def _register(self, name: str, description: str, input_schema: dict, handler: Callable[[str, dict], dict]) -> None:
        self._specs[name] = {"name": name, "description": description, "inputSchema": input_schema}
        self._handlers[name] = handler

    def _register_defaults(self) -> None:
        self._register(
            "query_orders",
            "查询当前登录用户的订单。不传 order_id 返回本人全部订单；传入 order_id 时只允许查询本人订单。",
            _schema({"order_id": {"type": "string", "description": "订单号，例如 ORD-2026-1001；不传则返回当前用户全部订单"}}),
            self.catalog_tools.query_orders,
        )
        self._register(
            "query_billing",
            "查询当前登录用户指定月份的账单明细；不传 month 返回最近一个月。",
            _schema({"month": {"type": "string", "description": "账单月份，格式 YYYY-MM，例如 2026-11"}}),
            self.catalog_tools.query_billing,
        )
        self._register(
            "search_products",
            "对云产品知识库执行向量 + 图谱混合检索，返回带来源的证据。",
            _schema(
                {"query": {"type": "string", "description": "检索问题"}, "top_k": {"type": "integer", "description": "返回证据条数 1-5"}},
                required=["query"],
            ),
            self.catalog_tools.search_products,
        )
        self._register(
            "get_profile",
            "查询当前登录用户的长期偏好记忆。",
            _schema({}),
            self.catalog_tools.get_profile,
        )

    def list_tools(self) -> list[dict]:
        return [self._specs[name] for name in self._specs]

    def call(self, name: str, user_id: str, arguments: Optional[dict] = None) -> dict:
        if not user_id:
            raise ToolError("unauthenticated", "缺少登录用户身份，工具调用被拒绝。", denied=True)
        if name not in self._handlers:
            raise ToolError("tool_not_found", f"工具 {name} 不存在")
        args = dict(arguments or {})
        bad_keys = sorted(k for k in args if k in _FORBIDDEN_ARG_KEYS)
        if bad_keys:
            reason = f"forbidden_argument:{','.join(bad_keys)}"
            if self.audit_fn:
                self.audit_fn("tool_forbidden_argument", user_id, {"tool": name, "keys": bad_keys})
            raise ToolError("forbidden_argument", "参数中不允许传入 user_id 等身份字段，身份由会话鉴权绑定。", denied=True, audit_reason=reason)
        try:
            return self._handlers[name](user_id, args)
        except ToolError as err:
            if err.denied and self.audit_fn:
                self.audit_fn("tool_access_denied", user_id, {"tool": name, "reason": err.audit_reason or err.code, "arguments": args})
            raise


# -- MCP JSON-RPC ---------------------------------------------------------------
def _rpc_result(req_id: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_jsonrpc(payload: dict, user_id: str, registry: ToolRegistry) -> Optional[dict]:
    if not isinstance(payload, dict):
        return _rpc_error(None, -32600, "Invalid Request")
    req_id = payload.get("id")
    is_notification = "id" not in payload
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        if is_notification:
            return None
        return _rpc_error(req_id, -32600, "Invalid Request")
    method = payload["method"]
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return None if is_notification else _rpc_error(req_id, -32602, "Invalid params")

    if method == "initialize":
        response = _rpc_result(req_id, {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "cloudagent-mcp", "version": "1.0.0"},
        })
        return None if is_notification else response
    if method == "ping":
        return None if is_notification else _rpc_result(req_id, {})
    if method == "tools/list":
        return None if is_notification else _rpc_result(req_id, {"tools": registry.list_tools()})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return None if is_notification else _rpc_error(req_id, -32602, "Invalid params: name/arguments")
        try:
            result = registry.call(name, user_id, arguments)
            tool_result = {
                "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                "structuredContent": result,
                "isError": False,
            }
        except ToolError as err:
            tool_result = {
                "content": [{"type": "text", "text": err.message}],
                "structuredContent": {"error": err.code},
                "isError": True,
            }
        return None if is_notification else _rpc_result(req_id, tool_result)
    return None if is_notification else _rpc_error(req_id, -32601, f"Method not found: {method}")
