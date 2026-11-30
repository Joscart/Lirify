# Lirify

Lyrics index/player split into two independent stacks that share one gRPC
contract:

- **Cloud serving (read-only, three Cloud Run services):** `python-backend`,
  `go-webui` (`DASHBOARD_MODE=readonly`) and `astro-webui`. They serve committed
  songs and pre-computed LLM embeddings. No scraping, no embeddings, no matrices,
  no index writes.
- **Local indexing (standalone, laptop):** `local-indexer` (ingestion + `core.py`
  + sentence-transformers Qwen3-Embedding-0.6B + Atlas/Qdrant writes) and
  `local-ui` (the same Go dashboard, `DASHBOARD_MODE=local`). It never calls the
  cloud API, and the cloud API never calls it.

Deep dives: `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md`,
`docs/MONGODB_SCHEMA.md`, and the agent skill at
`skills/lirify-playlist-indexer/SKILL.md` (its HTTP path is retired; see banner).

## Run and verify

- Serving stack: `docker compose up -d --build` starts `api`, `web`, `go-ui`
  against `MONGODB_URI`/`QDRANT_URL` from `.env` (Atlas + Qdrant Cloud here).
  `api` is read-only: index routes answer `403`, indexing RPCs `UNIMPLEMENTED`.
- Containerised databases:
  `docker compose -f docker-compose.yml -f docker-compose.local-db.yml up -d --build`
  adds `mongo`, `db-init`, `qdrant`.
- Local indexer stack:
  `docker compose -f docker-compose.yml -f docker-compose.local-indexer.yml up -d --build local-indexer local-ui`
  (ports: `local-ui` 8090, `local-indexer` 50052→50051). No llama.cpp service:
  `core.py` embeds with sentence-transformers inside `local-indexer`.
- First local-indexer start downloads `Qwen/Qwen3-Embedding-0.6B` into the
  `hf_cache` volume. Rebuilds after edits:
  `docker compose build local-indexer && docker compose up -d local-indexer`.
  The image builds from the repository root (it needs the generated gRPC stubs):
  `docker build -f services/local-indexer/Dockerfile .`
- Web search uses Cloudflare Workers AI. Configure `CF_WORKER_URL`, or
  `CF_ACCOUNT_ID` + `CF_API_TOKEN`, plus optional `CF_AI_MODEL`; unset falls back
  to lexical search.
- Logs: `docker compose logs -f api` / `... logs -f local-indexer`.
- Verify with:
  - `python3 -m py_compile services/api/app/*.py services/local-indexer/*.py`
  - `cd services/local-indexer && python3 -m unittest discover -s tests -p 'test_*.py'`
  - `cd services/go-ui && go build ./... && go vet ./...`
  - `cd services/web && npm run build`
  - `./scripts/gen_proto.sh --check` (fails if generated stubs drift)
- Smoke-test: `curl localhost:8000/health` (`mode=serve-only`), `/stats`,
  `/queue`, `/cache`, `/api/v1/bot/health`; `POST /index` → 403; then
  `curl localhost:8080/api/stats`, `curl localhost:8080/api/tracks`,
  `curl localhost:4321/health`.
- gRPC check: `grpcurl -proto proto/lirify.proto -plaintext localhost:8000 \
  lirify.v1.LirifyService/GetIndexStats`; local indexer on `localhost:50052`
  also exposes `lirify.v1.LirifyIndexerService/GetLocalIndex`.
- Index via `local-ui` (8090) or gRPC:
  `grpcurl -proto proto/lirify.proto -plaintext localhost:50052 -d
  '{"playlist_urls":["<url>"]}' lirify.v1.LirifyService/QueuePlaylists`.
  The local-indexer has no HTTP surface.
- Player dev: `cd services/web && npm run dev` (SSR; needs `GRPC_TARGET` and
  `PYTHON_BACKEND_URL`). `PUBLIC_API_BASE=http://HOST:8000` bypasses the SSR
  proxy for direct-to-API debugging.

## Architecture

