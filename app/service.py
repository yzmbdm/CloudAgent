# -*- coding: utf-8 -*-
"""ChatService：网关语义缓存前置 → LangGraph 执行/流式阶段事件 → 记忆写回 → Trace。"""
from __future__ import annotations

import json
import time
import uuid
from typing import Iterator, Optional

from app.agents.graph import compile_graph
from app.agents.nodes import AgentNodes
from app.config import Settings
from app.core.cache import CacheEntry, SemanticCache
from app.core.llm import LLMClient
from app.core.memory import MemoryManager
from app.core.retrieval import HybridRetriever
from app.core.security import inspect_query, is_cacheable_query, sanitize_query
from app.core.tools import CatalogTools, ToolRegistry
from app.core.tracing import TraceStore, estimate_tokens
from app.data.catalog import DOCUMENTS, FACTS


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _chunks(text: str, size: int = 16) -> Iterator[str]:
    for i in range(0, len(text), size):
        yield text[i:i + size]


class ChatService:
    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or Settings()
        self.settings.ensure_dirs()
        self.trace_store = TraceStore(self.settings.data_dir)
        self.cache = SemanticCache(self.settings.cache_similarity_threshold)
        self.memory = MemoryManager(self.settings.short_term_window, self.settings.long_term_top_k)
        self.retriever = HybridRetriever(
            DOCUMENTS, FACTS,
            vector_min_score=self.settings.vector_min_score,
            graph_min_score=self.settings.graph_min_score,
        )
        self.catalog_tools = CatalogTools(retriever=self.retriever, memory=self.memory)
        self.tools = ToolRegistry(self.catalog_tools, audit_fn=self.trace_store.audit)
        self.llm = LLMClient(self.settings)
        self.nodes = AgentNodes(self.retriever, self.tools, self.memory, self.llm, self.settings)
        self.graph = compile_graph(self.nodes)

    # ------------------------------------------------------------------ 准备
    def _prepare(self, user_id: str, query: str) -> tuple[str, dict, list[dict]]:
        sanitized = sanitize_query(query, self.settings.max_input_chars)
        security = inspect_query(sanitized)
        new_prefs: list[dict] = []
        if not security["blocked"]:
            new_prefs = self.memory.observe_user_message(user_id, sanitized)
        return sanitized, security, new_prefs

    def _initial_state(self, user_id: str, session_id: str, request_id: str, query: str, security: dict, new_prefs: list[dict]) -> dict:
        return {
            "query": query,
            "user_id": user_id,
            "session_id": session_id,
            "request_id": request_id,
            "new_preferences": new_prefs,
            "security": security,
            "memory": {},
            "route": [],
            "tasks": [],
            "pending": [],
            "current_agent": "",
            "events": [],
            "evidence": [],
            "tool_calls": [],
            "agent_outputs": [],
            "sources": [],
            "flags": [],
            "answer": "",
        }

    def _agents(self, state: dict) -> list[str]:
        return [o.get("agent", "") for o in state.get("agent_outputs", [])]

    def _base_trace(self, request_id: str, user_id: str, session_id: str, query: str, security: dict) -> dict:
        return {
            "request_id": request_id,
            "user_id": user_id,
            "session_id": session_id,
            "query": query[:200],
            "blocked": bool(security.get("blocked")),
            "security_reasons": security.get("reasons", []),
        }

    def _audit_flags(self, user_id: str, request_id: str, security: dict, flags: list[str]) -> None:
        if security.get("blocked"):
            self.trace_store.audit("prompt_injection_blocked", user_id, {"request_id": request_id, "reasons": security.get("reasons", [])})
        if "order_access_denied" in flags:
            self.trace_store.audit("order_cross_user_attempt", user_id, {"request_id": request_id})

    def _put_cache_if_eligible(self, query: str, final_state: dict) -> None:
        route = final_state.get("route") or []
        sources = final_state.get("sources") or []
        answer = final_state.get("answer") or ""
        if not is_cacheable_query(query):
            return
        if route == ["product"] and sources and answer and not final_state.get("flags"):
            self.cache.put(query, answer, sources, route=route)

    # ------------------------------------------------------------ 缓存命中构造
    def _cache_result(self, start: float, request_id: str, user_id: str, session_id: str, query: str, layer: str, entry: CacheEntry, similarity: float, security: dict, *, record: bool = True) -> tuple[dict, dict, dict]:
        latency_ms = _elapsed_ms(start)
        saved = estimate_tokens(query + entry.answer)
        stage = {
            "type": "stage", "node": "semantic_cache", "agent": "SemanticCache",
            "title": f"语义缓存命中（{layer}）",
            "detail": f"相似度 {similarity:.2f} · 跳过模型推理与检索 · 预计节省约 {saved} tokens",
            "latency_ms": latency_ms,
        }
        trace = self._base_trace(request_id, user_id, session_id, query, security)
        trace.update({
            "route": list(entry.route), "agents": ["SemanticCache"],
            "cache_hit": True, "cache_layer": layer, "cache_similarity": similarity,
            "latency_ms": latency_ms, "first_token_ms": latency_ms,
            "stages": [{k: stage[k] for k in ("node", "agent", "title", "detail", "latency_ms")}],
            "sources": [{"id": s.get("id"), "title": s.get("title"), "kind": s.get("kind"), "score": s.get("score")} for s in entry.sources],
            "tool_calls": [], "flags": [],
            "answer_chars": len(entry.answer),
            "tokens_estimate": estimate_tokens(entry.answer),
            "tokens_saved_estimate": saved,
        })
        if record:
            self.trace_store.record(trace)
        self.memory.append_turn(user_id, session_id, query, entry.answer)
        result = {
            "request_id": request_id,
            "answer": entry.answer,
            "sources": entry.sources,
            "route": list(entry.route),
            "agents": ["SemanticCache"],
            "cache_hit": True,
            "cache_layer": layer,
            "cache_similarity": similarity,
            "flags": [],
            "tool_calls": [],
            "latency_ms": latency_ms,
            "first_token_ms": latency_ms,
            "tokens_saved_estimate": saved,
            "trace": trace,
        }
        return result, stage, trace

    def close(self) -> None:
        self.retriever.close()

    # ---------------------------------------------------------------- 非流式
    def run_chat(self, user_id: str, session_id: str, query: str) -> dict:
        start = time.perf_counter()
        request_id = uuid.uuid4().hex[:12]
        sanitized, security, new_prefs = self._prepare(user_id, query)

        if not security["blocked"] and not new_prefs and is_cacheable_query(sanitized):
            layer, entry, similarity = self.cache.lookup(sanitized)
            if layer and entry is not None:
                result, _, _ = self._cache_result(start, request_id, user_id, session_id, sanitized, layer, entry, similarity, security)
                return result

        state = self._initial_state(user_id, session_id, request_id, sanitized, security, new_prefs)
        try:
            final_state = self.graph.invoke(state, config={"recursion_limit": 30})
            final_state = dict(final_state or {})
        except Exception as exc:  # pragma: no cover - 防御性兜底
            return self._error_result(start, request_id, user_id, session_id, sanitized, security, exc)

        answer = final_state.get("answer") or "抱歉，我暂时无法回答这个问题。"
        sources = final_state.get("sources") or []
        route = final_state.get("route") or []
        flags = final_state.get("flags") or []
        agent_outputs = final_state.get("agent_outputs") or []
        events = final_state.get("events") or []
        tool_calls = final_state.get("tool_calls") or []
        latency_ms = _elapsed_ms(start)

        trace = self._base_trace(request_id, user_id, session_id, sanitized, security)
        trace.update({
            "route": route,
            "agents": self._agents(final_state),
            "cache_hit": False, "cache_layer": None, "cache_similarity": None,
            "latency_ms": latency_ms, "first_token_ms": latency_ms,
            "stages": [{k: e.get(k) for k in ("node", "agent", "title", "detail", "latency_ms")} for e in events],
            "sources": [{"id": s.get("id"), "title": s.get("title"), "kind": s.get("kind"), "score": s.get("score")} for s in sources],
            "tool_calls": tool_calls,
            "flags": flags,
            "answer_chars": len(answer),
            "tokens_estimate": estimate_tokens(sanitized + answer),
            "tokens_saved_estimate": 0,
        })
        self._audit_flags(user_id, request_id, security, flags)
        self.trace_store.record(trace)
        if not security["blocked"]:
            self.memory.append_turn(user_id, session_id, sanitized, answer)
        self._put_cache_if_eligible(sanitized, final_state)

        return {
            "request_id": request_id,
            "answer": answer,
            "sources": sources,
            "route": route,
            "agents": self._agents(final_state),
            "agent_outputs": agent_outputs,
            "cache_hit": False,
            "cache_layer": None,
            "cache_similarity": None,
            "flags": flags,
            "tool_calls": tool_calls,
            "latency_ms": latency_ms,
            "first_token_ms": latency_ms,
            "tokens_estimate": trace["tokens_estimate"],
            "trace": trace,
        }

    def _error_result(self, start: float, request_id: str, user_id: str, session_id: str, query: str, security: dict, exc: Exception) -> dict:
        latency_ms = _elapsed_ms(start)
        answer = "抱歉，服务处理过程中出现异常，请稍后重试。"
        trace = self._base_trace(request_id, user_id, session_id, query, security)
        trace.update({
            "route": [], "agents": [], "cache_hit": False, "cache_layer": None, "cache_similarity": None,
            "latency_ms": latency_ms, "first_token_ms": latency_ms, "stages": [], "sources": [], "tool_calls": [],
            "flags": ["internal_error"], "answer_chars": len(answer), "tokens_estimate": 0, "tokens_saved_estimate": 0,
            "error": f"{type(exc).__name__}: {exc}"[:300],
        })
        self.trace_store.record(trace)
        return {
            "request_id": request_id, "answer": answer, "sources": [], "route": [], "agents": [],
            "agent_outputs": [], "cache_hit": False, "cache_layer": None, "cache_similarity": None,
            "flags": ["internal_error"], "tool_calls": [], "latency_ms": latency_ms, "first_token_ms": latency_ms,
            "tokens_estimate": 0, "trace": trace,
        }

    # ------------------------------------------------------------------ 流式
    def stream_sse(self, user_id: str, session_id: str, query: str) -> Iterator[str]:
        start = time.perf_counter()
        request_id = uuid.uuid4().hex[:12]
        sanitized, security, new_prefs = self._prepare(user_id, query)
        meta = {
            "request_id": request_id, "user_id": user_id, "session_id": session_id,
            "cache_hit": False, "cache_layer": None, "similarity": None,
        }

        # 1) 语义缓存命中：直接输出缓存答案
        if not security["blocked"] and not new_prefs and is_cacheable_query(sanitized):
            layer, entry, similarity = self.cache.lookup(sanitized)
            if layer and entry is not None:
                _, stage, trace = self._cache_result(
                    start, request_id, user_id, session_id, sanitized, layer, entry, similarity, security, record=False,
                )
                meta.update({"cache_hit": True, "cache_layer": layer, "similarity": similarity})
                yield sse("meta", meta)
                yield sse("stage", stage)
                first_token_ms: Optional[float] = None
                for chunk in _chunks(entry.answer):
                    if first_token_ms is None:
                        first_token_ms = _elapsed_ms(start)
                    yield sse("token", {"text": chunk})
                yield sse("sources", {"sources": entry.sources})
                latency_ms = _elapsed_ms(start)
                first_token_ms = first_token_ms if first_token_ms is not None else latency_ms
                trace["first_token_ms"] = first_token_ms
                trace["latency_ms"] = latency_ms
                self.trace_store.record(trace)
                done = {
                    "request_id": request_id, "latency_ms": latency_ms, "first_token_ms": first_token_ms,
                    "route": list(entry.route), "agents": ["SemanticCache"], "cache_hit": True, "cache_layer": layer,
                    "tokens_estimate": trace["tokens_estimate"], "tokens_saved_estimate": trace["tokens_saved_estimate"],
                    "flags": [],
                }
                yield sse("done", done)
                return

        yield sse("meta", meta)

        # 2) 未命中：执行 LangGraph，并逐节点推送 stage
        state = self._initial_state(user_id, session_id, request_id, sanitized, security, new_prefs)
        final_state: dict = {}
        emitted = 0
        try:
            for snapshot in self.graph.stream(state, stream_mode="values", config={"recursion_limit": 30}):
                if isinstance(snapshot, dict):
                    final_state = snapshot
                    events = snapshot.get("events") or []
                    for event in events[emitted:]:
                        yield sse("stage", event)
                    emitted = len(events)
        except Exception as exc:  # pragma: no cover - 防御性兜底
            trace = self._base_trace(request_id, user_id, session_id, sanitized, security)
            trace.update({
                "route": [], "agents": [], "cache_hit": False, "cache_layer": None, "cache_similarity": None,
                "latency_ms": _elapsed_ms(start), "first_token_ms": _elapsed_ms(start), "stages": [], "sources": [],
                "tool_calls": [], "flags": ["internal_error"], "answer_chars": 0, "tokens_estimate": 0, "tokens_saved_estimate": 0,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            })
            self.trace_store.record(trace)
            yield sse("error", {"message": "服务内部错误，请稍后重试。", "request_id": request_id})
            return

        answer = final_state.get("answer") or "抱歉，我暂时无法回答这个问题。"
        sources = final_state.get("sources") or []
        route = final_state.get("route") or []
        flags = final_state.get("flags") or []
        tool_calls = final_state.get("tool_calls") or []
        events = final_state.get("events") or []

        first_token_ms: Optional[float] = None
        for chunk in _chunks(answer):
            if first_token_ms is None:
                first_token_ms = _elapsed_ms(start)
            yield sse("token", {"text": chunk})

        yield sse("sources", {"sources": sources})

        latency_ms = _elapsed_ms(start)
        tokens_est = estimate_tokens(sanitized + answer)
        trace = self._base_trace(request_id, user_id, session_id, sanitized, security)
        trace.update({
            "route": route,
            "agents": self._agents(final_state),
            "cache_hit": False, "cache_layer": None, "cache_similarity": None,
            "latency_ms": latency_ms, "first_token_ms": first_token_ms if first_token_ms is not None else latency_ms,
            "stages": [{k: e.get(k) for k in ("node", "agent", "title", "detail", "latency_ms")} for e in events],
            "sources": [{"id": s.get("id"), "title": s.get("title"), "kind": s.get("kind"), "score": s.get("score")} for s in sources],
            "tool_calls": tool_calls,
            "flags": flags,
            "answer_chars": len(answer),
            "tokens_estimate": tokens_est,
            "tokens_saved_estimate": 0,
        })
        self._audit_flags(user_id, request_id, security, flags)
        self.trace_store.record(trace)
        if not security["blocked"]:
            self.memory.append_turn(user_id, session_id, sanitized, answer)
        self._put_cache_if_eligible(sanitized, final_state)

        done = {
            "request_id": request_id,
            "latency_ms": latency_ms,
            "first_token_ms": trace["first_token_ms"],
            "route": route,
            "agents": self._agents(final_state),
            "cache_hit": False,
            "cache_layer": None,
            "tokens_estimate": tokens_est,
            "tokens_saved_estimate": 0,
            "flags": flags,
        }
        yield sse("done", done)
