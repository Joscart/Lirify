"""Incremental cloud publication of songs (MongoDB Atlas) and vectors (Qdrant Cloud)."""

from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

_NAMESPACE_PUNTOS = uuid.UUID("6f0a1f4e-7c2b-5c6d-9f10-1b2c3d4e5f60")
_VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")


def id_punto(video_id: str) -> str:
    """Return deterministic UUIDv5 point id for Qdrant from a YouTube video_id."""
    return str(uuid.uuid5(_NAMESPACE_PUNTOS, video_id))


@dataclass(frozen=True)
class PublishTarget:
    """Resolved cloud storage coordinates for a publish operation."""

    mongo_uri: str
    db_name: str
    qdrant_url: str
    qdrant_api_key: str
    collection: str
    batch_size: int = 64

    @classmethod
    def from_args(
        cls,
        mongo_uri: str | None = None,
        db_name: str | None = None,
        qdrant_url: str | None = None,
        qdrant_api_key: str | None = None,
        coleccion: str | None = None,
        lote: int = 64,
    ) -> PublishTarget:
        uri = (mongo_uri or os.environ.get("MONGODB_URI") or os.environ.get("MONGO_URI") or "").strip()
        if not uri:
            raise RuntimeError("MONGODB_URI is required to publish")
        return cls(
            mongo_uri=uri,
            db_name=db_name or os.environ.get("MONGODB_DB") or "lirify",
            qdrant_url=(qdrant_url or os.environ.get("QDRANT_URL") or "").strip(),
            qdrant_api_key=(qdrant_api_key or os.environ.get("QDRANT_API_KEY") or "").strip(),
            collection=(coleccion or os.environ.get("QDRANT_COLLECTION") or "lirify_lyrics_qwen3").strip(),
            batch_size=max(1, lote),
        )


def build_mongo_document(cancion: dict[str, Any], ahora: float | None = None) -> dict[str, Any] | None:
    """Convert a track dict into the MongoDB Atlas `songs` document schema."""
    video_id = str(cancion.get("video_id") or cancion.get("videoId") or "")
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        return None
    letra = str(cancion.get("lyrics") or "")
    if not letra.strip():
        return None
    return {
        "videoId": video_id,
        "title": str(cancion.get("track") or cancion.get("title") or ""),
        "youtubeTitle": str(cancion.get("title") or cancion.get("track") or ""),
        "artist": str(cancion.get("artist") or ""),
        "language": str(cancion.get("language") or ""),
        "languages": list(
            cancion.get("languages")
            or cancion.get("idiomas_detectados")
            or ([cancion.get("language")] if cancion.get("language") else [])
        ),
        "lyrics": letra,
        "backend": str(cancion.get("backend") or ""),
        "schemaVersion": 1,
        "updatedAt": ahora or time.time(),
    }


def _qdrant_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key
    return headers


def _ensure_qdrant_collection(recurso: str, cabeceras: dict[str, str], dim: int, collection: str) -> None:
    import requests

    respuesta = requests.get(recurso, headers=cabeceras, timeout=15)
    if respuesta.status_code == 404:
        creada = requests.put(
            recurso,
            headers=cabeceras,
            json={"vectors": {"size": dim, "distance": "Cosine"}},
            timeout=30,
        )
        if creada.status_code >= 400:
            raise RuntimeError(f"qdrant create {collection} -> {creada.status_code}: {creada.text[:300]}")
    elif respuesta.status_code >= 400:
        raise RuntimeError(f"Qdrant collection lookup failed ({respuesta.status_code})")


def upsert_qdrant_points(
    target: PublishTarget, puntos: list[dict[str, Any]], dim: int
) -> int:
    """Create the Qdrant collection if absent and upsert vector points in batches."""
    import requests

    if not puntos or not target.qdrant_url:
        return 0
    cabeceras = _qdrant_headers(target.qdrant_api_key)
    recurso = f"{target.qdrant_url.rstrip('/')}/collections/{target.collection}"
    _ensure_qdrant_collection(recurso, cabeceras, dim, target.collection)

    escritos = 0
    for inicio in range(0, len(puntos), target.batch_size):
        chunk = puntos[inicio : inicio + target.batch_size]
        subida = requests.put(
            f"{recurso}/points?wait=true",
            headers=cabeceras,
            json={"points": chunk},
            timeout=60,
        )
        if subida.status_code >= 400 or (subida.json().get("result") or {}).get("status") != "completed":
            raise RuntimeError(f"qdrant upsert -> {subida.status_code}: {subida.text[:300]}")
        escritos += len(chunk)
    return escritos


def upsert_mongo_songs(
    target: PublishTarget, canciones: list[dict[str, Any]], estadisticas: dict[str, Any]
) -> tuple[int, int]:
    """Bulk-upsert songs into MongoDB Atlas and atomically increment `index_stats.revision`."""
    from pymongo import MongoClient, UpdateOne

    cliente = MongoClient(target.mongo_uri, serverSelectionTimeoutMS=15000)
    try:
        base = cliente[target.db_name]
        try:
            base["songs"].create_index("videoId", unique=True)
            base["songs"].create_index("language")
        except Exception as exc:  # noqa: BLE001 - existing cluster keeps serving
            print(f"[lirify] song indexes not created: {exc}", flush=True)

        operaciones = [
            UpdateOne(
                {"videoId": cancion["videoId"]},
                {"$set": cancion, "$setOnInsert": {"createdAt": cancion["updatedAt"]}},
                upsert=True,
            )
            for cancion in canciones
        ]
        resultado = base["songs"].bulk_write(operaciones, ordered=False)
        escritos = int(resultado.upserted_count + resultado.modified_count)

        base["index_stats"].update_one(
            {"_id": "global"},
            {"$set": {"build": estadisticas, "updatedAt": time.time(), "schemaVersion": 1}, "$inc": {"revision": 1}},
            upsert=True,
        )
        documento = base["index_stats"].find_one({"_id": "global"}) or {}
        return escritos, int(documento.get("revision") or 0)
    finally:
        cliente.close()
