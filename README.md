🌐 **Español** | [English](README.en.md)

# UPSpotify — Buscador y Recomendador Musical Inteligente por Letras

**UPSpotify** es una plataforma web de recuperación de información y recomendación musical centrada en el contenido lírico multilingüe. Permite buscar canciones mediante fragmentos de letra, descripciones semánticas, consultas translingües o dictado por voz, devolviendo un **Top 10** ordenado por similitud coseno, fragmentos líricos resaltados, **3 recomendaciones estrictamente disjuntas** por cada resultado y reproducción integrada con letras karaoke sincronizadas.

---

## Tabla de Contenidos

1. [Arquitectura del Sistema](#arquitectura-del-sistema)
2. [Capturas de la Interfaz](#capturas-de-la-interfaz)
3. [Motor de Machine Learning y Formulación](#motor-de-machine-learning-y-formulación)
4. [Resultados Experimentales y Benchmark](#resultados-experimentales-y-benchmark)
5. [Referencia de API REST y gRPC](#referencia-de-api-rest-y-grpc)
6. [Variables de Entorno](#variables-de-entorno)
7. [Inicio Rápido con Docker Desktop](#inicio-rápido-con-docker-desktop)
8. [Indexación Local (GPU / CPU)](#indexación-local-gpu--cpu)
9. [Documentación, Informe y Autores](#documentación-informe-y-autores)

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
| `astro-webui` | Astro SSR + TypeScript | `4321` | Interfaz web UPSpotify (*Salesian Night & Vinyl Gold*), i18n ES/EN en vivo, dictado por voz, proxy SSR seguro y reproductor YouTube IFrame persistente. |
| `python-backend` | FastAPI + gRPC + Caddy h2c | `8000` / `50051` | Índice TF-IDF disperso en RAM (`tfidf_engine.py`), búsqueda semántica Qwen3, `/api/player/course-search`, importación segura de pistas e inferencia Whisper. |
| `go-webui` | Go 1.22 + gRPC | `8080` / `8090` | Panel operativo de solo lectura en producción (`8080`) o control de trabajos en el indexador local (`8090`). |
| `local-indexer` | Python + PyTorch CUDA + `yt-dlp` | `8082` / `50052` | Extracción de YouTube y 9 proveedores de letras, NLP en 11 idiomas (Snowball + *lingua*), embeddings Qwen3 en `fp16` y publicación por lotes de 200 pistas. |

---

## Capturas de la Interfaz

### 1. Búsqueda por letra (Top 10, fragmentos y selector TF-IDF / LLM)
![Búsqueda por letra en UPSpotify](docs/screenshots/search-tfidf.png)

### 2. Reproductor persistente con letras karaoke sincronizadas
![Reproductor y letra sincronizada en UPSpotify](docs/screenshots/player-lyrics.png)

### 3. Importación de canciones individuales y listas de YouTube / YouTube Music
![Importación de pistas en UPSpotify](docs/screenshots/import-track.png)

---

## Motor de Machine Learning y Formulación

UPSpotify implementa un **motor dual seleccionable** (`mode=auto|llm|tfidf`) desde la interfaz web:

1. **Modelo Vectorial Clásico TF-IDF Disperso (`services/api/app/tfidf_engine.py`):**
   - Plegado de acentos NFKD, limpieza de marcas temporales LRC `[mm:ss.xx]` y filtrado de palabras vacías en español e inglés.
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

El repositorio incluye un benchmark reproducible en [`scripts/eval_retrieval.py`](scripts/eval_retrieval.py) sobre un corpus controlado de **40 canciones en 5 idiomas** (español, inglés, coreano, francés y portugués) y **35 consultas anotadas**:

| Categoría ($n$) | Hit@1 | Hit@10 | MRR@10 [IC 95 %] | NDCG@10 [IC 95 %] | Latencia $p_{50}$ | Latencia $p_{95}$ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Literal / parcial (20) | 1,0000 | 1,0000 | 1,0000 [1,00; 1,00] | 1,0000 [1,00; 1,00] | 0,022 ms | 0,029 ms |
| Título / artista (10) | 1,0000 | 1,0000 | 1,0000 [1,00; 1,00] | 1,0000 [1,00; 1,00] | 0,019 ms | 0,029 ms |
| Translingüe (5) | 0,2000 | 0,2000 | 0,2000 [0,00; 0,60] | 0,1226 [0,00; 0,37] | 0,025 ms | 0,039 ms |
| **Global TF-IDF (35)** | **0,8857** | **0,8857** | **0,8857 [0,77; 0,97]** | **0,8747 [0,75; 0,97]** | **0,022 ms** | **0,030 ms** |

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
| `POST /api/player/import` | `web` / `api` | Importa una canción individual de YouTube / YouTube Music (o encola una lista si el indexador local está conectado). |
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

1. **Prepara las variables de entorno:**
   ```bash
   cp .env.example .env
   ```
2. **Levanta la pila completa:**
   ```bash
   # Con bases de datos locales en contenedores (MongoDB + Qdrant):
   docker compose --profile local-db up -d --build

   # O conectado directamente a MongoDB Atlas + Qdrant Cloud:
   docker compose up -d --build
   ```
3. **Accede a los servicios:**
   - **Reproductor Web UPSpotify:** `http://localhost:4321`
   - **Panel Operativo Go:** `http://localhost:8080`
   - **Documentación Swagger API:** `http://localhost:8000/docs`
   - **Dashboard Qdrant:** `http://localhost:6333/dashboard`

---

## Indexación Local (GPU / CPU)

```bash
docker compose --profile indexer up -d --build   # CPU
docker compose --profile gpu up -d --build       # GPU NVIDIA (CUDA)
```
Panel local de control y progreso de lotes: `http://localhost:8090`.

---

## Verificación y Pruebas Automatizadas

```bash
python3 -m py_compile services/api/app/*.py services/local-indexer/*.py scripts/eval_retrieval.py
PYTHONPATH=services/api/app python3 -m unittest discover -s services/api/tests -p 'test_*.py' -v
(cd services/web && npm run build)
PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py
```

---

## Documentación, Informe y Autores

- **Informe Científico (Springer LNCS v2.25):** [`informe/informe.pdf`](informe/informe.pdf) · [`informe/informe.tex`](informe/informe.tex)
- **Arquitectura Técnica y Esquema:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Despliegue en la Nube (GCP + Terraform):** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- **Guía de Cambio de Dominio:** [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)
- **Sistema de Diseño:** [`DESIGN.md`](DESIGN.md) · **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)

**Autores (Facultad de Ingeniería — Carrera de Ingeniería en Ciencias de la Computación, Universidad Politécnica Salesiana, Ecuador):**
- Andrés Sebastián Castro Montenegro (`acastrom4@est.ups.edu.ec`)
- David Alejandro Cruz Palacios (`dcruzp5@est.ups.edu.ec`)
- Elvis Paul Garcia Acevedo (`egarciaa5@est.ups.edu.ec`)
- Jose Esteban Guallasamin Cevallos (`jguallasaminc@est.ups.edu.ec`)
- Naim Andre Michelena Andrade (`nmichelena@est.ups.edu.ec`)
