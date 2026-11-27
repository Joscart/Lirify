"""Shape the UPSpotify course-search response.

The cloud replica does not build TF-IDF matrices: ranking is the same
``search``/``recommend`` pair used by the player (pre-computed Qwen3 embeddings
with a lexical fallback). This module only assembles the course view on top of
those callables, so it stays pure and easy to test:

* at most :data:`RESULT_LIMIT` results, ordered by the search score;
* a lyric snippet per result;
* up to :data:`RECOMMENDATION_LIMIT` similar songs per result, never another
  track from the result list.
"""

from typing import Any, Callable, Dict, List, Optional

RESULT_LIMIT = 10
RECOMMENDATION_LIMIT = 3

Track = Dict[str, Any]
Lookup = Callable[[str], Optional[Track]]
Similar = Callable[[str, int], List[Track]]
Snippet = Callable[[Track, str], str]


def build_payload(
    query: str,
    scanned: int,
    found: Dict[str, Any],
    lookup: Lookup,
    similar: Similar,
    snippet: Snippet,
) -> Dict[str, Any]:
    """Assemble ``{query, scanned, results}`` from enriched search results.

    ``found`` is the ``search()`` payload whose ``results`` already carry the
    player track shape. ``lookup`` resolves a full song for the snippet,
    ``similar`` returns enriched tracks and ``snippet`` picks a lyric line.
    """
    rows: List[Track] = [
        result
        for result in (found.get("results") or [])[:RESULT_LIMIT]
        if result.get("video_id")
    ]
    top_ids = {result.get("video_id") for result in rows}
    results: List[Track] = []
    for result in rows:
        video_id = result.get("video_id") or ""
        song = lookup(video_id)
        recommendations: List[Track] = []
        limit = RECOMMENDATION_LIMIT + len(top_ids)
        for candidate in similar(video_id, limit) or []:
            if (candidate.get("video_id") or "") in top_ids:
                continue
            recommendations.append(
                {**candidate, "score": round(float(candidate.get("score") or 0), 6)}
            )
            if len(recommendations) >= RECOMMENDATION_LIMIT:
                break
        results.append(
            {
                **result,
                "score": round(float(result.get("score") or 0), 6),
                "snippet": snippet(song, query) if song else "",
                "recommendations": recommendations,
            }
        )
    return {"query": query, "scanned": int(scanned or 0), "results": results}
