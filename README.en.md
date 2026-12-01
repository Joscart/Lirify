🌐 [Español](README.md) | **English**

# UPSpotify

A lyrics-first music search and recommendation web application. Public YouTube and YouTube Music playlists or individual tracks are scraped, lyrics are resolved across 9 providers, tracks with lyrics are kept (any language), and the result powers dual-engine search (**classical TF-IDF cosine** + **Qwen3-Embedding-0.6B**), 3 strictly disjoint recommendations per result, synced LRC lyrics, and voice search.

| Stack | Services | Role |
| --- | --- | --- |
| **Cloud serving** | `astro-webui`, `go-webui`, `python-backend` | Serve committed songs, sparse TF-IDF search, Qwen3 semantic search, safe single-track cloud import, and Whisper transcription. |
| **Local indexing** | `local-indexer` + `local-ui` | `core.py` pipeline: scrape → LRC cleanup & 11-language NLP → Qwen3-Embedding-0.6B (GPU/CPU) → MongoDB Atlas + Qdrant Cloud. |

## Documentation & Academic Report

- **Academic Report (Springer LNCS, PDF & LaTeX):** [`informe/informe.pdf`](informe/informe.pdf) · [`informe/informe.tex`](informe/informe.tex)
- **Architecture, Scoring, Query Embeddings & Schema:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Deployment & Bootstrap:** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- **Domain Migration Guide:** [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)
- **Design System:** [`DESIGN.md`](DESIGN.md)
- **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)

## Interface Screenshots

### Lyrics Search (Top 10, matched snippets, and disjoint recommendations)
![Lyrics search in UPSpotify](docs/screenshots/search-tfidf.png)

### Player with Synced Lyrics & Theater Mode
![Player and synced lyrics in UPSpotify](docs/screenshots/player-lyrics.png)

### Single-Track & Playlist Import from YouTube / YouTube Music
![Track import in UPSpotify](docs/screenshots/import-track.png)

## Repository Layout

```text
Lirify/
├── README.md                 # Main documentation (Spanish)
├── README.en.md              # English documentation
├── CHANGELOG.md
├── DESIGN.md                 # UPSpotify "Salesian Night & Vinyl Gold" tokens & rules
├── Makefile                  # Short commands: make up, make test, make build-web
├── docker-compose.yml        # Unified Compose with profiles: local-db, indexer, gpu, public
├── informe/                  # Springer LNCS report (informe.pdf, informe.tex, referencias.bib, figures/)
├── proto/lirify.proto        # Single gRPC contract (Python / Go / TypeScript)
├── services/
│   ├── api/                  # FastAPI + gRPC serving (tfidf_engine.py, main.py, cloud_import.py)
│   ├── web/                  # Astro SSR UI (live ES/EN i18n, Web Speech + Whisper)
│   ├── local-indexer/        # Ingestion + core.py + GPU batch embedding
│   └── go-ui/                # Go operational dashboard
├── infra/                    # Terraform (Cloud Run, Artifact Registry, secrets, domains) + mongo/init.js
├── scripts/                  # gen_proto.sh, eval_retrieval.py, check_domains.sh, scripts/local/*
└── docs/
    ├── ARCHITECTURE.md
    ├── DEPLOYMENT.md
    ├── DOMAIN_MIGRATION.md
    └── screenshots/          # Web UI screenshots
```

## Quick Start (3 Steps)

1. **Configure environment:**
   ```bash
   cp .env.example .env
   ```
2. **Start the serving stack:**
   ```bash
   # Cloud databases (Atlas + Qdrant Cloud):
   docker compose up -d --build
   # Or containerised local MongoDB + Qdrant:
   docker compose --profile local-db up -d --build
   ```
3. **Open UPSpotify:**
   - **Web Player:** `http://localhost:4321`
   - **Read-only Dashboard:** `http://localhost:8080`
   - **API Docs:** `http://localhost:8000/docs`

### Optional: Local GPU/CPU Indexer
```bash
docker compose --profile indexer up -d --build       # CPU
docker compose --profile gpu up -d --build           # NVIDIA GPU
```
Local Dashboard with indexing controls: `http://localhost:8090`.

## Key Features

- **Dual ML Retrieval (`mode=auto|llm|tfidf`):** Switch live between **Qwen3-Embedding-0.6B** (1024-dim semantic cosine via Qdrant + Cloudflare Workers AI) and the **sparse TF-IDF vector-space model** (`tfidf_engine.py`).
- **Explainable Scoring & Disjoint Recommendations:** `0.85 · lyrics + 0.10 · title + 0.05 · artist` with an interactive *"Why it matches"* breakdown, guaranteed lyric snippets, and 3 strictly disjoint recommendations per result.
- **Voice Search:** Browser Web Speech API dictation + `POST /api/player/transcribe` (Cloudflare Workers AI Whisper) for audio clips.
- **Safe Single-Track & Playlist Import:** Accepts both single YouTube/YouTube Music song URLs and playlists. Cloud imports enforce $O(1)$ deduplication, concurrency limits, per-IP rate limiting, daily cap, and optional Turnstile verification.
- **Security & Observability:** SSR proxy path-traversal allowlist, CSP/HSTS/Permissions-Policy headers, configurable CORS, and structured JSON logs with `X-Request-ID`.

## Verify

```bash
python3 -m py_compile services/api/app/*.py services/local-indexer/*.py scripts/eval_retrieval.py
PYTHONPATH=services/api/app python3 -m unittest discover -s services/api/tests -p 'test_*.py' -v
(cd services/web && npm run build)
PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py
```