- `proto/lirify.proto` is the single contract. `scripts/gen_proto.sh` generates
  Python, Go and TypeScript stubs into `services/api/app/lirifypb`,
  `services/go-ui/internal/lirifypb`, `services/web/src/generated`; all three are
  committed and CI drift-checks them. Never hand-edit generated files.
  `LirifyService` carries read + index RPCs; `LirifyIndexerService` adds
  `PublishToCloud` and `GetLocalIndex` for the laptop only.
- `services/local-indexer/core.py` is **the engine**: text pipeline (one flat
  term list), inverted index, TF-IDF matrices, `SentenceTransformer`, `buscar()`,
  `recomendar()`, `estadisticas()` and `publicar()`. Tests:
  `services/local-indexer/tests/test_core.py` (offline, fake encoder).
- `services/local-indexer/ingest.py` is the only scraper (`yt-dlp`, noembed,
  langdetect); `lyrics_sources.py` holds the 9-provider Limusic chain. Add or
  reorder providers there.
- `services/local-indexer/pipeline.py` serialises playlists, keeps jobs in
  memory and calls `core.Indexer` → `core.publicar`. `local_server.py` is the
  gRPC entrypoint for `local-ui`; it registers both services and starts the
  admin HTTP app on `ADMIN_PORT` (8080).
- `services/local-indexer/db_admin.py` + `admin_api.py` are the local CRUD
  surface for Atlas and Qdrant (create/update/delete songs, delete/re-embed
  vectors, rebuild and **reset to zero**). go-ui proxies them under `/api/db/*`
  from the **Databases** panel. The HTTP port is published on `127.0.0.1:8082`
  only; never expose it.
- `services/api/app/main.py` is now a small read-only server: committed `STATE`
  from Atlas, lexical `search`, Qdrant `recommend_songs`, stats and the player
  router. It builds no matrices and imports no ingestion code.
- `services/api/app/store.py` is the **only** Mongo access layer. When
  `SERVE_ONLY=true` it refuses every index write; only `duration_put` (player
  metadata) is allowed.
- `services/api/app/vector.py` is the only Qdrant access layer and it is
  read-only in the cloud: `neighbours()` for recommendations, `NullVectorStore`
  fallback. It never creates the collection or upserts.
- `services/api/app/grpc_server.py` serves `lirify.v1.LirifyService` over h2c on
  `GRPC_PORT` from the FastAPI startup hook (`GRPC_INPROCESS`). Indexing RPCs
  abort with `UNIMPLEMENTED`. `Caddyfile` + `run.sh` mux one Cloud Run port.
- `services/api/app/player_api.py` is the additive, read-only `/api/player/*`
  router; it persists only resolved durations and the playback session. It
  tolerates `state["matrices"]` being empty (the cloud has no matrices).
  `/api/player/course-search` is built from the same `search`/`recommend`
  callables (course_search.py shapes score + snippet + 3 recommendations);
  `/api/player/import` and `/import/{job_id}` forward over gRPC to the laptop
  `local-indexer` when `LOCAL_INDEXER_TARGET` is set and answer `503` otherwise;
  `/track/{id}/lyrics` enriches plain lyrics with LRCLIB timestamps for playback
  only (never written back to Atlas). `/stream` and `/proxy` still resolve media
  with yt-dlp for API clients, but the Astro player plays through the YouTube
  IFrame in the browser and never calls them.
- `services/go-ui/{main,server,grpcclient,hub}.go` plus `templates/index.html`:
  JSON endpoints and SSE adapted from gRPC. `DASHBOARD_MODE=readonly` hides the
  controls and answers `403` on write routes; `local` adds `/api/publish` and
  `/api/local-index`. `/api/tracks` lists every committed track.
  `locale.go` + `locale_messages.go` resolve `?lang`/`upspotify-language` and
  translate via the template's `.Text`/`{{.Messages}}`; the template also
  ships the Tracks/Databases/Local index panels in both modes.
