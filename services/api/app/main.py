"""Lirify cloud serving replica.

This process is deliberately small: it reads committed songs from MongoDB Atlas
and the pre-computed LLM embeddings from Qdrant Cloud, then answers the player
and dashboard over REST + gRPC. It never scrapes, embeds, builds matrices or
writes index state. Indexing lives in `services/local-indexer`.
"""

from __future__ import annotations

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
from typing import Any

import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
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
TFIDF = TfidfEngine()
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

DURATIONS: dict[str, float] = {}
STATE: dict[str, Any] = {
    "songs": [],
    "ids": [],
    "by_id": {},
    "stats": {},
    "matrices": {},
    "build": {},
}
INDEX_LOADED = False
MONGO_ERROR = ""
STATE_REV = 0
_ERROR = ""
_LOADED_AT = 0.0
_CHECKED_AT = 0.0
_LOCK = threading.RLock()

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

    if PUBLIC_RATE_LIMIT > 0 and path in ("/api/player/course-search", "/api/player/import"):
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with _RATE_LOCK:
            bucket = _RATE_BUCKETS[f"{client_ip}:{path}"]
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


_EXTRA_SONGS: dict[str, dict[str, Any] | None] = {}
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


def hydrate_songs(video_ids: Iterable[str]) -> None:
    """Bulk-load rows outside the capped STATE window in one Mongo query."""
    missing = [
        video_id
        for video_id in dict.fromkeys(video_ids or [])
        if video_id and video_id not in STATE["by_id"] and video_id not in _EXTRA_SONGS
    ]
    if not missing:
        return
    rows: dict[str, dict[str, Any]] = {}
    try:
        rows = STORE.songs_get(missing)
    except Exception as exc:  # noqa: BLE001 - Atlas boundary
        print(f"[lirify] bulk hydration failed: {exc}", flush=True)
    for video_id in missing:
        row = rows.get(video_id)
        song = _song_like(row) if row else None
        if len(_EXTRA_SONGS) >= _EXTRA_SONG_CACHE:
            _EXTRA_SONGS.clear()
        _EXTRA_SONGS[video_id] = song


def song_meta(video_id: str) -> dict[str, Any] | None:
    """Return the song, hydrating from Atlas when a capped load skipped it.

    Cloud Run keeps at most ``MAX_INDEXED_SONGS`` rows in STATE, while Qdrant
    holds every vector. Without this fallback a legitimate result outside the
    window would be silently dropped from search and recommendations.
    """
    song = STATE["by_id"].get(video_id)
    if song is not None:
        return song
    if video_id in _EXTRA_SONGS:
        return _EXTRA_SONGS[video_id]
    row = None
    try:
        row = STORE.song_get(video_id)
    except Exception as exc:  # noqa: BLE001 - Atlas boundary
        print(f"[lirify] could not hydrate {video_id}: {exc}", flush=True)
    song = _song_like(row) if row else None
    if len(_EXTRA_SONGS) >= _EXTRA_SONG_CACHE:
        _EXTRA_SONGS.clear()
    _EXTRA_SONGS[video_id] = song
    return song


def load_state() -> None:
    """Hydrate metadata from Atlas. No matrices, no embeddings, no writes."""
    global INDEX_LOADED, MONGO_ERROR, STATE_REV, _LOADED_AT
    limite = MAX_INDEXED_SONGS if MAX_INDEXED_SONGS >= 0 else None
    try:
        stored = STORE.load_songs(limit=limite)
    except Exception as exc:  # noqa: BLE001 - Atlas boundary
        MONGO_ERROR = f"{type(exc).__name__}: {exc}"
        print(f"[lirify] could not load songs: {exc}", flush=True)
        return

    songs = []
    for row in stored:
        song = _song_like(row)
        if song is not None:
            songs.append(song)

    try:
        DURATIONS.update(
            {key: float(value) for key, value in STORE.durations_all().items()}
        )
    except Exception as exc:  # noqa: BLE001 - optional cache
        print(f"[lirify] duration cache unavailable: {exc}", flush=True)

    try:
        stats = STORE.stats_get() or {}
        revision = STORE.stats_revision()
    except Exception:  # noqa: BLE001 - Atlas boundary
        stats = {}
        revision = 0

    with _LOCK:
        STATE.update(
            songs=songs,
            ids=[song["video_id"] for song in songs],
            by_id={song["video_id"]: song for song in songs},
            stats=stats,
            build={},
            matrices={},
            revision=int(revision),
        )
        INDEX_LOADED = True
        MONGO_ERROR = ""
        STATE_REV = int(revision)
        _LOADED_AT = time.time()
    TFIDF.build(songs)
    _QUERY_CACHE.clear()
    print(
        f"[lirify] serving {len(songs)} committed songs (rev {STATE_REV}, "
        f"vectors={VECTORS.backend})",
        flush=True,
    )


