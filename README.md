🌐 **Español** | [English](README.en.md)

# 🎵 UPSpotify — Buscador y Recomendador Musical Inteligente por Letras

[![Astro](https://img.shields.io/badge/Astro-7.4-BC52EE?style=for-the-badge&logo=astro&logoColor=white)](https://astro.build/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-Workspace-DE5FE9?style=for-the-badge&logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![pnpm](https://img.shields.io/badge/pnpm-10.28-F69220?style=for-the-badge&logo=pnpm&logoColor=white)](https://pnpm.io/)
[![Qdrant](https://img.shields.io/badge/Qdrant-1024d%20HNSW-DC244C?style=for-the-badge)](https://qdrant.tech/)
[![MongoDB Atlas](https://img.shields.io/badge/MongoDB-Atlas-47A248?style=for-the-badge&logo=mongodb&logoColor=white)](https://www.mongodb.com/)
[![LaTeX](https://img.shields.io/badge/LaTeX-Springer%20LNCS-008080?style=for-the-badge&logo=latex&logoColor=white)](informe/informe.pdf)
![Licencia](https://img.shields.io/badge/Licencia-Acad%C3%A9mica%20UPS-blue?style=for-the-badge)

---

## 📌 Descripción General

**UPSpotify** es una plataforma web de recuperación de información y recomendación musical centrada en el contenido lírico multilingüe, desarrollada para la carrera de **Ingeniería en Ciencias de la Computación** de la **Universidad Politécnica Salesiana (UPS)** (Ecuador).

Permite buscar canciones mediante fragmentos literales de letra, paráfrasis semánticas, consultas bilingües o dictado por voz (Web Speech API + Whisper), devolviendo un **Top 10** ordenado por similitud coseno, fragmentos líricos resaltados, **3 recomendaciones estrictamente disjuntas** por cada resultado y reproducción integrada en YouTube sin cortes con letras karaoke sincronizadas (con desfase editable por canción). Además, permite importar pistas individuales desde **YouTube, YouTube Music, Spotify, SoundCloud, Apple Music y Deezer** (resolviendo enlaces externos a YouTube con respaldo directo de búsqueda si no hay coincidencia automática), incluso cuando no cuentan con letra pública (`metadata_only`).

---

## 📄 Artículo Científico y Demo en Vivo

* 🌐 **[Abrir UPSpotify en Producción](https://upspotify-grupo935.joscart.win)**
* 📥 **[Descargar Informe Científico — Springer LNCS v2.25 (PDF)](informe/informe.pdf)**
* 📝 **[Código Fuente LaTeX del Informe](informe/informe.tex)**

---

## 🎯 Objetivos

### Objetivo General
Diseñar e implementar un motor de recuperación y recomendación musical basado en letras multilingües, combinando el modelo vectorial clásico TF–IDF con representaciones densas de modelos de lenguaje en una arquitectura desacoplada de baja latencia.

### Objetivos Específicos
1. **Construcción de catálogo multilingüe**: Ingestar pistas de YouTube y nueve proveedores externos de letras con limpieza LRC, detección de idioma por línea y caché SQLite SHA-256 resistente a fallos de VRAM.
2. **Motor dual seleccionable**: Implementar en paralelo un índice TF–IDF disperso en RAM ($\approx 15\text{ MiB}$) y búsqueda semántica con `Qwen3-Embedding-0.6B` (1024 dimensiones) y fusión asimétrica de instrucciones en Qdrant Cloud.
3. **Recomendaciones disjuntas y experiencia de usuario**: Garantizar 3 recomendaciones disjuntas del *Top 10* por resultado, reproductor YouTube persistente sin cortes al minimizar, ajuste de sincronización por canción y entrada numérica directa.
4. **Calidad e integración continua**: Automatizar pruebas unitarias Python, compilación `pnpm` + Playwright E2E, compilación Go y verificación de imágenes Docker (`uv` + `pnpm`) mediante GitHub Actions.

---

## 📂 Estructura del Repositorio

```text
Lirify/
├── .github/workflows/
│   ├── quality.yml               # CI completo: uv (API/Indexer), Go UI, pnpm/Playwright y Docker
│   └── deploy.yml                # Despliegue automático a Google Cloud Run
├── docs/
│   ├── screenshots/              # Capturas reales de la interfaz (búsqueda, reproductor, importación)
│   ├── ARCHITECTURE.md           # Detalles de arquitectura y esquema de datos
│   ├── DEPLOYMENT.md             # Guía de despliegue en GCP + Terraform
│   └── DOMAIN_MIGRATION.md       # Guía paso a paso de migración de dominio
├── informe/
│   ├── figures/                  # Diagramas TikZ/PGFPlots vectoriales (fig01..fig05)
│   ├── informe.tex               # Artículo científico en plantilla oficial Springer LNCS v2.25
│   ├── informe.pdf               # Documento compilado (13 páginas)
│   └── referencias.bib           # Bibliografía verificada
├── infra/                        # Infraestructura como código (Terraform para Cloud Run)
├── proto/lirify.proto            # Contrato gRPC compartido entre servicios
├── scripts/
│   └── eval_retrieval.py         # Benchmark reproducible TF-IDF + inspección --from-mongo
├── services/
│   ├── api/                      # Backend FastAPI + gRPC + Caddy h2c (gestionado con uv)
│   ├── web/                      # Frontend Astro SSR + TypeScript (gestionado con pnpm)
│   ├── go-ui/                    # Panel operativo en Go 1.22 + gRPC
│   └── local-indexer/            # Ingesta local GPU/CPU + Qwen3 + Mongo/Qdrant (uv)
├── pyproject.toml                # Workspace uv, configuración Ruff y Pytest
├── docker-compose.yml            # Orquestación local completa
└── README.md
```

---

## 📑 Tabla de Contenidos

1. [Arquitectura del Sistema](#arquitectura-del-sistema)
2. [Capturas de la Interfaz](#capturas-de-la-interfaz)
3. [Motor de Machine Learning y Formulación](#motor-de-machine-learning-y-formulación)
4. [Resultados Experimentales y Benchmark](#resultados-experimentales-y-benchmark)
5. [Referencia de API REST y gRPC](#referencia-de-api-rest-y-grpc)
6. [Variables de Entorno](#variables-de-entorno)
7. [Inicio Rápido con Docker Desktop](#inicio-rápido-con-docker-desktop)
8. [Desarrollo Local con uv y pnpm](#desarrollo-local-con-uv-y-pnpm)
9. [Verificación, CI y Pruebas Automatizadas](#verificación-ci-y-pruebas-automatizadas)
10. [Autores y Licencia](#autores-y-licencia)

---

## Arquitectura del Sistema

UPSpotify desacopla la indexación intensiva por GPU del servicio web en producción mediante un contador monótono de revisión (`index_stats.revision`) y un contrato gRPC único ([`proto/lirify.proto`](proto/lirify.proto)):

```mermaid
flowchart LR
  subgraph Local["Estación de Indexación Local (GPU / CPU)"]
    LI["local-indexer (core.py + ingest.py)"]
    LUI["local-ui (Go :8090)"]
    SQL["Caché SQLite SHA-256"]
    LUI -->|gRPC| LI
    LI <--> SQL
  end

  subgraph CloudDB["Almacenes Gestionados"]
    MDB[("MongoDB Atlas\nsongs + index_stats")]
    QDR[("Qdrant Cloud\n1024 dims HNSW")]
  end

  subgraph CloudRun["Servicio Público (Google Cloud Run / Docker)"]
    API["python-backend\nFastAPI + gRPC (:8000 / :50051)"]
    WEB["astro-webui\nSSR + YouTube IFrame (:4321)"]
    GOUI["go-webui\nPanel solo lectura (:8080)"]
    CF["Cloudflare Workers AI\nQwen3-0.6B + Whisper"]
    API <-->|gRPC / REST| WEB
    API <-->|gRPC| GOUI
    API <--> CF
  end

  LI -->|lotes de 200| MDB
  LI -->|vectores 1024d| QDR
  MDB -->|hidrata al cambiar revision| API
  QDR -->|k-NN coseno| API
```

| Servicio | Tecnología | Puerto local | Responsabilidad |
| --- | --- | --- | --- |
| `astro-webui` | Astro 7 SSR + TypeScript (`pnpm`) | `4321` | Interfaz web UPSpotify (*Salesian Night & Vinyl Gold*), i18n ES/EN en vivo, dictado por voz, reproductor YouTube IFrame persistente sin cortes y desfase de letra por canción editable manualmente tanto en el panel lateral como en modo cine. |
| `python-backend` | FastAPI + gRPC + Caddy h2c (`uv`) | `8000` / `50051` | Índice TF-IDF disperso en RAM (`tfidf_engine.py`), búsqueda semántica Qwen3, `/api/player/course-search`, importación segura (con o sin letra pública) e inferencia Whisper. |
| `go-webui` | Go 1.22 + gRPC | `8080` / `8090` | Panel operativo de solo lectura con IAM en Cloud Run. En Compose, panel operativo en `8080` y control del indexador en `8090`. |
| `local-indexer` | Python + PyTorch CPU/CUDA + `yt-dlp` (`uv`) | `8082` / `50052` | Extracción de YouTube y 9 proveedores de letras, NLP en 11 idiomas (Snowball + *lingua*), embeddings Qwen3 en `fp16` y publicación por lotes de 200 pistas. |

---

## Capturas de la Interfaz

### 1. Búsqueda por letra (Top 10, fragmentos y selector TF-IDF / LLM)
![Búsqueda por letra en UPSpotify](docs/screenshots/search-tfidf.png)

### 2. Reproductor persistente con letras karaoke sincronizadas y ajuste por canción
![Reproductor y letra sincronizada en UPSpotify](docs/screenshots/player-lyrics.png)

### 3. Importación de canciones individuales y listas de YouTube / YouTube Music
![Importación de pistas en UPSpotify](docs/screenshots/import-track.png)

---

## Motor de Machine Learning y Formulación

UPSpotify implementa un **motor dual seleccionable** (`mode=auto|llm|tfidf`) desde la interfaz web:

1. **Modelo Vectorial Clásico TF-IDF Disperso (`services/api/app/tfidf_engine.py`):**
   - Plegado de acentos NFKD, limpieza de marcas temporales LRC `[mm:ss.xx]` y filtrado de palabras vacías en español e inglés (con respaldo automático a título y artista para pistas importadas sin letra).
   - Ponderación sublineal e inversa documental suavizada con normalización $L_2$:
     $$w_{t,d} = \big(1 + \log_{10} f_{t,d}\big) \cdot \left(\log_{10}\frac{N+1}{\mathrm{df}_t + 1} + 1\right), \qquad \cos(\mathbf{q}, \mathbf{d}) = \frac{\mathbf{q}\cdot\mathbf{d}}{\|\mathbf{q}\|_2 \|\mathbf{d}\|_2}$$
   - Ocupa $\approx 15\text{ MiB}$ en RAM para $7\,651$ canciones sin dependencias externas de ML.
2. **Modelo Semántico Neuronal (`Qwen3-Embedding-0.6B` + Qdrant HNSW):**
   - Vectores densos de **1024 dimensiones** almacenados sin prefijo para los documentos; en consulta se ejecutan en paralelo dos instrucciones asimétricas (*fragmento de letra* y *relevancia ordenada*) en Cloudflare Workers AI y se fusionan por máximo.
3. **Puntuación Multi-campo y Recomendaciones Disjuntas:**
   $$\mathrm{score}(q, s) = 0{,}85\,\cos(E(q), E(s)) + 0{,}10\,J(T(q), T(\text{título}_s)) + 0{,}05\,J(T(q), T(\text{artista}_s))$$
   Para cada resultado $r_k \in \mathcal{T}_{10}$, se filtran candidatos con $R_k \cap \mathcal{T}_{10} = \emptyset$ devolviendo hasta 3 recomendaciones disjuntas junto con el mejor fragmento coincidente de la letra.
4. **Entrada por Voz:** Dictado continuo en el navegador (Web Speech API) y respaldo servidor mediante **Whisper** (`@cf/openai/whisper`) en `POST /api/player/transcribe`.

---

## Resultados Experimentales y Benchmark

El repositorio incluye una prueba reproducible de corrección y latencia en [`scripts/eval_retrieval.py`](scripts/eval_retrieval.py) sobre un conjunto controlado de **40 pistas en 5 idiomas** (español, inglés, coreano, francés y portugués) y **35 consultas anotadas** (además de `--from-mongo` para inspeccionar directamente el catálogo en Atlas):

| Categoría ($n$) | Hit@1 | Hit@10 | MRR@10 [IC 95 %] | NDCG@10 [IC 95 %] | Latencia $p_{50}$ | Latencia $p_{95}$ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Literal / parcial (20) | 1,0000 | 1,0000 | 1,0000 [1,00; 1,00] | 1,0000 [1,00; 1,00] | 0,028 ms | 0,038 ms |
| Título / artista (10) | 1,0000 | 1,0000 | 1,0000 [1,00; 1,00] | 1,0000 [1,00; 1,00] | 0,023 ms | 0,035 ms |
| Paráfrasis (5) | 0,2000 | 0,2000 | 0,2000 [0,00; 0,60] | 0,1226 [0,00; 0,37] | 0,033 ms | 0,044 ms |
| **Global TF-IDF (35)** | **0,8857** | **0,8857** | **0,8857 [0,77; 0,97]** | **0,8747 [0,75; 0,97]** | **0,029 ms** | **0,041 ms** |

Las métricas de ranking son deterministas; las latencias corresponden a una ejecución de referencia y varían con el equipo y la carga.

- **Qwen3-Embedding-0.6B (catálogo vivo de 7 651 pistas):** la fusión de instrucciones asimétricas elevó el $\mathrm{MRR}$ de `0,29` a `0,79` y redujo el rango medio de `11,71` a `3,29`.
- **Indexación GPU (RTX 2050, 4 GiB VRAM):** `5,90 canciones/s` en frío (`1,67 GiB` de VRAM pico) y publicación continua de `4 943` canciones en 27 lotes de 200 pistas.

---

## Referencia de API REST y gRPC

| Método y Ruta | Servicio | Descripción |
| --- | --- | --- |
| `GET /health` | `api` | Estado del motor, `revision`, canciones indexadas y proveedor de embeddings activo. |
| `GET /api/player/bootstrap` | `web` / `api` | Catálogo inicial, listas generadas por idioma/artista y métricas de biblioteca. |
| `GET /api/player/course-search?q=...&mode=auto\|llm\|tfidf` | `web` / `api` | Búsqueda principal: Top 10, fragmentos resaltados, desglose de similitud y 3 recomendaciones disjuntas. |
| `GET /api/player/track/{video_id}/lyrics` | `web` / `api` | Letras sincronizadas LRC línea por línea (o enriquecimiento bajo demanda). |
| `POST /api/player/import` | `web` / `api` | Importa una canción individual desde YouTube, YouTube Music, Spotify, SoundCloud, Apple Music o Deezer (incluso sin letra pública como `metadata_only`), o devuelve búsqueda directa en YouTube si no hay coincidencia automática; encola playlists de YouTube en el indexador local. |
| `POST /api/player/transcribe` | `web` / `api` | Transcribe un clip de audio (hasta 5 MB) mediante Cloudflare Workers AI Whisper. |
| `gRPC Search / Recommend / GetTrack / MatrixPreview` | `api:50051` | Contrato de alto rendimiento compartido por `astro-webui` y `go-webui`. |

---

## Variables de Entorno

Copia `.env.example` a `.env` y ajusta según tu entorno:

| Variable | Por defecto (local) | Descripción |
| --- | --- | --- |
| `MONGODB_URI` | `mongodb://lirify:...@mongo:27017/lirify` | Cadena de conexión a MongoDB Atlas o contenedor local. |
| `QDRANT_URL` / `QDRANT_API_KEY` | `http://qdrant:6333` / vacío | Endpoint y clave de Qdrant Cloud o contenedor local. |
| `CLOUD_SINGLE_IMPORT` | `true` | Habilita la importación web de canciones individuales con deduplicación $O(1)$, cuota diaria y límite por IP. |
| `CF_ACCOUNT_ID` / `CF_API_TOKEN` | vacío | Credenciales de Cloudflare Workers AI para embeddings Qwen3 en consulta y transcripción Whisper. |
| `CORS_ORIGINS` | `https://upspotify-grupo935.joscart.win,...` | Lista blanca de orígenes permitidos en `python-backend`. |
| `WEB_DOMAIN` / `LIRIFY_DOMAIN` | `upspotify-grupo935.joscart.win` | Dominio público del reproductor web (ver [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)). |

---

## Inicio Rápido con Docker Desktop

Desde la raíz del repositorio, crea `.env` con los valores locales de ejemplo
si todavía no existe. Los comandos usan Bash.

```bash
test -f .env || cp .env.example .env
docker compose --profile local-db up -d --build
```

Abre el reproductor en `http://127.0.0.1:4321`, el dashboard en
`http://127.0.0.1:8080`, Swagger en `http://127.0.0.1:8000/docs` y el panel de
Qdrant en `http://127.0.0.1:6333/dashboard`. Con Atlas y Qdrant Cloud
configurados en `.env`, puedes ejecutar `docker compose up -d --build`.

Para añadir el indexador al entorno con bases locales, elige un perfil.

```bash
docker compose --profile local-db --profile indexer up -d --build  # CPU
docker compose --profile local-db --profile gpu up -d --build      # NVIDIA CUDA
```

El panel del indexador está en `http://127.0.0.1:8090`. El servicio de
administración HTTP y gRPC del indexador se publican en los puertos locales
8082 y 50052. Para enviar importaciones del reproductor al indexador,
configura `LOCAL_INDEXER_TARGET=local-indexer:50051` para CPU o
`LOCAL_INDEXER_TARGET=local-indexer-gpu:50051` para GPU.

Estos comandos reconstruyen la API, la web y el dashboard del stack local y conservan
los contenedores y volúmenes de MongoDB y Qdrant.

```bash
docker compose --profile local-db build api web go-ui
docker compose --profile local-db up -d --no-deps --no-build --wait api
docker compose --profile local-db up -d --no-deps --no-build --wait web go-ui
```

`http://127.0.0.1:8000/health` confirma que la API responde.
`http://127.0.0.1:8000/readyz` comprueba el catálogo y gRPC, y
`http://127.0.0.1:8080/readyz` comprueba la conexión del dashboard con la API.
El dashboard de Cloud Run requiere acceso IAM.
[Runbook de despliegue](docs/DEPLOYMENT.md).

---

## Desarrollo Local con `uv` y `pnpm`

Usa Python 3.11 para las pruebas y Node.js 24 con pnpm 10.28.2 para la web.
Instala desde los mismos archivos de dependencias que usa CI.

```bash
uv venv --python 3.11 .venv
uv pip sync --python .venv/bin/python services/api/requirements.txt scripts/requirements-ci.txt
(cd services/web && pnpm install --frozen-lockfile)
```

En Git Bash para Windows, usa `.venv/Scripts/python.exe` para instalar las
dependencias y `source .venv/Scripts/activate` para activar el entorno.

Con la API local levantada, puedes servir la web de desarrollo en el puerto
4322 mientras Docker usa el 4321.

```bash
cd services/web
PYTHON_BACKEND_URL=http://127.0.0.1:8000 GRPC_TARGET=127.0.0.1:50051 \
  GRPC_INSECURE=true pnpm run dev --port 4322
```

---

## Verificación, CI y Pruebas Automatizadas

Desde la raíz, activa el entorno Python creado arriba y ejecuta las pruebas.

```bash
source .venv/bin/activate
PYTHONPATH=services/api/app python -m unittest discover -s services/api/tests -v
python -c "from nltk import download; assert download('stopwords', quiet=True, raise_on_error=True)"
(cd services/local-indexer && python -m unittest discover -s tests -v)
(cd services/web && pnpm run check && pnpm run build)
python services/web/tests/browser_search.py --smoke-only
PYTHONPATH=services/api/app python scripts/eval_retrieval.py
```

La prueba Astro → gRPC → API arranca servidores en puertos de loopback
disponibles con un catálogo ficticio. Para ejecutar también las comprobaciones
en Chromium, instala el navegador con `python -m playwright install chromium`
y ejecuta el script sin `--smoke-only`.
[Flujo de CI](.github/workflows/quality.yml) · [Evaluación independiente de Qwen3](docs/DEPLOYMENT.md#109-evaluate-tf-idf-and-qwen3-separately).

---

## Autores y Licencia

Este proyecto fue desarrollado de forma colaborativa por:

* **Andrés Sebastián Castro Montenegro** (`acastrom4@est.ups.edu.ec`) — [@andyscar0309-sketch](https://github.com/andyscar0309-sketch)
* **David Alejandro Cruz Palacios** (`dcruzp5@est.ups.edu.ec`) — [@aledash3](https://github.com/aledash3)
* **Elvis Paúl García Acevedo** (`egarciaa5@est.ups.edu.ec`) — [@P1RULA1S](https://github.com/P1RULA1S)
* **José Esteban Guallasamín Cevallos** (`jguallasaminc@est.ups.edu.ec`) — [@Joscart](https://github.com/Joscart)
* **Naim Andre Michelena Andrade** (`nmichelena@est.ups.edu.ec`) — [@Andrexzx](https://github.com/Andrexzx)

Carrera de **Ingeniería en Ciencias de la Computación** — Facultad de Ingeniería  
**Universidad Politécnica Salesiana (UPS)** — Ecuador

### Documentación Adicional
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) · [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md) · [`DESIGN.md`](DESIGN.md) · [`CHANGELOG.md`](CHANGELOG.md)

### Licencia Académica
Este proyecto fue desarrollado con fines **académicos, educativos y de investigación** dentro de la **Universidad Politécnica Salesiana (UPS)**.