- `services/web` is the Astro SSR player with UPSpotify views (course-search
  landing/results, library, import, karaoke lyrics). `src/lib/locale.ts` owns the
  es/en switch; `src/lib/course-view.ts` renders a course result.
  `src/lib/player.ts` plays through the YouTube IFrame player in the browser
  (hidden `#yt-audio` for audio, `#yt-stage` in the theater) and never calls the
  backend's `/stream` or `/proxy`; no Google cookie ever reaches the server.
  `src/lib/grpc.ts` is server-only;
  `src/lib/cloudflare.ts` expands search queries with Workers AI;
  `src/lib/search-ai.ts` sends the raw query when `SEMANTIC_SEARCH=true` and
  otherwise merges per-keyword gRPC searches.
  `src/pages/api/player/[...path].ts` answers search/recommend over gRPC and
  proxies the rest (course-search, import, lyrics, stream) to python-backend.
- `scripts/` (except `gen_proto.sh` and `scripts/local/`) is standalone
  coursework/experimentation and is not wired into the services.
- `infra/` is the deployable stack; `infra/bootstrap/` creates the state bucket,
  Artifact Registry repo and Workload Identity Federation once, by hand.

## Indexing invariants

- Only `local-indexer` indexes. The index is accumulative: playlists add tracks;
  the library is never reset.
- Only songs with non-empty lyrics are committed. **Any language is indexable**;
  language detection is metadata only and unsupported languages fall back to a
  generic tokenizer instead of being dropped.
- `core.detectar_idiomas()` runs per line: `songs.language` keeps the primary
  ISO code and `songs.languages` stores every detected language (ordered, unique,
  ISO-639-1) in Atlas. Lines shorter than 3 words or below
  `LANGUAGE_MIN_CONFIDENCE` (0.65) are ignored to avoid false positives.
- Duplicates are skipped per `video_id` inside `core.indexar_canciones`.
- `core.publicar()` writes songs to Atlas and LLM embeddings to Qdrant, then bumps
  `index_stats.revision`. It is the only bulk cloud write path; the local admin
  CRUD (`db_admin.py`) updates one song at a time and keeps the in-memory index
  and the Qdrant point in sync.
- **Reset to zero** (`POST /db/vectors/reset`) drops the Qdrant collection,
  reloads terms from Atlas and re-embeds every song. **Rebuild vectors**
  (`POST /db/vectors/rebuild`) does the same without dropping the collection.
- No matrices are published. `index_stats.build` carries counts and embedding
  metadata only.
- `PUBLISH_ON_INDEX=1` publishes after each committed playlist;
  `PUBLISH_BATCH_SIZE` (default 200) publishes every N newly committed songs
  **while** a large playlist is still scraping, so a crash never loses hours of
  work. `LOCAL_INDEX_DIR` is no longer used (there are no local index files).
- `LOAD_ON_START=1` hydrates the in-memory index from Atlas so restarts keep the
  library and duplicate detection intact.
- **Never prune from a capped load.** A replica that hydrates a subset must not
  delete rows it did not read.
- Cloud instances compare `index_stats.revision` on inbound requests
  (`INDEX_CHECK_SECONDS`, 10) and via the 60 s poller, then re-read songs.
  `POST /admin/reload` forces it.
- Embeddings: sentence-transformers `Qwen/Qwen3-Embedding-0.6B`, 1024 dims,
  collection `lirify_lyrics_qwen3`. On the 4 GB RTX 2050 keep
  `EMBEDDING_BATCH_SIZE=4` and `EMBEDDING_MAX_TOKENS=1024`: CJK lyrics are ~1
  token per character, so a 6000-char text at batch 8 OOMs. `core._codificar`
  chunks the encode, flushes the CUDA cache between chunks and retries with a
  smaller batch on `out of memory`. Changing the token cap changes the cache key,
  so the first publish after a change re-embeds the whole library.
- Similarity weights in the cloud live in `main.WEIGHTS`: name `.10`, artist
  `.05`, lyrics `.85`. Jaccard is **only** title/artist; lyrics is Qdrant
  similarity.
- Web search embeds the query with the indexing model: `python-backend` prefers
  `QUERY_EMBED_URL/db/embed` (local indexer admin) and falls back to Cloudflare
  Workers AI `@cf/qwen/qwen3-embedding-0.6b` (`CF_ACCOUNT_ID` + `CF_API_TOKEN`),
  then searches Qdrant. `SEMANTIC_SEARCH=true` sends the raw query; with neither
  embedder configured search is lexical. Verify Cloudflare with
  `scripts/local/verify_cloudflare_embed.py`. Language is not a similarity dimension and there is no allow-list.
