# Prompt para el informe y los diagramas de indexación (Lirify)

Actúa como ingeniero de software senior y redactor técnico. Trabaja en
`/home/joscart/Work/Lirify`.

El entorno de diagramación ya está preparado:

- MCP `drawio` conectado en OpenCode (contenedor `jgraph/drawio-mcp` en
  `http://127.0.0.1:3001/mcp`).
- App nativa draw.io 32.7.4 en `~/.local/bin/drawio.AppImage` (entrada de menú
  incluida).
- Carpeta de trabajo: `docs/report/` y `docs/report/figures/`.

## Objetivo

Producir los diagramas, pseudocódigos y el informe LaTeX (Springer LNCS) de la
etapa de **indexación** de Lirify. El tema es solo indexación; el serving cloud
(`main.py`, `player_api.py`, `go-ui`, `astro`) queda fuera del alcance salvo
como consumidor en un diagrama de contexto.

## Fuente de verdad

- `services/local-indexer/core.py` es el motor. Lee también `ingest.py`,
  `pipeline.py`, `README.md`, `AGENTS.md` y `docs/ARCHITECTURE.md`.
- No inventes funciones, parámetros ni resultados. Si falta un dato, dilo.

## Contexto de despliegue (solo como límite del sistema)

La indexación es local; el cloud solo consume lo indexado. Descríbelo así, sin
convertir el informe en un documento de serving:

- **Local (portátil):** `local-indexer` (Python, `core.py`) + `local-ui`
  (dashboard Go en `http://localhost:8090`, `DASHBOARD_MODE=local`). El indexer
  corre en Docker con la GPU RTX 2050 y escribe directamente en Atlas/Qdrant.
- **Cloud (GCP Cloud Run, `us-central1`, free tier `min=0`, `max=1`):**
  `lirify-api` (python-backend, `SERVE_ONLY=true`), `lirify-web` (astro-webui) y
  `lirify-index` (go-webui, `DASHBOARD_MODE=readonly`). Son de solo lectura: no
  scrapean, no embeben, no escriben el índice.
- **Infraestructura:** `infra/` (Terraform) crea Cloud Run, Artifact Registry,
  secretos y dominios; `infra/bootstrap/` se ejecuta una vez (bucket de estado,
  Artifact Registry, Workload Identity Federation). GitHub Actions construye las
  imágenes y aplica Terraform en cada push.
- **Dominios:** `lirify.joscart.win` (player) e `index.joscart.win` (dashboard
  read-only); DNS solo en Cloudflare. No incluyas claves, URIs con contraseña ni
  tokens: usa nombres lógicos.

## Dónde viven los datos

| Dato | Ubicación | Quién escribe |
| --- | --- | --- |
| Canciones comprometidas (título, artista, letra, idioma, idiomas) | MongoDB Atlas, base `lirify`, colección `songs` | `local-indexer` |
| Estadísticas y `revision` | Atlas `lirify.index_stats` | `local-indexer` |
| Embeddings Qwen3 (1024 dims, coseno) | Qdrant Cloud, colección `lirify_lyrics_qwen3` | `local-indexer` |
| Duraciones resueltas para el player | Atlas `lirify.media_durations` | `python-backend` (solo metadata del player) |
| Términos, índice invertido, TF-IDF y matrices | memoria del proceso `local-indexer` | `core.py` |
| Caché de embeddings | volumen Docker `lirify_embedding_cache` (SQLite) | `core.py` |

No hay ficheros de índice locales: `data/` es legado y no se monta. El índice en
memoria se hidrata desde Atlas al arrancar (`LOAD_ON_START=1`).

## Flujo asíncrono indexador ↔ servicios web

1. `local-ui` encola un trabajo por gRPC (`QueuePlaylists` / `IndexPlaylist`,
   puerto host `50052`). El pipeline procesa **un trabajo a la vez**
   (`asyncio.Lock`).
2. El trabajo extrae IDs con `yt-dlp`, scrapea letras, descarta canciones sin
   letra y duplicados, e indexa en `core.py`.
