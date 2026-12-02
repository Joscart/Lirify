#!/usr/bin/env bash
# Run the local indexer on the GPU WITHOUT building an image.
#
# The CUDA runtime + torch come from the pulled PyTorch image; app dependencies,
# the HF model, NLTK data and the embedding cache live in named volumes and are
# reused on every restart. The container joins the compose network with the
# usual name, so local-ui/api keep working unchanged.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NAME="${NAME:-lirify-local-indexer}"
IMAGE="${IMAGE:-pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime}"
NETWORK="${NETWORK:-lirify_default}"
LOAD_ON_START="${LOAD_ON_START:-1}"

docker image inspect "$IMAGE" >/dev/null 2>&1 || docker pull "$IMAGE"
docker network inspect "$NETWORK" >/dev/null 2>&1 || docker network create "$NETWORK"
for volume in lirify_hf_cache lirify_embedding_cache lirify_pydeps lirify_nltk; do
  docker volume create "$volume" >/dev/null
done

docker rm -f "$NAME" >/dev/null 2>&1 || true

docker run -d --name "$NAME" \
  --restart unless-stopped \
  --gpus all \
  --network "$NETWORK" \
  --network-alias local-indexer \
  --env-file "$ROOT/.env" \
  -e GRPC_HOST=0.0.0.0 \
  -e ADMIN_HOST=0.0.0.0 \
  -e GRPC_PORT=50051 \
  -e ADMIN_PORT=8080 \
  -e EMBEDDING_DEVICE=cuda \
  -e EMBEDDING_DTYPE=float16 \
  -e EMBEDDING_BATCH_SIZE="${EMBEDDING_BATCH_SIZE:-4}" \
  -e EMBEDDING_MAX_CHARS="${EMBEDDING_MAX_CHARS:-6000}" \
  -e EMBEDDING_MAX_TOKENS="${EMBEDDING_MAX_TOKENS:-1024}" \
  -e EMBEDDING_CACHE_DIR=/data/embedding-cache \
  -e HF_HOME=/root/.cache/huggingface \
  -e NLTK_DATA=/data/nltk \
  -e LOAD_ON_START="$LOAD_ON_START" \
  -e PUBLISH_ON_INDEX="${PUBLISH_ON_INDEX:-1}" \
  -e PUBLISH_BATCH_SIZE="${PUBLISH_BATCH_SIZE:-200}" \
  -e PYTHONPATH=/app:/repo/services/api/app \
  -e PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
  -p "127.0.0.1:50052:50051" \
  -p "127.0.0.1:8082:8080" \
  -v "$ROOT/services/local-indexer:/app:ro" \
  -v "$ROOT:/repo:ro" \
  -v lirify_hf_cache:/root/.cache/huggingface \
  -v lirify_embedding_cache:/data/embedding-cache \
  -v lirify_pydeps:/opt/venv \
  -v lirify_nltk:/data/nltk \
  -v "$ROOT/scripts/local/gpu_entrypoint.sh:/entrypoint.sh:ro" \
  --entrypoint /entrypoint.sh \
  "$IMAGE" >/dev/null

echo "container: $NAME (GPU, no build)"
echo "gRPC:      127.0.0.1:50052"
echo "admin:     127.0.0.1:8082"
echo "logs:      docker logs -f $NAME"
