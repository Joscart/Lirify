"""Cosine similarity for the UPSpotify course search.

The read-only replica keeps no TF-IDF matrix, so the course view scores a small
candidate set on demand: every candidate's lyrics are turned into a log-term
vector and compared with the query (or with the parent song for recommendations).
That yields a real, bounded cosine in ``[0, 1]`` instead of the backend's
unbounded lexical relevance score, which is what the percentages display.

* results are ranked by query ↔ lyrics cosine, at most :data:`RESULT_LIMIT`;
* each result carries a lyric snippet and up to :data:`RECOMMENDATION_LIMIT`
  similar songs ranked by lyrics ↔ lyrics cosine, never repeating a result.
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


def build_payload(
    query: str,
    scanned: int,
    found: Dict[str, Any],
    lookup: Lookup,
    similar: Similar,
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

    def _fetch_similar(video_id: str) -> List[Track]:
        return similar(video_id, CANDIDATE_LIMIT) or []

    if len(top) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(top))) as pool:
            all_similar = list(pool.map(lambda item: _fetch_similar(item[2].get("video_id", "")), top))
    else:
        all_similar = [_fetch_similar(item[2].get("video_id", "")) for item in top]

    results = []
    for (score, result, song), candidates_sim in zip(top, all_similar):
        recommendations = []
        seen = set(top_ids)
        for candidate in candidates_sim:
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
        results.append(
            {
                **_scored(result, score),
                "snippet": snippet(song, query),
                "recommendations": recommendations[:RECOMMENDATION_LIMIT],
            }
        )
    return {"query": query, "scanned": int(scanned or 0), "results": results}
