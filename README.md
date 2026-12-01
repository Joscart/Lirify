🌐 **Español** | [English](README.en.md)

# UPSpotify

Buscador y recomendador web inteligente de canciones por contenido lírico multilingüe. Recolecta listas públicas o canciones individuales de YouTube y YouTube Music, resuelve letras en 9 proveedores externos, conserva únicamente pistas con letra (en cualquier idioma) y combina un **modelo vectorial clásico TF-IDF con similitud coseno** junto a **embeddings semánticos Qwen3-Embedding-0.6B** para devolver el *top 10* más cercano, fragmentos coincidentes, 3 recomendaciones estrictamente disjuntas por resultado, letras sincronizadas y búsqueda por voz.

| Pila | Servicios | Responsabilidad |
| --- | --- | --- |
| **Servicio en la nube** | `astro-webui`, `go-webui`, `python-backend` | Sirve el catálogo publicado, búsqueda TF-IDF dispersa, búsqueda semántica Qwen3, importación segura de pistas individuales y transcripción Whisper. |
| **Indexación local** | `local-indexer` + `local-ui` | Pipeline `core.py`: ingesta → limpieza LRC y NLP en 11 idiomas → Qwen3-Embedding-0.6B (GPU/CPU) → MongoDB Atlas + Qdrant Cloud. |

## Documentación e Informe Académico

- **Informe Científico (Springer LNCS, PDF y LaTeX):** [`informe/informe.pdf`](informe/informe.pdf) · [`informe/informe.tex`](informe/informe.tex)
- **Arquitectura, Puntuación y Esquema de Datos:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Despliegue y Bootstrap en la Nube:** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- **Guía de Cambio de Dominio:** [`docs/DOMAIN_MIGRATION.md`](docs/DOMAIN_MIGRATION.md)
- **Sistema de Diseño:** [`DESIGN.md`](DESIGN.md)
- **Registro de Cambios:** [`CHANGELOG.md`](CHANGELOG.md)

## Capturas de la Interfaz

### Búsqueda por letra (Top 10, fragmentos y recomendaciones disjuntas)
![Búsqueda por letra en UPSpotify](docs/screenshots/search-tfidf.png)

### Reproductor con letra sincronizada y modo cine
![Reproductor y letra sincronizada en UPSpotify](docs/screenshots/player-lyrics.png)

### Importación de canciones individuales y listas de YouTube / YouTube Music
![Importación de pistas en UPSpotify](docs/screenshots/import-track.png)

## Estructura del Repositorio

```text
Lirify/
├── README.md                 # Documentación principal (Español)
├── README.en.md              # Documentación en Inglés
├── CHANGELOG.md
├── DESIGN.md                 # Tokens "Salesian Night & Vinyl Gold"
├── Makefile                  # Comandos cortos: make up, make test, make build-web
├── docker-compose.yml        # Compose unificado con perfiles: local-db, indexer, gpu, public
├── informe/                  # Informe Springer LNCS (informe.pdf, informe.tex, referencias.bib, figures/)
├── proto/lirify.proto        # Contrato gRPC único (Python / Go / TypeScript)
├── services/
│   ├── api/                  # FastAPI + gRPC (tfidf_engine.py, main.py, cloud_import.py)
│   ├── web/                  # Interfaz Astro SSR (i18n ES/EN en vivo, Web Speech + Whisper)
│   ├── local-indexer/        # Ingesta + core.py + embeddings por lotes en GPU
│   └── go-ui/                # Panel operativo en Go
├── infra/                    # Terraform (Cloud Run, Artifact Registry, secretos, dominios) + mongo/init.js
├── scripts/                  # gen_proto.sh, eval_retrieval.py, check_domains.sh, scripts/local/*
└── docs/
    ├── ARCHITECTURE.md
    ├── DEPLOYMENT.md
    ├── DOMAIN_MIGRATION.md
    └── screenshots/          # Capturas de la interfaz web
```

## Inicio Rápido (3 pasos)

1. **Configura las variables de entorno:**
   ```bash
   cp .env.example .env
   ```
2. **Levanta la pila de servicio con Docker Desktop:**
   ```bash
   # Bases en la nube (Atlas + Qdrant Cloud):
   docker compose up -d --build
   # O bases locales contenerizadas (MongoDB + Qdrant):
   docker compose --profile local-db up -d --build
   ```
3. **Abre UPSpotify en tu navegador:**
   - **Reproductor Web:** `http://localhost:4321`
   - **Panel Go (solo lectura):** `http://localhost:8080`
   - **Documentación API (FastAPI):** `http://localhost:8000/docs`

### Opcional: Indexador local (CPU o GPU NVIDIA)
```bash
docker compose --profile indexer up -d --build       # CPU
docker compose --profile gpu up -d --build           # GPU NVIDIA
```
Panel local con controles de indexación: `http://localhost:8090`.

## Funcionalidades Clave

- **Motor ML Dual (`mode=auto|llm|tfidf`):** Cambia en vivo entre **Qwen3-Embedding-0.6B** (similitud coseno semántica de 1024 dimensiones en Qdrant + Cloudflare Workers AI) y el **modelo vectorial clásico TF-IDF disperso** (`tfidf_engine.py`).
- **Puntuación Explicable y Recomendaciones Disjuntas:** `0.85 · letra + 0.10 · título + 0.05 · artista` con desglose visual *"¿Por qué coincide?"*, fragmento garantizado de la letra y 3 recomendaciones estrictamente disjuntas del Top 10.
- **Búsqueda por Voz:** Dictado continuo con Web Speech API en el navegador y respaldo servidor `POST /api/player/transcribe` con Whisper (`@cf/openai/whisper`).
- **Importación Segura de Pistas Individuales y Listas:** Acepta enlaces de YouTube y YouTube Music (`watch?v=...&list=RD...`, `youtu.be/`, `/playlist`). La importación web aplica deduplicación $O(1)$, semáforo de concurrencia, límite de tasa por IP y cuota diaria.
- **Seguridad y Observabilidad:** Lista blanca contra *path traversal* en el proxy SSR, cabeceras CSP/HSTS/Permissions-Policy, CORS configurable y registros JSON estructurados con `X-Request-ID`.

## Verificación

```bash
python3 -m py_compile services/api/app/*.py services/local-indexer/*.py scripts/eval_retrieval.py
PYTHONPATH=services/api/app python3 -m unittest discover -s services/api/tests -p 'test_*.py' -v
(cd services/web && npm run build)
PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py
```
