# Changelog

All notable changes on branch `feat/v2-production-polish` compared to `main` (`bc02a61`).

## [Unreleased]

### Changed
- The web player loads similar songs as each result panel opens. The REST search API still returns recommendations by default.
- The indexer accepts up to 32 active jobs and retains the most recent 100 finished jobs.
- Vector rebuilds verify a staging collection before switching the Qdrant alias. The previous collection remains available for rollback.
- The Cloud Run dashboard requires IAM access. Local administrative ports bind to loopback.

### Fixed
- Theater mode moves focus into the dialog, keeps Tab navigation inside it, and restores focus to the opening control on exit.
- A failed publication can be retried by submitting the same playlist. The API publishes catalogue metadata, TF-IDF, and revision together.
- External imports validate destinations and redirects before fetching metadata. Audio uploads have a 5 MiB limit enforced while receiving the body.
- CI installs from pinned Python and pnpm dependency files and checks Astro types, the dependency audit, and the local Astro-to-gRPC path.

### Removed
- Removed the global playback session, manual `POST /admin/reload`, and legacy player matrix preview. Catalogue reads pick up published revisions automatically. Server-side streaming returns gRPC `UNIMPLEMENTED` on the serving replica.

## [2.1.0] — 2026-11-30

### Added
- **Sparse TF-IDF Cosine Engine (`services/api/app/tfidf_engine.py`):** In-memory sublinear TF-IDF inverted index with L2 normalization enabling real-time classical vector-space search and recommendations (`mode=tfidf`) alongside Qwen3 LLM embeddings (`mode=llm|auto`).
- **Safe Single-Track Cloud Import & Whisper Transcription (`services/api/app/cloud_import.py`):**
  - Supports individual song URLs from **YouTube, YouTube Music, Spotify, SoundCloud, Apple Music, and Deezer** (resolving external metadata via `oEmbed`/HTML and `yt-dlp ytsearch1` to a YouTube `videoId`, with a structured `youtube_match_not_found` `404` fallback and direct YouTube search button in the UI), plus playlists on the local indexer (`services/local-indexer/ingest.py`).
  - Allows importing tracks without public lyrics (`metadata_only` backend), indexing title and artist tokens in TF-IDF and embeddings.
  - Anti-abuse protection: instant $O(1)$ deduplication, `Semaphore(2)`, per-IP sliding-window rate limiting, configurable `MAX_CLOUD_IMPORTS_PER_DAY`, and optional Cloudflare Turnstile verification.
  - Added `POST /api/player/transcribe` backed by Cloudflare Workers AI (`@cf/openai/whisper`) as a universal fallback for speech/audio-clip search.
- **Persistent Player & Theater Mode Parity (`services/web/src/lib/player.ts`, `lyrics.ts`, `LyricsPanel.astro`, `Theater.astro`, `panels.css`):** Gapless YouTube IFrame playback when minimizing/expanding the player, per-song lyric timing offsets stored in `localStorage` (`lirify.lyrics.offsets.v2`, range `[-120, 120]` s) with synchronized direct numeric offset inputs (`−`/`+`/typed) in both the side lyrics panel and Theater mode, full playback controls (shuffle, repeat, like, mute/volume slider, queue, mini-player) in Theater mode, and smooth GPU-composited open/close Theater mode transitions with `prefers-reduced-motion` support.
- **Tooling & Full CI (`pyproject.toml`, `services/web/pnpm-lock.yaml`, `.github/workflows/quality.yml`):** Migrated Python services (`api` and `local-indexer`) to `uv` + `pyproject.toml`, migrated `services/web` to `pnpm@10.28.2`, and expanded GitHub Actions CI to 5 jobs (`api` with `uv`, `go-ui`, `proto`, `browser` with `pnpm` + Playwright, and `docker` buildx).
- **Retrieval Benchmark (`scripts/eval_retrieval.py`):** Reproducible Precision@10, Recall@10, MRR, and NDCG@10 evaluation with 95% bootstrap confidence intervals.
- **Security & Observability (`services/web/src/middleware.ts`, `services/api/app/main.py`):**
  - Security headers (`Strict-Transport-Security`, `Content-Security-Policy`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`).
  - Path-traversal protection and endpoint allowlist in `services/web/src/pages/api/player/[...path].ts`.
  - Configurable `CORS_ORIGINS`, sliding-window rate limiter, and structured JSON request logging with `X-Request-ID`.
- **UPSpotify Design System (`DESIGN.md`):** *"Salesian Night & Vinyl Gold"* (dark) and *"Warm Paper & UPS Cobalt"* (light) tokens, interactive ML mode switch, *"Why it matches"* similarity breakdown bars, and audio clip upload button in Search.
- **Live Subtle i18n:** Single ghost `#language-toggle` (`ES`/`EN`) in `Topbar.astro` switching language instantaneously without reloading the page or interrupting playback.

### Fixed
- Fixed `NameError: name 'frase' is not defined` in `services/api/app/main.py` lexical fallback search.
- Fixed $O(N)$ `song_by_id()` scan in `services/api/app/player_api.py` to use $O(1)$ `STATE["by_id"]` lookup.
- Fixed N+1 MongoDB Atlas queries and multi-seed score normalization in `recommend_songs()` (`services/api/app/main.py`).
- Fixed empty lyric snippets on semantic/cross-lingual results in `snippet_for()` (`services/api/app/player_api.py`) with accent folding and clean-line fallback.
- Parallelized dual-task query embeddings (`_query_vectors`) with LRU/TTL caching and parallelized `course_search` recommendation calls.
- Fixed deterministic vocabulary/document ordering in `services/local-indexer/core.py`.
- Translated all remaining English literals across `views.ts`, `Theater.astro`, `MiniPlayer.astro`, `CardTemplates.astro`, `PlayerBar.astro`, `LyricsPanel.astro`, `QueueDrawer.astro`, and generated playlists (`i18n_key`), and fixed dynamic language updates in `dictation.ts`.
- Unified `#/videos` with `#/library/videos`, removed duplicate mobile language `<select>` and nested `QueueDrawer` header, and removed zeroed stats and duplicate `<h1>` in `#/discover`.

### Removed / Consolidated
- Pruned 22 legacy prototype scripts and dumped JSON/NPY artifacts from `scripts/`, plus `docs/report/DIAGRAM_PROMPT.md`, `opencode.json`, `AGENTS.md`, `skills/lirify-playlist-indexer/`, `docs/report/code/core_indexing.py`, and obsolete `LlamaEmbedder` / `/stream` / `/proxy` server paths (returning `410 Gone`).
- Consolidated 4 `docker-compose*.yml` files into a single `docker-compose.yml` using Compose `profiles`, plus a root `Makefile`.
- Consolidated `SCORING.md`, `QUERY_EMBEDDINGS.md`, and `MONGODB_SCHEMA.md` into `docs/ARCHITECTURE.md`, and `infra/BOOTSTRAP.md` into `docs/DEPLOYMENT.md`.

### Documentation & Report
- Updated `docs/report/informe.tex` (Springer LNCS, 222-word abstract, Universidad Politécnica Salesiana affiliation) to document the full UPSpotify system (indexing, TF-IDF cosine, Qwen3 + 3 disjoint recommendations, Web Speech + Whisper, and evaluation), fixed `babel` `es-tabla` captioning, unified 9 lyrics providers, corrected Algorithms 2 & 3, added Radford et al. (2023) Whisper citation in `referencias.bib`, and organized style files into `docs/report/styles/`.
