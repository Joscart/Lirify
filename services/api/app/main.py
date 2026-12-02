"""Lirify cloud serving replica.

This process is deliberately small: it reads committed songs from MongoDB Atlas
and the pre-computed LLM embeddings from Qdrant Cloud, then answers the player
and dashboard over REST + gRPC. It never scrapes, embeds, builds matrices or
writes index state. Indexing lives in `services/local-indexer`.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import threading
import time
import unicodedata
import uuid
from collections import OrderedDict, defaultdict, deque
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError

import player_api
from store import get_store
from tfidf_engine import TfidfEngine
from vector import get_vector_store

WEIGHTS = {"name": 0.10, "artist": 0.05, "lyrics": 0.85}
JACCARD_SCOPE = "name+artist"
SERVE_ONLY = True
SERVING_MODE = "serve-only"
READ_ONLY_DETAIL = (
    "This instance serves committed state only (SERVE_ONLY=true). "
    "Indexing runs on the local-indexer stack."
)

STORE = get_store()
VECTORS = get_vector_store()
_QUERY_CACHE: OrderedDict[str, tuple[float, list[list[float]]]] = OrderedDict()
_QUERY_CACHE_MAX = 256
_QUERY_CACHE_TTL = float(os.environ.get("QUERY_EMBED_CACHE_TTL", "600"))

MAX_INDEXED_SONGS = int(os.environ.get("MAX_INDEXED_SONGS", "-1"))
REFRESH_SECONDS = float(os.environ.get("INDEX_REFRESH_SECONDS", "60"))
FRESHNESS_CHECK_SECONDS = float(os.environ.get("INDEX_CHECK_SECONDS", "10"))
PUBLIC_RATE_LIMIT = int(os.environ.get("PUBLIC_RATE_LIMIT_PER_MINUTE", "0"))
QUERY_EMBED_URL = (os.environ.get("QUERY_EMBED_URL") or "").strip().rstrip("/")
QUERY_EMBED_TIMEOUT = float(os.environ.get("QUERY_EMBED_TIMEOUT", "10"))
# Qwen3-Embedding is instruction-aware: the query side must carry the task
# instruction while documents (the indexed lyrics) stay plain. Two tasks are
# queried and fused (see _query_vectors): one targets exact lyric fragments,
# the other passage relevance. Ordering the results matters, so the second task
# says so. Override with a pipe-separated list, or empty to disable.
_DEFAULT_INSTRUCTS = (
    "Retrieve the song that contains this lyric fragment",
    "Given a web search query, retrieve relevant passages that answer the query; order the results by relevance",
)
_QUERY_INSTRUCT_RAW = os.environ.get("QUERY_EMBED_INSTRUCT")
QUERY_INSTRUCTS = tuple(
    part.strip()
    for part in (_DEFAULT_INSTRUCTS if _QUERY_INSTRUCT_RAW is None else _QUERY_INSTRUCT_RAW.split("|"))
    if part.strip()
)
CF_ACCOUNT_ID = (
    os.environ.get("CF_ACCOUNT_ID") or os.environ.get("CLOUDFLARE_ACCOUNT_ID") or ""
).strip()
CF_API_TOKEN = (
    os.environ.get("CF_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN") or ""
).strip()
CF_EMBED_MODEL = (
    os.environ.get("CF_EMBED_MODEL") or "@cf/qwen/qwen3-embedding-0.6b"
).strip()
CF_EMBED_TIMEOUT = float(os.environ.get("CF_EMBED_TIMEOUT", "20"))
QUERY_EMBEDDINGS = bool(QUERY_EMBED_URL or (CF_ACCOUNT_ID and CF_API_TOKEN))
QUERY_EMBEDDING_PROVIDER = (
    "local"
    if QUERY_EMBED_URL
    else ("cloudflare" if CF_ACCOUNT_ID and CF_API_TOKEN else "none")
)

@dataclass(frozen=True)
class Catalog:
    state: dict[str, Any]
    tfidf: TfidfEngine
    revision: int = 0
    loaded: bool = False
    loaded_at: float = 0.0
    extra_songs: dict[str, dict[str, Any] | None] = field(default_factory=dict)


DURATIONS = player_api.DURATIONS
CATALOG = Catalog(
    {"songs": [], "ids": [], "by_id": {}, "stats": {}, "matrices": {}, "build": {}},
    TfidfEngine(),
)
_CHECKED_AT = 0.0
_LOCK = threading.Lock()
_CATALOG_LOCK = threading.RLock()


_CORS_RAW = os.environ.get(
    "CORS_ORIGINS",
    "https://upspotify-grupo935.joscart.win,http://localhost:4321,http://127.0.0.1:4321",
)
CORS_ORIGINS = [origin.strip() for origin in _CORS_RAW.split(",") if origin.strip()]
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_RATE_LOCK = threading.Lock()

app = FastAPI(title="Lirify API", version="2.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or ["http://localhost:4321"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _observability_and_rate_limit(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    started = time.perf_counter()
    path = request.url.path

    course_read = path == "/api/player/course-search" or path.startswith("/api/player/course-recommendations/")
    if PUBLIC_RATE_LIMIT > 0 and course_read:
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with _RATE_LOCK:
            bucket = _RATE_BUCKETS[client_ip]
            while bucket and now - bucket[0] > 60.0:
                bucket.popleft()
            if len(bucket) >= PUBLIC_RATE_LIMIT:
                return JSONResponse(
                    {"detail": "Rate limit exceeded; slow down and retry shortly."},
                    status_code=429,
                    headers={"X-Request-ID": request_id},
                )
            bucket.append(now)

    response = await call_next(request)
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    response.headers["X-Request-ID"] = request_id
    if path not in ("/health", "/readyz"):
        print(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": path,
                    "status": response.status_code,
                    "latency_ms": latency_ms,
                }
            ),
            flush=True,
        )
    return response


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
def _stats_counts(songs: list[dict[str, Any]]) -> dict[str, int]:
    languages: dict[str, int] = {}
    backends: dict[str, int] = {}
    for song in songs:
        language = song.get("language") or "unknown"
        backend = song.get("backend") or "none"
        languages[language] = languages.get(language, 0) + 1
        backends[backend] = backends.get(backend, 0) + 1
    return {"languages": languages, "backends": backends}


_EXTRA_SONG_CACHE = 512


def _song_like(row: dict[str, Any]) -> dict[str, Any] | None:
    backend = (row.get("backend") or "").strip().lower()
    if backend == "instrumental":
        return None
    letra = (row.get("lyrics") or "").strip()
    if not letra and backend != "metadata_only":
        return None
    return {
        "video_id": row.get("video_id", ""),
        "track": row.get("track") or row.get("title", ""),
        "title": row.get("title", "") or row.get("track", ""),
        "artist": row.get("artist", ""),
        "language": row.get("language", ""),
        "lyrics": row.get("lyrics", ""),
        "backend": row.get("backend", ""),
        "duration": row.get("duration"),
    }


class SongLookupUnavailable(RuntimeError):
    pass


@app.exception_handler(SongLookupUnavailable)
async def song_lookup_unavailable(_request: Request, _error: SongLookupUnavailable):
    return JSONResponse({"detail": "Catalogue storage is unavailable"}, status_code=503)


def _remember_songs(catalog: Catalog, songs: dict[str, dict[str, Any] | None]) -> None:
    with _LOCK:
        catalog.extra_songs.update(songs)
        while len(catalog.extra_songs) > _EXTRA_SONG_CACHE:
            catalog.extra_songs.pop(next(iter(catalog.extra_songs)))


def hydrate_songs(video_ids: Iterable[str], catalog: Catalog | None = None) -> None:
    """Bulk-load rows outside the capped catalogue in one Mongo query."""
    catalog = catalog or CATALOG
    missing = [
        video_id
        for video_id in dict.fromkeys(video_ids)
        if video_id and video_id not in catalog.state["by_id"] and video_id not in catalog.extra_songs
    ]
    if not missing:
        return
    try:
        rows = STORE.songs_get(missing)
    except (PyMongoError, OSError) as exc:
        raise SongLookupUnavailable from exc
    _remember_songs(catalog, {video_id: _song_like(rows[video_id]) if video_id in rows else None for video_id in missing})


def song_meta(video_id: str, catalog: Catalog | None = None) -> dict[str, Any] | None:
    """Resolve a song in the snapshot or load it from MongoDB if the snapshot was capped."""
    catalog = catalog or CATALOG
    if video_id in catalog.state["by_id"]:
        return catalog.state["by_id"][video_id]
    with _LOCK:
        if video_id in catalog.extra_songs:
            return catalog.extra_songs[video_id]
    if not video_id:
        return None
    try:
        row = STORE.song_get(video_id)
    except (PyMongoError, OSError) as exc:
        raise SongLookupUnavailable from exc
    song = _song_like(row) if row else None
    _remember_songs(catalog, {video_id: song})
    return song


def load_state() -> bool:
    """Build off-thread and publish catalog, TF-IDF and revision together."""
    global CATALOG
    if getattr(STORE, "init_error", ""):
        return False
    with _CATALOG_LOCK:
        limit = MAX_INDEXED_SONGS if MAX_INDEXED_SONGS >= 0 else None
        try:
            revision = STORE.stats_revision()
            stored = STORE.load_songs(limit=limit)
            stats = STORE.stats_get() or {}
            songs = [song for row in stored if (song := _song_like(row)) is not None]
            index = TfidfEngine(songs)
            if STORE.stats_revision() != revision:
                return False
        except (PyMongoError, OSError) as exc:
            print(f"[lirify] catalogue load failed ({type(exc).__name__})", flush=True)
            return False

        try:
            DURATIONS.update({key: float(value) for key, value in STORE.durations_all().items()})
        except (PyMongoError, OSError, ValueError, TypeError) as exc:
            print(f"[lirify] duration cache unavailable ({type(exc).__name__})", flush=True)
        state = {
            "songs": songs,
            "ids": [song["video_id"] for song in songs],
            "by_id": {song["video_id"]: song for song in songs},
            "stats": stats,
            "build": {},
            "matrices": {},
            "revision": revision,
        }
        CATALOG = Catalog(state, index, revision, loaded=True, loaded_at=time.monotonic())
        print(f"[lirify] serving {len(songs)} committed songs (rev {revision}, vectors={VECTORS.backend})", flush=True)
        return True


def ensure_fresh_index() -> None:
    global _CHECKED_AT
    if time.monotonic() - _CHECKED_AT < FRESHNESS_CHECK_SECONDS:
        return
    if not _CATALOG_LOCK.acquire(blocking=False):
        return
    try:
        if time.monotonic() - _CHECKED_AT < FRESHNESS_CHECK_SECONDS:
            return
        _CHECKED_AT = time.monotonic()
        revision_changed = STORE.stats_revision() != CATALOG.revision
        refresh_due = time.monotonic() - CATALOG.loaded_at >= REFRESH_SECONDS
        if revision_changed or refresh_due:
            load_state()
    except (PyMongoError, OSError) as exc:
        print(f"[lirify] catalogue revision unavailable ({type(exc).__name__})", flush=True)
    finally:
        _CATALOG_LOCK.release()


def catalog_state() -> dict[str, Any]:
    ensure_fresh_index()
    return CATALOG.state


# ---------------------------------------------------------------------------
# Ranking over pre-computed LLM embeddings
# ---------------------------------------------------------------------------
def _tokens(texto: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+", (texto or "").lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def query_text(texto: str, instruct: str | None = None) -> str:
    """Prefix a search query the way Qwen3-Embedding expects (documents stay plain)."""
    if instruct is None:
        instruct = QUERY_INSTRUCTS[0] if QUERY_INSTRUCTS else ""
    if not instruct:
        return texto
    return f"Instruct: {instruct}\nQuery: {texto}"


def _embed_query_local(prefixed: str) -> list[float] | None:
    if not QUERY_EMBED_URL:
        return None
    respuesta = requests.post(
        f"{QUERY_EMBED_URL}/db/embed",
        json={"texts": [prefixed]},
        timeout=QUERY_EMBED_TIMEOUT,
    )
    respuesta.raise_for_status()
    vectores = (respuesta.json() or {}).get("vectors") or []
    return vectores[0] if vectores else None


def _embed_query_cloudflare(prefixed: str) -> list[float] | None:
    """Qwen3-Embedding-0.6B through Cloudflare Workers AI.

    Same model family as the local indexer, so query vectors live in the same
    space as the published lyrics embeddings.
    """
    if not (CF_ACCOUNT_ID and CF_API_TOKEN):
        return None
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}"
        f"/ai/run/{CF_EMBED_MODEL}"
    )
    respuesta = requests.post(
        url,
        headers={"Authorization": f"Bearer {CF_API_TOKEN}"},
        json={"text": [prefixed]},
        timeout=CF_EMBED_TIMEOUT,
    )
    respuesta.raise_for_status()
    payload = respuesta.json() or {}
    if payload.get("success") is False:
        raise RuntimeError(str(payload.get("errors") or "cloudflare embedding failed"))
    result = payload.get("result")
    if isinstance(result, list):
        data = result
    else:
        result = result or {}
        data = (
            result.get("data")
            or result.get("embeddings")
            or result.get("response")
            or payload.get("data")
            or payload.get("embeddings")
        )
    if isinstance(data, dict):
        data = data.get("data") or data.get("embeddings")
    if not data:
        raise RuntimeError("cloudflare embedding response has no vectors")
    if isinstance(data[0], (int, float)):
        data = [data]
    return [float(value) for value in data[0]]


def _embed_single_task(texto: str, instruct: str) -> list[float] | None:
    prefixed = query_text(texto, instruct)
    vector: list[float] | None = None
    if QUERY_EMBED_URL:
        try:
            vector = _embed_query_local(prefixed)
        except requests.RequestException as exc:
            print(f"[lirify] local query embedding failed: {exc}", flush=True)
    if not vector and CF_ACCOUNT_ID and CF_API_TOKEN:
        try:
            vector = _embed_query_cloudflare(prefixed)
        except (requests.RequestException, RuntimeError, ValueError, KeyError) as exc:
            print(f"[lirify] Cloudflare query embedding failed: {exc}", flush=True)
    return vector


def _query_vectors(texto: str) -> list[list[float]]:
    """Embed the query once per instruction task (in parallel when multiple)."""
    if not QUERY_INSTRUCTS:
        return []
    if len(QUERY_INSTRUCTS) == 1:
        vec = _embed_single_task(texto, QUERY_INSTRUCTS[0])
        return [vec] if vec else []
    with ThreadPoolExecutor(max_workers=len(QUERY_INSTRUCTS)) as pool:
        results = list(pool.map(lambda inst: _embed_single_task(texto, inst), QUERY_INSTRUCTS))
    return [vec for vec in results if vec]


def _cached_query_vectors(texto: str) -> list[list[float]]:
    if _QUERY_CACHE_TTL <= 0:
        return _query_vectors(texto)
    key = f"{QUERY_EMBED_URL}|{CF_ACCOUNT_ID}|{QUERY_INSTRUCTS}|{texto}"
    now = time.monotonic()
    with _LOCK:
        cached = _QUERY_CACHE.get(key)
        if cached and now - cached[0] < _QUERY_CACHE_TTL:
            _QUERY_CACHE.move_to_end(key)
            return cached[1]
    vectors = _query_vectors(texto)
    if vectors and len(vectors) == len(QUERY_INSTRUCTS):
        with _LOCK:
            _QUERY_CACHE[key] = (now, vectors)
            _QUERY_CACHE.move_to_end(key)
            while len(_QUERY_CACHE) > _QUERY_CACHE_MAX:
                _QUERY_CACHE.popitem(last=False)
    return vectors


def _norm_phrase(value: str) -> str:
    """Case/accent-insensitive words, for exact title matching."""
    folded = unicodedata.normalize("NFKD", (value or "").casefold())
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W\d_]+", folded))


def _summary(song: dict[str, Any], score: float) -> dict[str, Any]:
    return {
        "video_id": song["video_id"],
        "title": song["track"],
        "artist": song["artist"],
        "language": song["language"],
        "score": round(float(score), 6),
    }


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = math.sqrt(sum(value * value for value in left))
    norm_right = math.sqrt(sum(value * value for value in right))
    if not norm_left or not norm_right:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_left * norm_right)))


def search(q: str, limit: int = 20, mode: str = "auto") -> dict[str, Any]:
    """Hybrid search: Qwen3 embeddings or classical sparse TF-IDF cosine."""
    ensure_fresh_index()
    catalog = CATALOG
    query = (q or "").strip()
    limite = max(1, min(int(limit or 20), 100))
    if not query:
        return {"query": q, "results": []}

    if mode == "tfidf":
        return catalog.tfidf.search(query, limite)

    clave = _norm_phrase(query)
    exactas = [
        song
        for song in catalog.state["songs"]
        if clave and _norm_phrase(song["track"]) == clave
    ]

    if QUERY_EMBEDDINGS and VECTORS.backend != "none":
        try:
            best: dict[str, dict[str, Any]] = {}
            consulta_tokens = _tokens(query)
            vectors = _cached_query_vectors(query)
            vector_hits = [
                VECTORS.search_vector(vector, limite * 4) for vector in vectors
            ]
            hydrate_songs(
                (meta.get("video_id", "") for hits in vector_hits for meta, _ in hits), catalog
            )
            for hits in vector_hits:
                for meta, similitud in hits:
                    song = song_meta(meta.get("video_id", ""), catalog)
                    if song is None:
                        continue
                    # Weighted comparison: lyrics from the Qwen3 vectors in
                    # Qdrant, names/artists from the Atlas rows hydrated into
                    # STATE (songs.track/title and songs.artist).
                    name_jaccard = _jaccard(consulta_tokens, _tokens(song["track"]))
                    artist_jaccard = _jaccard(consulta_tokens, _tokens(song["artist"]))
                    puntaje = (
                        WEIGHTS["lyrics"]
                        * float(similitud)
                        + WEIGHTS["name"] * name_jaccard
                        + WEIGHTS["artist"] * artist_jaccard
                    )
                    fila = _summary(song, puntaje)
                    fila["lyrics_similarity"] = round(float(similitud), 6)
                    fila["name_similarity"] = round(name_jaccard, 6)
                    fila["artist_similarity"] = round(artist_jaccard, 6)
                    fila["weights"] = WEIGHTS
                    # Marker only: the percentage stays the weighted formula.
                    if clave and _norm_phrase(song["track"]) == clave:
                        fila["exact"] = True
                    current = best.get(song["video_id"])
                    if current is None or fila["score"] > current["score"]:
                        best[song["video_id"]] = fila
            # Exact titles that did not surface in the vector top-K still get
            # scored: compare the stored embedding with the query vectors.
            missing = [song for song in exactas if song["video_id"] not in best]
            for song in missing:
                stored = VECTORS.vector(song["video_id"])
                if not stored or not vectors:
                    continue
                similitud = max(_cosine(stored, vector) for vector in vectors)
                name_jaccard = _jaccard(consulta_tokens, _tokens(song["track"]))
                artist_jaccard = _jaccard(consulta_tokens, _tokens(song["artist"]))
                puntaje = (
                    WEIGHTS["lyrics"] * similitud
                    + WEIGHTS["name"] * name_jaccard
                    + WEIGHTS["artist"] * artist_jaccard
                )
                fila = _summary(song, puntaje)
                fila["lyrics_similarity"] = round(similitud, 6)
                fila["name_similarity"] = round(name_jaccard, 6)
                fila["artist_similarity"] = round(artist_jaccard, 6)
                fila["weights"] = WEIGHTS
                fila["exact"] = True
                best[song["video_id"]] = fila
            semanticos = sorted(best.values(), key=lambda row: -row["score"])
            if semanticos:
                return {
                    "query": query,
                    "results": semanticos[:limite],
                    "engine": "embeddings",
                }
        except requests.RequestException as exc:
            print(f"[lirify] query embedding failed: {exc}", flush=True)

    if catalog.tfidf.songs:
        tfidf_out = catalog.tfidf.search(query, limite)
        if tfidf_out.get("results"):
            return tfidf_out

    consulta = _tokens(query)
    frase = query.lower()
    resultados: list[dict[str, Any]] = []
    for song in catalog.state["songs"]:
        titulo = _tokens(song["track"])
        artista = _tokens(song["artist"])
        letra = song["lyrics"].lower()
        puntaje = 0.0
        if consulta:
            puntaje += len(consulta & titulo) / len(consulta)
            puntaje += 0.6 * len(consulta & artista) / len(consulta)
            puntaje += 0.25 * min(letra.count(token) for token in consulta)
        if frase in song["track"].lower():
            puntaje += 1.0
        if frase in song["artist"].lower():
            puntaje += 0.5
        if puntaje <= 0:
            continue
        resultados.append(_summary(song, puntaje))

    resultados.sort(key=lambda row: -row["score"])
    return {"query": query, "results": resultados[:limite]}


def recommend_songs(seed_video_ids: list[str], limit: int = 10, mode: str = "auto") -> dict[str, Any]:
    """Vector recommendation over Qdrant embeddings or sparse TF-IDF."""
    ensure_fresh_index()
    catalog = CATALOG
    limite = max(1, min(int(limit or 10), 50))
    hydrate_songs(seed_video_ids or [], catalog)
    seeds = [
        video_id
        for video_id in dict.fromkeys(seed_video_ids or [])
        if song_meta(video_id, catalog) is not None
    ]
    if not seeds:
        return {"seed_video_id": "", "recommendations": [], "engine": "none"}

    if mode == "tfidf" or VECTORS.backend == "none":
        if catalog.tfidf.songs:
            return catalog.tfidf.recommend(seeds[0], limite)
        if VECTORS.backend == "none":
            return {
                "seed_video_id": seeds[0],
                "seed_video_ids": seeds,
                "recommendations": [],
                "engine": "none",
                "weights": WEIGHTS,
            }

    semilla = song_meta(seeds[0], catalog)
    if semilla is None:
        return {"seed_video_id": "", "recommendations": [], "engine": "none"}

    seed_set = set(seeds)
    totales: dict[str, float] = {}
    peso_total = 0.0
    for posicion, seed in enumerate(seeds[:5]):
        peso = 1.0 / (1 + posicion)
        peso_total += peso
        for candidate_id, similitud in VECTORS.neighbours(seed, limite * 3):
            if candidate_id in seed_set:
                continue
            totales[candidate_id] = totales.get(candidate_id, 0.0) + peso * float(
                similitud
            )

    if peso_total > 0:
        for candidate_id in list(totales.keys()):
            totales[candidate_id] = max(0.0, min(1.0, totales[candidate_id] / peso_total))

    pool = sorted(totales.items(), key=lambda item: -item[1])[: limite * 2]
    hydrate_songs((candidate_id for candidate_id, _ in pool), catalog)
    recomendaciones = []
    for candidate_id, similitud in pool:
        candidato = song_meta(candidate_id, catalog)
        if candidato is None:
            continue
        name_jaccard = _jaccard(_tokens(semilla["track"]), _tokens(candidato["track"]))
        artist_jaccard = _jaccard(
            _tokens(semilla["artist"]), _tokens(candidato["artist"])
        )
        puntaje = (
            WEIGHTS["lyrics"] * similitud
            + WEIGHTS["name"] * name_jaccard
            + WEIGHTS["artist"] * artist_jaccard
        )
        fila = _summary(candidato, puntaje)
        fila["lyrics_similarity"] = round(float(similitud), 6)
        fila["name_similarity"] = round(name_jaccard, 6)
        fila["artist_similarity"] = round(artist_jaccard, 6)
        fila["weights"] = WEIGHTS
        recomendaciones.append(fila)
        if len(recomendaciones) >= limite:
            break
    recomendaciones.sort(key=lambda row: -row["score"])
    return {
        "seed_video_id": seeds[0],
        "seed_video_ids": seeds,
        "recommendations": recomendaciones,
        "engine": "qdrant",
        "weights": WEIGHTS,
    }


def recommend(video_id: str, limit: int = 10, seeds: str = "", mode: str = "auto") -> dict[str, Any]:
    seed_list = [video_id] + [seed.strip() for seed in seeds.split(",") if seed.strip()]
    payload = recommend_songs(seed_list, limit, mode=mode)
    if not payload["recommendations"] and song_meta(video_id) is None:
        raise HTTPException(404, "Unknown video id")
    return {"video_id": video_id, **payload}


# ---------------------------------------------------------------------------
# Stats and health
# ---------------------------------------------------------------------------
def stats_payload() -> dict[str, Any]:
    ensure_fresh_index()
    catalog = CATALOG
    songs = catalog.state["songs"]
    counts = _stats_counts(songs)
    build = catalog.state.get("stats") or {}
    return {
        "indexed_songs": len(songs),
        "video_ids": len(songs),
        "vocabulary_size": 0,
        "inverted_terms": 0,
        "lyrics_tokens": 0,
        "languages": counts["languages"],
        "backends": counts["backends"],
        "playlist_pending": 0,
        "matrix_pending": 0,
        "failed_songs": 0,
        "cached_lyrics": 0,
        "jobs": [],
        "matrices_available": [],
        "weights": WEIGHTS,
        "generated_at": int(time.time()),
        "lyrics_providers": [],
        "top_terms": [],
        "stateless": True,
        "tracks_store": STORE.backend,
        "vectors_store": VECTORS.backend,
        "max_indexed_songs": MAX_INDEXED_SONGS,
        "serve_only": True,
        "mode": SERVING_MODE,
        "embedding_provider": "precomputed",
        "tokenizer": "",
        "jaccard_scope": JACCARD_SCOPE,
        "local_vocabulary_terms": 0,
        "local_inverted_terms": 0,
        "local_index_dir": "",
        "revision": catalog.revision,
        "embedding_model": build.get("embedding_model", ""),
        "embedding_dim": build.get("embedding_dim", 0),
        "query_embeddings": QUERY_EMBEDDINGS,
        "query_embedding_provider": QUERY_EMBEDDING_PROVIDER,
    }


@app.get("/health")
def health():
    catalog = CATALOG
    return {
        "status": "ok",
        "mode": SERVING_MODE,
        "serve_only": True,
        "revision": catalog.revision,
        "indexed_songs": len(catalog.state["songs"]),
        "query_embeddings": QUERY_EMBEDDINGS,
        "query_embedding_provider": QUERY_EMBEDDING_PROVIDER,
    }


@app.get("/readyz")
def readyz():
    catalog = CATALOG
    grpc_required = os.environ.get("GRPC_INPROCESS", "1") != "0"
    grpc_ready = not grpc_required or getattr(app.state, "grpc_server", None) is not None
    checks = {
        "index_loaded": catalog.loaded,
        "store": STORE.backend,
        "grpc": grpc_ready,
        "vectors": VECTORS.backend,
        "revision": catalog.revision,
    }
    if not (catalog.loaded and grpc_ready):
        return JSONResponse({"status": "unavailable", **checks}, status_code=503)
    return {"status": "ready", **checks}


@app.get("/stats")
@app.get("/api/stats")
def stats():
    return stats_payload()


@app.get("/queue")
def queue_status():
    return {"pending": 0, "queue": [], "mode": SERVING_MODE}


@app.get("/cache")
def cache_status():
    return {"cached_lyrics": 0, "failed_songs": 0, "mode": SERVING_MODE}


@app.get("/providers")
def providers():
    return {"providers": [], "mode": SERVING_MODE}


@app.get("/matrices")
def matrices():
    return {"matrices": [], "mode": SERVING_MODE}


@app.get("/search")
def search_route(q: str, limit: int = 20, mode: str = "auto"):
    return search(q, limit, mode=mode)


@app.get("/recommend/{video_id}")
def recommend_route(video_id: str, limit: int = 10, seeds: str = "", mode: str = "auto"):
    return recommend(video_id, limit, seeds, mode=mode)


@app.get("/song/{video_id}")
def song(video_id: str):
    ensure_fresh_index()
    song = song_meta(video_id)
    if song is None:
        raise HTTPException(404, "Unknown video id")
    return song


@app.get("/songs")
@app.get("/tracks")
def songs(offset: int = 0, limit: int = 50, language: str = ""):
    ensure_fresh_index()
    rows = CATALOG.state["songs"]
    if language:
        rows = [row for row in rows if row["language"] == language]
    return {"total": len(rows), "songs": rows[offset : offset + limit]}


def _require_indexer(feature: str) -> None:
    raise HTTPException(403, f"{feature} is unavailable: {READ_ONLY_DETAIL}")


@app.post("/index")
async def index(_request: Request):
    _require_indexer("/index")


@app.post("/queue")
async def queue_playlists(_request: Request):
    _require_indexer("/queue")


@app.get("/extract")
def extract(_url: str = ""):
    _require_indexer("/extract")


@app.post("/retry")
def retry_failed():
    _require_indexer("/retry")


@app.api_route(
    "/api/v1/bot/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"]
)
async def bot_surface(path: str):
    if path == "health":
        return {"status": "ok", "mode": SERVING_MODE, "serve_only": True}
    _require_indexer(f"/api/v1/bot/{path}")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
async def load_initial_catalog() -> None:
    while not CATALOG.loaded:
        await asyncio.to_thread(load_state)
        if not CATALOG.loaded:
            await asyncio.sleep(REFRESH_SECONDS)


@app.on_event("startup")
async def _startup() -> None:
    if os.environ.get("GRPC_INPROCESS", "1") != "0":
        try:
            import grpc_server

            app.state.grpc_server = await grpc_server.start_server()
        except Exception as exc:  # noqa: BLE001 - gRPC is optional at boot
            app.state.grpc_server = None
            print(f"[lirify] gRPC server not started: {exc}", flush=True)
    app.state.initial_catalog_load = asyncio.create_task(load_initial_catalog())


@app.on_event("shutdown")
async def _shutdown() -> None:
    initial_load = app.state.initial_catalog_load
    initial_load.cancel()
    with suppress(asyncio.CancelledError):
        await initial_load
    server = getattr(app.state, "grpc_server", None)
    if server is not None:
        import grpc_server

        await grpc_server.stop_server(server)


app.include_router(player_api.build_router(catalog_state, search, recommend, song_meta))
