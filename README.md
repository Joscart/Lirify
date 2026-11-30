# Lirify

A lyrics-first music index and player. Public YouTube playlists are scraped,
lyrics are resolved, tracks with lyrics are kept (any language), and the result
powers search, recommendations and synced lyrics.

Lirify is two independent stacks sharing one gRPC contract and one pair of
databases:

| Stack | Services | Role |
| --- | --- | --- |
| **Cloud serving** (read-only) | `astro-webui`, `go-webui`, `python-backend` | Serve committed songs + pre-computed LLM embeddings. No scraping, no embeddings, no matrices, no index writes. |
| **Local indexing** (laptop) | `local-indexer` + `local-ui` | `core.py` pipeline: scrape → terms → Qwen3-Embedding-0.6B → Atlas + Qdrant. |

| Service | URL | Stack |
| --- | --- | --- |
| `astro-webui` | https://lirify.joscart.win | Astro SSR player; Cloudflare Workers AI search, gRPC recommendations |
| `go-webui` | https://index.joscart.win | Read-only dashboard (`DASHBOARD_MODE=readonly`) |
| `python-backend` | Cloud Run, private URL | FastAPI + gRPC (h2c), read-only serving |
| `local-ui` | http://localhost:8090 | Same Go dashboard with index/publish controls |
| `local-indexer` | gRPC `:50052` → `:50051` | Ingestion, `core.py`, sentence-transformers embeddings, cloud writes |

- **Architecture:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Deployment runbook:** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- **Database schema:** [`docs/MONGODB_SCHEMA.md`](docs/MONGODB_SCHEMA.md)

## Contract first

Every service boundary is defined once in [`proto/lirify.proto`](proto/lirify.proto)
and generated into Python, Go and TypeScript:

```bash
./scripts/gen_proto.sh          # regenerate all three
./scripts/gen_proto.sh --check  # CI: fail on drift
```

Generated code is committed (`services/api/app/lirifypb`,
`services/go-ui/internal/lirifypb`, `services/web/src/generated`). Never
hand-edit it.

`LirifyService` carries read + index RPCs, so the local dashboard and the cloud
services speak one contract. `LirifyIndexerService` adds `PublishToCloud` and
`GetLocalIndex` and is registered only by `local-indexer`.

## `core.py` is the engine

`services/local-indexer/core.py` owns the whole index: text pipeline, terms,
inverted index, TF-IDF matrices (memory only), Qwen3 embeddings, `buscar()`,
`recomendar()`, `estadisticas()` and `publicar()`. The cloud API has no copy of
that logic; it reads the published state.

Database ownership:

| State | Home | Writer |
| --- | --- | --- |
| Tracks (title, artist, lyrics, language) | Atlas `songs` | `local-indexer` |
| Index statistics + `revision` | Atlas `index_stats` | `local-indexer` |
| Resolved media durations | Atlas `media_durations` | `python-backend` (player metadata) |
| Qwen3-Embedding-0.6B vectors (1024-dim) | Qdrant `lirify_lyrics_qwen3` | `local-indexer` |
| Terms, TF-IDF, similarity matrices | local process memory | `core.py` |
| Listening/search history | browser `localStorage` | browser |

Only songs and LLM embeddings are published. No matrices reach the cloud and no
container writes to disk.

## Recommendations and web search

- **Recommendations** use the pre-computed embeddings only: Qdrant cosine
  neighbours per seed, blended with `.10` title / `.05` artist Jaccard
  (`.85` lyrics). Weights live in `python-backend` (`main.WEIGHTS`).
- **Web search** embeds the query with the same Qwen3-Embedding-0.6B model used
  for indexing. `python-backend` prefers `QUERY_EMBED_URL/db/embed` (the local
  indexer) and falls back to Cloudflare Workers AI
  (`CF_ACCOUNT_ID` + `CF_API_TOKEN`, model `@cf/qwen/qwen3-embedding-0.6b`), then
  searches Qdrant with that 1024-dim vector. Set `SEMANTIC_SEARCH=true` on the
  web service to send the raw query. Verify the Cloudflare model with
  `scripts/local/verify_cloudflare_embed.py`. Without either embedder search is
  lexical; Cloudflare remains an optional query expander for the web UI.

