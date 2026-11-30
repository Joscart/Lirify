# =============================================================================
# Extracto literal de services/local-indexer/core.py
# Proyecto Lirify - etapa de indexacion. Solo se copian lineas de core.py;
# los encabezados indican el rango exacto del archivo original.
# =============================================================================


# --- core.py lineas 1-56: docstring del módulo, imports y constantes de configuración ---

"""Lirify core engine.

`Indexer` owns the whole index lifecycle in one place:

* text pipeline (normalise -> tokenise -> stopwords -> stemming),
* inverted index, vocabulary and TF-IDF/cosine matrices (local only),
* LLM embeddings (Qwen3-Embedding-0.6B through sentence-transformers),
* search and recommendation over the LLM embeddings,
* publication of songs + embeddings to MongoDB Atlas and Qdrant Cloud.

The cloud serving API never builds matrices: Atlas keeps the songs and Qdrant
keeps the pre-computed LLM embeddings, and that is all the web UI reads.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterable, Sequence
from typing import Any

import nltk
import numpy as np
from lingua import LanguageDetectorBuilder
from nltk.corpus import stopwords
from sentence_transformers import SentenceTransformer

JSON_LISTAS = ("ids", "titulos", "artistas", "idiomas", "backends", "letras")

_PALABRAS_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_ETIQUETA_LRC_RE = re.compile(r"^\[[A-Za-z]+:.*?\]$", re.MULTILINE)
_MARCA_TIEMPO_RE = re.compile(r"\[\d{1,2}:\d{2}(?::\d{2})?(?:\.\d{1,3})?\]")
_ETIQUETA_RE = re.compile(r"<[^>]+>")

CONFIANZA_MINIMA = float(os.environ.get("LANGUAGE_MIN_CONFIDENCE", "0.65"))
EMBEDDING_DEVICE = (os.environ.get("EMBEDDING_DEVICE") or "auto").strip().lower()
EMBEDDING_DTYPE = (os.environ.get("EMBEDDING_DTYPE") or "float16").strip().lower()
EMBEDDING_BATCH = int(os.environ.get("EMBEDDING_BATCH_SIZE", "4"))
EMBEDDING_MAX_CHARS = int(os.environ.get("EMBEDDING_MAX_CHARS", "6000"))
# Hard token cap for the encoder. Characters are not tokens: CJK lyrics hit one
# token per character, so a 6000-char text can be ~6000 tokens and blow the 4 GB
# card at batch > 4. 1024 tokens (~750 English words) already covers a full song.
EMBEDDING_MAX_TOKENS = int(os.environ.get("EMBEDDING_MAX_TOKENS", "1024"))
# Encode in chunks and release the CUDA cache between them: a single encode()
# over thousands of songs fragments VRAM until it raises CUDA OOM.
EMBEDDING_CHUNK = int(os.environ.get("EMBEDDING_CHUNK", "256"))
EMBEDDING_CACHE_DIR = (os.environ.get("EMBEDDING_CACHE_DIR") or "").strip()
_CACHE_LOCK = threading.Lock()

_NAMESPACE_PUNTOS = uuid.UUID("6f0a1f4e-7c2b-5c6d-9f10-1b2c3d4e5f60")

# --- core.py lineas 59-67: limpieza de letra e identificador estable de punto Qdrant ---

def limpiar_letra(texto: str) -> str:
    texto = _MARCA_TIEMPO_RE.sub(" ", texto or "")
    texto = _ETIQUETA_LRC_RE.sub(" ", texto)
    return _ETIQUETA_RE.sub(" ", texto).strip()


def id_punto(video_id: str) -> str:
    return str(uuid.uuid5(_NAMESPACE_PUNTOS, video_id))


# --- core.py lineas 69-140: estructuras de datos y estado del Indexer ---

class Indexer:
    def __init__(
        self,
        modelo_embeddings: Any = None,
        modelo_id: str | None = None,
        dimension_embeddings: int | None = None,
        cache_dir: str | None = None,
    ):
        self.STATES = {
            0: "En espera de documentos",
            1: "Inicializando",
            2: "Procesando documentos",
            3: "Indexando documentos",
        }
        self.state = 0
        self.languages = [
            "english",
            "spanish",
            "french",
            "german",
            "italian",
            "portuguese",
            "dutch",
            "swedish",
            "norwegian",
            "danish",
            "finnish",
        ]
        self.stop_words: dict[str, set] = {}
        self.stemmer: dict[str, Any] = {}
        self.inicializar_stopwords()
        self.inicializar_stemmer()

        self.inverted_index: dict[str, dict[int, list[int]]] = {}
        self.vocabulary: set = set()
        self.docs_id: set = set()

        self.ids: list[str] = []
        self.titulos: list[str] = []
        self.artistas: list[str] = []
        self.idiomas: list[str] = []
        self.idiomas_detectados: list[list[str]] = []
        self.backends: list[str] = []
        self.letras: list[str] = []

        self.matriz_incidencia = None
        self.matriz_bolsa_palabras = None
        self.matriz_tf = None
        self.vector_idf = None
        self.matriz_tfidf = None

        self.modelo_id = (
            modelo_id
            or os.environ.get("EMBEDDING_MODEL")
            or "Qwen/Qwen3-Embedding-0.6B"
        ).strip()
        self.modelo_embeddings = modelo_embeddings
        self.cache_dir = (
            cache_dir if cache_dir is not None else EMBEDDING_CACHE_DIR
        ).strip()
        self.cache_hits = 0
        self.cache_misses = 0
        self.embedding_device = "unknown"
        self.matriz_embeddings_llm: np.ndarray | None = None
        self.dimension_embeddings = int(
            dimension_embeddings or os.environ.get("EMBEDDING_DIM", "1024") or 1024
        )

        self.language_detector = LanguageDetectorBuilder.from_all_languages().build()

    # ------------------------------------------------------------------
    # Inicialización

# --- core.py lineas 352-470: detección de idioma por línea y pipeline de texto ---

    def detectar_idioma(self, texto: str) -> str | None:
        if not (texto or "").strip():
            return None
        idioma_detectado = self.language_detector.detect_language_of(texto)
        return idioma_detectado.name.lower() if idioma_detectado else None

    def detectar_idiomas(self, texto: str, minimo: int = 8) -> list[str]:
        """Every language detected line by line, in first-appearance order.

        Short or metadata-only lines are skipped (timestamps, ``[ar:...]`` tags),
        and the primary language of the song is usually the first entry.
        """
        detectados: list[str] = []
        for linea in (texto or "").splitlines():
            limpia = _MARCA_TIEMPO_RE.sub(" ", linea)
            limpia = _ETIQUETA_LRC_RE.sub(" ", limpia).strip()
            if len(limpia) < minimo or len(_PALABRAS_RE.findall(limpia)) < 3:
                continue

            try:
                valores = self.language_detector.compute_language_confidence_values(
                    limpia
                )
            except AttributeError:
                valores = []
            if valores:
                mejor = valores[0]
                if float(getattr(mejor, "value", 0.0)) < CONFIANZA_MINIMA:
                    continue
                deteccion = getattr(mejor, "language", None)
            else:
                deteccion = self.language_detector.detect_language_of(limpia)
            if deteccion is None:
                continue

            try:
                codigo = deteccion.iso_code_639_1.name.lower()
            except (AttributeError, ValueError):
                codigo = deteccion.name.lower()
            if codigo and codigo not in detectados:
                detectados.append(codigo)
        return detectados

    def normalizar_texto(self, texto: str, idioma: str | None) -> str | None:
        if not texto:
            return None
        if idioma == "english":
            return re.sub(r"[^a-zA-Z0-9]", " ", texto).lower()
        if idioma == "spanish":
            return re.sub(r"[^a-zA-Z0-9áéíóúüñÁÉÍÓÚÜÑ]", " ", texto).lower()
        if idioma == "french":
            return re.sub(r"[^a-zA-Z0-9àâçéèêëîïôûùüÿñæœ]", " ", texto).lower()
        if idioma == "german":
            return re.sub(r"[^a-zA-Z0-9äöüßÄÖÜ]", " ", texto).lower()
        if idioma == "italian":
            return re.sub(r"[^a-zA-Z0-9àèéìíîòóùú]", " ", texto).lower()
        if idioma == "portuguese":
            return re.sub(r"[^a-zA-Z0-9áàâãçéêíóôõúü]", " ", texto).lower()
        if idioma == "dutch":
            return re.sub(r"[^a-zA-Z0-9áéíóúüñÁÉÍÓÚÜÑ]", " ", texto).lower()
        if idioma == "swedish":
            return re.sub(r"[^a-zA-Z0-9åäöÅÄÖ]", " ", texto).lower()
        if idioma in {"norwegian", "danish"}:
            return re.sub(r"[^a-zA-Z0-9æøåÆØÅ]", " ", texto).lower()
        if idioma == "finnish":
            return re.sub(r"[^a-zA-Z0-9äöÄÖ]", " ", texto).lower()
        return re.sub(r"[^\w\s]", " ", texto).lower()

    def eliminar_stopwords(
        self, tokens: Sequence[str], idioma: str | None
    ) -> list[str] | None:
        if not tokens:
            return None
        stop = self.stop_words.get(idioma or "") or set()
        filtradas = [palabra for palabra in tokens if palabra not in stop]
        return filtradas or None

    def aplicar_stemming(
        self, tokens: Sequence[str], idioma: str | None
    ) -> list[str] | None:
        if not tokens:
            return None
        stemmer = self.stemmer.get(idioma or "")
        if stemmer is None:
            return list(tokens)
        return [stemmer.stem(palabra) for palabra in tokens]

    def tokenizar_texto(
        self, texto: str, idioma: str | None = None
    ) -> list[str] | None:
        if not texto:
            return None
        return _PALABRAS_RE.findall(texto)

    def procesar_texto(self, texto: str) -> list[str] | None:
        """Return one flat list of terms for the whole (multi-line) text."""
        if not texto:
            return None
        procesed_text: list[str] = []
        for line in texto.splitlines():
            idioma = self.detectar_idioma(line)
            if not idioma:
                continue
            line = self.normalizar_texto(line, idioma)
            if not line:
                continue
            line = self.tokenizar_texto(line, idioma)
            if not line:
                continue
            line = self.eliminar_stopwords(line, idioma)
            if not line:
                continue
            line = self.aplicar_stemming(line, idioma)
            if not line:
                continue
            procesed_text.extend(line)
        return procesed_text or None

    # ------------------------------------------------------------------

# --- core.py lineas 473-558: alta de documentos y deduplicación de canciones ---

    def agregar_documento(
        self,
        texto: str,
        video_id: str = "",
        titulo: str = "",
        artista: str = "",
        idioma: str = "",
        backend: str = "",
        languages: Iterable[str] | None = None,
    ) -> int | None:
        if not texto:
            return None

        palabras_procesadas = self.procesar_texto(texto)
        if not palabras_procesadas:
            return None

        id_documento = max(self.docs_id, default=-1) + 1
        self.docs_id.add(id_documento)
        self._asegurar_metadatos(id_documento)
        self.ids[id_documento] = video_id
        self.titulos[id_documento] = titulo
        self.artistas[id_documento] = artista
        self.idiomas[id_documento] = idioma
        detectados = list(languages) if languages else self.detectar_idiomas(texto)
        if idioma and idioma != "unknown" and idioma not in detectados:
            detectados.insert(0, idioma)
        self.idiomas_detectados[id_documento] = detectados
        self.backends[id_documento] = backend
        self.letras[id_documento] = texto

        for posicion, palabra in enumerate(palabras_procesadas):
            if palabra not in self.vocabulary:
                self.vocabulary.add(palabra)
                self.inverted_index[palabra] = {}
            self.inverted_index[palabra].setdefault(id_documento, []).append(posicion)

        self.invalidar_matrices()
        return id_documento

    def agregar_cancion(self, cancion: dict[str, Any]) -> int | None:
        video_id = str(cancion.get("video_id") or cancion.get("videoId") or "")
        letra = str(cancion.get("lyrics") or cancion.get("letra") or "")
        id_documento = self.agregar_documento(
            letra,
            video_id=video_id,
            titulo=str(
                cancion.get("track")
                or cancion.get("title")
                or cancion.get("titulo")
                or ""
            ),
            artista=str(cancion.get("artist") or cancion.get("artista") or ""),
            idioma=str(cancion.get("language") or cancion.get("idioma") or ""),
            backend=str(cancion.get("backend") or ""),
            languages=cancion.get("languages") or cancion.get("idiomas_detectados"),
        )
        if id_documento is not None:
            cancion["languages"] = list(self.idiomas_detectados[id_documento])
        return id_documento

    def indexar_canciones(
        self, canciones: Iterable[dict[str, Any]], calcular_embeddings: bool = True
    ) -> list[int]:
        existentes = {video_id for video_id in self.ids if video_id}
        agregados = []
        for cancion in canciones:
            video_id = str(cancion.get("video_id") or cancion.get("videoId") or "")
            if video_id and video_id in existentes:
                continue
            id_documento = self.agregar_cancion(cancion)
            if id_documento is None:
                continue
            if video_id:
                existentes.add(video_id)
            agregados.append(id_documento)
        if agregados and calcular_embeddings and self.matriz_embeddings_llm is not None:
            for id_documento in agregados:
                self.agregar_documento_con_embeddings(id_documento)
        return agregados

    def id_de(self, video_id: str) -> int | None:
        for id_documento, actual in enumerate(self.ids):
            if actual == video_id:
                return id_documento
        return None

# --- core.py lineas 677-730: matrices TF-IDF y similitud coseno (solo local) ---

    def construir_matriz_incidencia_binaria(self) -> np.ndarray:
        matriz = np.zeros((len(self.vocabulary), len(self.docs_id)), dtype=int)
        for i, palabra in enumerate(self.vocabulary):
            for j, id_documento in enumerate(sorted(self.docs_id)):
                if id_documento in self.inverted_index[palabra]:
                    matriz[i][j] = 1
        return matriz

    def construir_bolsa_de_palabras(self) -> np.ndarray:
        matriz = np.zeros((len(self.vocabulary), len(self.docs_id)), dtype=int)
        for i, palabra in enumerate(self.vocabulary):
            for j, id_documento in enumerate(sorted(self.docs_id)):
                if id_documento in self.inverted_index[palabra]:
                    matriz[i][j] = len(self.inverted_index[palabra][id_documento])
        return matriz

    def construir_matriz_tf(self) -> np.ndarray:
        if self.matriz_bolsa_palabras is None:
            self.matriz_bolsa_palabras = self.construir_bolsa_de_palabras()
        matriz_tf = np.zeros_like(self.matriz_bolsa_palabras, dtype=float)
        data = self.matriz_bolsa_palabras
        condicion = data > 0
        matriz_tf = np.log10(data, where=condicion, out=matriz_tf)
        matriz_tf[condicion] += 1
        return matriz_tf

    def construir_vector_idf(self) -> np.ndarray:
        if self.matriz_incidencia is None:
            self.matriz_incidencia = self.construir_matriz_incidencia_binaria()
        df = np.sum(self.matriz_incidencia, axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            idf = np.log10(max(len(self.docs_id), 1) / np.where(df == 0, 1, df))
        return np.nan_to_num(idf, nan=0.0, posinf=0.0, neginf=0.0)

    def construir_matriz_tfidf(self) -> np.ndarray:
        if self.matriz_tf is None:
            self.matriz_tf = self.construir_matriz_tf()
        if self.vector_idf is None:
            self.vector_idf = self.construir_vector_idf()
        matriz = self.matriz_tf * self.vector_idf[:, np.newaxis]
        normas = np.linalg.norm(matriz, axis=0)
        normas[normas == 0] = 1.0
        return matriz / normas

    def construir_matriz_similaridad_coseno(self) -> np.ndarray:
        if self.matriz_tfidf is None:
            self.matriz_tfidf = self.construir_matriz_tfidf()
        similitud = self.matriz_tfidf.T @ self.matriz_tfidf
        return np.clip(similitud, 0.0, 1.0)

    def construir_matriz_distancia_coseno(self) -> np.ndarray:
        return 1 - self.construir_matriz_similaridad_coseno()

    def reconstruir_documento(self, id_documento: int) -> list[str]:

# --- core.py lineas 742-932: caché SQLite, recorte, chunks, batch y reintento por OOM ---

    def _texto_embedding(self, id_documento: int) -> str:
        letra = self.letras[id_documento] if id_documento < len(self.letras) else ""
        return limpiar_letra(letra) or " ".join(
            self.reconstruir_documento(id_documento)
        )

    def _recortar(self, texto: str) -> str:
        return (texto or "")[:EMBEDDING_MAX_CHARS]

    def _cache_path(self) -> str:
        return os.path.join(self.cache_dir, "embeddings.sqlite3")

    def _cache_key(self, texto: str) -> str:
        return hashlib.sha256(
            f"{self.modelo_id}\x00{EMBEDDING_MAX_TOKENS}\x00{texto}".encode(
                "utf-8", "replace"
            )
        ).hexdigest()

    def _cache_leer(self, claves: Sequence[str]) -> dict[str, list[float]]:
        if not self.cache_dir:
            return {}
        os.makedirs(self.cache_dir, exist_ok=True)
        encontrados: dict[str, list[float]] = {}
        with _CACHE_LOCK:
            conexion = sqlite3.connect(self._cache_path(), timeout=30)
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

    def _cache_guardar(self, filas: Sequence[tuple[str, np.ndarray]]) -> None:
        if not self.cache_dir or not filas:
            return
        os.makedirs(self.cache_dir, exist_ok=True)
        with _CACHE_LOCK:
            conexion = sqlite3.connect(self._cache_path(), timeout=30)
            try:
                conexion.execute("PRAGMA journal_mode=WAL")
                conexion.execute(
                    "CREATE TABLE IF NOT EXISTS embeddings "
                    "(key TEXT PRIMARY KEY, dim INTEGER, vector BLOB)"
                )
                conexion.executemany(
                    "INSERT OR REPLACE INTO embeddings (key, dim, vector) VALUES (?, ?, ?)",
                    [
                        (
                            clave,
                            len(vector),
                            np.asarray(vector, dtype=np.float32).tobytes(),
                        )
                        for clave, vector in filas
                    ],
                )
                conexion.commit()
            finally:
                conexion.close()

    def _codificar(self, textos: Sequence[str]) -> np.ndarray:
        recortados = [self._recortar(texto) for texto in textos]
        claves = [self._cache_key(texto) for texto in recortados]
        cacheados = self._cache_leer(claves) if self.cache_dir else {}

        faltantes = [
            indice for indice, clave in enumerate(claves) if clave not in cacheados
        ]
        self.cache_hits += len(recortados) - len(faltantes)
        self.cache_misses += len(faltantes)

        if faltantes:
            modelo = self.inicializar_modelo_embeddings()
            vectores = self._codificar_textos(
                modelo, [recortados[indice] for indice in faltantes]
            )
            matriz = np.asarray(vectores, dtype=np.float32).reshape(len(faltantes), -1)
            for posicion, indice in enumerate(faltantes):
                cacheados[claves[indice]] = matriz[posicion].tolist()
            self._cache_guardar(
                [
                    (claves[indice], matriz[posicion])
                    for posicion, indice in enumerate(faltantes)
                ]
            )

        return np.asarray([cacheados[clave] for clave in claves], dtype=np.float32)

    def _liberar_cuda(self) -> None:
        """Drop the caching allocator's free blocks after a chunk.

        Without this, a single ``encode()`` over a whole library keeps growing
        the reserved arena until the 4 GB card raises CUDA OOM.
        """
        if self.embedding_device != "cuda":
            return
        try:
            import torch
        except ImportError:
            return
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def _codificar_textos(self, modelo: Any, textos: Sequence[str]) -> np.ndarray:
        """Encode in chunks, shrinking the batch if CUDA runs out of memory."""
        tamano = max(1, EMBEDDING_BATCH)
        bloque = max(tamano, EMBEDDING_CHUNK)
        salidas = []
        for inicio in range(0, len(textos), bloque):
            trozo = textos[inicio : inicio + bloque]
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
                    break
                except RuntimeError as exc:
                    if "out of memory" not in str(exc).lower() or tamano <= 1:
                        raise
                    tamano = max(1, tamano // 2)
                    print(
                        f"[lirify] CUDA OOM while embedding; retrying with "
                        f"batch={tamano}",
                        flush=True,
                    )
                    self._liberar_cuda()
            self._liberar_cuda()
        return np.concatenate(
            [np.asarray(salida) for salida in salidas], axis=0
        )

    def embedding_de_texto(self, texto: str) -> list[float]:
        vector = self._codificar([self._recortar(limpiar_letra(texto) or texto)])[0]
        self.dimension_embeddings = int(vector.shape[0])
        return vector.astype(float).tolist()

    def construir_matriz_embeddings_llm(self) -> np.ndarray:
        ids = sorted(self.docs_id)
        if not ids:
            self.matriz_embeddings_llm = np.zeros(
                (0, self.dimension_embeddings), dtype=np.float32
            )
            return self.matriz_embeddings_llm
        matriz = self._codificar([self._texto_embedding(i) for i in ids])
        self.dimension_embeddings = int(matriz.shape[1])
        self.matriz_embeddings_llm = matriz
        return matriz

    def agregar_documento_con_embeddings(self, id_documento: int) -> None:
        vector = self._codificar([self._texto_embedding(id_documento)])[0]
        if self.matriz_embeddings_llm is None:
            self.matriz_embeddings_llm = vector.reshape(1, -1)
            return
        if id_documento < len(self.matriz_embeddings_llm):
            self.matriz_embeddings_llm[id_documento] = vector
        else:
            self.matriz_embeddings_llm = np.vstack(
                [self.matriz_embeddings_llm, vector.reshape(1, -1)]
            )

    def _matriz_embeddings_normalizada(self) -> np.ndarray | None:
        if self.matriz_embeddings_llm is None:
            if not self.docs_id:
                return None
            self.construir_matriz_embeddings_llm()
        matriz = self.matriz_embeddings_llm
        if matriz is None or not len(matriz):
            return None
        normas = np.linalg.norm(matriz, axis=1, keepdims=True)
        normas[normas == 0] = 1.0
        return matriz / normas

    # ------------------------------------------------------------------
    # Consultas (búsqueda y recomendación sobre embeddings)

# --- core.py lineas 1063-1106: estadísticas del índice ---

    def estadisticas(self) -> dict[str, Any]:
        idiomas: dict[str, int] = {}
        detectados: dict[str, int] = {}
        backends: dict[str, int] = {}
        for i in sorted(self.docs_id):
            if i < len(self.idiomas) and self.idiomas[i]:
                idiomas[self.idiomas[i]] = idiomas.get(self.idiomas[i], 0) + 1
            if i < len(self.idiomas_detectados):
                for idioma in self.idiomas_detectados[i]:
                    detectados[idioma] = detectados.get(idioma, 0) + 1
            if i < len(self.backends) and self.backends[i]:
                backends[self.backends[i]] = backends.get(self.backends[i], 0) + 1
        tokens = sum(
            len(posiciones)
            for documentos in self.inverted_index.values()
            for posiciones in documentos.values()
        )
        return {
            "songs_indexed": len(self.docs_id),
            "video_ids": sum(1 for video_id in self.ids if video_id),
            "vocabulary_size": len(self.vocabulary),
            "inverted_terms": len(self.inverted_index),
            "lyrics_tokens": tokens,
            "languages": idiomas,
            "detected_languages": detectados,
            "backends": backends,
            "embedding_model": self.modelo_id,
            "embedding_dim": self.dimension_embeddings,
            "embedding_provider": "sentence-transformers",
            "embedding_device": self.embedding_device,
            "embedding_batch_size": EMBEDDING_BATCH,
            "embedding_cache": {
                "enabled": bool(self.cache_dir),
                "hits": self.cache_hits,
                "misses": self.cache_misses,
            },
            "state": self.STATES.get(self.state, ""),
        }

    async def get_state(self) -> int:
        return self.state

    # ------------------------------------------------------------------
    # Publicación a la nube (solo canciones + embeddings LLM)

# --- core.py lineas 1108-1382: documentos de canción, puntos Qdrant y publicación ---

    def _documento_de_cancion(
        self, cancion: dict[str, Any], ahora: float | None = None
    ) -> dict[str, Any] | None:
        video_id = str(cancion.get("video_id") or cancion.get("videoId") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id or ""):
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

    def _documentos_mongo(self) -> list[dict[str, Any]]:
        documentos = []
        vistos: set[str] = set()
        for i in sorted(self.docs_id):
            documento = self._documento_de_cancion(
                {
                    "video_id": self.ids[i] if i < len(self.ids) else "",
                    "track": self.titulos[i] if i < len(self.titulos) else "",
                    "artist": self.artistas[i] if i < len(self.artistas) else "",
                    "language": self.idiomas[i] if i < len(self.idiomas) else "",
                    "languages": list(
                        self.idiomas_detectados[i]
                        if i < len(self.idiomas_detectados)
                        else []
                    ),
                    "lyrics": self.letras[i] if i < len(self.letras) else "",
                    "backend": self.backends[i] if i < len(self.backends) else "",
                }
            )
            if documento is None or documento["videoId"] in vistos:
                continue
            vistos.add(documento["videoId"])
            documentos.append(documento)
        return documentos

    def _puntos_de_canciones(
        self, canciones: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        validas = []
        for cancion in canciones:
            documento = self._documento_de_cancion(cancion)
            if documento is not None:
                validas.append((documento, cancion))
        if not validas:
            return []
        vectores = self._codificar(
            [
                limpiar_letra(documento["lyrics"]) or documento["lyrics"]
                for documento, _ in validas
            ]
        )
        self.dimension_embeddings = int(vectores.shape[1])
        return [
            {
                "id": id_punto(documento["videoId"]),
                "vector": vector.astype(float).tolist(),
                "payload": {
                    "video_id": documento["videoId"],
                    "title": documento["title"],
                    "artist": documento["artist"],
                    "language": documento["language"],
                },
            }
            for (documento, _), vector in zip(validas, vectores)
        ]

    def _puntos_qdrant(self) -> list[dict[str, Any]]:
        if self.matriz_embeddings_llm is None:
            return []
        puntos = []
        for i in sorted(self.docs_id):
            video_id = self.ids[i] if i < len(self.ids) else ""
            if not video_id:
                continue
            puntos.append(
                {
                    "id": id_punto(video_id),
                    "vector": self.matriz_embeddings_llm[i].astype(float).tolist(),
                    "payload": {
                        "video_id": video_id,
                        "title": self.titulos[i] or "",
                        "artist": self.artistas[i] or "",
                        "language": self.idiomas[i] or "",
                    },
                }
            )
        return puntos

    def publicar(
        self,
        mongo_uri: str | None = None,
        db_name: str | None = None,
        qdrant_url: str | None = None,
        qdrant_api_key: str | None = None,
        coleccion: str | None = None,
        lote: int = 64,
        solo: Iterable[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Write songs to Atlas and LLM embeddings to Qdrant. Nothing else.

        ``solo`` limits the write to a freshly indexed batch: only those songs are
        embedded and upserted, instead of re-encoding the whole library.
        """
        from pymongo import MongoClient, UpdateOne

        uri = (
            mongo_uri
            or os.environ.get("MONGODB_URI")
            or os.environ.get("MONGO_URI")
            or ""
        ).strip()
        db_name = db_name or os.environ.get("MONGODB_DB") or "lirify"
        qdrant_url = (qdrant_url or os.environ.get("QDRANT_URL") or "").strip()
        qdrant_api_key = (
            qdrant_api_key or os.environ.get("QDRANT_API_KEY") or ""
        ).strip()
        coleccion = (
            coleccion or os.environ.get("QDRANT_COLLECTION") or "lirify_lyrics_qwen3"
        ).strip()

        if not uri:
            raise RuntimeError("MONGODB_URI is required to publish")

        puntos = None
        if solo is None:
            canciones = self._documentos_mongo()
        else:
            lote_canciones = list(solo)
            documentos = [
                documento
                for documento in (
                    self._documento_de_cancion(cancion) for cancion in lote_canciones
                )
                if documento is not None
            ]
            canciones = documentos
            puntos = self._puntos_de_canciones(lote_canciones)
        if not canciones:
            raise RuntimeError(
                "Nothing indexed yet: index a playlist before publishing"
            )
        if solo is None and self.matriz_embeddings_llm is None:
            self.construir_matriz_embeddings_llm()

        cliente = MongoClient(uri, serverSelectionTimeoutMS=15000)
        base = cliente[db_name]
        try:
            base["songs"].create_index("videoId", unique=True)
            base["songs"].create_index("language")
        except Exception as exc:  # noqa: BLE001 - an existing cluster keeps serving
            print(f"[lirify] song indexes not created: {exc}", flush=True)
        operaciones = [
            UpdateOne(
                {"videoId": cancion["videoId"]},
                {
                    "$set": cancion,
                    "$setOnInsert": {"createdAt": cancion["updatedAt"]},
                },
                upsert=True,
            )
            for cancion in canciones
        ]
        resultado = base["songs"].bulk_write(operaciones, ordered=False)
        escritos = int(resultado.upserted_count + resultado.modified_count)

        vectores = 0
        if qdrant_url:
            vectores = self._publicar_qdrant(
                qdrant_url, qdrant_api_key, coleccion, lote, puntos
            )

        estadisticas = self.estadisticas()
        revision = 0
        try:
            base["index_stats"].update_one(
                {"_id": "global"},
                {
                    "$set": {
                        "build": estadisticas,
                        "updatedAt": time.time(),
                        "schemaVersion": 1,
                    },
                    "$inc": {"revision": 1},
                },
                upsert=True,
            )
            documento = base["index_stats"].find_one({"_id": "global"}) or {}
            revision = int(documento.get("revision") or 0)
        finally:
            cliente.close()

        return {
            "published": True,
            "songs": len(canciones),
            "written": escritos,
            "vectors": vectores,
            "revision": revision,
            "database": db_name,
            "collection": coleccion if qdrant_url else "",
            "embedding_model": self.modelo_id,
            "embedding_dim": self.dimension_embeddings,
        }

    def _publicar_qdrant(
        self,
        url: str,
        api_key: str,
        coleccion: str,
        lote: int,
        puntos: list[dict[str, Any]] | None = None,
    ) -> int:
        import requests

        if puntos is None:
            puntos = self._puntos_qdrant()
        if not puntos:
            return 0
        base = url.rstrip("/")
        cabeceras = {"Content-Type": "application/json"}
        if api_key:
            cabeceras["api-key"] = api_key
        recurso = f"{base}/collections/{coleccion}"

        respuesta = requests.get(recurso, headers=cabeceras, timeout=15)
        if respuesta.status_code == 404:
            creada = requests.put(
                recurso,
                headers=cabeceras,
                json={
                    "vectors": {
                        "size": self.dimension_embeddings,
                        "distance": "Cosine",
                    }
                },
                timeout=30,
            )
            if creada.status_code >= 400:
                raise RuntimeError(
                    f"qdrant create {coleccion} -> {creada.status_code}: "
                    f"{creada.text[:300]}"
                )

        escritos = 0
        for inicio in range(0, len(puntos), max(1, lote)):
            chunk = puntos[inicio : inicio + max(1, lote)]
            subida = requests.put(
                f"{recurso}/points?wait=true",
                headers=cabeceras,
                json={"points": chunk},
                timeout=60,
            )
            if subida.status_code >= 400:
                raise RuntimeError(
                    f"qdrant upsert -> {subida.status_code}: {subida.text[:300]}"
                )
            escritos += len(chunk)
        return escritos