- The public REST surface is rate limited per IP
  (`PUBLIC_RATE_LIMIT_PER_MINUTE`; 0 disables it).

## Gotchas

- Indexing routes in the cloud are gone by design: `/index`, `/queue`,
  `/extract`, `/retry` return `403` and the bot router is not mounted.
- Switching embedding dimension requires a **new Qdrant collection name**
  (`QDRANT_COLLECTION`) plus a publish backfill. Never point 1024-dim vectors at
  the old 256-dim `lirify_lyrics`.
- `local_indexer` is heavy on first run (torch + model download). The image
  defaults to **CPU torch**; GPU indexing needs the privileged toolkit setup
  (`nvidia-container-toolkit`, `nvidia-ctk runtime configure`), then run
  `scripts/local/run_indexer_gpu.sh`. It needs no image build: the PyTorch CUDA
  base image is used directly, app deps install once into the `lirify_pydeps`
  volume, and `lirify_hf_cache` / `lirify_embedding_cache` / NLTK data persist.
  `docker-compose.gpu.yml` is the build alternative (same CUDA env, but Docker
  content-store failures can block it).
- Embeddings use a persistent SQLite cache (`EMBEDDING_CACHE_DIR`, compose:
  `/data/embedding-cache`). `core._codificar` keys by model + text hash, so
  republish/reset only encodes new or changed lyrics.
- `data/` is legacy and unmounted. Do not reintroduce file I/O in the cloud API.
- `services/api/app/qwen_tokenizer.py` is no longer imported by any service; it is
  kept only because it carries uncommitted user edits.
- MongoDB is configured by **connection string only**: `MONGODB_URI` (alias
  `MONGO_URI`) for the API, `MONGO_ROOT_URI` for `db-init`. The DB name comes from
  the URI path when `MONGODB_DB` is unset.
- Atlas users live in `admin`: `MONGODB_URI` needs `authSource=admin`.
- GitHub environment variables/secrets are invisible to jobs that do not declare
  the environment. All config-consuming jobs declare `Lirify`; check with
  `scripts/setup-github.sh --check`.
- After editing Python code, `docker compose up -d api` is not enough: run
  `docker compose build api && docker compose up -d api` (or the local-indexer
  equivalent).
- README and this file must stay in sync with `core.py`, `pipeline.py`,
  `main.py`, `store.py`, `vector.py` and the proto.
- `GET /song/{id}` and `/songs` expose only committed songs.
- `yt-dlp` is required at runtime for playlist extraction (local-indexer) and the
  optional `/api/player/stream|proxy` endpoints (python-backend). The Astro
  player no longer calls them: playback is the browser's YouTube IFrame, so the
  visitor's own session is used and no cookie is stored server-side. YouTube bot
  challenges are an egress problem for API clients and indexing, not for the
  player.
- go-webui has no WebSocket: SSE `/api/events` is fed by the gRPC stats watch.
  Update `templates/index.html` and `hub.go` together.
- Astro is `output: "server"` (node adapter); use `npm run build && npm start`.
- Cloud Run reserves `PORT` (`K_*`/`CLOUD_RUN_*`): never declare them in
  `infra/main.tf`. Images default to 8080.
- Terraform state has a GCS lock: do not `terraform apply` locally during a CI
  deploy (`Error 412 ... tflock`).
- The index host is `index.joscart.win` (direct child of the verified apex).
  Domain mappings need owner verification and **DNS only** Cloudflare records.
- The `*.run.app` edge intercepts `/healthz`; use `/health` publicly (`go-webui`
  keeps `/healthz` for container-local probes) and `/readyz`.
- Free tier: `us-central1`/`us-east1`, `min=0`, `max=1`. Raising either breaks
  the always-free assumption.
- YouTube anti-bot challenges are terminal for the server by design; retries are
  agent-driven and jittered, and one large playlist beats many small ones.
- `skills/lirify-playlist-indexer` documents the retired Cloud Run bot API; use
  the local dashboard or local gRPC instead.