3. Cada `PUBLISH_BATCH_SIZE=200` canciones nuevas, `publicar()` hace upsert en
   Atlas y Qdrant y **incrementa `index_stats.revision`**. El batch no espera al
   final de la playlist.
4. `python-backend` (Cloud Run) compara `revision` cada 60 s
   (`INDEX_REFRESH_SECONDS`) y en cada petición (`INDEX_CHECK_SECONDS=10`);
   cuando cambia, relee las canciones de Atlas y sirve el catálogo nuevo sin
   redeploy. `POST /admin/reload` fuerza la recarga.
5. El indexador **nunca llama a la API cloud** y el cloud **nunca llama al
   portátil**. El único acoplamiento es Atlas + Qdrant + `revision`.

## Estructura del repositorio (mínima)

```
proto/lirify.proto                  contrato gRPC único; stubs generados en py/go/ts
services/local-indexer/
  core.py                           motor: texto, índice invertido, TF-IDF, embeddings, publicar
  ingest.py                         yt-dlp + proveedores de letras
  lyrics_sources.py                 cadena de proveedores de letras
  pipeline.py                       cola, trabajos, lotes de 200, autopublicación
  local_server.py                   gRPC local (50051) + admin HTTP
  db_admin.py, admin_api.py         CRUD/reset/rebuild de Atlas y Qdrant
  tests/test_core.py                tests offline con encoder falso
services/api/                       python-backend read-only (main.py, store.py, vector.py)
services/go-ui/                     dashboard Go (local/readonly, SSE, plantillas)
services/web/                       player Astro SSR
infra/                              Terraform (Cloud Run, AR, secretos, dominios)
scripts/                            gen_proto.sh y helpers locales
docs/                               ARCHITECTURE.md, DEPLOYMENT.md, MONGODB_SCHEMA.md, report/
```

## Reglas

- **No reinicies ni detengas `lirify-local-indexer`**: hay un batch de
  indexación en curso.
- No modifiques el código de producción. Solo lee y escribe en `docs/report/`.
- Todo el código y las estructuras de datos importantes del informe deben
  aislarse en `docs/report/code/core_indexing.py` como extracto literal de
  `core.py`; el informe describe ese motor y no mezcla serving.
- Usa el MCP `drawio` para dibujar. Antes del primer XML, llama
  `get_drawio_reference("xml")`. Para flujogramas puedes usar `create_diagram`
  con Mermaid; para diagramas de bloques precisos, XML. Guarda el XML en
  `.drawio` y exporta PDF/PNG.
- No inventes métricas: usa las mediciones de esta sesión y verifica con logs y
  `nvidia-smi`. Si falta un dato, dilo.

## Entregables

0. `docs/report/figures/fig00-contexto-despliegue.drawio`
   Diagrama de contexto (límite del sistema): portátil (`local-indexer` +
   `local-ui`) escribe Atlas/Qdrant; Cloud Run de solo lectura lee; flecha de
   `revision` cada 60 s; GitHub Actions + Terraform despliegan el cloud.
   Etiquétalo como **límite del sistema de indexación**, no como el tema del
   informe.

1. `docs/report/figures/fig01-arquitectura-indexacion.drawio` + `.pdf`/`.png`
   Diagrama de bloques end-to-end: URL/cola → yt-dlp → proveedores de letras →
   filtro de letras → `core.py` → embeddings Qwen3 → Atlas/Qdrant → revisión.
   Muestra los límites (`local-indexer`, Atlas, Qdrant) y el batch de 200.

2. `fig02-flujograma-pipeline.drawio`
   Flujograma de `ingest.cargar_playlist_por_lotes` + `pipeline._procesar`:
   extraer IDs, por canción `scrape_cancion`, ¿hay letra? no → `skip`; sí →
   indexar; ¿duplicado? sí → descartar; no → agregar; cada 200 nuevas →
   publicar; fin → `committed`/`published`.

