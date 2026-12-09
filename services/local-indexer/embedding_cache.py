"""Persistent SQLite embedding cache and CUDA OOM-safe batch encoding."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

EMBEDDING_DEVICE = (os.environ.get("EMBEDDING_DEVICE") or "auto").strip().lower()
EMBEDDING_DTYPE = (os.environ.get("EMBEDDING_DTYPE") or "float16").strip().lower()
EMBEDDING_BATCH = int(os.environ.get("EMBEDDING_BATCH_SIZE", "4"))
EMBEDDING_MAX_CHARS = int(os.environ.get("EMBEDDING_MAX_CHARS", "6000"))
# Characters are not tokens: CJK lyrics hit ~1 token/char, so cap tokens for 4 GB GPUs.
EMBEDDING_MAX_TOKENS = int(os.environ.get("EMBEDDING_MAX_TOKENS", "1024"))
# Encode in chunks and clear CUDA cache between them to prevent VRAM fragmentation.
EMBEDDING_CHUNK = int(os.environ.get("EMBEDDING_CHUNK", "256"))
EMBEDDING_CACHE_DIR = (os.environ.get("EMBEDDING_CACHE_DIR") or "").strip()

_CACHE_LOCK = threading.Lock()


def select_device() -> str:
    """Resolve the torch device ('cuda' or 'cpu') respecting EMBEDDING_DEVICE."""
    if EMBEDDING_DEVICE in {"cpu", "cuda"}:
        if EMBEDDING_DEVICE == "cuda" and not _cuda_available(warn=True):
            return "cpu"
        return EMBEDDING_DEVICE
    return "cuda" if _cuda_available(warn=False) else "cpu"


def _cuda_available(warn: bool) -> bool:
    try:
        import torch

        if torch.cuda.is_available():
            return True
        if warn:
            print(
                "[lirify] EMBEDDING_DEVICE=cuda but CUDA is unavailable; falling back to CPU",
                flush=True,
            )
        return False
    except ImportError:
        if warn:
            print("[lirify] torch is missing; falling back to CPU embeddings", flush=True)
        return False


def load_sentence_transformer(modelo_id: str) -> tuple[Any, str]:
    """Instantiate SentenceTransformer with configured device, dtype, and token cap."""
    dispositivo = select_device()
    opciones: dict[str, Any] = {"device": dispositivo}
    if dispositivo == "cuda" and EMBEDDING_DTYPE in {"float16", "half"}:
        try:
            import torch

            opciones["model_kwargs"] = {"torch_dtype": torch.float16}
        except ImportError:
            pass
    modelo = _build_sentence_transformer(modelo_id, opciones)
    try:
        modelo.max_seq_length = max(1, EMBEDDING_MAX_TOKENS)
    except (AttributeError, ValueError):
        pass
    if dispositivo == "cpu":
        try:
            import torch

            torch.set_num_threads(max(1, os.cpu_count() or 1))
        except ImportError:
            pass
    print(
        f"[lirify] embeddings on {dispositivo} "
        f"(batch={EMBEDDING_BATCH}, dtype={EMBEDDING_DTYPE if dispositivo == 'cuda' else 'float32'}, "
        f"max_tokens={EMBEDDING_MAX_TOKENS})",
        flush=True,
    )
    return modelo, dispositivo


def _build_sentence_transformer(modelo_id: str, opciones: dict[str, Any]) -> Any:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(modelo_id, **opciones)


def release_cuda_cache(device: str) -> None:
    """Drop the caching allocator's free blocks after a chunk."""
    if device != "cuda":
        return
    try:
        import torch
    except ImportError:
        return
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def encode_in_chunks(modelo: Any, textos: Sequence[str], device: str) -> np.ndarray:
    """Encode texts in bounded chunks, halving batch size on CUDA OOM."""
    tamano = max(1, EMBEDDING_BATCH)
    bloque = max(tamano, EMBEDDING_CHUNK)
    salidas = []
    for inicio in range(0, len(textos), bloque):
        trozo = textos[inicio : inicio + bloque]
        tamano = _encode_chunk_with_oom_backoff(modelo, trozo, tamano, device, salidas)
        release_cuda_cache(device)
    return np.concatenate([np.asarray(salida) for salida in salidas], axis=0)


