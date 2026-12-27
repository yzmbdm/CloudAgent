# -*- coding: utf-8 -*-
"""L1/L2 双层语义缓存。

- L1：问题规范化后哈希精确匹配，O(1)。
- L2：问题向量余弦相似度 >= threshold 命中（同义改写的标准问法）。
- 只应缓存「与用户身份无关的标准产品问答」，由调用方（ChatService）负责准入。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from app.core.embedding import cosine, embed, normalize_text


_SYNONYM_GROUPS = [
    (("多少钱", "价格", "价钱", "收费", "费用", "报价", "花多少钱"), " 价格 "),
    (("特性", "功能", "能力"), " 功能 "),
    (("包月", "月付", "每月", "一个月", "每个月"), " 包月 "),
    (("包年", "年付", "每年"), " 包年 "),
]
_FILLERS = ("请问", "请", "我想问", "想问", "一下", "帮我", "的", "吗", "呢", "啊", "呀", "是多少", "是什么", "有哪些", "有什么", "是否")


def normalize_for_cache(query: str) -> str:
    """缓存用规范化：统一同义计费词并去掉无意义语气/疑问填充词。"""
    text = (query or "").lower()
    for words, replacement in _SYNONYM_GROUPS:
        for word in words:
            text = text.replace(word, replacement)
    for filler in _FILLERS:
        text = text.replace(filler, " ")
    return normalize_text(text)


def cache_key(query: str) -> str:
    return normalize_for_cache(query).replace(" ", "")


@dataclass
class CacheEntry:
    key: str
    question: str
    answer: str
    sources: list[dict]
    embedding: np.ndarray
    route: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    hits: int = 0


class SemanticCache:
    def __init__(self, similarity_threshold: float = 0.82):
        self.threshold = similarity_threshold
        self._entries: dict[str, CacheEntry] = {}
        self._lock = threading.Lock()
        self.l1_hits = 0
        self.l2_hits = 0
        self.misses = 0

    def lookup(self, query: str) -> tuple[Optional[str], Optional[CacheEntry], float]:
        key = cache_key(query)
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                entry.hits += 1
                self.l1_hits += 1
                return "L1", entry, 1.0
            qv = embed(normalize_for_cache(query))
            best_entry: Optional[CacheEntry] = None
            best_sim = 0.0
            for candidate in self._entries.values():
                sim = cosine(qv, candidate.embedding)
                if sim > best_sim:
                    best_sim = sim
                    best_entry = candidate
            if best_entry is not None and best_sim >= self.threshold:
                best_entry.hits += 1
                self.l2_hits += 1
                # 语义命中后提升为 L1，便于后续精确问法直接命中
                self._entries[key] = best_entry
                return "L2", best_entry, round(best_sim, 4)
            self.misses += 1
            return None, None, 0.0

    def put(self, query: str, answer: str, sources: list[dict], route: Optional[list[str]] = None) -> CacheEntry:
        key = cache_key(query)
        with self._lock:
            entry = CacheEntry(
                key=key,
                question=query,
                answer=answer,
                sources=sources,
                embedding=embed(normalize_for_cache(query)),
                route=list(route or []),
            )
            self._entries[key] = entry
            return entry

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.l1_hits = self.l2_hits = self.misses = 0

    def stats(self) -> dict:
        with self._lock:
            total = self.l1_hits + self.l2_hits + self.misses
            unique_entries = {id(e): e for e in self._entries.values()}.values()
            return {
                "entries": len(unique_entries),
                "l1_hits": self.l1_hits,
                "l2_hits": self.l2_hits,
                "misses": self.misses,
                "hit_rate": round((self.l1_hits + self.l2_hits) / total, 4) if total else 0.0,
                "threshold": self.threshold,
                "questions": [e.question for e in unique_entries],
            }
