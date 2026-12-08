# Despliegue de UPSpotify

- [Entorno local](#entorno-local)
- [Operación del indexador](#operación-del-indexador)
- [Evaluación de la búsqueda](#evaluación-de-la-búsqueda)
- [Producción en Cloud Run](#producción-en-cloud-run)
- [Diagnóstico](#diagnóstico)

## Entorno local

Con Docker y Docker Compose instalados, ejecuta los comandos en Bash desde la raíz del repositorio. En Windows puedes usar Git Bash.

```bash
test -f .env || cp .env.example .env
docker compose --profile local-db up -d --build
```

| Servicio | Dirección |
| --- | --- |
| UPSpotify | <http://127.0.0.1:4321> |
| Panel administrativo | <http://127.0.0.1:8080> |
| API y documentación interactiva | <http://127.0.0.1:8000/docs> |
| Panel de Qdrant | <http://127.0.0.1:6333/dashboard> |

El perfil `local-db` inicia MongoDB y Qdrant locales. Para usar Atlas y Qdrant Cloud, configura sus conexiones en [`.env` a partir del ejemplo](../.env.example) y ejecuta `docker compose up -d --build`.

### Reconstruir los servicios de consulta

Con el entorno local en ejecución, estos comandos reconstruyen la API, la web y el panel conservando los contenedores y volúmenes de MongoDB y Qdrant.

```bash
docker compose --profile local-db build api web go-ui
docker compose --profile local-db up -d --no-deps --no-build --wait api
docker compose --profile local-db up -d --no-deps --no-build --wait web go-ui
```

`http://127.0.0.1:8000/health` verifica que la API responde. Su `/readyz` comprueba el catálogo y gRPC. El `/readyz` del panel, en el puerto 8080, comprueba su conexión con la API.

### Verificar Astro y gRPC desde código fuente

Usa Python 3.11, Node 24, `uv` y la versión de `pnpm` declarada por [la aplicación web](../services/web/package.json). La prueba inicia los servicios en puertos locales libres y busca en un catálogo de prueba en memoria.

```bash
uv venv --python 3.11 .venv
uv pip sync --python .venv/bin/python services/api/requirements.txt scripts/requirements-ci.txt
(cd services/web && pnpm install --frozen-lockfile && pnpm run build)
.venv/bin/python services/web/tests/browser_search.py --smoke-only
```

En Git Bash para Windows, sustituye `.venv/bin/python` por `.venv/Scripts/python.exe`. Consulta [el flujo de calidad](../.github/workflows/quality.yml) para ejecutar las demás comprobaciones del repositorio.

## Operación del indexador

Elige un perfil. Ambos usan los mismos puertos locales.

Con CPU:

```bash
docker compose --profile local-db --profile indexer up -d --build
```

Con una GPU NVIDIA y CUDA disponible para Docker:

```bash
docker compose --profile local-db --profile gpu up -d --build
```

Para ejecutar el indexador con Atlas y Qdrant Cloud, configura `.env` y omite `--profile local-db`. El indexador publica su interfaz gRPC en `127.0.0.1:50052` y su administración HTTP en `127.0.0.1:8082`. El panel está en <http://127.0.0.1:8090>.

Para enviar importaciones del reproductor al indexador local, usa `LOCAL_INDEXER_TARGET=local-indexer:50051` con CPU o `LOCAL_INDEXER_TARGET=local-indexer-gpu:50051` con GPU. Para generar vectores de consulta con el mismo modelo, configura `QUERY_EMBED_URL=http://local-indexer:8080` o la URL del servicio GPU equivalente, según el perfil. [Proveedores de vectores](ARCHITECTURE.md#vectores-de-consulta)

### Indexar y publicar

1. Abre el panel del indexador y añade la URL de una lista con **Index now**.
2. Sigue el avance en **Live events**. El indexador publica el catálogo y sus vectores en las bases configuradas.
3. Usa **Publish to cloud** para volver a publicar desde el panel cuando corresponda. Tras consultar el catálogo, confirma que la API ve la revisión publicada en `/readyz`.

En una reconstrucción completa, mantén el mismo `QDRANT_COLLECTION` entre la API y el indexador. El indexador verifica una colección temporal y conserva la colección anterior al activar la nueva. Antes de reconstruir en local, comprueba que haya espacio para mantener la colección activa y la temporal. Para cambiar la dimensión de los vectores, prepara una colección nueva antes de cambiar el destino de las consultas.

### Desarrollo y diagnóstico del indexador

- [Indexador de desarrollo](../scripts/local/run_indexer_dev.sh) — Inicia el servicio con el código local montado.
- [Indexador GPU](../scripts/local/run_indexer_gpu.sh) — Usa una imagen de ejecución con CUDA y conserva la caché del modelo.
- [Comprobación de Cloudflare Workers AI](../scripts/local/verify_cloudflare_embed.py) — Comprueba que el proveedor devuelve la dimensión esperada.

```bash
grpcurl -proto proto/lirify.proto -plaintext localhost:50052 \
  lirify.v1.LirifyIndexerService/GetLocalIndex
docker compose --profile indexer logs -f local-indexer
```

Para el perfil GPU, consulta los registros de `local-indexer-gpu` con `--profile gpu`.

## Evaluación de la búsqueda

### TF-IDF

El corpus de prueba contiene 40 canciones y 35 consultas anotadas. Incluye búsquedas por fragmento, título o artista y paráfrasis. El evaluador también comprueba que las recomendaciones no repitan canciones de los resultados principales.

```bash
PYTHONPATH=services/api/app python scripts/eval_retrieval.py
```

El resultado reproducido en la revisión fue un MRR@10 de 0,8857. La integración continua exige al menos 0,85 en este conjunto. [Script de evaluación](../scripts/eval_retrieval.py)

### Qwen3

Usa un entorno de prueba con el indexador local disponible en `127.0.0.1:8082` y el modelo `Qwen/Qwen3-Embedding-0.6B`. El [script del indexador de desarrollo](../scripts/local/run_indexer_dev.sh) lo inicia con `LOAD_ON_START=0` de forma predeterminada. Instala NumPy y Requests en el entorno de Python donde ejecutarás la prueba.

La prueba usa el mismo corpus anotado. Genera vectores para letras y consultas, los normaliza y ordena las pistas por similitud coseno. Mide el modelo de forma aislada. El ranking de producción también usa candidatos de Qdrant y pondera título y artista. Registra la revisión del modelo, el dispositivo y la configuración de los lotes al guardar el resultado.

```bash
PYTHONPATH=services/api/app:scripts python - <<'PY'
import json

import numpy as np
import requests

from eval_retrieval import CORPUS, QUERIES, evaluate_queries


def embed(texts):
    response = requests.post(
        "http://127.0.0.1:8082/db/embed",
        json={"texts": texts},
        timeout=120,
    )
    response.raise_for_status()
    payload = response.json()
    assert payload["model"] == "Qwen/Qwen3-Embedding-0.6B"
    assert payload["dim"] == 1024 and len(payload["vectors"]) == len(texts)
    vectors = np.asarray(payload["vectors"], dtype=float)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)


lyrics = [track["lyrics"] for track in CORPUS]
documents = np.vstack([embed(lyrics[start:start + 8]) for start in range(0, len(lyrics), 8)])


def rank(query):
    vector = embed([f"Instruct: Retrieve the song that contains this lyric fragment\nQuery: {query}"])[0]
    indices = np.argsort(-(documents @ vector), kind="stable")[:10]
    return [CORPUS[index]["video_id"] for index in indices]


print(json.dumps(evaluate_queries(QUERIES, rank, k=10, repeats=1), indent=2))
PY
```

## Producción en Cloud Run

Cloud Run ejecuta la API, la aplicación web y el panel. El panel requiere acceso IAM. El indexador de listas se ejecuta aparte. Configura MongoDB Atlas para el catálogo y Qdrant Cloud para los vectores. [Arquitectura](ARCHITECTURE.md)

### Preparar el proyecto

Para una instalación nueva, prepara un proyecto de Google Cloud con facturación habilitada, credenciales de administración para el aprovisionamiento inicial, acceso al repositorio de GitHub y control del DNS si vas a publicar dominios propios. Instala `gcloud` y Terraform.

1. Selecciona el proyecto en `gcloud` y autentica Terraform con `gcloud auth application-default login`. El ID del despliegue existente es `lirify-514907`.
2. Aplica [`infra/bootstrap`](../infra/bootstrap/) para crear el registro de imágenes, la identidad de despliegue y el almacenamiento del estado. En `github_repository` indica el propietario y nombre reales del repositorio. La federación de identidad comprueba ese valor.
3. Crea un usuario de aplicación en Atlas con acceso al catálogo. Guarda la cadena de conexión en `MONGODB_URI` y configura el acceso de red según la salida del entorno.
4. Crea un clúster de Qdrant y una clave de API. Guarda los valores en `QDRANT_URL` y `QDRANT_API_KEY` y usa la misma colección en la API y el indexador.
5. Genera el token de la interfaz de bots con `openssl rand -hex 32` y guárdalo como `BOT_INGEST_API_KEY`.

Ejemplo de aprovisionamiento inicial, desde la raíz del repositorio y con `GCP_PROJECT_ID`, `GCP_REGION` y `GITHUB_REPOSITORY` definidos en el entorno:

```bash
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap apply \
  -var "project_id=$GCP_PROJECT_ID" \
  -var "region=$GCP_REGION" \
  -var "github_repository=$GITHUB_REPOSITORY"
```

Para el despliegue existente, conserva el estado del aprovisionamiento inicial. Trátalo como material restringido junto con el estado remoto y los planes guardados. Pueden contener los valores de las versiones de Secret Manager gestionadas por Terraform.

### Configurar GitHub Actions

En la configuración de GitHub, abre **Secrets and variables → Actions** y registra los datos que usa [el flujo de despliegue](../.github/workflows/deploy.yml). Usa el ámbito que selecciona el flujo. Por defecto, el entorno de GitHub Actions se llama `Lirify`. `DEPLOY_ENVIRONMENT` o la entrada de un despliegue manual pueden seleccionar otro.

| Tipo | Nombre | Valor |
| --- | --- | --- |
| Variable | `GCP_PROJECT_ID` / `GCP_REGION` | Proyecto y región de Cloud Run. |
| Variable | `TF_STATE_BUCKET` | Salida `state_bucket` del aprovisionamiento. |
| Variable | `GCP_WORKLOAD_IDENTITY_PROVIDER` | Salida `workload_identity_provider`. |
| Variable | `GCP_DEPLOY_SERVICE_ACCOUNT` | Salida `deploy_service_account`. |
| Variable | `DASHBOARD_INVOKER_MEMBERS` | Lista JSON de operadores autorizados por IAM. |
| Variable | `ENABLE_DOMAIN_MAPPINGS` | Habilita el mapeo después de verificar el dominio. |
| Secreto | `MONGODB_URI` | Conexión de Atlas. |
| Secreto | `QDRANT_URL` / `QDRANT_API_KEY` | URL y clave de Qdrant. |
| Secreto | `BOT_INGEST_API_KEY` | Token de la interfaz de bots. |

Para usar Cloudflare Workers AI, proporciona `CF_ACCOUNT_ID` y `CF_API_TOKEN`. El [script de configuración de GitHub](../scripts/setup-github.sh) verifica variables y secretos con `--check` y permite indicar el ámbito con `--env`.

### Desplegar y verificar

El flujo `deploy.yml` se ejecuta con cambios en `main` o mediante ejecución manual. Las comprobaciones de calidad y configuración preceden a la publicación de imágenes y a la actualización de los servicios con Terraform.

1. Obtén las URL de los servicios en el resumen de la ejecución o con `gcloud run services list`.
2. Comprueba `/health` y `/readyz` en la API. Verifica `/stats` para revisar el catálogo y el almacén vectorial.
3. Para verificar el panel con una identidad autorizada, ejecuta `gcloud run services proxy lirify-index --region us-central1` en el despliegue existente y abre la URL local que indique el comando.
4. Si usas dominios propios, verifica el dominio en Google Cloud antes de habilitar el mapeo. Añade los registros que devuelve Terraform y comprueba el certificado antes de dirigir tráfico. [Procedimiento de dominios](DOMAIN_MIGRATION.md)

Para verificar gRPC en el despliegue existente, usa el destino TLS de la API:

```bash
API=$(gcloud run services describe lirify-api --region us-central1 --format='value(status.url)')
curl --fail --silent --show-error "$API/health"
curl --fail --silent --show-error "$API/readyz"
grpcurl -proto proto/lirify.proto -H "x-lirify-client: runbook" \
  "${API#https://}:443" lirify.v1.LirifyService/GetIndexStats
```

### Operación y reversión

| Tarea | Procedimiento |
| --- | --- |
| Volver a desplegar una revisión | Ejecuta el flujo manual con el commit que quieres publicar. |
| Rotar una credencial | Actualiza el secreto correspondiente en GitHub y vuelve a ejecutar el flujo para crear la nueva versión en Secret Manager. |
| Verificar una publicación de catálogo | Consulta la API y comprueba que la revisión de `/readyz` coincide con la publicada. |
| Cambiar de colección vectorial | Prepara y verifica la colección nueva antes de actualizar `QDRANT_COLLECTION` en la API y el indexador. |
| Revertir la aplicación | Dirige el tráfico a una revisión anterior conocida y comprueba las rutas de salud. |
| Restaurar los vectores | Recupera la colección previa mediante su alias activo. Esta operación es independiente de la revisión de Cloud Run. |

## Diagnóstico

| Síntoma | Qué comprobar |
| --- | --- |
| Faltan variables o secretos durante el despliegue | Verifica el ámbito que selecciona `DEPLOY_ENVIRONMENT` y los nombres que espera el flujo. |
| El panel responde, pero `/readyz` devuelve `503` | Comprueba el destino gRPC y los registros de la API. |
| `/stats` indica `tracks_store = memory` | Verifica que la revisión recibe `MONGODB_URI`. |
| Las recomendaciones semánticas están vacías | Comprueba Qdrant, el proveedor de vectores y que la colección activa tenga datos del modelo correcto. |
| La API rechaza `IndexPlaylist` | Envía la operación al indexador local. |
| El certificado permanece pendiente | Revisa la verificación del dominio, los registros DNS y el estado del mapeo en Cloud Run. |
