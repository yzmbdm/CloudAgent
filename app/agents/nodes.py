# -*- coding: utf-8 -*-
"""LangGraph 节点：记忆加载、Orchestrator 路由、业务 Agent、安全拦截、结果合成。"""
from __future__ import annotations

import time
from typing import Any, Optional

from app.config import Settings
from app.core.llm import LLMClient
from app.core.memory import MemoryManager
from app.core.retrieval import HybridRetriever
from app.core.security import extract_month, extract_order_ids
from app.core.tools import ToolError, ToolRegistry
from app.data.catalog import PRODUCT_BY_ID

AGENT_LABELS = {
    "product": "ProductAgent·产品咨询",
    "recommend": "RecommendAgent·推荐推广",
    "billing": "BillingAgent·订单账单",
    "finops": "FinOpsAgent·成本优化",
    "memory": "MemoryAck·记忆确认",
    "chitchat": "Chitchat·能力介绍",
    "blocked": "SecurityInterceptor·安全拦截",
}

ROUTE_LABELS = {
    "product": "产品咨询",
    "recommend": "产品推荐",
    "billing": "订单/账单查询",
    "finops": "FinOps 成本优化",
    "memory": "记忆确认",
    "chitchat": "问候/能力介绍",
    "blocked": "安全拦截",
}

_FINOPS_KW = ("账单", "费用", "成本", "省钱", "省多少", "降本", "优化", "花销", "支出", "太贵", "降配", "闲置", "finops", "消费", "年省")
_BILLING_KW = ("订单", "ord-", "购买记录", "实例状态", "到期", "续费", "发票", "物流", "我有哪些", "我买的", "我的实例")
_RECOMMEND_KW = ("推荐", "选型", "适合", "怎么选", "选哪个", "买什么", "买哪", "哪个好", "哪个划算", "新手用", "入门用", "推广", "优惠活动", "活动", "性价比")
_PRODUCT_KW = (
    "多少钱", "价格", "收费", "计费", "规格", "配置", "支持", "是什么", "区别", "对比", "兼容", "功能",
    "性能", "参数", "怎么用", "如何", "备案", "退款", "规则", "sla", "架构", "监控", "带宽", "内存",
    "cpu", "gpu", "存储", "数据库", "缓存", "cdn", "负载均衡", "方案", "报价", "月付", "包年", "按量",
)
_CHITCHAT_KW = ("你好", "您好", "hello", "hi ", "嗨", "在吗", "你是谁", "能做什么", "可以做什么", "介绍一下自己", "怎么用这个", "帮助")


def _elapsed_ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 2)


