🌐 [Español](README.md) | **English**

# 🎵 UPSpotify — Multilingual Lyrics Search & Music Recommendation Engine

[![Astro](https://img.shields.io/badge/Astro-7.4-BC52EE?style=for-the-badge&logo=astro&logoColor=white)](https://astro.build/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-Workspace-DE5FE9?style=for-the-badge&logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![pnpm](https://img.shields.io/badge/pnpm-10.28-F69220?style=for-the-badge&logo=pnpm&logoColor=white)](https://pnpm.io/)
[![Qdrant](https://img.shields.io/badge/Qdrant-1024d%20HNSW-DC244C?style=for-the-badge)](https://qdrant.tech/)
[![MongoDB Atlas](https://img.shields.io/badge/MongoDB-Atlas-47A248?style=for-the-badge&logo=mongodb&logoColor=white)](https://www.mongodb.com/)
[![LaTeX](https://img.shields.io/badge/LaTeX-Springer%20LNCS-008080?style=for-the-badge&logo=latex&logoColor=white)](informe/informe.pdf)
![License](https://img.shields.io/badge/License-UPS%20Academic-blue?style=for-the-badge)

---

## 📌 Overview

**UPSpotify** is a web-based music information retrieval and recommendation platform centered on multilingual lyrical content, developed for the **Computer Science Engineering** program at **Universidad Politécnica Salesiana (UPS)** (Ecuador).

It enables searching songs via literal lyric fragments, semantic paraphrases, cross-lingual queries, or voice dictation (Web Speech API + Whisper), returning a **Top 10** ranked by cosine similarity, highlighted lyric snippets, **3 strictly disjoint recommendations** per result, and gapless persistent YouTube playback with karaoke-synced lyrics (featuring per-song editable sync offsets). It also supports importing individual tracks from **YouTube, YouTube Music, Spotify, SoundCloud, Apple Music, and Deezer** (resolving external track URLs to YouTube with a direct YouTube search fallback if no automatic match is found), even when no public lyrics exist (`metadata_only`).

---

## 📄 Scientific Paper & Live Demo

* 🌐 **[Open Live UPSpotify Deployment](https://upspotify-grupo935.joscart.win)**
* 📥 **[Download Scientific Paper — Springer LNCS v2.25 (PDF)](informe/informe.pdf)**
* 📝 **[LaTeX Source of the Paper](informe/informe.tex)**

---

## 🎯 Objectives

### General Objective
Design and implement a multilingual lyrics-based music retrieval and recommendation engine combining classical sparse TF–IDF vector-space scoring with dense language-model embeddings in a decoupled low-latency architecture.

### Specific Objectives
1. **Multilingual catalog construction**: Ingest YouTube tracks and nine external lyrics providers with LRC cleanup, per-line language detection, and VRAM-resilient SHA-256 SQLite caching.
2. **Selectable dual engine**: Run an in-memory sparse TF–IDF index ($\approx 15\text{ MiB}$) alongside semantic retrieval using `Qwen3-Embedding-0.6B` (1024 dimensions) and dual-instruction max fusion on Qdrant Cloud.
3. **Disjoint recommendations & UX**: Guarantee 3 disjoint recommendations from the *Top 10* per result, gapless persistent YouTube playback across minimize/expand, and per-song editable numeric lyric sync offsets.
4. **Quality & Continuous Integration**: Automate Python unit tests (`uv`), `pnpm` + Playwright E2E checks, Go vet/build, and Docker image builds via GitHub Actions.

---

## 📂 Repository Structure

```text
Lirify/
├── .github/workflows/
│   ├── quality.yml               # Full CI: uv (API/Indexer), Go UI, pnpm/Playwright, and Docker
│   └── deploy.yml                # Automated Google Cloud Run deployment
├── docs/
│   ├── screenshots/              # Real UI screenshots (search, player, import)
│   ├── ARCHITECTURE.md           # Architecture & database schema notes
│   ├── DEPLOYMENT.md             # GCP + Terraform deployment guide
│   └── DOMAIN_MIGRATION.md       # Step-by-step domain migration guide
├── informe/
│   ├── figures/                  # Vector TikZ/PGFPlots figures (fig01..fig05)
│   ├── informe.tex               # Official Springer LNCS v2.25 paper source
│   ├── informe.pdf               # Compiled 12-page PDF paper
│   └── referencias.bib           # Verified bibliography
├── infra/                        # Infrastructure as Code (Terraform for Cloud Run)
├── proto/lirify.proto            # Shared gRPC contract across services
├── scripts/
│   └── eval_retrieval.py         # Reproducible TF-IDF benchmark + --from-mongo catalog check
├── services/
│   ├── api/                      # FastAPI + gRPC + Caddy h2c backend (managed with uv)
│   ├── web/                      # Astro SSR + TypeScript frontend (managed with pnpm)
│   ├── go-ui/                    # Operational Go 1.22 + gRPC dashboard
│   └── local-indexer/            # GPU/CPU ingestion + Qwen3 + Mongo/Qdrant (uv)
├── pyproject.toml                # uv workspace, Ruff, and Pytest configuration
├── docker-compose.yml            # Full local stack orchestration
└── README.en.md
```

---

## 📑 Table of Contents

1. [System Architecture](#system-architecture)
2. [Interface Screenshots](#interface-screenshots)
3. [Machine Learning Engine & Formulation](#machine-learning-engine--formulation)
4. [Experimental Results & Benchmark](#experimental-results--benchmark)
5. [REST & gRPC API Reference](#rest--grpc-api-reference)
6. [Environment Variables](#environment-variables)
7. [Quick Start with Docker Desktop](#quick-start-with-docker-desktop)
8. [Local Development with uv & pnpm](#local-development-with-uv--pnpm)
9. [Verification, CI & Automated Tests](#verification-ci--automated-tests)
10. [Authors & License](#authors--license)

---

## System Architecture

UPSpotify decouples GPU-intensive indexing from the stateless cloud serving layer via a monotonic revision counter (`index_stats.revision`) and a single gRPC contract ([`proto/lirify.proto`](proto/lirify.proto)):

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
    QDR[("Qdrant Cloud\n1024d HNSW")]
  end

  subgraph CloudRun["Public Serving Layer (Google Cloud Run / Docker)"]
    API["python-backend\nFastAPI + gRPC (:8000 / :50051)"]
    WEB["astro-webui\nSSR + YouTube IFrame (:4321)"]
    GOUI["go-webui\nRead-only Dashboard (:8080)"]
    CF["Cloudflare Workers AI\nQwen3-0.6B + Whisper"]
    API <-->|gRPC / REST| WEB
    API <-->|gRPC| GOUI
    API <--> CF
  end

  LI -->|200-song batches| MDB
  LI -->|1024d vectors| QDR
  MDB -->|hydrate on revision bump| API
  QDR -->|cosine k-NN| API
```

| Service | Stack | Local Port | Responsibility |
| --- | --- | --- | --- |
| `astro-webui` | Astro 7 SSR + TypeScript (`pnpm`) | `4321` | UPSpotify web UI (*Salesian Night & Vinyl Gold*), live ES/EN i18n, voice dictation, gapless persistent YouTube IFrame player, and per-song editable numeric lyric sync offsets in both the side lyrics panel and Theater mode. |
| `python-backend` | FastAPI + gRPC + Caddy h2c (`uv`) | `8000` / `50051` | In-memory sparse TF-IDF index (`tfidf_engine.py`), Qwen3 semantic search, `/api/player/course-search`, safe single-track import (with or without public lyrics), and Whisper inference. |
| `go-webui` | Go 1.22 + gRPC | `8080` / `8090` | Read-only operational dashboard with IAM on Cloud Run. In Compose, the serving dashboard is on `8080` and indexer controls are on `8090`. |
| `local-indexer` | Python + PyTorch CPU/CUDA + `yt-dlp` (`uv`) | `8082` / `50052` | YouTube + 9-provider lyrics extraction, 11-language NLP (Snowball + *lingua*), `fp16` Qwen3 embeddings, and configurable publication batches of 200 tracks by default. |

---

## Interface Screenshots

### 1. Lyric Search (Top 10, Highlighted Snippets & TF-IDF / LLM Toggle)
![Lyric search in UPSpotify](docs/screenshots/search-tfidf.png)

### 2. Persistent Player with Synced Karaoke Lyrics & Per-Song Offset
![Player and synced lyrics in UPSpotify](docs/screenshots/player-lyrics.png)

### 3. Single-Track & Playlist Import from YouTube / YouTube Music
![Track import in UPSpotify](docs/screenshots/import-track.png)

---

## Machine Learning Engine & Formulation

UPSpotify provides a **real-time selectable dual engine** (`mode=auto|llm|tfidf`):

1. **Classical Sparse TF-IDF Vector Space (`services/api/app/tfidf_engine.py`):**
   - NFKD accent folding, LRC timestamp stripping `[mm:ss.xx]`, and ES/EN stopword filtering (with automatic fallback to title and artist tokens for lyrics-less tracks).
   - Sublinear TF and smoothed IDF with $L_2$ normalization:
     $$w_{t,d} = \big(1 + \log_{10} f_{t,d}\big) \cdot \left(\log_{10}\frac{N+1}{\mathrm{df}_t + 1} + 1\right), \qquad \cos(\mathbf{q}, \mathbf{d}) = \frac{\mathbf{q}\cdot\mathbf{d}}{\|\mathbf{q}\|_2 \|\mathbf{d}\|_2}$$
   - Uses $\approx 15\text{ MiB}$ RAM for $7\,651$ tracks with zero external ML inference dependencies.
2. **Neural Semantic Retrieval (`Qwen3-Embedding-0.6B` + Qdrant HNSW):**
   - **1024-dimensional** dense vectors stored unprefixed for documents; queries are encoded in parallel with two asymmetric instructions (*lyric snippet* and *ranking relevance*) on Cloudflare Workers AI and fused via `max`.
3. **Multi-Field Scoring & Disjoint Recommendations:**
   $$\mathrm{score}(q, s) = 0{,}85\,\cos(E(q), E(s)) + 0{,}10\,J(T(q), T(\text{title}_s)) + 0{,}05\,J(T(q), T(\text{artist}_s))$$
   For each $r_k \in \mathcal{T}_{10}$, candidates with $R_k \cap \mathcal{T}_{10} = \emptyset$ are filtered to return up to 3 disjoint recommendations plus the best matching lyric line.
4. **Voice Input:** Continuous browser dictation (Web Speech API) backed by server-side **Whisper** (`@cf/openai/whisper`) at `POST /api/player/transcribe`.

---

## Experimental Results & Benchmark

[`scripts/eval_retrieval.py`](scripts/eval_retrieval.py) provides a reproducible correctness and latency verification suite over **40 tracks across 5 languages** (Spanish, English, Korean, French, Portuguese) and **35 annotated queries** (plus `--from-mongo` to inspect the live Atlas catalog):

| Category ($n$) | Hit@1 | Hit@10 | MRR@10 [95% CI] | NDCG@10 [95% CI] | Latency $p_{50}$ | Latency $p_{95}$ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Literal / partial (20) | 1.0000 | 1.0000 | 1.0000 [1.00, 1.00] | 1.0000 [1.00, 1.00] | 0.028 ms | 0.038 ms |
| Title / artist (10) | 1.0000 | 1.0000 | 1.0000 [1.00, 1.00] | 1.0000 [1.00, 1.00] | 0.023 ms | 0.035 ms |
| Paraphrase (5) | 0.2000 | 0.2000 | 0.2000 [0.00, 0.60] | 0.1226 [0.00, 0.37] | 0.033 ms | 0.044 ms |
| **Overall TF-IDF (35)** | **0.8857** | **0.8857** | **0.8857 [0.77, 0.97]** | **0.8747 [0.75, 0.97]** | **0.029 ms** | **0.041 ms** |

Ranking metrics are deterministic; latencies come from one reference run and vary with hardware and load.

- **Qwen3-Embedding-0.6B (live 7,651-track catalog):** dual-instruction max fusion raised $\mathrm{MRR}$ from `0.29` to `0.79` and reduced mean rank from `11.71` to `3.29`.
- **GPU Indexing (RTX 2050, 4 GiB VRAM):** `5.90 tracks/s` cold throughput (`1.67 GiB` peak VRAM) and continuous publication of `4,943` tracks across 27 batches of 200.

---

## REST & gRPC API Reference

| Method & Path | Service | Description |
| --- | --- | --- |
| `GET /health` | `api` | Engine status, `revision`, indexed song count, and active embedding backend. |
| `GET /api/player/bootstrap` | `web` / `api` | Initial catalog, auto-generated language/artist playlists, and library stats. |
| `GET /api/player/course-search?q=...&mode=auto\|llm\|tfidf` | `web` / `api` | Main search endpoint: Top 10, highlighted snippets, similarity breakdown, and 3 disjoint recommendations. |
| `GET /api/player/track/{video_id}/lyrics` | `web` / `api` | Line-by-line synced LRC lyrics (with on-demand enrichment). |
| `POST /api/player/import` | `web` / `api` | Imports a single track from YouTube, YouTube Music, Spotify, SoundCloud, Apple Music, or Deezer (even without public lyrics as `metadata_only`), returning a direct YouTube search fallback if no automatic match is found; queues YouTube playlists on the local indexer. |
| `POST /api/player/transcribe` | `web` / `api` | Transcribes an audio clip (up to 5 MB) via Cloudflare Workers AI Whisper. |
| `gRPC Search / Recommend / GetTrack / MatrixPreview` | `api:50051` | High-performance gRPC contract shared by `astro-webui` and `go-webui`. |

---

## Environment Variables

Copy `.env.example` to `.env` and configure for your environment:

| Variable | Default (local) | Description |
| --- | --- | --- |
| `MONGODB_URI` | `mongodb://lirify:...@mongo:27017/lirify` | MongoDB Atlas or local container connection string. |
| `QDRANT_URL` / `QDRANT_API_KEY` | `http://qdrant:6333` / empty | Qdrant Cloud or local container endpoint and API key. |
| `CLOUD_SINGLE_IMPORT` | `true` | Enables public single-track import with $O(1)$ deduplication, daily quota, and per-IP rate limiting. |
| `CF_ACCOUNT_ID` / `CF_API_TOKEN` | empty | Cloudflare Workers AI credentials for query Qwen3 embeddings and Whisper transcription. |
| `CORS_ORIGINS` | `https://upspotify-grupo935.joscart.win,...` | Allowed origins in `python-backend`. |
| `WEB_DOMAIN` / `LIRIFY_DOMAIN` | `upspotify-grupo935.joscart.win` | Public domain of the web player (see [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)). |

---

## Quick Start with Docker Desktop

From the repository root, create `.env` with the sample local settings if
the file does not exist. The commands use Bash.

```bash
test -f .env || cp .env.example .env
docker compose --profile local-db up -d --build
```

Open the player at `http://127.0.0.1:4321`, the dashboard at
`http://127.0.0.1:8080`, Swagger at `http://127.0.0.1:8000/docs`, and Qdrant
at `http://127.0.0.1:6333/dashboard`. With Atlas and Qdrant Cloud configured
in `.env`, you can run `docker compose up -d --build`.

To add an indexer to the local database setup, choose one profile.

```bash
docker compose --profile local-db --profile indexer up -d --build  # CPU
docker compose --profile local-db --profile gpu up -d --build      # NVIDIA CUDA
```

The indexer dashboard is at `http://127.0.0.1:8090`. Its HTTP admin and gRPC
ports are published locally on 8082 and 50052. To send player imports to the
indexer, set `LOCAL_INDEXER_TARGET=local-indexer:50051` for CPU or
`LOCAL_INDEXER_TARGET=local-indexer-gpu:50051` for GPU.

These commands rebuild the API, web, and dashboard in a running local stack while
preserving the MongoDB and Qdrant containers and volumes.

```bash
docker compose --profile local-db build api web go-ui
docker compose --profile local-db up -d --no-deps --no-build --wait api
docker compose --profile local-db up -d --no-deps --no-build --wait web go-ui
```

`http://127.0.0.1:8000/health` checks that the API responds.
`http://127.0.0.1:8000/readyz` checks the catalogue and gRPC, and
`http://127.0.0.1:8080/readyz` checks the dashboard's connection to the API.
The Cloud Run dashboard requires IAM access.
[Deployment runbook](docs/DEPLOYMENT.md).

---

## Local Development with `uv` & `pnpm`

Use Python 3.11 for tests and Node.js 24 with pnpm 10.28.2 for the web app.
Install from the same dependency files used by CI.

```bash
uv venv --python 3.11 .venv
uv pip sync --python .venv/bin/python services/api/requirements.txt scripts/requirements-ci.txt
(cd services/web && pnpm install --frozen-lockfile)
```

In Git Bash on Windows, use `.venv/Scripts/python.exe` to install dependencies
and `source .venv/Scripts/activate` to activate the environment.

With the local API running, serve the development web app on port 4322
while Docker uses 4321.

```bash
cd services/web
PYTHON_BACKEND_URL=http://127.0.0.1:8000 GRPC_TARGET=127.0.0.1:50051 \
  GRPC_INSECURE=true pnpm run dev --port 4322
```

---

## Verification, CI & Automated Tests

From the repository root, activate the Python environment created above and
run the checks.

```bash
source .venv/bin/activate
PYTHONPATH=services/api/app python -m unittest discover -s services/api/tests -v
python -c "from nltk import download; assert download('stopwords', quiet=True, raise_on_error=True)"
(cd services/local-indexer && python -m unittest discover -s tests -v)
(cd services/web && pnpm run check && pnpm run build)
python services/web/tests/browser_search.py --smoke-only
PYTHONPATH=services/api/app python scripts/eval_retrieval.py
```

The Astro → gRPC → API smoke test starts servers on available loopback
ports and uses a synthetic catalogue. To run the Chromium checks as well,
install the browser with `python -m playwright install chromium` and run
the script without `--smoke-only`.
[CI workflow](.github/workflows/quality.yml) · [Separate Qwen3 evaluation](docs/DEPLOYMENT.md#109-evaluate-tf-idf-and-qwen3-separately).

---

## Authors & License

This project was collaboratively developed by:

* **Andrés Sebastián Castro Montenegro** (`acastrom4@est.ups.edu.ec`) — [@andyscar0309-sketch](https://github.com/andyscar0309-sketch)
* **David Alejandro Cruz Palacios** (`dcruzp5@est.ups.edu.ec`) — [@aledash3](https://github.com/aledash3)
* **Elvis Paúl García Acevedo** (`egarciaa5@est.ups.edu.ec`) — [@P1RULA1S](https://github.com/P1RULA1S)
* **José Esteban Guallasamín Cevallos** (`jguallasaminc@est.ups.edu.ec`) — [@Joscart](https://github.com/Joscart)
* **Naim Andre Michelena Andrade** (`nmichelena@est.ups.edu.ec`) — [@Andrexzx](https://github.com/Andrexzx)

**Computer Science Engineering** — Faculty of Engineering  
**Universidad Politécnica Salesiana (UPS)** — Ecuador

### Additional Documentation
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) · [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md) · [`DESIGN.md`](DESIGN.md) · [`CHANGELOG.md`](CHANGELOG.md)

### Academic License
This project was developed exclusively for **academic, educational, and research purposes** at **Universidad Politécnica Salesiana (UPS)**.