## Run the cloud serving stack locally

```bash
cp .env.example .env      # already present in this checkout

# Cloud databases (Atlas + Qdrant Cloud) — what .env points at today:
docker compose up -d --build

# or containerised databases, no cloud account:
docker compose -f docker-compose.yml -f docker-compose.local-db.yml up -d --build
```

- Player: http://localhost:4321
- Read-only dashboard: http://localhost:8080
- API docs: http://localhost:8000/docs

`api` is read-only: `/index`, `/queue`, `/extract`, `/retry` and the bot routes
answer `403`; indexing gRPC RPCs answer `UNIMPLEMENTED`.

## Run the standalone local indexer

The first start downloads `Qwen/Qwen3-Embedding-0.6B` into the `hf_cache` volume
(~1.2 GB, cached afterwards).

```bash
docker compose -f docker-compose.yml -f docker-compose.local-indexer.yml \
  up -d --build local-indexer local-ui

# Dashboard with controls: http://localhost:8090
# Indexing gRPC:            localhost:50052
```

The indexer reads `MONGODB_URI`, `QDRANT_URL` and `QDRANT_API_KEY` from `.env`,
hydrates committed songs from Atlas at startup, and publishes after every
committed playlist (`PUBLISH_ON_INDEX=1`). Large playlists are published every
`PUBLISH_BATCH_SIZE` songs (default 200) while they are still scraping, so a
long index run makes progress in Atlas and Qdrant instead of losing everything
if it dies at the end.

For GPU indexing after configuring nvidia-container-toolkit, use the no-build GPU
container (recommended: it avoids Docker layer builds entirely):

```bash
scripts/local/run_indexer_gpu.sh
```

It runs the pulled PyTorch CUDA image with `--gpus all`, joins the compose
network as `lirify-local-indexer`, and stages everything in named volumes:
Python deps (`lirify_pydeps`), the HF model (`lirify_hf_cache`), NLTK data and
the SQLite embedding cache (`lirify_embedding_cache`). Restarts reuse them, so
the model is not downloaded again and unchanged lyrics are not re-embedded.
`core.py` uses CUDA automatically, float16, `EMBEDDING_BATCH_SIZE=4` and
`EMBEDDING_MAX_TOKENS=1024`. The token cap matters on the 4 GB RTX 2050: CJK
lyrics are roughly one token per character, so a 6000-character text padded
across a batch of 8 fills the card and raises CUDA OOM. `_codificar` encodes in
chunks, releases the CUDA cache between them and retries a smaller batch if it
still runs out of memory.

The `docker-compose.gpu.yml` overlay is the image-build alternative; it needs a
healthy Docker content store.

The **Databases** panel in `local-ui` gives full CRUD over both stores:

- Mongo songs: list/filter, create, edit, delete.
- Qdrant vectors: list, delete, re-embed one point.
- **Rebuild vectors**: re-embed every song over the existing collection.
- **Reset to zero**: drop the collection, reload the index from Atlas and
  re-embed everything from scratch.

The admin HTTP app runs inside `local-indexer` on container port 8080 and is
published as `127.0.0.1:8082` only; go-ui proxies it server-side under
`/api/db/*`.

## Player (UPSpotify)

The Astro player opens on **Search**: type a word or phrase from a lyric and the
result list shows each match with its score, a highlighted lyric excerpt and up
to three similar songs. The "catalogue" block underneath lists the committed
library. **Biblioteca** filters tracks by title and artist, and **Agregar
canciones** queues a public or unlisted playlist.

- Search calls `GET /api/player/course-search?q=…` through the Astro SSR proxy.
  `python-backend` ranks with the same query path as `/api/player/search`
  (Qwen3 query embedding → Qdrant cosine, `.85` lyrics / `.10` title / `.05`
  artist, lexical fallback) and then asks `recommend` for similar songs, which
  never include another result in the top ten.
