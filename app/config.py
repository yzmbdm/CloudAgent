# -*- coding: utf-8 -*-
"""应用配置。所有敏感项从环境变量读取，默认值保证离线可运行。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

try:  # 可选：存在 python-dotenv 时自动加载项目根目录 .env
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env")
except Exception:  # pragma: no cover
    pass


@dataclass
class Settings:
    app_name: str = "CloudAgent 智能客服助手"
    version: str = "1.0.0"
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("CLOUDAGENT_DATA_DIR", str(ROOT_DIR / "data"))))
    # 语义缓存
    cache_similarity_threshold: float = float(os.getenv("CACHE_SIM_THRESHOLD", "0.82"))
    cache_first_token_budget_ms: float = float(os.getenv("CACHE_FIRST_TOKEN_BUDGET_MS", "80"))
    # 记忆
    short_term_window: int = int(os.getenv("SHORT_TERM_WINDOW", "8"))
    long_term_top_k: int = int(os.getenv("LONG_TERM_TOP_K", "3"))
    # 检索
    retrieval_top_k: int = int(os.getenv("RETRIEVAL_TOP_K", "4"))
    vector_min_score: float = float(os.getenv("VECTOR_MIN_SCORE", "0.13"))
    graph_min_score: float = float(os.getenv("GRAPH_MIN_SCORE", "0.20"))
    # 可选 LLM（OpenAI 兼容）；为空时启用确定性本地引擎
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    llm_model: str = os.getenv("LLM_MODEL", "gpt-4o-mini")
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "12"))
    max_input_chars: int = int(os.getenv("MAX_INPUT_CHARS", "2000"))

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
