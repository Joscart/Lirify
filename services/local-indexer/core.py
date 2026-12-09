"""Lirify core engine facade.

`Indexer` coordinates the local index lifecycle:
* multilingual NLP (`nlp.py`),
* inverted index and local TF-IDF/cosine matrices,
* cached Qwen3-Embedding-0.6B encoding (`embedding_cache.py`),
* search and recommendation over pre-computed embeddings,
* incremental publication to MongoDB Atlas and Qdrant Cloud (`publisher.py`).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

from embedding_cache import (
    EMBEDDING_CACHE_DIR,
    EMBEDDING_MAX_CHARS,
    EmbeddingCache,
    encode_in_chunks,
    load_sentence_transformer,
    select_device,
)
from nlp import (
    CONFIANZA_MINIMA,
    DEFAULT_LANGUAGES,
    PALABRAS_RE,
    TextProcessor,
    limpiar_letra,
    load_stemmers,
    load_stopwords,
)
from publisher import (
    PublishTarget,
    build_mongo_document,
    id_punto,
    upsert_mongo_songs,
    upsert_qdrant_points,
)

JSON_LISTAS = ("ids", "titulos", "artistas", "idiomas", "backends", "letras")
_META_FIELDS = ("ids", "titulos", "artistas", "idiomas", "idiomas_detectados", "backends", "letras")
__all__ = ["CONFIANZA_MINIMA", "Indexer", "JSON_LISTAS", "id_punto", "limpiar_letra"]


class Indexer:
    """Facade owning the in-memory inverted index, embeddings matrix, and cloud publication."""

    def __init__(
        self,
        modelo_embeddings: Any = None,
        modelo_id: str | None = None,
        dimension_embeddings: int | None = None,
        cache_dir: str | None = None,
    ) -> None:
        self.STATES = {
            0: "En espera de documentos",
            1: "Inicializando",
            2: "Procesando documentos",
            3: "Indexando documentos",
        }
        self.state = 0
        self._nlp = TextProcessor(DEFAULT_LANGUAGES)
        self.languages = self._nlp.languages
        self.stop_words = self._nlp.stop_words
        self.stemmer = self._nlp.stemmer
        self.language_detector = self._nlp.language_detector

        self._reset_index_storage()
        self.modelo_id = (modelo_id or os.environ.get("EMBEDDING_MODEL") or "Qwen/Qwen3-Embedding-0.6B").strip()
        self.modelo_embeddings = modelo_embeddings
        self.cache_dir = (cache_dir if cache_dir is not None else EMBEDDING_CACHE_DIR).strip()
        self._cache = EmbeddingCache(self.cache_dir, self.modelo_id)
        self.embedding_device = "unknown"
        self.matriz_embeddings_llm: np.ndarray | None = None
        self.dimension_embeddings = int(dimension_embeddings or os.environ.get("EMBEDDING_DIM", "1024") or 1024)

    def _reset_index_storage(self) -> None:
        self.inverted_index: dict[str, dict[int, list[int]]] = {}
        self.vocabulary: set[str] = set()
        self.docs_id: set[int] = set()
        self.ids: list[str] = []
        self.titulos: list[str] = []
        self.artistas: list[str] = []
        self.idiomas: list[str] = []
        self.idiomas_detectados: list[list[str]] = []
        self.backends: list[str] = []
        self.letras: list[str] = []
        self.invalidar_matrices()

    @property
    def cache_hits(self) -> int:
        return self._cache.hits

    @cache_hits.setter
    def cache_hits(self, value: int) -> None:
        self._cache.hits = value

    @property
    def cache_misses(self) -> int:
        return self._cache.misses

    @cache_misses.setter
    def cache_misses(self, value: int) -> None:
        self._cache.misses = value

    def dispositivo_embeddings(self) -> str:
        return select_device()

    def inicializar_modelo_embeddings(self) -> Any:
        if self.modelo_embeddings is None:
            self.modelo_embeddings, self.embedding_device = load_sentence_transformer(self.modelo_id)
        return self.modelo_embeddings

    def inicializar_stopwords(self) -> None:
        self.stop_words = load_stopwords(self.languages)

    def inicializar_stemmer(self) -> None:
        self.stemmer = load_stemmers(self.languages)

    def invalidar_matrices(self) -> None:
        self.matriz_incidencia = None
        self.matriz_bolsa_palabras = None
        self.matriz_tf = None
        self.vector_idf = None
        self.matriz_tfidf = None

    def _asegurar_metadatos(self, id_documento: int) -> None:
        while len(self.ids) <= id_documento:
            self.ids.append("")
            self.titulos.append("")
            self.artistas.append("")
            self.idiomas.append("")
            self.idiomas_detectados.append([])
            self.backends.append("")
            self.letras.append("")

    def a_diccionario(self, incluir_embeddings: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "modelo_id": self.modelo_id,
            "dimension": self.dimension_embeddings,
            "documentos": [self._doc_snapshot(i) for i in sorted(self.docs_id)],
            "inverted_index": {
                palabra: {str(doc): list(pos) for doc, pos in docs.items()}
                for palabra, docs in self.inverted_index.items()
            },
        }
        if incluir_embeddings and self.matriz_embeddings_llm is not None:
            payload["embeddings"] = self.matriz_embeddings_llm.astype(float).tolist()
        return payload

    def _doc_snapshot(self, i: int) -> dict[str, Any]:
        return {
            "video_id": self.ids[i] if i < len(self.ids) else "",
            "titulo": self.titulos[i] if i < len(self.titulos) else "",
            "artista": self.artistas[i] if i < len(self.artistas) else "",
            "idioma": self.idiomas[i] if i < len(self.idiomas) else "",
            "idiomas_detectados": list(self.idiomas_detectados[i] if i < len(self.idiomas_detectados) else []),
            "backend": self.backends[i] if i < len(self.backends) else "",
            "letra": self.letras[i] if i < len(self.letras) else "",
        }

    def desde_diccionario(self, payload: dict[str, Any]) -> None:
        self.limpiar()
        if payload.get("modelo_id"):
            self.modelo_id = str(payload["modelo_id"])
            self._cache.modelo_id = self.modelo_id
        dimension = int(payload.get("dimension") or self.dimension_embeddings)
        self.dimension_embeddings = dimension

        documentos = payload.get("documentos") or []
        for idx, doc in enumerate(documentos):
            self.docs_id.add(idx)
            self._asegurar_metadatos(idx)
            self.ids[idx] = str(doc.get("video_id") or "")
            self.titulos[idx] = str(doc.get("titulo") or "")
            self.artistas[idx] = str(doc.get("artista") or "")
            self.idiomas[idx] = str(doc.get("idioma") or "")
            self.idiomas_detectados[idx] = list(doc.get("idiomas_detectados") or [])
            self.backends[idx] = str(doc.get("backend") or "")
            self.letras[idx] = str(doc.get("letra") or "")

        self.inverted_index = {
            palabra: {int(doc): list(pos) for doc, pos in docs.items()}
            for palabra, docs in (payload.get("inverted_index") or {}).items()
        }
        self.vocabulary = set(self.inverted_index.keys())
        self._restore_embeddings(payload.get("embeddings"), dimension)
        self.invalidar_matrices()

    def _restore_embeddings(self, embeddings: Any, dimension: int) -> None:
        if not embeddings:
            return
        matriz = np.asarray(embeddings, dtype=np.float32)
        if matriz.ndim == 2 and matriz.shape == (len(self.docs_id), dimension):
            self.matriz_embeddings_llm = matriz

    def guardar(self, path: str, incluir_embeddings: bool = True) -> None:
        carpeta = os.path.dirname(path)
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            json.dump(self.a_diccionario(incluir_embeddings=incluir_embeddings), file, ensure_ascii=False)

    def cargar(self, path: str) -> None:
        with open(path, "r", encoding="utf-8") as file:
            self.desde_diccionario(json.load(file))

    def detectar_idioma(self, texto: str) -> str | None:
        return self._nlp.detectar_idioma(texto)

    def detectar_idiomas(self, texto: str, minimo: int = 8) -> list[str]:
        return self._nlp.detectar_idiomas(texto, minimo=minimo)

    def normalizar_texto(self, texto: str, idioma: str | None) -> str | None:
        return self._nlp.normalizar_texto(texto, idioma)

    def eliminar_stopwords(self, tokens: Sequence[str], idioma: str | None) -> list[str] | None:
        return self._nlp.eliminar_stopwords(tokens, idioma)

    def aplicar_stemming(self, tokens: Sequence[str], idioma: str | None) -> list[str] | None:
        return self._nlp.aplicar_stemming(tokens, idioma)

    def tokenizar_texto(self, texto: str, idioma: str | None = None) -> list[str] | None:
        return self._nlp.tokenizar_texto(texto, idioma)

    def procesar_texto(self, texto: str) -> list[str] | None:
        return self._nlp.procesar_texto(texto)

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

        self._aplicar_terminos(id_documento, palabras_procesadas)
        self.invalidar_matrices()
        return id_documento

    def agregar_cancion(self, cancion: dict[str, Any]) -> int | None:
        video_id = str(cancion.get("video_id") or cancion.get("videoId") or "")
        letra = str(cancion.get("lyrics") or cancion.get("letra") or "")
        id_documento = self.agregar_documento(
            letra,
            video_id=video_id,
            titulo=str(cancion.get("track") or cancion.get("title") or cancion.get("titulo") or ""),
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

    def _quitar_terminos(self, id_documento: int) -> None:
        for palabra in list(self.inverted_index):
            documentos = self.inverted_index[palabra]
            if id_documento not in documentos:
                continue
            del documentos[id_documento]
            if not documentos:
                del self.inverted_index[palabra]
                self.vocabulary.discard(palabra)

    def _aplicar_terminos(self, id_documento: int, terminos: Sequence[str]) -> None:
        for posicion, palabra in enumerate(terminos):
            self.vocabulary.add(palabra)
            self.inverted_index.setdefault(palabra, {}).setdefault(id_documento, []).append(posicion)

    def actualizar_cancion(self, cancion: dict[str, Any]) -> bool:
        """Update one indexed song in place; returns False when it is unknown."""
        video_id = str(cancion.get("video_id") or cancion.get("videoId") or "")
        id_documento = self.id_de(video_id)
        if id_documento is None:
            return False

        letra = str(cancion.get("lyrics") or cancion.get("letra") or "")
        terminos = self.procesar_texto(letra) or []
        self._quitar_terminos(id_documento)
        if terminos:
            self._aplicar_terminos(id_documento, terminos)

        self._update_song_metadata(id_documento, video_id, cancion, letra)
        self.invalidar_matrices()
        if self.matriz_embeddings_llm is not None:
            if terminos:
                self.agregar_documento_con_embeddings(id_documento)
            else:
                self.matriz_embeddings_llm[id_documento] = 0.0
        return True

    def _update_song_metadata(
        self, id_documento: int, video_id: str, cancion: dict[str, Any], letra: str
    ) -> None:
        self.ids[id_documento] = video_id
        self.titulos[id_documento] = str(cancion.get("track") or cancion.get("title") or "")
        self.artistas[id_documento] = str(cancion.get("artist") or "")
        idioma = str(cancion.get("language") or "")
        self.idiomas[id_documento] = idioma
        detectados = list(
            cancion.get("languages") or cancion.get("idiomas_detectados") or []
        ) or self.detectar_idiomas(letra)
        if idioma and idioma != "unknown" and idioma not in detectados:
            detectados.insert(0, idioma)
        self.idiomas_detectados[id_documento] = detectados
        self.backends[id_documento] = str(cancion.get("backend") or "")
        self.letras[id_documento] = letra

    def eliminar_cancion(self, video_id: str) -> bool:
        """Remove one song, compacting the last document into its slot."""
        id_documento = self.id_de(video_id)
        if id_documento is None:
            return False

        self._quitar_terminos(id_documento)
        ultimo = max(self.docs_id)
        if id_documento != ultimo:
            self._swap_last_slot(id_documento, ultimo)
        self._shrink_storage(ultimo)
        self.invalidar_matrices()
        return True

    def _swap_last_slot(self, id_documento: int, ultimo: int) -> None:
        for documentos in self.inverted_index.values():
            if ultimo in documentos:
                documentos[id_documento] = documentos.pop(ultimo)
        for campo_name in _META_FIELDS:
            campo = getattr(self, campo_name)
            if ultimo < len(campo):
                campo[id_documento] = campo[ultimo]
        if self.matriz_embeddings_llm is not None:
            self.matriz_embeddings_llm[id_documento] = self.matriz_embeddings_llm[ultimo]

    def _shrink_storage(self, ultimo: int) -> None:
        self.docs_id.discard(ultimo)
        for campo_name in _META_FIELDS:
            campo = getattr(self, campo_name)
            while len(campo) > ultimo:
                campo.pop()
        if self.matriz_embeddings_llm is not None:
            self.matriz_embeddings_llm = self.matriz_embeddings_llm[:ultimo]

    def limpiar(self) -> None:
        self._reset_index_storage()
        self.matriz_embeddings_llm = None
        self.cache_hits = 0
        self.cache_misses = 0

    def construir_matriz_incidencia_binaria(self) -> np.ndarray:
        vocab = sorted(self.vocabulary)
        docs = sorted(self.docs_id)
        matriz = np.zeros((len(vocab), len(docs)), dtype=int)
        for i, palabra in enumerate(vocab):
            postings = self.inverted_index[palabra]
            for j, id_documento in enumerate(docs):
                if id_documento in postings:
                    matriz[i][j] = 1
        return matriz

    def construir_bolsa_de_palabras(self) -> np.ndarray:
        vocab = sorted(self.vocabulary)
        docs = sorted(self.docs_id)
        matriz = np.zeros((len(vocab), len(docs)), dtype=int)
        for i, palabra in enumerate(vocab):
            postings = self.inverted_index[palabra]
            for j, id_documento in enumerate(docs):
                if id_documento in postings:
                    matriz[i][j] = len(postings[id_documento])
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
        return np.clip(self.matriz_tfidf.T @ self.matriz_tfidf, 0.0, 1.0)

    def construir_recorte_coseno(self, ids: Sequence[int]) -> np.ndarray:
        documentos = len(self.docs_id)
        pesos = np.zeros((len(self.vocabulary), len(ids)), dtype=float)
        for fila, termino in enumerate(sorted(self.vocabulary)):
            postings = self.inverted_index[termino]
            idf = np.log10(max(documentos, 1) / max(len(postings), 1))
            for columna, documento in enumerate(ids):
                apariciones = postings.get(documento)
                if apariciones:
                    pesos[fila, columna] = (1.0 + np.log10(len(apariciones))) * idf
        normas = np.linalg.norm(pesos, axis=0)
        normas[normas == 0] = 1.0
        pesos /= normas
        return np.clip(pesos.T @ pesos, 0.0, 1.0)

    def reconstruir_documento(self, id_documento: int) -> list[str]:
        if id_documento not in self.docs_id:
            return []
        return [palabra for palabra in self.vocabulary if id_documento in self.inverted_index[palabra]]

    def _texto_embedding(self, id_documento: int) -> str:
        letra = self.letras[id_documento] if id_documento < len(self.letras) else ""
        return limpiar_letra(letra) or " ".join(self.reconstruir_documento(id_documento))

    def _recortar(self, texto: str) -> str:
        return (texto or "")[:EMBEDDING_MAX_CHARS]

    def _cache_path(self) -> str:
        return self._cache.path()

    def _cache_key(self, texto: str) -> str:
        return self._cache.key_for(texto)

    def _cache_leer(self, claves: Sequence[str]) -> dict[str, list[float]]:
        return self._cache.read(claves)

    def _cache_guardar(self, filas: Sequence[tuple[str, np.ndarray]]) -> None:
        self._cache.write(filas)

    def _codificar(self, textos: Sequence[str]) -> np.ndarray:
        self._cache.cache_dir = self.cache_dir
        self._cache.modelo_id = self.modelo_id
        return self._cache.encode_with_cache(
            textos,
            lambda faltantes: encode_in_chunks(
                self.inicializar_modelo_embeddings(), faltantes, self.embedding_device
            ),
        )

    def embedding_de_texto(self, texto: str) -> list[float]:
        vector = self._codificar([self._recortar(limpiar_letra(texto) or texto)])[0]
        self.dimension_embeddings = int(vector.shape[0])
        return vector.astype(float).tolist()

    def construir_matriz_embeddings_llm(self) -> np.ndarray:
        ids = sorted(self.docs_id)
        if not ids:
            self.matriz_embeddings_llm = np.zeros((0, self.dimension_embeddings), dtype=np.float32)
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
            self.matriz_embeddings_llm = np.vstack([self.matriz_embeddings_llm, vector.reshape(1, -1)])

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

    def _tokens_meta(self, texto: str) -> set[str]:
        return set(PALABRAS_RE.findall((texto or "").lower()))

    def _bonificacion_meta(self, consulta: str, id_documento: int) -> float:
        tokens = self._tokens_meta(consulta)
        if not tokens:
            return 0.0
        titulo = self._tokens_meta(self.titulos[id_documento] if id_documento < len(self.titulos) else "")
        artista = self._tokens_meta(self.artistas[id_documento] if id_documento < len(self.artistas) else "")
        return 0.5 * (len(tokens & titulo) / len(tokens)) + 0.3 * (len(tokens & artista) / len(tokens))

    def _resumen(self, id_documento: int, puntaje: float) -> dict[str, Any]:
        return {
            "video_id": self.ids[id_documento] if id_documento < len(self.ids) else "",
            "title": self.titulos[id_documento] if id_documento < len(self.titulos) else "",
            "artist": self.artistas[id_documento] if id_documento < len(self.artistas) else "",
            "language": self.idiomas[id_documento] if id_documento < len(self.idiomas) else "",
            "score": round(float(puntaje), 6),
        }

    def buscar(self, consulta: str, limite: int = 20) -> dict[str, Any]:
        limite = max(1, min(int(limite or 20), 100))
        if not (consulta or "").strip():
            return {"query": consulta, "results": []}
        matriz = self._matriz_embeddings_normalizada()
        if matriz is None:
            return {"query": consulta, "results": [], "engine": "none"}

        vector = np.asarray(self.embedding_de_texto(consulta), dtype=np.float32)
        norma = float(np.linalg.norm(vector))
        if norma > 0:
            vector = vector / norma
        similitudes = matriz @ vector

        resultados = []
        for id_documento in np.argsort(-similitudes)[: limite * 2]:
            id_documento = int(id_documento)
            puntaje = float(similitudes[id_documento]) + self._bonificacion_meta(consulta, id_documento)
            if puntaje <= 0:
                continue
            resultados.append(self._resumen(id_documento, puntaje))
            if len(resultados) >= limite:
                break
        resultados.sort(key=lambda fila: -fila["score"])
        return {"query": consulta, "results": resultados, "engine": "embeddings"}

    def recomendar(self, video_ids: Sequence[str], limite: int = 10) -> dict[str, Any]:
        """Recommend songs similar to the given seeds (browser-owned history)."""
        limite = max(1, min(int(limite or 10), 50))
        seeds = [vid for vid in dict.fromkeys(video_ids or []) if vid in self.ids]
        if not seeds:
            return {"seed_video_id": "", "recommendations": [], "engine": "none"}

        matriz = self._matriz_embeddings_normalizada()
        if matriz is None:
            return {"seed_video_id": seeds[0], "recommendations": [], "engine": "none"}

        indice_por_id = {vid: i for i, vid in enumerate(self.ids)}
        totales = self._aggregate_seed_similarities(matriz, indice_por_id, seeds, limite)
        semilla = indice_por_id[seeds[0]]
        recomendaciones = [
            self._resumen(doc_id, self._blend_rec_score(semilla, doc_id, sim))
            for doc_id, sim in sorted(totales.items(), key=lambda fila: -fila[1])[:limite]
        ]
        return {
            "seed_video_id": seeds[0],
            "seed_video_ids": seeds,
            "recommendations": recomendaciones,
            "engine": "embeddings",
            "weights": {"name": 0.10, "artist": 0.05, "lyrics": 0.85},
        }

    def _aggregate_seed_similarities(
        self,
        matriz: np.ndarray,
        indice_por_id: dict[str, int],
        seeds: Sequence[str],
        limite: int,
    ) -> dict[int, float]:
        totales: dict[int, float] = {}
        seed_set = set(seeds)
        for posicion, video_id in enumerate(seeds[:5]):
            peso = 1.0 / (1 + posicion)
            similitudes = matriz @ matriz[indice_por_id[video_id]]
            for doc_id in np.argsort(-similitudes)[: limite * 3 + len(seeds)]:
                doc_idx = int(doc_id)
                if self.ids[doc_idx] not in seed_set:
                    totales[doc_idx] = totales.get(doc_idx, 0.0) + peso * float(similitudes[doc_idx])
        return totales

    def _blend_rec_score(self, semilla: int, doc_id: int, similitud: float) -> float:
        return (
            0.85 * similitud
            + 0.10 * self._jaccard_meta(semilla, doc_id, self.titulos)
            + 0.05 * self._jaccard_meta(semilla, doc_id, self.artistas)
        )

    def _jaccard_meta(self, izquierda: int, derecha: int, campo: list[str]) -> float:
        if izquierda >= len(campo) or derecha >= len(campo):
            return 0.0
        a = self._tokens_meta(campo[izquierda])
        b = self._tokens_meta(campo[derecha])
        if not a and not b:
            return 1.0
        if not a or not b:
            return 0.0
        return len(a & b) / len(a | b)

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
            "embedding_batch_size": int(os.environ.get("EMBEDDING_BATCH_SIZE", "4")),
            "embedding_cache": {
                "enabled": bool(self.cache_dir),
                "hits": self.cache_hits,
                "misses": self.cache_misses,
            },
        }

    def _documento_de_cancion(
        self, cancion: dict[str, Any], ahora: float | None = None
    ) -> dict[str, Any] | None:
        return build_mongo_document(cancion, ahora=ahora)

    def _documentos_mongo(self) -> list[dict[str, Any]]:
        documentos = []
        vistos: set[str] = set()
        for i in sorted(self.docs_id):
            doc = build_mongo_document(
                {
                    "video_id": self.ids[i] if i < len(self.ids) else "",
                    "track": self.titulos[i] if i < len(self.titulos) else "",
                    "artist": self.artistas[i] if i < len(self.artistas) else "",
                    "language": self.idiomas[i] if i < len(self.idiomas) else "",
                    "languages": list(self.idiomas_detectados[i] if i < len(self.idiomas_detectados) else []),
                    "lyrics": self.letras[i] if i < len(self.letras) else "",
                    "backend": self.backends[i] if i < len(self.backends) else "",
                }
            )
            if doc is not None and doc["videoId"] not in vistos:
                vistos.add(doc["videoId"])
                documentos.append(doc)
        return documentos

    def _puntos_de_canciones(self, canciones: list[dict[str, Any]]) -> list[dict[str, Any]]:
        validas = [(doc, cancion) for cancion in canciones if (doc := build_mongo_document(cancion)) is not None]
        if not validas:
            return []
        vectores = self._codificar([limpiar_letra(doc["lyrics"]) or doc["lyrics"] for doc, _ in validas])
        self.dimension_embeddings = int(vectores.shape[1])
        return [
            {
                "id": id_punto(doc["videoId"]),
                "vector": vec.astype(float).tolist(),
                "payload": {
                    "video_id": doc["videoId"],
                    "title": doc["title"],
                    "artist": doc["artist"],
                    "language": doc["language"],
                },
            }
            for (doc, _), vec in zip(validas, vectores)
        ]

    def _puntos_qdrant(self) -> list[dict[str, Any]]:
        if self.matriz_embeddings_llm is None:
            return []
        return [
            {
                "id": id_punto(self.ids[i]),
                "vector": self.matriz_embeddings_llm[i].astype(float).tolist(),
                "payload": {
                    "video_id": self.ids[i],
                    "title": self.titulos[i] or "",
                    "artist": self.artistas[i] or "",
                    "language": self.idiomas[i] or "",
                },
            }
            for i in sorted(self.docs_id)
            if i < len(self.ids) and self.ids[i]
        ]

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
        """Write songs to Atlas and LLM embeddings to Qdrant. Nothing else."""
        target = PublishTarget.from_args(mongo_uri, db_name, qdrant_url, qdrant_api_key, coleccion, lote)
        canciones, puntos = self._prepare_publish_payload(solo)
        vectores = upsert_qdrant_points(target, puntos if puntos is not None else self._puntos_qdrant(), self.dimension_embeddings)
        escritos, revision = upsert_mongo_songs(target, canciones, self.estadisticas())
        return {
            "published": True,
            "songs": len(canciones),
            "written": escritos,
            "vectors": vectores,
            "revision": revision,
            "database": target.db_name,
            "collection": target.collection if target.qdrant_url else "",
            "embedding_model": self.modelo_id,
            "embedding_dim": self.dimension_embeddings,
        }

    def _prepare_publish_payload(
        self, solo: Iterable[dict[str, Any]] | None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
        if solo is None:
            canciones = self._documentos_mongo()
            puntos = None
            if canciones and self.matriz_embeddings_llm is None:
                self.construir_matriz_embeddings_llm()
        else:
            lote_canciones = list(solo)
            canciones = [doc for c in lote_canciones if (doc := build_mongo_document(c)) is not None]
            puntos = self._puntos_de_canciones(lote_canciones)
        if not canciones:
            raise RuntimeError("Nothing indexed yet: index a playlist before publishing")
        return canciones, puntos

    def _publicar_qdrant(
        self,
        url: str,
        api_key: str,
        coleccion: str,
        lote: int,
        puntos: list[dict[str, Any]] | None = None,
    ) -> int:
        target = PublishTarget(
            mongo_uri="unused",
            db_name="unused",
            qdrant_url=url,
            qdrant_api_key=api_key,
            collection=coleccion,
            batch_size=max(1, lote),
        )
        resolved = puntos if puntos is not None else self._puntos_qdrant()
        return upsert_qdrant_points(target, resolved, self.dimension_embeddings)
