"""Multilingual text cleaning, language detection, tokenization, and Snowball stemming."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import Any

import nltk
from lingua import LanguageDetectorBuilder
from nltk.corpus import stopwords
from nltk.stem.snowball import SnowballStemmer

PALABRAS_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_ETIQUETA_LRC_RE = re.compile(r"^\[[A-Za-z]+:.*?\]$", re.MULTILINE)
_MARCA_TIEMPO_RE = re.compile(r"\[\d{1,2}:\d{2}(?::\d{2})?(?:\.\d{1,3})?\]")
_ETIQUETA_RE = re.compile(r"<[^>]+>")

CONFIANZA_MINIMA = float(os.environ.get("LANGUAGE_MIN_CONFIDENCE", "0.65"))

DEFAULT_LANGUAGES = (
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
)

_NORMALIZE_PATTERNS: dict[str, re.Pattern[str]] = {
    "english": re.compile(r"[^a-zA-Z0-9]"),
    "spanish": re.compile(r"[^a-zA-Z0-9áéíóúüñÁÉÍÓÚÜÑ]"),
    "french": re.compile(r"[^a-zA-Z0-9àâçéèêëîïôûùüÿñæœ]"),
    "german": re.compile(r"[^a-zA-Z0-9äöüßÄÖÜ]"),
    "italian": re.compile(r"[^a-zA-Z0-9àèéìíîòóùú]"),
    "portuguese": re.compile(r"[^a-zA-Z0-9áàâãçéêíóôõúü]"),
    "dutch": re.compile(r"[^a-zA-Z0-9áéíóúüñÁÉÍÓÚÜÑ]"),
    "swedish": re.compile(r"[^a-zA-Z0-9åäöÅÄÖ]"),
    "norwegian": re.compile(r"[^a-zA-Z0-9æøåÆØÅ]"),
    "danish": re.compile(r"[^a-zA-Z0-9æøåÆØÅ]"),
    "finnish": re.compile(r"[^a-zA-Z0-9äöÄÖ]"),
}
_DEFAULT_NORMALIZE_RE = re.compile(r"[^\w\s]")


def limpiar_letra(texto: str) -> str:
    """Strip LRC timestamps, metadata tags, and markup from lyrics."""
    texto = _MARCA_TIEMPO_RE.sub(" ", texto or "")
    texto = _ETIQUETA_LRC_RE.sub(" ", texto)
    return _ETIQUETA_RE.sub(" ", texto).strip()


def load_stopwords(languages: Sequence[str]) -> dict[str, set[str]]:
    """Load NLTK stopwords for each configured language."""
    stop_words: dict[str, set[str]] = {}
    downloaded = False
    for language in languages:
        try:
            stop_words[language] = set(stopwords.words(language))
        except (LookupError, OSError, ValueError):
            if not downloaded:
                try:
                    nltk.download("stopwords", quiet=True)
                except (OSError, RuntimeError):
                    pass
                downloaded = True
            try:
                stop_words[language] = set(stopwords.words(language))
            except (LookupError, OSError, ValueError):
                stop_words[language] = set()
    return stop_words


def load_stemmers(languages: Sequence[str]) -> dict[str, Any]:
    """Load Snowball stemmers for each configured language."""
    stemmers: dict[str, Any] = {}
    for language in languages:
        try:
            stemmers[language] = SnowballStemmer(language)
        except (LookupError, OSError, ValueError):
            stemmers[language] = None
    return stemmers


class TextProcessor:
    """Encapsulates language detection, normalization, stopword removal, and stemming."""

    def __init__(self, languages: Sequence[str] = DEFAULT_LANGUAGES) -> None:
        self.languages = list(languages)
        self.stop_words = load_stopwords(self.languages)
        self.stemmer = load_stemmers(self.languages)
        self.language_detector = LanguageDetectorBuilder.from_all_languages().build()

    def detectar_idioma(self, texto: str) -> str | None:
        if not texto or not texto.strip():
            return None
        detected = self.language_detector.detect_language_of(texto)
        return detected.name.lower() if detected else None

    def detectar_idiomas(self, texto: str, minimo: int = 8) -> list[str]:
        detectados: list[str] = []
        for linea in (texto or "").splitlines():
            limpia = limpiar_letra(linea)
            if len(limpia) < minimo:
                continue
            codigo = self._codigo_linea(limpia)
            if codigo and codigo not in detectados:
                detectados.append(codigo)
        return detectados

    def _codigo_linea(self, limpia: str) -> str:
        deteccion = None
        if hasattr(self.language_detector, "compute_language_confidence_values"):
            valores = self.language_detector.compute_language_confidence_values(limpia)
            if not valores:
                return ""
            mejor = valores[0]
            if float(getattr(mejor, "value", 0.0)) < CONFIANZA_MINIMA:
                return ""
            deteccion = getattr(mejor, "language", None)
        else:
            deteccion = self.language_detector.detect_language_of(limpia)
        if deteccion is None:
            return ""
        try:
            return deteccion.iso_code_639_1.name.lower()
        except (AttributeError, ValueError):
            return deteccion.name.lower()

    def normalizar_texto(self, texto: str, idioma: str | None) -> str | None:
        if not texto:
            return None
        pattern = _NORMALIZE_PATTERNS.get(idioma or "", _DEFAULT_NORMALIZE_RE)
        return pattern.sub(" ", texto).lower()

    def eliminar_stopwords(self, tokens: Sequence[str], idioma: str | None) -> list[str] | None:
        if not tokens:
            return None
        stop = self.stop_words.get(idioma or "") or set()
        filtradas = [palabra for palabra in tokens if palabra not in stop]
        return filtradas or None

    def aplicar_stemming(self, tokens: Sequence[str], idioma: str | None) -> list[str] | None:
        if not tokens:
            return None
        stemmer = self.stemmer.get(idioma or "")
        if stemmer is None:
            return list(tokens)
        return [stemmer.stem(palabra) for palabra in tokens]

    def tokenizar_texto(self, texto: str, idioma: str | None = None) -> list[str] | None:
        if not texto:
            return None
        return PALABRAS_RE.findall(texto)

    def procesar_texto(self, texto: str) -> list[str] | None:
        """Return one flat list of stemmed terms for the whole multi-line text."""
        if not texto:
            return None
        terminos: list[str] = []
        for linea in texto.splitlines():
            idioma = self.detectar_idioma(linea)
            if not idioma:
                continue
            normalizada = self.normalizar_texto(linea, idioma)
            tokens = self.tokenizar_texto(normalizada or "", idioma) if normalizada else None
            filtrados = self.eliminar_stopwords(tokens, idioma) if tokens else None
            stems = self.aplicar_stemming(filtrados, idioma) if filtrados else None
            if stems:
                terminos.extend(stems)
        return terminos or None