- Import posts to `/api/player/import`. The serving API forwards it over gRPC to
  the laptop `local-indexer` (`QueuePlaylists`), so the job runs where scraping
  and embeddings live. Configure it with `LOCAL_INDEXER_TARGET`
  (`local-indexer:50051` in the local overlay); without it the endpoint answers
  `503` and the page explains that indexing is local. `GET
  /api/player/import/{job_id}` polls `GetJob` and reports status/stage/added.
- `/api/player/track/{id}/lyrics` prefers the stored LRC timestamps. When the
  committed lyrics are plain text, playback asks LRCLIB
  (`https://lrclib.net/api/search`) for a synced version of the same recording
  (title, artist, lyrics overlap ≥ 0.75 and duration within 5 s) and caches the
  result for playback only. The ranking corpus never changes.
- Topbar offers Español/English (cookie `upspotify-language`, passed to the local
  dashboard) and a dark/light theme that follows the system preference first.
- Playback is **client-side**: the queue drives the YouTube IFrame Player, so the
  visitor's own browser session (cookies, account, region) is used. The backend
  never resolves media, never proxies bytes and never holds a Google session, so
  YouTube bot checks cannot block the player. `/api/player/stream` and
  `/api/player/proxy` still exist for API clients but the web UI does not call
  them. Some uploads disable embedding; those cannot be played in an iframe and
  the player shows the YouTube error instead (audio-only extraction through the
  backend is the legacy path, not used by the UI).

The **local** compose overlay sets `LOCAL_INDEXER_TARGET` on the `api` service
and `SEMANTIC_SEARCH=true` on `web`, so the same player can queue playlists
against the laptop indexer while serving committed state.

## Verify

```bash
./scripts/gen_proto.sh --check
python3 -m py_compile services/api/app/*.py services/local-indexer/*.py
(cd services/api && PYTHONPATH=app python3 -m unittest discover -s tests -p 'test_*.py')
(cd services/local-indexer && python3 -m unittest discover -s tests -p 'test_*.py')
(cd services/go-ui && go test ./... && go build ./... && go vet ./...)
(cd services/web && npm run build)
python3 services/web/tests/browser_search.py   # Playwright: search, themes, import, mobile
```

`browser_search.py` starts the FastAPI fixture (`services/api/tests/serve_fixture.py`)
and the built Astro server, then drives Chromium through the search view,
course results, karaoke lyrics, library filter, import form, language switch and
the 360 px layout. `.github/workflows/quality.yml` runs both suites before the
deploy workflow builds images.

Smoke test:

```bash
curl localhost:8000/health          # liveness; mode=serve-only, revision
curl localhost:8000/readyz          # readiness: Atlas hydrated (503 until ready)
curl localhost:8000/stats           # serve_only: true, vectors: qdrant
curl -o /dev/null -w '%{http_code}\n' -X POST localhost:8000/index \
  -H 'Content-Type: application/json' -d '{"url":"https://youtu.be/xxxxxxxxxxx"}'   # 403
curl localhost:8080/api/stats       # go-webui JSON
curl localhost:8080/api/tracks      # every committed track
curl localhost:4321/health          # astro-webui
```

gRPC end to end:

```bash
grpcurl -proto proto/lirify.proto -plaintext localhost:8000 \
  lirify.v1.LirifyService/GetIndexStats

grpcurl -proto proto/lirify.proto -plaintext localhost:50052 \
  lirify.v1.LirifyIndexerService/GetLocalIndex
```

## Index a playlist (local only)

```bash
grpcurl -proto proto/lirify.proto -plaintext localhost:50052 \
  -d '{"playlist_urls":["<url>"]}' lirify.v1.LirifyService/QueuePlaylists
```

The local-indexer has no HTTP surface. The supported UIs are the player's
**Agregar canciones** page (`LOCAL_INDEXER_TARGET` set on the API) and `local-ui`
(`http://localhost:8090`); ingestion uses `yt-dlp` plus the nine-provider lyric
chain.
