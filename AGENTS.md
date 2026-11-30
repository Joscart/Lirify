# Lirify

Lyrics index/player split into two stacks that share one gRPC contract:

- **Cloud serving (read-only, Cloud Run):** `python-backend` (`SERVE_ONLY=true`),
  `go-webui` (`DASHBOARD_MODE=readonly`) and `astro-webui`. They serve committed
  songs plus pre-computed embeddings: no scraping, no embeddings, no matrices, no
  index writes.
- **Local indexing (laptop only):** `local-indexer` (ingest + `core.py` +
  sentence-transformers + Atlas/Qdrant writes) and `local-ui` (the same Go
  dashboard with `DASHBOARD_MODE=local`). Neither half calls the other;
  `index_stats.revision` is the only coupling.

Deep dives: `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md`,
`docs/MONGODB_SCHEMA.md`, `docs/SCORING.md`, `docs/QUERY_EMBEDDINGS.md`.
`skills/lirify-playlist-indexer/SKILL.md` documents a retired HTTP bot API — read
its banner before following it.

## Run and verify

- Serving stack: `docker compose up -d --build` starts `api`, `web`, `go-ui`
  against `MONGODB_URI`/`QDRANT_URL` from `.env`. In that mode index routes
  answer `403` and indexing RPCs `UNIMPLEMENTED`.
- Containerised databases:
  `docker compose -f docker-compose.yml -f docker-compose.local-db.yml up -d --build`
  adds `mongo`, `db-init`, `qdrant` and `seed-catalogue` (which mounts
  `data/songs.json` to seed Mongo).
- Local indexer stack:
  `docker compose -f docker-compose.yml -f docker-compose.local-indexer.yml up -d --build local-indexer local-ui`.
  Ports: `local-ui` 8090, gRPC 50052→50051, admin HTTP `127.0.0.1:8082`→8080.
- The indexer image builds from the **repository root** (`docker build -f
  services/local-indexer/Dockerfile .`) because it needs the generated stubs.
  Which update path you need depends on how the container was started:
  `scripts/local/run_indexer_gpu.sh` bind-mounts `services/local-indexer` at
  `/app`, so `docker restart lirify-local-indexer` picks up code edits with no
  rebuild; the compose stack copies the code into the image, so it needs
  `docker compose build local-indexer && docker compose up -d local-indexer`
  (`up -d` alone reuses the old image).
- A restart is not free: with `LOAD_ON_START=1` the process re-hydrates the
  library from Atlas and stays unresponsive (gRPC and the admin port included)
  for roughly a minute per 1.3k songs, so check the queue is idle before you
  bounce it.
- First indexer start downloads `Qwen/Qwen3-Embedding-0.6B` into the `hf_cache`
  volume.
- Verify:
  - `python3 -m py_compile services/api/app/*.py services/local-indexer/*.py`
  - `(cd services/api && PYTHONPATH=app python3 -m unittest discover -s tests -p 'test_*.py')`
  - `(cd services/local-indexer && python3 -m unittest discover -s tests -p 'test_*.py')`
    (offline; fake encoder, no GPU or network)
  - `(cd services/go-ui && go test ./... && go build ./... && go vet ./...)`
  - `(cd services/web && npm run build)`
  - `./scripts/gen_proto.sh --check` (regenerates into a temp dir, fails on drift)
- State without going through the UI: `curl -s 127.0.0.1:8082/db/overview`
  (songs, revision, Qdrant points, cache hits/misses), `curl -s
  localhost:8090/api/queue` (jobs with `added`/`stage`), `curl -s
  localhost:8000/health` (`mode=serve-only`), `curl -s localhost:8080/api/stats`.
- gRPC: `grpcurl -proto proto/lirify.proto -plaintext localhost:8000
  lirify.v1.LirifyService/GetIndexStats`. The laptop exposes the same service on
  50052 plus `lirify.v1.LirifyIndexerService/GetLocalIndex`.
