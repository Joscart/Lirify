"""Cosine similarity and course-search assembly for UPSpotify.

The serving replica maintains an in-memory sparse TF-IDF inverted index via
``tfidf_engine.py`` alongside optional Qwen3 dense embeddings. When a backend
caller omits pre-computed similarity scores, :func:`lyrics_similarity` provides
a bounded ``[0, 1]`` log-TF cosine fallback over candidate lyrics.

* results are ranked by weighted cosine similarity, at most :data:`RESULT_LIMIT`;
* each result carries a lyric snippet and up to :data:`RECOMMENDATION_LIMIT`
  disjoint similar songs, never repeating a result in the top 10.
"""

import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, List, Optional

RESULT_LIMIT = 10
RECOMMENDATION_LIMIT = 3
# How many candidates the backend search should return before re-ranking.
CANDIDATE_LIMIT = 60

_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)

Track = Dict[str, Any]
Lookup = Callable[[str], Optional[Track]]
Similar = Callable[[str, int], List[Track]]
Snippet = Callable[[Track, str], str]


def terms(text: str) -> List[str]:
    return _TOKEN.findall((text or "").casefold())


def vector(text: str) -> Dict[str, float]:
    """Log-term-frequency vector; repeated words count, but with diminishing weight."""
    counts = Counter(terms(text))
    return {term: 1.0 + math.log(count) for term, count in counts.items()}


def _norm(vec: Dict[str, float]) -> float:
    return math.sqrt(sum(weight * weight for weight in vec.values()))


def lyrics_similarity(left: str, right: str) -> float:
    """Cosine between two texts, clamped to ``[0, 1]``."""
    a, b = vector(left), vector(right)
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(weight * b.get(term, 0.0) for term, weight in a.items())
    denominator = _norm(a) * _norm(b)
    if denominator <= 0:
        return 0.0
    return max(0.0, min(1.0, dot / denominator))


def _scored(result: Track, score: float) -> Track:
    bounded = max(0.0, min(1.0, float(score or 0.0)))
    return {
        **result,
        "score": round(bounded, 6),
        "match": int(round(bounded * 100)),
    }


def rank_recommendations(song: Track, candidates: Iterable[Track], excluded: Iterable[str], lookup: Lookup) -> List[Track]:
    recommendations = []
    seen = set(excluded) | {song.get("video_id")}
    for candidate in candidates:
        video_id = candidate.get("video_id") or ""
        if not video_id or video_id in seen:
            continue
        other = lookup(video_id)
        if other is None:
            continue
        seen.add(video_id)
        # The backend recommendation score is a bounded semantic similarity
        # to this song; fall back to lyrics cosine when it has no score.
        raw = float(candidate.get("score") or 0.0)
        rec_score = (
            max(0.0, min(1.0, raw))
            if raw > 0
            else lyrics_similarity(song.get("lyrics") or "", other.get("lyrics") or "")
        )
        recommendations.append(_scored(candidate, rec_score))
    recommendations.sort(key=lambda item: -item["score"])
    return recommendations[:RECOMMENDATION_LIMIT]


def build_payload(
    query: str,
    scanned: int,
    found: Dict[str, Any],
    lookup: Lookup,
    similar: Optional[Similar],
    snippet: Snippet,
) -> Dict[str, Any]:
    """Assemble ``{query, scanned, results}`` from enriched search results.

    When the backend ranked with embeddings it attaches the individual
    comparisons: ``lyrics_similarity`` (raw Qwen3 cosine), ``name_similarity``
    and ``artist_similarity`` (Jaccard over the Atlas title/artist tokens) plus
    the weighted ``score``. The course view displays that weighted score, which
    is exactly ``0.85 * lyrics + 0.10 * name + 0.05 * artist``. Without a query
    embedder the fields are absent and the lexical log-TF cosine is used.
    """
    candidates = []
    for result in (found.get("results") or [])[:CANDIDATE_LIMIT]:
        video_id = result.get("video_id") or ""
        song = lookup(video_id)
        if song is None:
            continue
        semantic = result.get("lyrics_similarity")
        if isinstance(semantic, (int, float)):
            score = max(0.0, min(1.0, float(result.get("score") or semantic)))
        else:
            score = lyrics_similarity(query, song.get("lyrics") or "")
        candidates.append((score, result, song))

    # A title-only match has no lyric overlap; keep the backend order so the
    # track is still reachable, but it honestly scores 0 %.
    positive = [item for item in candidates if item[0] > 0]
    if positive:
        positive.sort(key=lambda item: (-item[0], item[1].get("video_id") or ""))
    else:
        positive = candidates
    top = positive[:RESULT_LIMIT]
    top_ids = {result.get("video_id") for _, result, _ in top}

    if similar is None:
        all_similar = [[] for _ in top]
    elif len(top) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(top))) as pool:
            all_similar = list(pool.map(lambda item: similar(item[2]["video_id"], CANDIDATE_LIMIT), top))
    else:
        all_similar = [similar(item[2]["video_id"], CANDIDATE_LIMIT) for item in top]

    results = []
    for (score, result, song), candidates_sim in zip(top, all_similar):
        results.append(
            {
                **_scored(result, score),
                "snippet": snippet(song, query),
                "recommendations": rank_recommendations(song, candidates_sim, top_ids, lookup),
            }
        )
    return {"query": query, "scanned": int(scanned or 0), "results": results}
