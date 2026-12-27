# -*- coding: utf-8 -*-
"""FastAPI 入口：鉴权、对话（JSON/SSE）、记忆、追踪、MCP JSON-RPC、前端静态资源。"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.auth import get_current_user, public_user
from app.config import FRONTEND_DIR, Settings
from app.core.tools import handle_jsonrpc
from app.data.catalog import PRODUCTS, USERS
from app.models import ChatRequest
from app.service import ChatService


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings()
    service = ChatService(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        service.close()

    app = FastAPI(
        title="CloudAgent 智能客服助手 · 多 Agent 协同服务平台",
        version=settings.version,
        description="FastAPI + LangGraph + 语义缓存 + Hybrid RAG + MCP 工具 + 分层记忆 + SSE",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.settings = settings
    app.state.service = service

    # -------------------------------------------------------------- 基础接口
    @app.get("/api/health")
    def health(request: Request) -> dict:
        return {
            "status": "ok",
            "app": settings.app_name,
            "version": settings.version,
            "llm": {
                "enabled": service.llm.enabled,
                "mode": "llm" if service.llm.enabled else "local-deterministic",
                "model": settings.llm_model if service.llm.enabled else None,
            },
            "cache": {"entries": service.cache.stats()["entries"], "threshold": settings.cache_similarity_threshold},
            "retrieval": {"documents": len(service.retriever.vector_index.docs), "facts": len(service.retriever.graph_index.facts)},
            "mcp": {"endpoint": "/mcp", "tools": len(service.tools.list_tools())},
        }

    @app.get("/api/demo/users")
    def demo_users() -> dict:
        return {"users": [public_user(u) for u in USERS.values()], "note": "仅本地演示；生产应接入 SSO/JWT"}

    @app.get("/api/products")
    def products() -> dict:
        return {
            "products": [
                {
                    "id": p["id"], "name": p["name"], "category": p["category"], "tagline": p["tagline"],
                    "price_text": p["price_text"], "use_cases": p["use_cases"], "promo": p.get("promo", ""),
                }
                for p in PRODUCTS
            ]
        }

    # ------------------------------------------------------------------ 对话
    @app.post("/api/chat")
    def chat(req: ChatRequest, request: Request, user: dict = Depends(get_current_user)) -> dict:
        svc: ChatService = request.app.state.service
        return svc.run_chat(user["user_id"], req.session_id, req.message)

    @app.post("/api/chat/stream")
    def chat_stream(req: ChatRequest, request: Request, user: dict = Depends(get_current_user)):
        svc: ChatService = request.app.state.service
        generator = svc.stream_sse(user["user_id"], req.session_id, req.message)
        return StreamingResponse(
            generator,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    # -------------------------------------------------------------- 记忆/追踪
    @app.get("/api/memory")
    def memory(request: Request, session_id: str = Query(default="default", max_length=64), user: dict = Depends(get_current_user)) -> dict:
        svc: ChatService = request.app.state.service
        return svc.memory.snapshot(user["user_id"], session_id)

    @app.get("/api/traces")
    def traces(request: Request, limit: int = Query(default=20, ge=1, le=100), user: dict = Depends(get_current_user)) -> dict:
        svc: ChatService = request.app.state.service
        items = svc.trace_store.list(user_id=user["user_id"], limit=limit)
        return {"user_id": user["user_id"], "traces": items}

    @app.get("/api/cache/stats")
    def cache_stats(request: Request, user: dict = Depends(get_current_user)) -> dict:
        svc: ChatService = request.app.state.service
        return svc.cache.stats()

    # ------------------------------------------------------------------- MCP
    @app.post("/mcp")
    async def mcp_endpoint(request: Request, user: dict = Depends(get_current_user)):
        svc: ChatService = request.app.state.service
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ValueError):
            return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        response = handle_jsonrpc(payload, user["user_id"], svc.tools)
        if response is None:
            return Response(status_code=202)
        return JSONResponse(response)

    # ---------------------------------------------------------------- 前端资源
    if FRONTEND_DIR.exists():
        app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR)), name="assets")

        @app.get("/", include_in_schema=False)
        def index():
            index_file = Path(FRONTEND_DIR) / "index.html"
            if not index_file.exists():
                raise HTTPException(status_code=404, detail="frontend not built")
            return FileResponse(str(index_file))

    return app


app = create_app()