3. `fig03-core-py.drawio`
   Bloques internos de `core.py`: normalización/limpieza, detección de idioma
   por línea, tokenización/stemming/stopwords, índice invertido y TF-IDF,
   embeddings (cache, chunk, batch, OOM retry), publicación; estructuras
   `ids`, `titulos`, `artistas`, `letras`, `inverted_index`, `vocabulary`,
   `matriz_embeddings_llm`.

4. Pseudocódigos LaTeX (`algorithm`/`algorithmic`):
   - `indexar_canciones` (dedup, `agregar_cancion`, invalidar matrices).
   - `_codificar_textos` (cache SQLite, chunks, batch, CUDA OOM → batch/2,
     `empty_cache`).
   - `publicar` (documentos, `bulk_write` Atlas, upsert Qdrant, `revision`).

5. Tabla de materiales: ASUS TUF A15, Ryzen 5 7535HS, 15.9 GiB RAM, RTX 2050
   4 GB, CachyOS, Docker 29, Python 3.11, sentence-transformers,
   Qwen3-Embedding-0.6B, MongoDB Atlas M0, Qdrant Cloud, 1024 dims, colección
   `lirify_lyrics_qwen3`, `EMBEDDING_BATCH_SIZE=4`,
   `EMBEDDING_MAX_TOKENS=1024`, `EMBEDDING_MAX_CHARS=6000`,
   `PUBLISH_BATCH_SIZE=200`.

6. Informe `docs/report/informe.tex` (LNCS, español, 6–12 páginas):
   - Resumen de 200–250 palabras.
   - Palabras clave (3–10).
   - Introducción: problema, contexto y estado del arte.
   - Materiales y Métodos: diagramas, pseudocódigo, software y hardware.
     Incluye un apartado breve de **contexto de ejecución** (1–2 párrafos +
     `fig00`) con el despliegue local/cloud, la ubicación de los datos y la
     propagación por `revision`; el resto de Métodos y todos los Experimentos
     se centran en la indexación.
   - Experimentos: tiempos, VRAM, cache y throughput. Datos verificados:
     1.259 canciones embebidas en frío en 213,4 s con pico de 1,67 GiB;
     playlist *cianuro* de 4.625 pistas con 4.084 nuevas; más de 5.400
     canciones en Atlas/Qdrant; publicación cada 200.
   - Conclusiones y Prospectivas.
   - Referencias solo de artículos científicos o libros.

7. Compila el PDF con `pdflatex`/`bibtex` y deja `docs/report/informe.pdf`.
   Incluye los `.tex`, `.bib`, figuras y el extracto de `core.py`.

## Referencias sugeridas

- Salton, G., Buckley, C. (1988). Term-weighting approaches in automatic text
  retrieval. *Information Processing & Management*.
- Manning, C. D., Raghavan, P., Schütze, H. (2008). *Introduction to
  Information Retrieval*. Cambridge University Press.
- Reimers, N., Gurevych, I. (2019). Sentence-BERT. *EMNLP*.
- Malkov, Y. A., Yashunin, D. A. (2018). HNSW. *IEEE TPAMI*.
- Joulin, A., et al. (2016). FastText. *EACL*.
- Qwen Team (2025). Qwen3 Technical Report.
- Un artículo MDPI/Springer sobre lyrics, embeddings o recuperación semántica.

## Criterios de aceptación

- Diagramas legibles en A4, sin solapamientos, con leyenda y flechas
  etiquetadas.
- El flujograma refleja el código real (nombres de funciones y decisiones).
- El pseudocódigo es fiel a `core.py` y cabe en una columna/página LNCS.
- El informe es de **indexación**: el cloud aparece solo como consumidor y como
  mecanismo de propagación (`revision`); no documentes endpoints del player,
  IFrame, cookies ni detalles de serving.
- Todas las cifras son verificables.

Al terminar, entrégame las rutas de los `.drawio`, PDF/PNG, `.tex`/`.pdf` y un
resumen de cinco líneas con lo generado y lo que quedó pendiente.
