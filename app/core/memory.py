# -*- coding: utf-8 -*-
"""分层记忆：短期滑动窗口（Redis List 适配位）+ 长期偏好向量记忆（Milvus 适配位）。"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from app.core.embedding import cosine, embed

_PREF_PATTERNS = [
    re.compile(r"(?:请?你?记住|记一下|记录一下)[，,：:\s]*(.+)"),
    re.compile(r"我(?:比较|更)?(?:喜欢|偏好|习惯|常用|倾向于|更倾向|想要|希望使用)(.+)"),
    re.compile(r"我的偏好(?:是|为)?[，,：:\s]*(.+)"),
]
_TAIL_NOISE = re.compile(r"[，,。.！!？?\s]*(?:请)?你?记住.*$")
# 偏好片段只取到标点或请求动词之前，避免把「我喜欢用 Python，请推荐服务器」整句存成偏好
_PREF_CUT = re.compile(
    r"(?:[，,。；;！!？?\n]|(?:请)?你?记住|帮我|请帮|给我|推荐|适合|多少钱|怎么|哪款|哪个|哪家|想买|想选|要买|报价|价格)"
)
_KEY_HINTS = [
    (("python", "java", "go ", "golang", "c++", "javascript", "typescript"), "编程语言偏好"),
    (("预算", "成本", "便宜", "省钱", "费用"), "预算偏好"),
    (("简洁", "详细", "简短", "回答风格"), "回答风格"),
    (("运维", "开发", "学生", "产品经理", "创业", "架构师"), "角色背景"),
]


def extract_preference(query: str) -> Optional[tuple[str, str, str]]:
    """从用户话语中抽取偏好，返回 (key, value, text) 或 None。"""
    q = (query or "").strip()
    if not q:
        return None
    raw: Optional[str] = None
    for pattern in _PREF_PATTERNS:
        m = pattern.search(q)
        if m:
            raw = m.group(1).strip()
            break
    if raw is None and "记住" in q:
        before = q.split("记住", 1)[0].strip(" ，,。.！!？?")
        if before:
            raw = before
    if not raw:
        return None
    raw = _TAIL_NOISE.sub("", raw)
    raw = _PREF_CUT.split(raw, 1)[0].strip(" ，,。.！!？?：:")
    if len(raw) < 2:
        return None
    raw = raw[:80]
    value = raw
    if value.startswith("我") and len(value) > 2:
        value = value[1:]
    lowered = value.lower()
    key = "一般偏好"
    for hints, name in _KEY_HINTS:
        if any(h in lowered for h in hints):
            key = name
            break
    text = f"用户偏好（{key}）：{value}"
    return key, value, text


class ShortTermMemory:
    """按 (user_id, session_id) 隔离的滑动窗口。"""

    def __init__(self, window: int = 8):
        self.window = window
        self._data: dict[tuple[str, str], deque] = {}
        self._lock = threading.Lock()

    def append(self, user_id: str, session_id: str, role: str, content: str) -> None:
        with self._lock:
            dq = self._data.setdefault((user_id, session_id), deque(maxlen=self.window))
            dq.append({"role": role, "content": content[:800], "ts": round(time.time(), 3)})

    def recent(self, user_id: str, session_id: str) -> list[dict]:
        with self._lock:
            dq = self._data.get((user_id, session_id))
            return list(dq) if dq else []

    def clear(self, user_id: str, session_id: str) -> None:
        with self._lock:
            self._data.pop((user_id, session_id), None)


@dataclass
class MemoryFact:
    user_id: str
    key: str
    value: str
    text: str
    embedding: np.ndarray
    created_at: float = field(default_factory=time.time)


class LongTermMemory:
    """长期偏好记忆：按用户隔离，保存向量与文本，支持向量召回。"""

    def __init__(self, top_k: int = 3):
        self.top_k = top_k
        self._facts: list[MemoryFact] = []
        self._lock = threading.Lock()

    def add(self, user_id: str, key: str, value: str, text: str) -> Optional[MemoryFact]:
        with self._lock:
            for fact in self._facts:
                if fact.user_id == user_id and fact.text == text:
                    return None
            fact = MemoryFact(user_id=user_id, key=key, value=value, text=text, embedding=embed(text))
            self._facts.append(fact)
            return fact

    def recall(self, user_id: str, query: str, top_k: Optional[int] = None) -> list[dict]:
        k = top_k or self.top_k
        with self._lock:
            user_facts = [f for f in self._facts if f.user_id == user_id]
        if not user_facts:
            return []
        qv = embed(query)
        scored = []
        for fact in user_facts:
            scored.append((cosine(qv, fact.embedding), fact))
        scored.sort(key=lambda x: (-x[0], -x[1].created_at))
        return [
            {"key": f.key, "value": f.value, "text": f.text, "score": round(float(s), 4)}
            for s, f in scored[:k]
        ]

    def list(self, user_id: str) -> list[dict]:
        with self._lock:
            return [
                {"key": f.key, "value": f.value, "text": f.text, "created_at": round(f.created_at, 3)}
                for f in self._facts if f.user_id == user_id
            ]

    def clear(self, user_id: Optional[str] = None) -> None:
        with self._lock:
            if user_id is None:
                self._facts.clear()
            else:
                self._facts = [f for f in self._facts if f.user_id != user_id]


class MemoryManager:
    def __init__(self, window: int = 8, top_k: int = 3):
        self.short_term = ShortTermMemory(window)
        self.long_term = LongTermMemory(top_k)
        self.window = window

    def observe_user_message(self, user_id: str, query: str) -> list[dict]:
        extracted = extract_preference(query)
        if not extracted:
            return []
        key, value, text = extracted
        fact = self.long_term.add(user_id, key, value, text)
        if fact is None:
            return []
        return [{"key": key, "value": value, "text": text}]

    def load_context(self, user_id: str, session_id: str, query: str) -> dict:
        return {
            "short_term": self.short_term.recent(user_id, session_id),
            "long_term": self.long_term.recall(user_id, query),
        }

    def append_turn(self, user_id: str, session_id: str, user_query: str, assistant_answer: str) -> None:
        self.short_term.append(user_id, session_id, "user", user_query)
        self.short_term.append(user_id, session_id, "assistant", assistant_answer[:600])

    def snapshot(self, user_id: str, session_id: str) -> dict:
        return {
            "user_id": user_id,
            "session_id": session_id,
            "window": self.window,
            "short_term": self.short_term.recent(user_id, session_id),
            "long_term": self.long_term.list(user_id),
        }