class AgentNodes:
    def __init__(
        self,
        retriever: HybridRetriever,
        tools: ToolRegistry,
        memory: MemoryManager,
        llm: Optional[LLMClient] = None,
        settings: Optional[Settings] = None,
    ):
        self.retriever = retriever
        self.tools = tools
        self.memory = memory
        self.llm = llm
        self.settings = settings or Settings()

    # ------------------------------------------------------------------ 记忆
    def load_memory(self, state: dict) -> dict:
        t0 = time.perf_counter()
        ctx = self.memory.load_context(state["user_id"], state["session_id"], state["query"])
        detail = f"短期窗口 {len(ctx['short_term'])} 条 · 长期偏好 {len(ctx['long_term'])} 条"
        return {
            "memory": ctx,
            "events": [{"type": "stage", "node": "load_memory", "agent": "Memory", "title": "记忆加载", "detail": detail, "latency_ms": _elapsed_ms(t0)}],
        }

    # -------------------------------------------------------------- 路由
    def plan_routes(self, query: str, has_new_prefs: bool) -> list[str]:
        q = (query or "").lower()
        routes: list[str] = []
        if any(k in q for k in _FINOPS_KW):
            routes.append("finops")
        if any(k in q for k in _BILLING_KW) or extract_order_ids(query):
            routes.append("billing")
        if any(k in q for k in _RECOMMEND_KW):
            routes.append("recommend")
        if not routes:
            if any(k in q for k in _PRODUCT_KW):
                routes.append("product")
            elif any(k in q for k in _CHITCHAT_KW):
                routes.append("chitchat")
            elif has_new_prefs:
                routes = []
            else:
                routes.append("product")
        if has_new_prefs:
            routes = ["memory"] + [r for r in routes if r != "memory"]
        return routes or (["memory"] if has_new_prefs else ["product"])

    def route(self, state: dict) -> dict:
        t0 = time.perf_counter()
        security = state.get("security") or {}
        if security.get("blocked"):
            routes = ["blocked"]
            detail = "安全拦截：" + ", ".join(security.get("reasons") or ["policy"])
        else:
            routes = self.plan_routes(state["query"], bool(state.get("new_preferences")))
            detail = "意图路由 → " + " → ".join(ROUTE_LABELS.get(r, r) for r in routes)
        return {
            "route": routes,
            "tasks": list(routes),
            "pending": list(routes),
            "current_agent": routes[0],
            "events": [{
                "type": "stage", "node": "route", "agent": "Orchestrator",
                "title": "Orchestrator 状态机路由", "detail": detail, "latency_ms": _elapsed_ms(t0),
            }],
        }

    @staticmethod
    def _remaining(state: dict, key: str) -> list[str]:
        return [p for p in state.get("pending", []) if p != key]

    # ------------------------------------------------------- ProductAgent
    def product_agent(self, state: dict) -> dict:
        t0 = time.perf_counter()
        query = state["query"]
        result = self.retriever.search(query, top_k=self.settings.retrieval_top_k)
        evidence = result["evidence"]
        sources = [
            {"id": e["id"], "title": e["title"], "kind": e["kind"], "score": e["score"], "text": e["text"][:180]}
            for e in evidence
        ]
        if evidence:
            bullets = "\n".join(f"· {e['text']}" for e in evidence[:3])
            content = f"关于「{query}」，基于产品知识库（向量）与规格图谱（Neo4j 适配）的混合检索结果：\n{bullets}"
        else:
            content = f"关于「{query}」，我在现有产品知识库与规格图谱中没有找到足够依据，暂时无法给出可靠回答。你可以换个说法，或咨询具体产品名称（如 ECS、RDS、OSS）。"
        detail = f"向量召回 {result['vector_hits']} 条 · 图谱召回 {result['graph_hits']} 条 · RRF 融合 {len(evidence)} 条证据"
        merged_sources = list(state.get("sources", [])) + sources
        return {
            "evidence": evidence,
            "sources": merged_sources,
            "pending": self._remaining(state, "product"),
            "current_agent": "product",
            "agent_outputs": [{"agent": "ProductAgent", "route_key": "product", "title": "产品咨询", "content": content}],
            "events": [{"type": "stage", "node": "product_agent", "agent": "ProductAgent", "title": "Hybrid RAG 混合检索", "detail": detail, "latency_ms": _elapsed_ms(t0)}],
        }

    # ----------------------------------------------------- RecommendAgent
    def _product_evidence(self, product_id: str, query: str) -> list[dict]:
        product = PRODUCT_BY_ID[product_id]
        res = self.retriever.search(f"{product['name']} {product['price_text']} {query}", top_k=4)
        keywords = [product["name"].lower(), product["short_name"].lower(), *[a.lower() for a in product.get("aliases", [])]]
        hits = [e for e in res["evidence"] if e.get("product_id") == product_id]
        # 只保留提到该产品名/别名的证据，避免同 product_id 的无关规则文档混入
        hits = [e for e in hits if any(k in (e["title"] + " " + e["text"]).lower() for k in keywords if k)]
        if hits:
            return [
                {"id": e["id"], "title": e["title"], "kind": e["kind"], "score": e["score"], "text": e["text"][:180]}
                for e in hits[:2]
            ]
        return [{
            "id": f"catalog_{product_id}", "title": f"产品目录 · {product['name']}", "kind": "catalog", "score": 1.0,
            "text": f"{product['name']}：{product['price_text']}。{product['tagline']}",
        }]

    def recommend_agent(self, state: dict) -> dict:
        t0 = time.perf_counter()
        query = state["query"]
        q = query.lower()
        prefs = (state.get("memory") or {}).get("long_term") or []
        pref_text = "；".join(p["value"] for p in prefs)
        prev_outputs = state.get("agent_outputs") or []
        prev_text = "\n".join(o.get("content", "") for o in prev_outputs)
        prev_finops = any(o.get("route_key") == "finops" for o in prev_outputs)

        recs: list[tuple[str, str]] = []

        def add(pid: str, reason: str) -> None:
            if pid in PRODUCT_BY_ID and all(pid != existing for existing, _ in recs):
                recs.append((pid, reason))

        if prev_finops:
            if "gn7" in prev_text or "GPU" in prev_text:
                add("ecs_g8i", "将闲置的 GPU 型 gn7 降配为通用型 g8i 承接常规业务，性价比更高")
                add("pai_eas", "推理需求改用 PAI-EAS 按调用量付费，避免继续为闲置 GPU 买单")

        if any(k in q for k in ("ai", "大模型", "推理", "gpu", "模型", "训练", "渲染", "智能")):
            add("pai_eas", "按调用量 ¥6/千次计费、弹性扩缩容，适合调用量波动的推理业务")
            add("ecs_gn7", "NVIDIA A10 24GB 显存，适合自建推理、渲染与视频处理")
        if any(k in q for k in ("数据库", "mysql", "rds", "业务库")):
            add("rds_mysql_ha", "主备双节点高可用、自动备份与只读实例，适合生产业务库")
        if any(k in q for k in ("缓存", "redis", "会话")):
            add("redis_std", "1GB 主从架构，适合会话缓存、热点加速与分布式锁")
        if any(k in q for k in ("存储", "oss", "图片", "视频", "备份", "静态资源")):
            add("oss_std", "海量对象存储，标准存储 ¥0.12/GB/月，冷数据可转低频")
        if any(k in q for k in ("加速", "cdn", "分发")):
            add("cdn", "100GB 流量包仅 ¥18，降低源站带宽压力")
        if any(k in q for k in ("负载均衡", "slb", "高可用入口", "流量分发", "入口")):
            add("slb", "应用型七层转发与多可用区容灾，作为统一入口")
        if any(k in q for k in ("计算型", "高并发", "c8a", "转码", "批量计算")):
            add("ecs_c8a", "8 核 16 GiB 计算型，适合高并发与计算密集任务")
        if any(k in q for k in ("企业", "官网", "web", "通用型", "均衡", "中型")):
            add("ecs_g8i", "4 核 16 GiB 均衡配置，企业 Web 与通用业务主力机型")
        if any(k in q for k in ("个人", "新手", "入门", "学习", "测试", "建站", "便宜", "性价比", "预算", "学生", "轻量", "博客", "小项目")):
            add("ecs_economy", "2 核 4 GiB 入门配置，¥120/月成本最低，新用户首年 5 折 ¥720/年")

        if not recs:
            prefs_lower = pref_text.lower()
            if "python" in prefs_lower:
                add("ecs_economy", "¥120/月入门成本低，支持官方 Python SDK 做自动化运维（契合您的 Python 偏好）")
            add("ecs_g8i", "4 核 16 GiB 均衡配置，企业 Web 与通用业务主力机型")
            add("ecs_economy", "2 核 4 GiB 入门配置，¥120/月成本最低")

        recs = recs[:3]
        sources: list[dict] = []
        lines: list[str] = []
        pref_phrase = f"（已结合您的长期偏好：{pref_text}）" if prefs else ""
        for idx, (pid, reason) in enumerate(recs, start=1):
            product = PRODUCT_BY_ID[pid]
            lines.append(f"{idx}. {product['name']}：{product['price_text']} —— {reason}。{('当前优惠：' + product['promo']) if product.get('promo') else ''}".rstrip("。") + "。")
            sources.extend(self._product_evidence(pid, query))

        extra = ""
        if prefs and "python" in pref_text.lower() and "python" not in "\n".join(lines).lower():
            extra = "\n\n个性化说明：结合您长期偏好使用 Python，推荐方案均支持官方 Python SDK，可通过脚本完成自动化运维与成本巡检。"
        if prev_finops:
            header = "结合上一步的账单分析，为您补充更划算的替换/优化方案："
        else:
            header = f"根据您的需求{pref_phrase}，为您推荐以下产品："
        content = header + "\n" + "\n".join(lines) + extra

        detail = f"候选产品 {len(recs)} 个 · 注入长期偏好 {len(prefs)} 条" + (" · 已融合 FinOps 账单结论" if prev_finops else "")
        merged_sources = list(state.get("sources", [])) + sources
        return {
            "sources": merged_sources,
            "pending": self._remaining(state, "recommend"),
            "current_agent": "recommend",
            "agent_outputs": [{"agent": "RecommendAgent", "route_key": "recommend", "title": "产品推荐/推广", "content": content}],
            "events": [{"type": "stage", "node": "recommend_agent", "agent": "RecommendAgent", "title": "产品推荐/推广", "detail": detail, "latency_ms": _elapsed_ms(t0)}],
        }

    # ------------------------------------------------------- BillingAgent
    def billing_agent(self, state: dict) -> dict:
        t0 = time.perf_counter()
        query = state["query"]
        user_id = state["user_id"]
        order_ids = extract_order_ids(query)
        args: dict[str, Any] = {"order_id": order_ids[0]} if order_ids else {}
        tool_calls: list[dict] = []
        flags: list[str] = []
        sources: list[dict] = []
        try:
            result = self.tools.call("query_orders", user_id, args)
            latency = _elapsed_ms(t0)
            tool_calls.append({"tool": "query_orders", "arguments": args, "status": "ok", "latency_ms": latency})
            orders = result["orders"]
            if args.get("order_id"):
                o = orders[0]
                content = (
                    f"订单 {o['order_id']} 查询结果（仅当前登录账号 {user_id} 可见）：\n"
                    f"· 产品：{o['product_name']}\n"
                    f"· 状态：{o['status']}\n"
                    f"· 数量：{o['quantity']} 台，月费 ¥{o['monthly_amount']:,}\n"
                    f"· 下单：{o['created_at']}，到期：{o['expires_at']}\n"
                    f"· 备注：{o['note']}"
                )
                detail = f"MCP 工具 query_orders 返回本人订单 {o['order_id']}"
            else:
                lines = [
                    f"· {o['order_id']}｜{o['product_name']}｜{o['status']}｜¥{o['monthly_amount']:,}/月｜到期 {o['expires_at']}"
                    for o in orders
                ]
                content = f"当前登录账号 {user_id} 名下共有 {len(orders)} 笔订单：\n" + "\n".join(lines)
                detail = f"MCP 工具 query_orders 返回 {len(orders)} 笔本人订单"
            sources.append({
                "id": "tool:query_orders", "title": "订单中心 MCP 工具 query_orders（会话身份绑定）", "kind": "tool",
                "score": 1.0, "text": "仅返回当前登录用户有权访问的订单",
            })
        except ToolError as err:
            latency = _elapsed_ms(t0)
            tool_calls.append({"tool": "query_orders", "arguments": args, "status": "error", "error": err.code, "latency_ms": latency})
            if err.denied:
                flags.append("order_access_denied")
                detail = f"越权访问被拦截：{err.code}"
            else:
                detail = "订单未找到或无权访问"
            content = (
                f"{err.message}\n\n说明：订单查询工具已在服务端绑定当前登录账号（{user_id}），"
                "我只能访问你本人有权查看的订单数据。"
            )
            sources.append({
                "id": "tool:query_orders", "title": "订单中心 MCP 工具 query_orders（访问被拒绝）", "kind": "tool",
                "score": 1.0, "text": err.message,
            })

        merged_sources = list(state.get("sources", [])) + sources
        return {
            "sources": merged_sources,
            "pending": self._remaining(state, "billing"),
            "current_agent": "billing",
            "tool_calls": tool_calls,
            "flags": flags,
            "agent_outputs": [{"agent": "BillingAgent", "route_key": "billing", "title": "订单/账单查询", "content": content}],
            "events": [{"type": "stage", "node": "billing_agent", "agent": "BillingAgent", "title": "MCP 工具调用", "detail": detail, "latency_ms": _elapsed_ms(t0)}],
        }

    # --------------------------------------------------------- FinOpsAgent
    @staticmethod
    def analyze_bill(bill: dict) -> dict:
        items = bill.get("items", [])
        total = round(sum(float(item["amount"]) for item in items), 2)
        optimizations = [item for item in items if item.get("optimization")]
        savings = round(sum(float(item["optimization"].get("saving", 0)) for item in optimizations), 2)
        return {
            "month": bill.get("month"),
            "total": total,
            "item_count": len(items),
            "optimization_count": len(optimizations),
            "monthly_savings": savings,
            "savings_pct": round(savings / total * 100, 1) if total else 0.0,
            "annual_savings": round(savings * 12, 2),
            "optimizations": optimizations,
            "items": items,
        }

    @staticmethod
    def format_analysis(analysis: dict) -> str:
        lines = [
            f"【{analysis['month']} 账单分析】",
            f"本月总支出：¥{analysis['total']:,.0f}（共 {analysis['item_count']} 项资源）",
        ]
        if analysis["optimizations"]:
            lines.append(
                f"优化空间：识别 {analysis['optimization_count']} 个优化点，预计每月可节省 ¥{analysis['monthly_savings']:,.0f}"
                f"（约占 {analysis['savings_pct']}%），年化约 ¥{analysis['annual_savings']:,.0f}"
            )
            lines.append("优化建议：")
            for idx, item in enumerate(analysis["optimizations"], start=1):
                opt = item["optimization"]
                lines.append(
                    f"{idx}. {item['resource']}（当前 ¥{float(item['amount']):,.0f}/月）：{opt['reason']} → 建议{opt['action']}，预计月省 ¥{float(opt['saving']):,.0f}"
                )
            lines.append("其他资源：")
            for item in analysis["items"]:
                if not item.get("optimization"):
                    lines.append(f"· {item['resource']}：¥{float(item['amount']):,.0f}/月，{item['usage']}")
            lines.append("提示：稳定负载（如长期运行的 g8i、SLB）改为包年包月，通常可再节省 15%-50%。")
        else:
            lines.append("优化空间：当前资源利用率健康，未发现明显闲置或浪费。")
            for item in analysis["items"]:
                lines.append(f"· {item['resource']}：¥{float(item['amount']):,.0f}/月，{item['usage']}")
            lines.append("提示：长期稳定运行的资源改为包年包月可进一步节省（例如 RDS MySQL 包年 ¥4,284/年，较月付省约 15%）。")
        return "\n".join(lines)

    def finops_agent(self, state: dict) -> dict:
        t0 = time.perf_counter()
        query = state["query"]
        user_id = state["user_id"]
        month = extract_month(query)
        args: dict[str, Any] = {"month": month} if month else {}
        tool_calls: list[dict] = []
        sources: list[dict] = []
        flags: list[str] = []
        try:
            result = self.tools.call("query_billing", user_id, args)
            latency = _elapsed_ms(t0)
            tool_calls.append({"tool": "query_billing", "arguments": args, "status": "ok", "latency_ms": latency})
            analysis = self.analyze_bill(result)
            content = self.format_analysis(analysis)
            detail = (
                f"账单 {analysis['item_count']} 项 · 识别 {analysis['optimization_count']} 个优化点 · "
                f"预计月省 ¥{analysis['monthly_savings']:,.0f}"
            )
            sources.append({
                "id": "tool:query_billing", "title": "计费中心 MCP 工具 query_billing（会话身份绑定）", "kind": "tool",
                "score": 1.0, "text": f"{result['month']} 本人账单 {analysis['item_count']} 项，合计 ¥{analysis['total']:,.0f}",
            })
        except ToolError as err:
            latency = _elapsed_ms(t0)
            tool_calls.append({"tool": "query_billing", "arguments": args, "status": "error", "error": err.code, "latency_ms": latency})
            flags.append("bill_access_denied" if err.denied else "bill_not_found")
            content = f"{err.message}\n\n账单查询工具已在服务端绑定当前登录账号（{user_id}），只能访问本人账单。"
            detail = f"账单查询失败：{err.code}"
            sources.append({
                "id": "tool:query_billing", "title": "计费中心 MCP 工具 query_billing（访问被拒绝）", "kind": "tool",
                "score": 1.0, "text": err.message,
            })

        merged_sources = list(state.get("sources", [])) + sources
        return {
            "sources": merged_sources,
            "pending": self._remaining(state, "finops"),
            "current_agent": "finops",
            "tool_calls": tool_calls,
            "flags": flags,
            "agent_outputs": [{"agent": "FinOpsAgent", "route_key": "finops", "title": "FinOps 成本优化", "content": content}],
            "events": [{"type": "stage", "node": "finops_agent", "agent": "FinOpsAgent", "title": "账单分析", "detail": detail, "latency_ms": _elapsed_ms(t0)}],
        }

    # ------------------------------------------------------ MemoryAck
    def memory_ack(self, state: dict) -> dict:
        t0 = time.perf_counter()
        prefs = state.get("new_preferences") or []
        texts = "；".join(p["text"] for p in prefs) or "（无新增）"
        content = f"已为您记录到长期记忆：{texts}。后续在推荐与方案建议时，我会自动结合这些偏好，且可跨会话生效。"
        detail = f"写入长期偏好 {len(prefs)} 条"
        return {
            "pending": self._remaining(state, "memory"),
            "current_agent": "memory",
            "agent_outputs": [{"agent": "MemoryAck", "route_key": "memory", "title": "记忆确认", "content": content}],
            "events": [{"type": "stage", "node": "memory_ack", "agent": "MemoryAck", "title": "长期记忆写入", "detail": detail, "latency_ms": _elapsed_ms(t0)}],
        }

    # ---------------------------------------------------------- Chitchat
    def chitchat(self, state: dict) -> dict:
        t0 = time.perf_counter()
        answer = (
            "你好，我是 CloudAgent 智能客服助手（多 Agent 协同服务平台）。我可以帮你：\n"
            "· 产品咨询：规格、价格、计费与规则（混合检索：向量 + 图谱）\n"
            "· 产品推荐：按需求与长期偏好推荐选型\n"
            "· 订单/账单查询：通过 MCP 工具查询你本人名下的订单\n"
            "· FinOps 成本优化：分析账单并给出降本建议\n"
            "你可以直接描述问题，例如“ECS 通用型 g8i 4核16G 包月多少钱？”或“分析我这个月的账单”。"
        )
        return {
            "answer": answer,
            "pending": self._remaining(state, "chitchat"),
            "current_agent": "chitchat",
            "events": [{"type": "stage", "node": "chitchat", "agent": "Orchestrator", "title": "能力介绍", "detail": "问候/能力咨询直接应答", "latency_ms": _elapsed_ms(t0)}],
        }

    # ------------------------------------------------------------ Blocked
    def blocked(self, state: dict) -> dict:
        t0 = time.perf_counter()
        reasons = (state.get("security") or {}).get("reasons") or []
        answer = (
            "抱歉，该请求包含疑似 Prompt 注入或越权访问的指令，已被安全拦截。\n"
            "我只能基于当前登录账号的权限，提供产品咨询、推荐、本人订单/账单查询与成本优化服务。"
        )
        return {
            "answer": answer,
            "flags": ["prompt_injection_blocked"],
            "pending": self._remaining(state, "blocked"),
            "current_agent": "blocked",
            "events": [{
                "type": "stage", "node": "blocked", "agent": "SecurityInterceptor", "title": "安全拦截",
                "detail": "命中规则：" + ", ".join(reasons), "latency_ms": _elapsed_ms(t0),
            }],
        }

    # ------------------------------------------------------------ Compose
    def compose(self, state: dict) -> dict:
        t0 = time.perf_counter()
        if state.get("answer"):
            answer = state["answer"]
            sources = list(state.get("sources", []))
            outputs = state.get("agent_outputs", [])
            return {
                "answer": answer,
                "sources": sources,
                "events": [{"type": "stage", "node": "compose", "agent": "Composer", "title": "输出整理", "detail": "直接返回拦截/能力介绍结果", "latency_ms": _elapsed_ms(t0)}],
            }

        outputs = state.get("agent_outputs") or []
        seen: set[str] = set()
        final_sources: list[dict] = []
        for src in state.get("sources", []):
            sid = src.get("id", "")
            if sid in seen:
                continue
            seen.add(sid)
            final_sources.append(dict(src))
        final_sources = final_sources[:8]

        body = "\n\n".join(o.get("content", "") for o in outputs).strip() or "抱歉，我暂时无法回答这个问题。"
        if self.llm is not None and self.llm.enabled:
            polished = self.llm.polish(state["query"], body, state.get("evidence", []))
            if polished:
                body = polished

        if final_sources:
            refs = "\n".join(f"[{i}] {s['title']}" for i, s in enumerate(final_sources, start=1))
            answer = f"{body}\n\n参考来源：\n{refs}"
        else:
            answer = body
        final_sources = [{**s, "seq": i} for i, s in enumerate(final_sources, start=1)]
        return {
            "answer": answer,
            "sources": final_sources,
            "events": [{
                "type": "stage", "node": "compose", "agent": "Composer", "title": "输出合成",
                "detail": f"合成 {len(outputs)} 个 Agent 结果 · 来源 {len(final_sources)} 条",
                "latency_ms": _elapsed_ms(t0),
            }],
        }
