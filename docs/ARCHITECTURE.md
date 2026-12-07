# Arquitectura de UPSpotify

La aplicación consulta la API para buscar canciones, obtener recomendaciones y cargar letras. El navegador reproduce los videos mediante el reproductor integrado de YouTube. El indexador local procesa listas y publica cambios en el catálogo.

| Componente | Responsabilidad |
| --- | --- |
| Aplicación web (Astro) | Presenta la búsqueda, las recomendaciones, el reproductor y las letras sincronizadas. |
| API (FastAPI) | Consulta el catálogo y sirve búsquedas, recomendaciones y datos del reproductor mediante REST y gRPC. |
| Panel administrativo (Go) | Muestra pistas, estadísticas y tareas. La versión local añade controles de indexación, y el panel de Cloud Run requiere acceso IAM. |
| Indexador local (Python) | Procesa listas, prepara los índices y publica cambios en MongoDB y Qdrant. |
| MongoDB | Guarda las pistas, sus letras y las revisiones del catálogo. |
| Qdrant | Almacena los vectores que usa la búsqueda semántica. |

## Búsqueda y recomendaciones

La vista de búsqueda consulta `GET /api/player/course-search` a través de Astro. La API ordena hasta diez pistas y elige un fragmento de letra para cada resultado. La interfaz solicita recomendaciones al abrir el resultado. El endpoint REST puede incluirlas en la respuesta inicial.

- **TF-IDF.** La API construye un índice disperso a partir del catálogo disponible. Pondera los términos por su frecuencia en la pista y por lo comunes que son en el corpus. Las consultas comparan los vectores normalizados por similitud coseno.
- **Qwen3.** Qdrant recupera candidatos mediante vectores del modelo `Qwen/Qwen3-Embedding-0.6B`. El ranking semántico combina la similitud coseno de la letra (0,85) con la similitud de Jaccard del título (0,10) y del artista (0,05). La API puede complementar los candidatos con coincidencias de título.

Cada resultado puede ofrecer hasta tres recomendaciones. Para cada resultado, el filtro excluye las pistas de la lista principal y elimina duplicados de sus recomendaciones. La cantidad final depende de los candidatos disponibles.

### Vectores de consulta

El proveedor local se configura con `QUERY_EMBED_URL`, que apunta al servicio que expone `/db/embed`. Cloudflare Workers AI puede generar los vectores cuando está configurado. Si la búsqueda semántica no devuelve resultados, la API prueba TF-IDF y, si hace falta, busca coincidencias de texto en el catálogo.

| Variable | Función |
| --- | --- |
| `QUERY_EMBED_URL` / `QUERY_EMBED_TIMEOUT` | URL base y tiempo de espera del servicio de vectores local. |
| `CF_ACCOUNT_ID` / `CF_API_TOKEN` | Credenciales para Cloudflare Workers AI. |
| `CF_EMBED_MODEL` / `CF_EMBED_TIMEOUT` | Modelo y tiempo de espera del proveedor remoto. |
| `QDRANT_COLLECTION` / `QDRANT_VECTOR_SIZE` | Colección activa y dimensión esperada. Deben coincidir entre la API y el indexador. |

Los vectores de consulta y de documento deben usar el mismo modelo. La configuración de Qwen3 usa 1024 dimensiones. Si cambia el modelo o la dimensión, prepara otra colección y publícala antes de dirigir las consultas hacia ella. [Procedimiento de evaluación](DEPLOYMENT.md#evaluación-de-la-búsqueda)

## Indexación y publicación

El indexador local recibe las listas, extrae sus pistas y prepara los datos para publicar. Identifica cada canción por su ID de YouTube y conserva el catálogo al añadir nuevas pistas. Cuando se configura `LOCAL_INDEXER_TARGET`, la API deriva las tareas de indexación al servicio indicado. Si no hay indexador configurado, la API puede publicar una pista individual cuando `CLOUD_SINGLE_IMPORT` está habilitado.

La publicación registra los cambios en el catálogo y su revisión. La API detecta las revisiones publicadas y actualiza sus datos. En una reconstrucción de vectores, el indexador comprueba la colección temporal antes de cambiar el alias activo de Qdrant. Conserva la colección anterior para poder restaurarla.

### Dónde se guardan los datos

| Datos | Ubicación |
| --- | --- |
| Pistas y metadatos | Colección `songs` en MongoDB. |
| Estadísticas y revisión | Documento global de `index_stats` en MongoDB. |
| Caché de letras, errores y tareas | Colecciones `lyrics_cache`, `failed_songs`, `jobs` y `stashes`. |
| Duraciones resueltas | Colección `media_durations` en MongoDB. |
| Vectores de letras | Colección activa de Qdrant, `lirify_lyrics_qwen3` en la configuración actual. |
| Índices de términos | Memoria de los procesos que los construyen. |
| Preferencias de reproducción y sincronización | Almacenamiento local del navegador. |

Las pistas se identifican por `videoId` en MongoDB y las tareas por `jobId`. La definición de colecciones e índices está en el [almacén de la API](../services/api/app/store.py).

## Interfaces y diagnóstico

| Interfaz | Alcance |
| --- | --- |
| [REST en Swagger](http://127.0.0.1:8000/docs) | Operaciones HTTP de la API local. |
| [Contrato gRPC](../proto/lirify.proto) | Búsqueda, recomendaciones, pistas, estadísticas y operaciones del indexador. |
| `MatrixPreview` | El indexador local genera la matriz. La API de consulta devuelve una respuesta vacía. |
| `IndexPlaylist` y otras operaciones de indexación gRPC | Disponibles en el indexador local. La API de consulta rechaza estas operaciones. |
| `/db/songs`, `/db/vectors` y `/db/index/reload` | Administración HTTP del indexador local. |
| `/health` y `/readyz` | Estado del proceso y disponibilidad de sus dependencias, respectivamente. |

## Código de referencia

- [Búsqueda y recomendaciones de la API](../services/api/app/main.py)
- [Vista de búsqueda por letra](../services/api/app/course_search.py)
- [Motor TF-IDF](../services/api/app/tfidf_engine.py)
- [Indexación local](../services/local-indexer/core.py)
- [Acceso a Qdrant](../services/api/app/vector.py)

Consulta [el informe del proyecto](../informe/informe.pdf) para las fórmulas y los experimentos, y [la guía de diseño](../DESIGN.md) para la interfaz.