- Queue a playlist: `grpcurl -proto proto/lirify.proto -plaintext localhost:50052
  -d '{"playlist_urls":["<url>"]}' lirify.v1.LirifyService/QueuePlaylists`.
- Player dev: `cd services/web && npm run dev` (needs `GRPC_TARGET` and
  `PYTHON_BACKEND_URL`); `npm run build && npm start` for the SSR build.
  `PUBLIC_API_BASE=http://HOST:8000` bypasses the SSR proxy.

## Architecture

- `proto/lirify.proto` is the single contract. `scripts/gen_proto.sh` generates
  Python, Go and TypeScript stubs into `services/api/app/lirifypb`,
  `services/go-ui/internal/lirifypb` and `services/web/src/generated`; all three
  are committed and CI drift-checks them. Never hand-edit generated files.
  `LirifyService` carries read + index RPCs; `LirifyIndexerService` adds
  `PublishToCloud` and `GetLocalIndex` and exists only on the laptop.
- `services/local-indexer/core.py` is **the engine**: text pipeline (one flat term
  list), inverted index with positions, TF-IDF matrices, `SentenceTransformer`,
  `buscar()`, `recomendar()`, `estadisticas()`, `publicar()`.
- `services/local-indexer/ingest.py` is the only scraper (`yt-dlp`, noembed,
  `langdetect` for the primary `language`); `lyrics_sources.py` holds the
  provider chain (`PROVIDERS`, nine entries). Add or reorder
  providers there, not in `ingest.py`. Two detectors coexist: `language` is
  langdetect's whole-song guess, `languages` is `core.detectar_idiomas()`
  (`lingua`, per line), so the two fields can disagree.
- `services/local-indexer/pipeline.py` keeps jobs in memory, processes **one job
  at a time** (`asyncio.Lock`) and calls `core.Indexer` → `core.publicar`.
  `local_server.py` is the gRPC entrypoint for `local-ui`; it registers both
  services and starts the admin HTTP app on `ADMIN_PORT` (8080).
- `services/local-indexer/db_admin.py` + `admin_api.py` are the local CRUD
  surface for Atlas/Qdrant (edit a song, delete/re-embed vectors, rebuild, reset
  to zero). `go-ui` proxies them under `/api/db/*` from the **Databases** panel.
- `services/api/app/main.py` is a small read-only server (committed `STATE`,
  lexical search, Qdrant `recommend_songs`, stats, player router). It builds no
  matrices and imports no ingestion code.
- `services/api/app/store.py` is the only Mongo access layer and enforces
  `SERVE_ONLY` on every write except `duration_put` (player metadata).
  `services/api/app/vector.py` is the only Qdrant layer and is read-only in the
  cloud (`neighbours()`, `NullVectorStore`); it never creates or upserts.
- `services/api/app/grpc_server.py` serves h2c on `GRPC_PORT` from the FastAPI
  startup hook (`GRPC_INPROCESS=0` disables it); `Caddyfile` + `run.sh` mux one
  Cloud Run port.
- `services/api/app/player_api.py` is the additive `/api/player/*` router: it
  persists only resolved durations and the playback session, answers
  `course-search` from the same `search`/`recommend` callables, forwards
  `import` over gRPC to the laptop when `LOCAL_INDEXER_TARGET` is set (`503`
  otherwise), and enriches lyrics with LRCLIB timestamps without writing back.
- `services/go-ui`: JSON endpoints and SSE (`/api/events`, no WebSocket) adapted
  from gRPC. `readonly` hides the controls and answers `403` on write routes;
  `local` adds `/api/publish` and `/api/local-index`. `locale.go` +
  `locale_messages.go` resolve `?lang`/`upspotify-language`.
- `services/web` is the Astro SSR player (`output: "server"`). `src/lib/player.ts`
  plays through the YouTube IFrame in the browser and never calls the backend's
  `/stream` or `/proxy`; `src/lib/grpc.ts` is server-only;
  `src/lib/search-ai.ts` sends the raw query when `SEMANTIC_SEARCH=true`.
