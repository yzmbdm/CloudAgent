# -*- coding: utf-8 -*-
"""链路追踪与审计。写内存队列 + data/*.jsonl 持久化。"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) * 0.7))


class TraceStore:
    def __init__(self, data_dir: Path, max_items: int = 500):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.traces_file = self.data_dir / "traces.jsonl"
        self.audit_file = self.data_dir / "audit.jsonl"
        self._traces: deque = deque(maxlen=max_items)
        self._audits: deque = deque(maxlen=max_items)
        self._lock = threading.Lock()

    @staticmethod
    def _append_jsonl(path: Path, payload: dict) -> None:
        try:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            # 观测数据写入失败不应影响主流程
            pass

    def record(self, trace: dict) -> dict:
        trace = dict(trace)
        trace.setdefault("ts", round(time.time(), 3))
        with self._lock:
            self._traces.append(trace)
            self._append_jsonl(self.traces_file, trace)
        return trace

    def list(self, user_id: Optional[str] = None, limit: int = 50) -> list[dict]:
        with self._lock:
            items = list(self._traces)
        if user_id is not None:
            items = [t for t in items if t.get("user_id") == user_id]
        return list(reversed(items))[:limit]

    def audit(self, event: str, user_id: Optional[str], detail: Optional[dict] = None) -> dict:
        payload = {
            "ts": round(time.time(), 3),
            "event": event,
            "user_id": user_id,
            "detail": detail or {},
        }
        with self._lock:
            self._audits.append(payload)
            self._append_jsonl(self.audit_file, payload)
        return payload

    def audits(self, limit: int = 100) -> list[dict]:
        with self._lock:
            return list(reversed(self._audits))[:limit]
