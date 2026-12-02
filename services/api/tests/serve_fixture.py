"""Run the real player API with a deterministic, in-memory song index.

`services/web/tests/browser_search.py` starts this fixture and drives the built
Astro app against it. Ranking is a local lexical stand-in for the Qwen3/Qdrant
path so the test is offline: same response shapes, no Atlas, no network.
"""

import os
import re
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

import indexer_client
import main
from store import MemoryStore
import player_api


def song(number, lyrics, language="es", title=None):
    return {
        "video_id": f"video{number:06d}",
        "track": title or f"Canción {number}",
        "title": title or f"Canción {number}",
        "artist": "Artista de prueba",
        "lyrics": lyrics,
        "language": language,
        "backend": "fixture",
        "duration": 180,
    }


SONGS = [
    *(song(i, f"[00:02.50]Mi amor es eterno, luces {i}.") for i in range(10)),
    *(song(i, f"La noche tiene un eco eterno {i}.") for i in range(10, 14)),
]
STATE = {
    "songs": SONGS,
    "ids": [item["video_id"] for item in SONGS],
    "by_id": {item["video_id"]: item for item in SONGS},
    "stats": {},
    "matrices": {},
    "build": {},
}


def _words(value):
    return set(re.findall(r"[^\W\d_]+", (value or "").lower()))


def _jaccard(left, right):
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


WEIGHTS = {"name": 0.10, "artist": 0.05, "lyrics": 0.85}


def search(query, limit=20, *, mode="auto"):
    words = [word for word in _words(query) if len(word) > 2]
    if not words:
        return {"query": query, "results": []}
    results = []
    for item in SONGS:
        haystack = _words(f"{item['lyrics']} {item['track']}")
        hits = sum(1 for word in words if word in haystack)
        if not hits:
            continue
        # Mimic the production weighted comparison: the fixture has no vectors,
        # so the lyrics term is a fixed pseudo-cosine that grows with the hits.
        lyrics = min(0.95, 0.55 + 0.05 * hits)
        name_jaccard = _jaccard(set(words), _words(item["track"]))
        artist_jaccard = _jaccard(set(words), _words(item["artist"]))
        results.append({
            "video_id": item["video_id"],
            "title": item["track"],
            "artist": item["artist"],
            "language": item["language"],
            "score": round(
                WEIGHTS["lyrics"] * lyrics
                + WEIGHTS["name"] * name_jaccard
                + WEIGHTS["artist"] * artist_jaccard,
                6,
            ),
            "lyrics_similarity": round(lyrics, 6),
            "name_similarity": round(name_jaccard, 6),
            "artist_similarity": round(artist_jaccard, 6),
            "weights": WEIGHTS,
        })
    results.sort(key=lambda row: -row["score"])
    return {"query": query, "results": results[:limit]}


def recommend(video_id, limit=10, seeds="", *, mode="auto"):
    seed = STATE["by_id"].get(video_id)
    if seed is None:
        return {"video_id": video_id, "recommendations": [], "engine": "fixture"}
    reference = _words(seed["lyrics"])
    candidates = []
    for item in SONGS:
        if item["video_id"] == video_id:
            continue
        overlap = len(reference & _words(item["lyrics"]))
        candidates.append((overlap, item))
    candidates.sort(key=lambda pair: -pair[0])
    recommendations = []
    for overlap, item in candidates[:limit]:
        lyrics = overlap / max(1, len(reference))
        name_jaccard = _jaccard(_words(seed["track"]), _words(item["track"]))
        artist_jaccard = _jaccard(_words(seed["artist"]), _words(item["artist"]))
        recommendations.append({
            "video_id": item["video_id"],
            "title": item["track"],
            "artist": item["artist"],
            "language": item["language"],
            "score": round(
                WEIGHTS["lyrics"] * lyrics
                + WEIGHTS["name"] * name_jaccard
                + WEIGHTS["artist"] * artist_jaccard,
                6,
            ),
            "lyrics_similarity": round(lyrics, 6),
            "name_similarity": round(name_jaccard, 6),
            "artist_similarity": round(artist_jaccard, 6),
            "weights": WEIGHTS,
        })
    return {"video_id": video_id, "recommendations": recommendations, "engine": "fixture"}


# The import form must not need a laptop indexer in CI.
_JOBS = {}


def queue_playlist(url, limit=None, source="astro-webui"):
    job_id = f"job-fixture-{len(_JOBS) + 1}"
    _JOBS[job_id] = {"status": "queued", "stage": "queue", "added": None, "error": None}
    return {"job_id": job_id, "status": "queued"}


def job_status(job_id):
    return {"job_id": job_id, **_JOBS[job_id]}


class FixtureStore(MemoryStore):
    def load_songs(self, limit=None):
        return SONGS[-limit:] if limit else SONGS


@asynccontextmanager
async def lifespan(_app):
    main.STORE = FixtureStore()
    await main._startup()
    try:
        yield
    finally:
        await main._shutdown()


app = FastAPI(title="UPSpotify fixture", lifespan=lifespan)
app.add_api_route("/readyz", main.readyz)
app.include_router(player_api.build_router(lambda: STATE, search, recommend))


@app.get("/health")
def health():
    return {"status": "ok", "mode": "fixture", "indexed_songs": len(SONGS)}


indexer_client.queue_playlist = queue_playlist
indexer_client.job_status = job_status


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["FIXTURE_HTTP_PORT"]))
