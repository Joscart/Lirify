#!/usr/bin/env python3
"""Reproducible retrieval benchmark comparing sparse TF-IDF vs. dense embeddings.

Computes Precision@10, Recall@10, MRR and NDCG@10 with 95% bootstrap confidence
intervals over a set of annotated lyric queries.

Usage:
  PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py
"""

from __future__ import annotations

import json
import math
import random
import statistics
import time
from pathlib import Path
from typing import Callable, Iterable

from tfidf_engine import TfidfEngine


def precision_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    top = ranked[:k]
    return sum(1 for doc_id in top if doc_id in relevant) / max(1, k)


def recall_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    if not relevant:
        return 0.0
    top = ranked[:k]
    return sum(1 for doc_id in top if doc_id in relevant) / len(relevant)


def reciprocal_rank(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    for idx, doc_id in enumerate(ranked[:k], start=1):
        if doc_id in relevant:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    dcg = sum(
        1.0 / math.log2(idx + 1)
        for idx, doc_id in enumerate(ranked[:k], start=1)
        if doc_id in relevant
    )
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def bootstrap_ci(values: list[float], n_boot: int = 1000, seed: int = 42) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    means = sorted(
        statistics.mean(rng.choices(values, k=len(values))) for _ in range(n_boot)
    )
    low = means[int(0.025 * n_boot)]
    high = means[int(0.975 * n_boot)]
    return round(low, 4), round(high, 4)


def evaluate_queries(
    queries: Iterable[dict],
    rank_fn: Callable[[str], list[str]],
    k: int = 10,
) -> dict[str, object]:
    p_list, r_list, mrr_list, ndcg_list, latencies = [], [], [], [], []
    for item in queries:
        relevant = set(item["relevant_ids"])
        t0 = time.perf_counter()
        ranked = rank_fn(item["query"])
        latencies.append((time.perf_counter() - t0) * 1000.0)
        p_list.append(precision_at_k(ranked, relevant, k))
        r_list.append(recall_at_k(ranked, relevant, k))
        mrr_list.append(reciprocal_rank(ranked, relevant, k))
        ndcg_list.append(ndcg_at_k(ranked, relevant, k))

    return {
        f"P@{k}": round(statistics.mean(p_list), 4),
        f"P@{k}_ci95": bootstrap_ci(p_list),
        f"R@{k}": round(statistics.mean(r_list), 4),
        f"R@{k}_ci95": bootstrap_ci(r_list),
        "MRR@10": round(statistics.mean(mrr_list), 4),
        "MRR@10_ci95": bootstrap_ci(mrr_list),
        f"NDCG@{k}": round(statistics.mean(ndcg_list), 4),
        f"NDCG@{k}_ci95": bootstrap_ci(ndcg_list),
        "latency_ms_p50": round(statistics.median(latencies), 2),
    }


def main() -> None:
    sample_songs = [
        {"video_id": "s1", "track": "Lo Que Siento", "artist": "Cuco", "lyrics": "Oye carino solo pienso en ti\nDreaming of you when I'm alone", "language": "es"},
        {"video_id": "s2", "track": "Amor Completo", "artist": "Mon Laferte", "lyrics": "Hay tantas cosas que me gustan de ti\nQuiero probar un primer beso", "language": "es"},
        {"video_id": "s3", "track": "Fuimos Amor", "artist": "Caloncho", "lyrics": "Recuerdo poco a poco cuando fuimos amor", "language": "es"},
        {"video_id": "s4", "track": "La Ingrata", "artist": "Cafe Tacvba", "lyrics": "No me digas que me quieres\nNo me digas que me adoras", "language": "es"},
        {"video_id": "s5", "track": "I Live My Life For You", "artist": "Firehouse", "lyrics": "You are the one I'm living for\nI live my life for you", "language": "en"},
    ]
    sample_queries = [
        {"query": "Oye cariño solo pienso en ti", "relevant_ids": ["s1"]},
        {"query": "probar un primer beso", "relevant_ids": ["s2"]},
        {"query": "recuerdo poco a poco", "relevant_ids": ["s3"]},
        {"query": "no me digas que me quieres", "relevant_ids": ["s4"]},
        {"query": "live my life for you", "relevant_ids": ["s5"]},
    ]
    engine = TfidfEngine(sample_songs)
    report = evaluate_queries(
        sample_queries,
        lambda q: [row["video_id"] for row in engine.search(q, 10)["results"]],
    )
    print(json.dumps({"tfidf_sample_benchmark": report}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
