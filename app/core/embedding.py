# -*- coding: utf-8 -*-
"""确定性文本嵌入（本地向量化）。

生产环境可替换为真实 embedding 模型 + Milvus；本地实现用于离线演示与测试：
- 英文/数字按词（小写）权重 1.0
- 中文按双字 n-gram 权重 1.2，单字权重 0.35
- 哈希到 512 维并带符号累加，归一化
"""
from __future__ import annotations

import hashlib
import re
from typing import Iterable

import numpy as np

EMBED_DIM = 512
_WORD_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)?")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def normalize_text(text: str) -> str:
    text = (text or "").lower().strip()
    text = _PUNCT_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    return text


def tokenize(text: str) -> list[tuple[str, float]]:
    text = normalize_text(text)
    tokens: list[tuple[str, float]] = []
    for word in _WORD_RE.findall(text):
        tokens.append((f"w:{word}", 1.0))
    for seg in _CJK_RE.findall(text):
        if len(seg) == 1:
            tokens.append((f"c:{seg}", 1.0))
            continue
        for i in range(len(seg) - 1):
            tokens.append((f"b:{seg[i:i + 2]}", 1.2))
        for ch in seg:
            tokens.append((f"c:{ch}", 0.35))
    if not tokens:
        tokens.append((f"raw:{text or 'empty'}", 1.0))
    return tokens


def embed(text: str) -> np.ndarray:
    vec = np.zeros(EMBED_DIM, dtype=np.float32)
    for token, weight in tokenize(text):
        digest = hashlib.md5(token.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "little") % EMBED_DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign * weight
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


def embed_many(texts: Iterable[str]) -> np.ndarray:
    vectors = [embed(t) for t in texts]
    if not vectors:
        return np.zeros((0, EMBED_DIM), dtype=np.float32)
    return np.vstack(vectors)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))
