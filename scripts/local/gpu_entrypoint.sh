#!/usr/bin/env bash
# First start: build a venv that inherits torch/CUDA from the PyTorch base image,
# then install only the app dependencies. The venv and the NLTK data live in
# volumes, so restarts reuse them (requirements-hash guarded).
set -euo pipefail

VENV=/opt/venv
REQ=/app/requirements.txt
HASH="$(sha256sum "$REQ" | awk '{print $1}')"

if [[ ! -x "$VENV/bin/python" ]]; then
  echo "[lirify] creating runtime venv (torch comes from the base image)"
  python -m venv --system-site-packages "$VENV"
fi

if [[ ! -f "$VENV/.requirements" || "$(cat "$VENV/.requirements")" != "$HASH" ]]; then
  echo "[lirify] installing app dependencies into $VENV"
  "$VENV/bin/pip" install --no-cache-dir --upgrade pip
  "$VENV/bin/pip" install --no-cache-dir -r "$REQ"
  echo "$HASH" > "$VENV/.requirements"
else
  echo "[lirify] dependencies already staged in $VENV"
fi

export NLTK_DATA="${NLTK_DATA:-/data/nltk}"
mkdir -p "$NLTK_DATA"
"$VENV/bin/python" -c "import nltk; nltk.download('stopwords', quiet=True)" || true

export PATH="$VENV/bin:$PATH"
cd /app
exec "$VENV/bin/python" /app/local_server.py
