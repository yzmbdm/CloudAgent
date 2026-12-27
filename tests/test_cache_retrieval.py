# -*- coding: utf-8 -*-
from __future__ import annotations

from app.core.cache import SemanticCache
from app.core.embedding import cosine, embed


def test_embedding_deterministic_and_normalized():
    a = embed("ECS 通用型 g8i 4核16G 包月多少钱")
    b = embed("ECS 通用型 g8i 4核16G 包月多少钱")
    assert a.shape == (512,)
    assert cosine(a, b) > 0.999
    assert cosine(a, embed("RDS MySQL 高可用版")) < 0.5


def test_cache_l1_exact_hit():
    cache = SemanticCache(similarity_threshold=0.82)
    cache.put("ECS 通用型 g8i 4核16G 包月多少钱？", "answer", [{"id": "s1"}], ["product"])
    layer, entry, sim = cache.lookup("ECS 通用型 g8i 4核16G 包月多少钱？")
    assert layer == "L1"
    assert entry is not None and entry.answer == "answer"
    assert sim == 1.0
    # 仅语气词差异也应命中 L1（规范化后同 key）
    layer2, _, _ = cache.lookup("请问 ECS 通用型 g8i 4核16G 包月价格是多少？")
    assert layer2 == "L1"


def test_cache_l2_paraphrase_hit_and_unrelated_miss():
    cache = SemanticCache(similarity_threshold=0.82)
    cache.put("ECS 通用型 g8i 4核16G 包月多少钱？", "answer", [{"id": "s1"}], ["product"])
    layer, entry, sim = cache.lookup("g8i 通用型 4核16G 一个月多少钱")
    assert layer == "L2"
    assert entry is not None and entry.answer == "answer"
    assert sim >= 0.82
    miss_layer, miss_entry, _ = cache.lookup("RDS MySQL 高可用版支持哪些特性？")
    assert miss_layer is None and miss_entry is None
    stats = cache.stats()
    assert stats["entries"] == 1  # L2 命中提升为 L1 后仍按唯一缓存条目计数
    assert stats["l1_hits"] == 0 and stats["l2_hits"] == 1 and stats["misses"] == 1


def test_hybrid_retrieval_parallel_fusion(svc):
    res = svc.retriever.search("ECS 通用型 g8i 4核16G 包月价格", top_k=4)
    kinds = {e["kind"] for e in res["evidence"]}
    assert "vector" in kinds and "graph" in kinds
    assert res["vector_hits"] > 0 and res["graph_hits"] > 0
    ids = [e["id"] for e in res["evidence"]]
    assert len(ids) == len(set(ids))
    assert any(e["id"] == "f_price_g8i" for e in res["evidence"])
    price_ev = next(e for e in res["evidence"] if e["id"] == "f_price_g8i")
    assert "¥612" in price_ev["text"]
    # 融合结果按 RRF 分数降序
    scores = [e["score"] for e in res["evidence"]]
    assert scores == sorted(scores, reverse=True)


def test_graph_only_fact_recall_for_spec(svc):
    res = svc.retriever.graph_index.search("RDS MySQL 高可用版月付价格", top_k=4)
    assert any(f["id"] == "f_price_rds" for f in res)
    res2 = svc.retriever.vector_index.search("网站上线前需要备案吗", top_k=3)
    assert any(d["id"] == "doc_icp" for d in res2)
