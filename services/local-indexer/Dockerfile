# Standalone local indexer: owns ingestion, the core.py engine and every
# Atlas/Qdrant write. It does not import the cloud API.
#
# Build from the repository root (needs the generated gRPC stubs):
#   docker build -f services/local-indexer/Dockerfile .
FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    GRPC_HOST=0.0.0.0 \
    ADMIN_HOST=0.0.0.0 \
    GRPC_PORT=50051

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /bin/uv
COPY services/local-indexer/requirements.txt services/local-indexer/torch-cpu.in /tmp/
RUN uv pip install --system --no-cache --no-deps --index-url https://download.pytorch.org/whl/cpu -r /tmp/torch-cpu.in \
    && uv pip install --system --no-cache --no-deps -r /tmp/requirements.txt \
    && uv pip check --system \
    && python -c "from nltk import download; assert download('stopwords', quiet=True, raise_on_error=True)"

COPY services/api/app/lirifypb/ /app/lirifypb/
COPY services/local-indexer/nlp.py /app/nlp.py
COPY services/local-indexer/embedding_cache.py /app/embedding_cache.py
COPY services/local-indexer/publisher.py /app/publisher.py
COPY services/local-indexer/core.py /app/core.py
COPY services/local-indexer/ingest.py /app/ingest.py
COPY services/local-indexer/lyrics_sources.py /app/lyrics_sources.py
COPY services/local-indexer/pipeline.py /app/pipeline.py
COPY services/local-indexer/db_admin.py /app/db_admin.py
COPY services/local-indexer/admin_api.py /app/admin_api.py
COPY services/local-indexer/local_server.py /app/local_server.py
COPY services/local-indexer/run.sh /run.sh
RUN chmod +x /run.sh

EXPOSE 50051 8080
CMD ["/run.sh"]