def ensure_fresh_index(force: bool = False) -> None:
    global _CHECKED_AT
    if not force and (time.time() - _CHECKED_AT) < FRESHNESS_CHECK_SECONDS:
        return
    _CHECKED_AT = time.time()
    try:
        revision = STORE.stats_revision()
    except Exception:  # noqa: BLE001 - Atlas boundary
        return
    if force or revision != STATE_REV:
        load_state()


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
    if vectors:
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
    query = (q or "").strip()
    limite = max(1, min(int(limit or 20), 100))
    if not query:
        return {"query": q, "results": []}

    if mode == "tfidf":
        if not TFIDF.songs and STATE["songs"]:
            TFIDF.build(STATE["songs"])
        return TFIDF.search(query, limite)

    clave = _norm_phrase(query)
    exactas = [
        song
        for song in STATE["songs"]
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
                meta.get("video_id", "") for hits in vector_hits for meta, _ in hits
            )
            for hits in vector_hits:
                for meta, similitud in hits:
                    song = song_meta(meta.get("video_id", ""))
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

    if not TFIDF.songs and STATE["songs"]:
        TFIDF.build(STATE["songs"])
    if TFIDF.songs:
        tfidf_out = TFIDF.search(query, limite)
        if tfidf_out.get("results"):
            return tfidf_out

    consulta = _tokens(query)
    frase = query.lower()
    resultados: list[dict[str, Any]] = []
    for song in STATE["songs"]:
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
    limite = max(1, min(int(limit or 10), 50))
    hydrate_songs(seed_video_ids or [])
    seeds = [
        video_id
        for video_id in dict.fromkeys(seed_video_ids or [])
        if song_meta(video_id) is not None
    ]
    if not seeds:
        return {"seed_video_id": "", "recommendations": [], "engine": "none"}

    if mode == "tfidf" or VECTORS.backend == "none":
        if not TFIDF.songs and STATE["songs"]:
            TFIDF.build(STATE["songs"])
        if TFIDF.songs:
            return TFIDF.recommend(seeds[0], limite)
        if VECTORS.backend == "none":
            return {
                "seed_video_id": seeds[0],
                "seed_video_ids": seeds,
                "recommendations": [],
                "engine": "none",
                "weights": WEIGHTS,
            }

    semilla = song_meta(seeds[0])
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
    hydrate_songs(candidate_id for candidate_id, _ in pool)
    recomendaciones = []
    for candidate_id, similitud in pool:
        candidato = song_meta(candidate_id)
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
    songs = STATE["songs"]
    counts = _stats_counts(songs)
    build = STATE.get("stats") or {}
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
        "revision": STATE_REV,
        "embedding_model": build.get("embedding_model", ""),
        "embedding_dim": build.get("embedding_dim", 0),
        "query_embeddings": QUERY_EMBEDDINGS,
        "query_embedding_provider": QUERY_EMBEDDING_PROVIDER,
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "mode": SERVING_MODE,
        "serve_only": True,
        "revision": STATE_REV,
        "indexed_songs": len(STATE["songs"]),
        "query_embeddings": QUERY_EMBEDDINGS,
        "query_embedding_provider": QUERY_EMBEDDING_PROVIDER,
    }


@app.get("/readyz")
def readyz():
    checks = {
        "index_loaded": INDEX_LOADED,
        "store": STORE.backend,
        "mongo_error": MONGO_ERROR,
        "vectors": VECTORS.backend,
        "revision": STATE_REV,
    }
    if not INDEX_LOADED:
        return JSONResponse({"status": "loading", **checks}, status_code=503)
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


@app.post("/admin/reload")
def admin_reload():
    load_state()
    return {"status": "reloaded", "revision": STATE_REV, "songs": len(STATE["songs"])}


@app.get("/search")
def search_route(q: str, limit: int = 20, mode: str = "auto"):
    return search(q, limit, mode=mode)


@app.get("/recommend/{video_id}")
def recommend_route(video_id: str, limit: int = 10, seeds: str = "", mode: str = "auto"):
    return recommend(video_id, limit, seeds, mode=mode)


@app.get("/song/{video_id}")
def song(video_id: str):
    if video_id not in STATE["by_id"]:
        raise HTTPException(404, "Unknown video id")
    return STATE["by_id"][video_id]


@app.get("/songs")
@app.get("/tracks")
def songs(offset: int = 0, limit: int = 50, language: str = ""):
    ensure_fresh_index()
    rows = STATE["songs"]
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
@app.on_event("startup")
async def _startup() -> None:
    load_state()
    if os.environ.get("GRPC_INPROCESS", "1") != "0":
        try:
            import grpc_server

            app.state.grpc_server = await grpc_server.start_server()
        except Exception as exc:  # noqa: BLE001 - gRPC is optional at boot
            app.state.grpc_server = None
            print(f"[lirify] gRPC server not started: {exc}", flush=True)


@app.on_event("shutdown")
async def _shutdown() -> None:
    server = getattr(app.state, "grpc_server", None)
    if server is not None:
        import grpc_server

        await grpc_server.stop_server(server)


# Player routes are read-only shapers of STATE.
from player_api import build_router as _build_player_router

app.include_router(_build_player_router(lambda: STATE, search, recommend, song_meta))
