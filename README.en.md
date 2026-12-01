🌐 [Español](README.md) | **English**

# UPSpotify — Multilingual Lyrics-First Music Search & Recommendation Engine

**UPSpotify** is an intelligent web-based music retrieval and recommendation platform driven by multilingual lyric content. It supports searching by partial lyric snippets, semantic descriptions, cross-lingual queries, or voice dictation, returning a cosine-ranked **Top 10**, highlighted lyric snippets, **3 strictly disjoint recommendations** per result, and integrated playback with synced karaoke lyrics.

---

## Table of Contents

1. [System Architecture](#system-architecture)
2. [Interface Screenshots](#interface-screenshots)
3. [Machine Learning Engine & Mathematical Formulation](#machine-learning-engine--mathematical-formulation)
4. [Experimental Results & Benchmark](#experimental-results--benchmark)
5. [REST & gRPC API Reference](#rest--grpc-api-reference)
6. [Environment Variables](#environment-variables)
7. [Quick Start with Docker Desktop](#quick-start-with-docker-desktop)
8. [Local Indexing (GPU / CPU)](#local-indexing-gpu--cpu)
9. [Documentation, Report & Authors](#documentation-report--authors)

---

## System Architecture

UPSpotify decouples GPU-intensive batch indexing from stateless cloud serving through a monotonic revision counter (`index_stats.revision`) and a single gRPC contract ([`proto/lirify.proto`](proto/lirify.proto)):

```mermaid
flowchart LR
  subgraph Local["Local Indexing Workstation (GPU / CPU)"]
    LI["local-indexer (core.py + ingest.py)"]
    LUI["local-ui (Go :8090)"]
    SQL["SHA-256 SQLite Cache"]
    LUI -->|gRPC| LI
    LI <--> SQL
  end

  subgraph CloudDB["Managed Stores"]
    MDB[("MongoDB Atlas\nsongs + index_stats")]
    QDR[("Qdrant Cloud\n1024-dim HNSW")]
  end

  subgraph CloudRun["Public Serving (Google Cloud Run / Docker)"]
    API["python-backend\nFastAPI + gRPC (:8000 / :50051)"]
    WEB["astro-webui\nSSR + YouTube IFrame (:4321)"]
    GOUI["go-webui\nRead-only Dashboard (:8080)"]
    CF["Cloudflare Workers AI\nQwen3-0.6B + Whisper"]
    API <-->|gRPC / REST| WEB
    API <-->|gRPC| GOUI
    API <--> CF
  end

  LI -->|200-song batches| MDB
  LI -->|1024-dim vectors| QDR
  MDB -->|hydrates on revision bump| API
  QDR -->|cosine k-NN| API
```

| Service | Stack | Local Port | Role |
| --- | --- | --- | --- |
| `astro-webui` | Astro SSR + TypeScript | `4321` | UPSpotify web UI (*Salesian Night & Vinyl Gold*), live ES/EN i18n, voice dictation, hardened SSR proxy, and persistent YouTube IFrame player. |
| `python-backend` | FastAPI + gRPC + Caddy h2c | `8000` / `50051` | In-memory sparse TF-IDF index (`tfidf_engine.py`), Qwen3 semantic search, `/api/player/course-search`, safe single-track import, and Whisper transcription. |
| `go-webui` | Go 1.22 + gRPC | `8080` / `8090` | Read-only operational dashboard in production (`8080`) or local indexer job controller (`8090`). |
| `local-indexer` | Python + PyTorch CUDA + `yt-dlp` | `8082` / `50052` | YouTube scraping + 9 lyrics providers, 11-language NLP (Snowball + *lingua*), `fp16` Qwen3 embeddings, and 200-track batch publishing. |

---

## Interface Screenshots

### 1. Lyrics Search (Top 10, matched snippets & TF-IDF / LLM mode switch)
![Lyrics search in UPSpotify](docs/screenshots/search-tfidf.png)

### 2. Persistent Player with Synced Karaoke Lyrics
![Player and synced lyrics in UPSpotify](docs/screenshots/player-lyrics.png)

### 3. Single-Track & Playlist Import from YouTube / YouTube Music
![Track import in UPSpotify](docs/screenshots/import-track.png)

---

## Machine Learning Engine & Mathematical Formulation

UPSpotify provides a **live-switchable dual retrieval engine** (`mode=auto|llm|tfidf`):

1. **Classical Sparse TF-IDF Vector-Space Model (`services/api/app/tfidf_engine.py`):**
   - NFKD accent folding, LRC timestamp stripping `[mm:ss.xx]`, and ES/EN stopword filtering.
   - Sublinear term frequency, smoothed IDF, and $L_2$-normalized cosine similarity:
     $$w_{t,d} = \big(1 + \log_{10} f_{t,d}\big) \cdot \left(\log_{10}\frac{N+1}{\mathrm{df}_t + 1} + 1\right), \qquad \cos(\mathbf{q}, \mathbf{d}) = \frac{\mathbf{q}\cdot\mathbf{d}}{\|\mathbf{q}\|_2 \|\mathbf{d}\|_2}$$
   - Uses only $\approx 15\text{ MiB}$ RAM for $7\,651$ songs with zero external ML dependencies.
2. **Dense Neural Semantic Engine (`Qwen3-Embedding-0.6B` + Qdrant HNSW):**
   - **1024-dimensional** document vectors stored unprefixed; queries are encoded in parallel via Cloudflare Workers AI using two asymmetric instructions (*lyric snippet* and *ranked relevance*) and fused by `max`.
3. **Multi-Field Scoring & Disjoint Recommendations:**
   $$\mathrm{score}(q, s) = 0{,}85\,\cos(E(q), E(s)) + 0{,}10\,J(T(q), T(\text{title}_s)) + 0{,}05\,J(T(q), T(\text{artist}_s))$$
   For every result $r_k \in \mathcal{T}_{10}$, candidate recommendations are filtered with $R_k \cap \mathcal{T}_{10} = \emptyset$, returning up to 3 disjoint tracks alongside the best matching lyric snippet.
4. **Voice Search:** Continuous browser dictation (Web Speech API) plus server-side **Whisper** (`@cf/openai/whisper`) at `POST /api/player/transcribe`.

---

## Experimental Results & Benchmark

The repository includes a reproducible benchmark in [`scripts/eval_retrieval.py`](scripts/eval_retrieval.py) over a **40-song 5-language corpus** (Spanish, English, Korean, French, Portuguese) and **35 annotated queries**:

| Category ($n$) | Hit@1 | Hit@10 | MRR@10 [95% CI] | NDCG@10 [95% CI] | Latency $p_{50}$ | Latency $p_{95}$ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Literal / partial (20) | 1.0000 | 1.0000 | 1.0000 [1.00, 1.00] | 1.0000 [1.00, 1.00] | 0.022 ms | 0.029 ms |
| Title / artist (10) | 1.0000 | 1.0000 | 1.0000 [1.00, 1.00] | 1.0000 [1.00, 1.00] | 0.019 ms | 0.029 ms |
| Cross-lingual (5) | 0.2000 | 0.2000 | 0.2000 [0.00, 0.60] | 0.1226 [0.00, 0.37] | 0.025 ms | 0.039 ms |
| **Overall TF-IDF (35)** | **0.8857** | **0.8857** | **0.8857 [0.77, 0.97]** | **0.8747 [0.75, 0.97]** | **0.022 ms** | **0.030 ms** |

- **Qwen3-Embedding-0.6B (live 7,651-track catalogue):** dual-instruction fusion raised `MRR` from `0.29` to `0.79` and lowered mean relevant rank from `11.71` to `3.29`.
- **GPU Indexing (RTX 2050, 4 GiB VRAM):** `5.90 songs/s` cold encoding (`1.67 GiB` peak VRAM) and continuous publishing of `4,943` songs across 27 batches of 200 tracks.

---

## REST & gRPC API Reference

| Method & Route | Service | Description |
| --- | --- | --- |
| `GET /health` | `api` | Engine status, `revision`, indexed song count, and active query embedding provider. |
| `GET /api/player/bootstrap` | `web` / `api` | Initial catalogue, language/artist playlists, and library stats. |
| `GET /api/player/course-search?q=...&mode=auto\|llm\|tfidf` | `web` / `api` | Primary search: Top 10, matched snippets, similarity breakdown, and 3 disjoint recommendations. |
| `GET /api/player/track/{video_id}/lyrics` | `web` / `api` | Line-by-line synced LRC lyrics (or on-demand enrichment). |
| `POST /api/player/import` | `web` / `api` | Imports an individual YouTube / YouTube Music track (or queues a playlist when local indexer is attached). |
| `POST /api/player/transcribe` | `web` / `api` | Transcribes an audio clip (up to 5 MB) via Cloudflare Workers AI Whisper. |
| `gRPC Search / Recommend / GetTrack / MatrixPreview` | `api:50051` | High-throughput RPC contract shared by `astro-webui` and `go-webui`. |

---

## Environment Variables

Copy `.env.example` to `.env` and adjust for your environment:

| Variable | Local Default | Description |
| --- | --- | --- |
| `MONGODB_URI` | `mongodb://lirify:...@mongo:27017/lirify` | MongoDB Atlas or local container connection string. |
| `QDRANT_URL` / `QDRANT_API_KEY` | `http://qdrant:6333` / empty | Qdrant Cloud or local container endpoint and API key. |
| `CLOUD_SINGLE_IMPORT` | `true` | Enables web single-track import with $O(1)$ deduplication, daily quota, and per-IP rate limiting. |
| `CF_ACCOUNT_ID` / `CF_API_TOKEN` | empty | Cloudflare Workers AI credentials for Qwen3 query embeddings and Whisper transcription. |
| `CORS_ORIGINS` | `https://upspotify-grupo935.joscart.win,...` | Allowed origin allowlist on `python-backend`. |
| `WEB_DOMAIN` / `LIRIFY_DOMAIN` | `upspotify-grupo935.joscart.win` | Public web player hostname (see [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)). |

---

## Quick Start with Docker Desktop

1. **Configure environment:**
   ```bash
   cp .env.example .env
   ```
2. **Start the serving stack:**
   ```bash
   # With containerised local MongoDB + Qdrant:
   docker compose --profile local-db up -d --build

   # Or connected directly to MongoDB Atlas + Qdrant Cloud:
   docker compose up -d --build
   ```
3. **Open the services:**
   - **UPSpotify Web Player:** `http://localhost:4321`
   - **Go Operational Dashboard:** `http://localhost:8080`
   - **FastAPI Swagger Docs:** `http://localhost:8000/docs`
   - **Qdrant Dashboard:** `http://localhost:6333/dashboard`

---

## Local Indexing (GPU / CPU)

```bash
docker compose --profile indexer up -d --build   # CPU
docker compose --profile gpu up -d --build       # NVIDIA GPU (CUDA)
```
Local indexing control dashboard: `http://localhost:8090`.

---

## Verification & Automated Tests

```bash
python3 -m py_compile services/api/app/*.py services/local-indexer/*.py scripts/eval_retrieval.py
PYTHONPATH=services/api/app python3 -m unittest discover -s services/api/tests -p 'test_*.py' -v
(cd services/web && npm run build)
PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py
```

---

## Documentation, Report & Authors

- **Scientific Report (Springer LNCS v2.25):** [`informe/informe.pdf`](informe/informe.pdf) · [`informe/informe.tex`](informe/informe.tex)
- **Technical Architecture & Schema:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Cloud Deployment (GCP + Terraform):** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- **Domain Migration Guide:** [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)
- **Design System:** [`DESIGN.md`](DESIGN.md) · **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)

**Authors (Faculty of Engineering — Computer Science Engineering, Universidad Politécnica Salesiana, Ecuador):**
- Andrés Sebastián Castro Montenegro (`acastrom4@est.ups.edu.ec`)
- David Alejandro Cruz Palacios (`dcruzp5@est.ups.edu.ec`)
- Elvis Paul Garcia Acevedo (`egarciaa5@est.ups.edu.ec`)
- Jose Esteban Guallasamin Cevallos (`jguallasaminc@est.ups.edu.ec`)
- Naim Andre Michelena Andrade (`nmichelena@est.ups.edu.ec`)