def _encode_chunk_with_oom_backoff(
    modelo: Any,
    trozo: Sequence[str],
    tamano: int,
    device: str,
    salidas: list[Any],
) -> int:
    while True:
        try:
            salidas.append(
                modelo.encode(
                    trozo,
                    batch_size=tamano,
                    convert_to_numpy=True,
                    show_progress_bar=False,
                )
            )
            return tamano
        except RuntimeError as exc:
            if "out of memory" not in str(exc).lower() or tamano <= 1:
                raise
            tamano = max(1, tamano // 2)
            print(f"[lirify] CUDA OOM while embedding; retrying with batch={tamano}", flush=True)
            release_cuda_cache(device)


class EmbeddingCache:
    """SQLite WAL-backed embedding cache keyed by model ID, token cap, and text."""

    def __init__(self, cache_dir: str, modelo_id: str) -> None:
        self.cache_dir = cache_dir
        self.modelo_id = modelo_id
        self.hits = 0
        self.misses = 0

    def path(self) -> str:
        return os.path.join(self.cache_dir, "embeddings.sqlite3")

    def key_for(self, texto: str) -> str:
        raw = f"{self.modelo_id}\x00{EMBEDDING_MAX_TOKENS}\x00{texto}".encode("utf-8", "replace")
        return hashlib.sha256(raw).hexdigest()

    def read(self, claves: Sequence[str]) -> dict[str, list[float]]:
        if not self.cache_dir:
            return {}
        os.makedirs(self.cache_dir, exist_ok=True)
        encontrados: dict[str, list[float]] = {}
        with _CACHE_LOCK:
            conexion = sqlite3.connect(self.path(), timeout=30)
            try:
                conexion.execute(
                    "CREATE TABLE IF NOT EXISTS embeddings "
                    "(key TEXT PRIMARY KEY, dim INTEGER, vector BLOB)"
                )
                for clave in claves:
                    fila = conexion.execute(
                        "SELECT dim, vector FROM embeddings WHERE key = ?", (clave,)
                    ).fetchone()
                    if not fila:
                        continue
                    dim, blob = fila
                    vector = np.frombuffer(blob, dtype=np.float32)
                    if len(vector) == dim:
                        encontrados[clave] = vector.tolist()
            finally:
                conexion.close()
        return encontrados

    def write(self, filas: Sequence[tuple[str, np.ndarray]]) -> None:
        if not self.cache_dir or not filas:
            return
        os.makedirs(self.cache_dir, exist_ok=True)
        with _CACHE_LOCK:
            conexion = sqlite3.connect(self.path(), timeout=30)
            try:
                conexion.execute("PRAGMA journal_mode=WAL")
                conexion.execute(
                    "CREATE TABLE IF NOT EXISTS embeddings "
                    "(key TEXT PRIMARY KEY, dim INTEGER, vector BLOB)"
                )
                conexion.executemany(
                    "INSERT OR REPLACE INTO embeddings (key, dim, vector) VALUES (?, ?, ?)",
                    [
                        (clave, len(vec), np.asarray(vec, dtype=np.float32).tobytes())
                        for clave, vec in filas
                    ],
                )
                conexion.commit()
            finally:
                conexion.close()

    def encode_with_cache(
        self, textos: Sequence[str], encode_fn: Callable[[Sequence[str]], np.ndarray]
    ) -> np.ndarray:
        recortados = [(texto or "")[:EMBEDDING_MAX_CHARS] for texto in textos]
        claves = [self.key_for(texto) for texto in recortados]
        cacheados = self.read(claves) if self.cache_dir else {}
        faltantes = [i for i, clave in enumerate(claves) if clave not in cacheados]
        self.hits += len(recortados) - len(faltantes)
        self.misses += len(faltantes)

        if faltantes:
            vectores = encode_fn([recortados[i] for i in faltantes])
            matriz = np.asarray(vectores, dtype=np.float32).reshape(len(faltantes), -1)
            for pos, idx in enumerate(faltantes):
                cacheados[claves[idx]] = matriz[pos].tolist()
            self.write([(claves[idx], matriz[pos]) for pos, idx in enumerate(faltantes)])

        return np.asarray([cacheados[clave] for clave in claves], dtype=np.float32)