- `scripts/` (except `gen_proto.sh` and `scripts/local/`) is standalone
  coursework and is not wired into the services.
- `infra/` is the deployable stack; `infra/bootstrap/` runs once by hand (state
  bucket, Artifact Registry, Workload Identity Federation).

## Indexing invariants

- Only `local-indexer` indexes. The index is accumulative: playlists add tracks,
  the library is never reset.
- Only songs with non-empty lyrics are committed. **Any language is indexable**;
  language detection is metadata only and unsupported languages fall back to a
  generic tokenizer instead of being dropped.
- `core.detectar_idiomas()` runs per line: `songs.language` keeps the primary ISO
  code, `songs.languages` every detected language (ordered, unique, ISO-639-1).
  Lines under 8 characters or 3 words, or below `LANGUAGE_MIN_CONFIDENCE` (0.65),
  are ignored.
- Duplicates are skipped per `video_id` inside `core.indexar_canciones`.
- `core.publicar()` writes songs to Atlas and embeddings to Qdrant, then bumps
  `index_stats.revision`. It is the only bulk write path; the admin CRUD updates
  one song at a time and keeps the in-memory index and the Qdrant point in sync.
- No matrices are published; `index_stats.build` carries counts and embedding
  metadata only.
- `PUBLISH_ON_INDEX=1` publishes after each playlist; `PUBLISH_BATCH_SIZE`
  (default 200) publishes **while** a long playlist is still scraping, and the
  trailing partial batch is flushed at the end. Published batches survive a
  crash; the in-flight scrape does not.
- `LOAD_ON_START=1` hydrates the index from Atlas so restarts keep the library
  and duplicate detection. **Never prune from a capped load**: a replica that
  hydrated a subset must not delete rows it did not read.
- Cloud instances compare `index_stats.revision` on inbound requests
  (`INDEX_CHECK_SECONDS`, 10) and via the poller (`INDEX_REFRESH_SECONDS`, 60);
  `POST /admin/reload` forces it.
- Embeddings: `Qwen/Qwen3-Embedding-0.6B`, 1024 dims, collection
  `lirify_lyrics_qwen3`. On the 4 GB RTX 2050 keep `EMBEDDING_BATCH_SIZE=4` and
  `EMBEDDING_MAX_TOKENS=1024` (CJK is ~1 token per character, so a 6000-char text
  at batch 8 OOMs). `core._codificar_textos` encodes in chunks of
  `EMBEDDING_CHUNK` (256), frees the CUDA cache between chunks and halves the
  batch on `out of memory`. The cache key includes model and token cap, so
  changing either re-embeds the whole library.
- Cloud scoring: `main.WEIGHTS` name `.10`, artist `.05`, lyrics `.85`; Jaccard
  is only title/artist, lyrics is Qdrant similarity.
- Query embeddings: `python-backend` prefers `QUERY_EMBED_URL/db/embed` (local
  indexer admin) and falls back to Cloudflare Workers AI
  (`CF_ACCOUNT_ID` + `CF_API_TOKEN`, optional `CF_AI_MODEL`), then searches
  Qdrant. With neither configured search is lexical.
- The public REST surface is rate limited per IP
  (`PUBLIC_RATE_LIMIT_PER_MINUTE`, default `0` = disabled).

## Gotchas

- Cloud indexing routes are gone by design: `/index`, `/queue`, `/extract`,
  `/retry` return `403` and the bot router is not mounted.
- `./scripts/gen_proto.sh --check` compares whole files **including the generator
  version header**: CI pins protoc 36.1, grpcio-tools 1.66.2, protoc-gen-go
  1.36.6 and protoc-gen-go-grpc 1.5.1. Another local protoc produces a
  header-only diff and a false failure.
- Switching embedding dimension requires a **new** `QDRANT_COLLECTION` plus a
  publish backfill. Never point 1024-dim vectors at the old 256-dim
  `lirify_lyrics`.
