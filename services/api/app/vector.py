"""Read-only Qdrant Cloud access for pre-computed LLM embeddings.

The local indexer publishes one Qwen3-Embedding-0.6B vector per committed track
(or the cloud single-track importer upserts one point via Cloudflare Workers AI).
No matrices are stored or rebuilt here.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import requests

SERVE_ONLY = os.environ.get("SERVE_ONLY", "1").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}

DEFAULT_DIM = int(os.environ.get("QDRANT_VECTOR_SIZE", "1024"))
COLLECTION = os.environ.get("QDRANT_COLLECTION", "lirify_lyrics_qwen3")

# Namespaced UUIDs are what Qdrant accepts as point ids; video ids are not UUIDs.
_POINT_NAMESPACE = uuid.UUID("6f0a1f4e-7c2b-5c6d-9f10-1b2c3d4e5f60")


def point_id(video_id: str) -> str:
    return str(uuid.uuid5(_POINT_NAMESPACE, video_id))


class VectorStore:
    backend = "none"
    dim = DEFAULT_DIM
    read_only = SERVE_ONLY

    def healthy(self) -> bool:
        return False

    def ensure(self) -> bool:
        return False

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        return 0

    def delete(self, video_ids: list[str]) -> int:
        return 0

    def count(self) -> int:
        return 0

    def neighbours(self, video_id: str, limit: int = 10) -> list[tuple[str, float]]:
        return []

    def search_vector(
        self, vector: list[float], limit: int = 10
    ) -> list[tuple[dict[str, Any], float]]:
        return []

    def vector(self, video_id: str) -> list[float] | None:
        return None


class QdrantStore(VectorStore):
    backend = "qdrant"

    def __init__(self, url: str, api_key: str = "", dim: int = DEFAULT_DIM) -> None:
        self.base = url.rstrip("/")
        self.api_key = api_key
        self.dim = dim
        self.collection = COLLECTION
        self.read_only = SERVE_ONLY
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
        if api_key:
            self.session.headers.update({"api-key": api_key})
        self._ready = False

    def _url(self, path: str) -> str:
        return f"{self.base}/collections/{self.collection}{path}"

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any] | None:
        try:
            response = self.session.request(
                method,
                self._url(path),
                timeout=float(os.environ.get("QDRANT_TIMEOUT", "15")),
                **kwargs,
            )
        except requests.RequestException as exc:
            print(f"[lirify] qdrant request failed: {exc}", flush=True)
            return None
        if response.status_code == 404:
            self._ready = False
            return None
        if response.status_code >= 400:
            print(
                f"[lirify] qdrant {method} {path} -> {response.status_code}: {response.text[:300]}",
                flush=True,
            )
            return None
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}

    def healthy(self) -> bool:
        try:
            response = self.session.get(
                f"{self.base}/collections/{self.collection}", timeout=10
            )
            return response.status_code == 200
        except requests.RequestException:
            return False

    def ensure(self) -> bool:
        if self._ready:
            return True
        existing = self._request("GET", "")
        if existing is None:
            if self.read_only:
                print(
                    f"[lirify] qdrant collection {self.collection} does not exist; "
                    "read-only replica will serve no recommendations",
                    flush=True,
                )
                return False
            created = self._request(
                "PUT",
                "",
                json={"vectors": {"size": self.dim, "distance": "Cosine"}},
            )
            self._ready = created is not None
            return self._ready
        size = (
            existing.get("result", {})
            .get("config", {})
            .get("params", {})
            .get("vectors", {})
            .get("size")
        )
        if size and int(size) != self.dim:
            message = (
                f"qdrant collection {self.collection!r} has dimension {size}, "
                f"but this process is configured for {self.dim}."
            )
            print(f"[lirify] {message}", flush=True)
            if not self.read_only:
                raise RuntimeError(message)
            self.dim = int(size)
        self._ready = True
        return True

    def count(self) -> int:
        payload = self._request("POST", "/points/count", json={"exact": True})
        if not payload:
            return 0
        return int(payload.get("result", {}).get("count", 0))

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        if not points or not self.ensure():
            return 0
        written = 0
        for start in range(0, len(points), 64):
            chunk = points[start : start + 64]
            payload = self._request("PUT", "/points?wait=true", json={"points": chunk}) or {}
            if (payload.get("result") or {}).get("status") != "completed":
                break
            written += len(chunk)
        return written

    def delete(self, video_ids: list[str]) -> int:
        if self.read_only or not video_ids or not self.ensure():
            return 0
        ids = [point_id(v) for v in video_ids if v]
        self._request("POST", "/points/delete?wait=true", json={"points": ids})
        return len(ids)

    def neighbours(self, video_id: str, limit: int = 10) -> list[tuple[str, float]]:
        if not video_id or not self.ensure():
            return []
        seed = self._request("GET", f"/points/{point_id(video_id)}?with_vector=true")
        if not seed:
            return []
        result = seed.get("result") or {}
        vector = result.get("vector")
        if isinstance(vector, dict):
            vector = next(iter(vector.values()), None)
        if not vector:
            return []
        payload = self._request(
            "POST",
            "/points/search",
            json={
                "vector": vector,
                "limit": max(1, min(limit + 1, 500)),
                "with_payload": True,
                "filter": {"must_not": [{"has_id": [point_id(video_id)]}]},
            },
        )
        hits = (payload or {}).get("result") or []
        out: list[tuple[str, float]] = []
        for hit in hits:
            candidate = (hit.get("payload") or {}).get("video_id")
            if candidate:
                out.append((candidate, float(hit.get("score", 0.0))))
        return out[:limit]

    def vector(self, video_id: str) -> list[float] | None:
        """Stored embedding for one song (used to score exact-title hits)."""
        if not video_id or not self.ensure():
            return None
        payload = self._request("GET", f"/points/{point_id(video_id)}?with_vector=true")
        result = (payload or {}).get("result") or {}
        stored = result.get("vector")
        if isinstance(stored, dict):
            stored = next(iter(stored.values()), None)
        return [float(value) for value in stored] if stored else None

    def search_vector(
        self, vector: list[float], limit: int = 10
    ) -> list[tuple[dict[str, Any], float]]:
        if not vector or not self.ensure():
            return []
        payload = self._request(
            "POST",
            "/points/search",
            json={
                "vector": vector,
                "limit": max(1, min(limit, 500)),
                "with_payload": True,
                "with_vector": False,
            },
        )
        hits = (payload or {}).get("result") or []
        out: list[tuple[dict[str, Any], float]] = []
        for hit in hits:
            meta = hit.get("payload") or {}
            if meta.get("video_id"):
                out.append((meta, float(hit.get("score", 0.0))))
        return out[:limit]


class NullVectorStore(VectorStore):
    backend = "none"


_VECTORS: VectorStore | None = None


def get_vector_store() -> VectorStore:
    global _VECTORS
    if _VECTORS is not None:
        return _VECTORS
    url = (os.environ.get("QDRANT_URL") or "").strip()
    if not url:
        print(
            "[lirify] QDRANT_URL is not set; no pre-computed embeddings to recommend from.",
            flush=True,
        )
        _VECTORS = NullVectorStore()
        return _VECTORS
    _VECTORS = QdrantStore(
        url, os.environ.get("QDRANT_API_KEY", "").strip(), DEFAULT_DIM
    )
    return _VECTORS


def reset_vector_store() -> None:
    global _VECTORS
    _VECTORS = None
