# -*- coding: utf-8 -*-
"""混合检索：向量路（Milvus 适配器）+ 图谱路（Neo4j 适配器）+ RRF 融合。

- VectorIndex：长文本知识切块向量化后余弦召回（模糊概念、规则、说明）。
- GraphIndex：三元组事实（价格、规格、兼容关系）关键词+向量打分召回（精确数据）。
- HybridRetriever：两路并发召回，RRF 融合去重，返回带 kind 的证据列表。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np

from app.core.embedding import embed, embed_many, tokenize


class VectorIndex:
    """本地向量索引（对应 Milvus 的 search 接口）。"""

    def __init__(self, docs: list[dict], min_score: float = 0.13):
        self.docs = docs
        self.min_score = min_score
        self.matrix = embed_many([self._searchable_text(d) for d in docs]) if docs else np.zeros((0, 512), dtype=np.float32)

    @staticmethod
    def _searchable_text(doc: dict) -> str:
        return f"{doc.get('title', '')} {doc.get('content', '')}"

    def search(self, query: str, top_k: int = 4) -> list[dict]:
        if not self.docs:
            return []
        qv = embed(query)
        scores = self.matrix @ qv
        order = np.argsort(-scores)
        results: list[dict] = []
        for idx in order[: top_k * 2]:
            score = float(scores[idx])
            if score < self.min_score:
                continue
            doc = self.docs[int(idx)]
            results.append({
                "id": doc["id"],
                "kind": "vector",
                "title": doc["title"],
                "text": doc["content"],
                "raw_score": round(score, 4),
                "product_id": doc.get("product_id", ""),
            })
            if len(results) >= top_k:
                break
        return results


class GraphIndex:
    """本地图谱索引（对应 Neo4j 的精确事实查询）。"""

    def __init__(self, facts: list[dict], min_score: float = 0.20):
        self.facts = facts
        self.min_score = min_score
        self.matrix = embed_many([self._searchable_text(f) for f in facts]) if facts else np.zeros((0, 512), dtype=np.float32)
        self.token_sets = [set(t for t, _ in tokenize(self._searchable_text(f))) for f in facts]

    @staticmethod
    def _searchable_text(fact: dict) -> str:
        return f"{fact.get('subject', '')} {fact.get('relation', '')} {fact.get('obj', '')} {fact.get('text', '')}"

    def search(self, query: str, top_k: int = 4) -> list[dict]:
        if not self.facts:
            return []
        qv = embed(query)
        q_tokens = set(t for t, _ in tokenize(query))
        results: list[dict] = []
        for idx, fact in enumerate(self.facts):
            cos = float(self.matrix[idx] @ qv)
            f_tokens = self.token_sets[idx]
            overlap = len(q_tokens & f_tokens)
            coverage = overlap / max(1, len(q_tokens))
            score = 0.55 * cos + 0.45 * coverage
            if score < self.min_score:
                continue
            results.append({
                "id": fact["id"],
                "kind": "graph",
                "title": f"{fact['subject']} · {fact['relation']}",
                "text": fact["text"],
                "raw_score": round(score, 4),
                "product_id": fact.get("product_id", ""),
            })
        results.sort(key=lambda x: -x["raw_score"])
        return results[:top_k]


class HybridRetriever:
    """向量 + 图谱并行召回，RRF 融合。"""

    RRF_K = 60

    def __init__(self, docs: list[dict], facts: list[dict], vector_min_score: float = 0.13, graph_min_score: float = 0.20):
        self.vector_index = VectorIndex(docs, min_score=vector_min_score)
        self.graph_index = GraphIndex(facts, min_score=graph_min_score)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hybrid-recall")

    def close(self) -> None:
        self._pool.shutdown(wait=False)

    def search(self, query: str, top_k: int = 4) -> dict[str, Any]:
        # 两路并行召回
        vector_future = self._pool.submit(self.vector_index.search, query, top_k * 2)
        graph_future = self._pool.submit(self.graph_index.search, query, top_k * 2)
        vector_hits = vector_future.result()
        graph_hits = graph_future.result()

        fused: dict[str, dict] = {}
        for hit_list in (vector_hits, graph_hits):
            for rank, item in enumerate(hit_list, start=1):
                key = item["id"]
                rrf = 1.0 / (self.RRF_K + rank)
                if key in fused:
                    fused[key]["rrf"] += rrf
                    fused[key]["recalled_by"].append(item["kind"])
                else:
                    fused[key] = {**item, "rrf": rrf, "recalled_by": [item["kind"]]}

        evidence = []
        for item in fused.values():
            item["score"] = round(item.pop("rrf") * self.RRF_K, 4)
            evidence.append(item)
        evidence.sort(key=lambda x: -x["score"])

        return {
            "evidence": evidence[:top_k],
            "vector_hits": len(vector_hits),
            "graph_hits": len(graph_hits),
            "fused_hits": len(evidence),
            "vector_ids": [h["id"] for h in vector_hits],
            "graph_ids": [h["id"] for h in graph_hits],
        }