- `local-indexer` is heavy on first run (torch + model). The image defaults to
  **CPU torch**; GPU indexing needs `nvidia-container-toolkit` and
  `scripts/local/run_indexer_gpu.sh`, which runs the stock PyTorch CUDA image and
  installs app deps into the `lirify_pydeps` volume (no image build).
  `docker-compose.gpu.yml` is the build alternative and can trip on Docker
  content-store failures.
- Embeddings use a persistent SQLite cache (`EMBEDDING_CACHE_DIR`, compose:
  `/data/embedding-cache`) keyed by model + token cap + text hash, so republish
  and reset only encode new or changed lyrics.
- `data/` is gitignored and **no longer tracked**: nothing in a fresh clone
  reads it. A local `data/songs.json` still feeds the optional `seed-catalogue`
  service in the local-db overlay; without it the seed is simply empty. Do not
  reintroduce file I/O in the cloud API. `models/` is gitignored and unused.
- `services/api/app/qwen_tokenizer.py` is dead code: not imported anywhere.
- MongoDB is configured by **connection string only**: `MONGODB_URI` (alias
  `MONGO_URI`) for the API, `MONGO_ROOT_URI` for `db-init`; the database name
  comes from the URI path when `MONGODB_DB` is unset. Atlas users live in
  `admin`, so the URI needs `authSource=admin`.
- GitHub environment variables/secrets are invisible to jobs that do not declare
  the environment; all config-consuming jobs declare `Lirify`. Audit with
  `scripts/setup-github.sh --check`.
- After editing Python in a container, `docker compose up -d <svc>` is not
  enough: build first (see Run and verify).
- `GET /song/{id}` and `/songs` expose only committed songs.
- `yt-dlp` is required at runtime for playlist extraction and for the optional
  `/api/player/stream|proxy` endpoints. The Astro player does not use them: it
  plays through the browser's YouTube IFrame, so no cookie is stored server-side
  and YouTube bot challenges hit indexing, not playback.
- `go-ui` has no WebSocket: SSE `/api/events` is fed by the gRPC stats watch.
  Change `templates/index.html` and `hub.go` together.
- Cloud Run reserves `PORT` (`K_*`/`CLOUD_RUN_*`): never declare them in
  `infra/main.tf`; images default to 8080.
- Terraform state has a GCS lock: do not `terraform apply` locally during a CI
  deploy (`Error 412 ... tflock`).
- The index host is `index.joscart.win` (direct child of the verified apex).
  Domain mappings need owner verification and **DNS-only** Cloudflare records.
- The `*.run.app` edge intercepts `/healthz`: use `/health` publicly (`go-webui`
  keeps `/healthz` for container probes) and `/readyz`.
- Free tier: `us-central1`/`us-east1`, `min=0`, `max=1`. Raising either breaks
  the always-free assumption.
- YouTube anti-bot challenges are terminal by design; retries are agent-driven
  and jittered, and one large playlist beats many small ones.
- README and this file must stay in sync with `core.py`, `pipeline.py`,
  `main.py`, `store.py`, `vector.py` and the proto.

## Informe (`docs/report`)

Deliverable of the indexing write-up; independent from the services.

- `informe.tex` + `informe.pdf` (LNCS, Spanish), `referencias.bib`,
  `figures/*.{drawio,pdf,png}`, `code/core_indexing.py` (literal `core.py`
  extract with line ranges; regenerate if `core.py` moves).
- System TeX Live here has **no** `llncs.cls` and no `algorithm.sty` /
  `algpseudocode.sty`; they are vendored next to `informe.tex`. Compile from that
  directory with `TEXINPUTS=.:$TEXINPUTS BSTINPUTS=.:$BSTINPUTS` and run
  `pdflatex` → `bibtex` → `pdflatex` ×2.
- Regenerate figures from the `.drawio` sources (they already carry geometry and
  styles): `~/.local/bin/drawio.AppImage -x -f pdf -o out.pdf in.drawio
  --no-sandbox` (`-f png -s 2` for raster). The `drawio` MCP in `opencode.json`
  expects a local server at `http://127.0.0.1:3001/mcp`.
