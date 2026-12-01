"""Lightweight sparse TF-IDF cosine search and recommendation engine.

Allows the cloud serving replica to execute the classical vector-space model
(Literal 2) in real time alongside Qwen3 dense embeddings (Literal 6), using
only Python stdlib (~15 MB RAM for ~7.6k songs) without external ML packages.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_TIME_TAG_RE = re.compile(r"\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]")
_META_TAG_RE = re.compile(r"^\[(?:ar|ti|al|by|offset|length|re|ve|au):.*\]$", re.I)

_STOPWORDS = frozenset(
    {
        # Spanish
        "de", "la", "que", "el", "en", "y", "a", "los", "del", "se", "las", "por",
        "un", "para", "con", "no", "una", "su", "al", "lo", "como", "mas", "pero",
        "sus", "le", "ya", "o", "este", "si", "porque", "esta", "entre", "cuando",
        "muy", "sin", "sobre", "tambien", "me", "hasta", "hay", "donde", "quien",
        "desde", "todo", "nos", "durante", "todos", "uno", "les", "ni", "contra",
        "otros", "ese", "eso", "ante", "ellos", "e", "esto", "mi", "tu", "te", "ti",
        "es", "son", "fue", "soy", "eres", "ha", "han", "yo", "ella", "el", "ella",
        # English
        "the", "be", "to", "of", "and", "in", "that", "have", "it", "for", "not",
        "on", "with", "he", "as", "you", "do", "at", "this", "but", "his", "by",
        "from", "they", "we", "say", "her", "she", "or", "an", "will", "my", "one",
        "all", "would", "there", "their", "what", "so", "up", "out", "if", "about",
        "who", "get", "which", "go", "me", "when", "make", "can", "like", "time",
        "just", "him", "know", "take", "into", "your", "is", "are", "was", "were",
        "am", "been", "has", "had", "i", "im", "oh", "ah", "yeah", "la", "na",
    }
)

WEIGHTS = {"name": 0.10, "artist": 0.05, "lyrics": 0.85}


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKD", (text or "").casefold())
    return "".join(ch for ch in folded if not unicodedata.combining(ch))


def tokenize(text: str, drop_stopwords: bool = True) -> list[str]:
    cleaned = _TIME_TAG_RE.sub(" ", text or "")
    tokens = _TOKEN_RE.findall(_fold(cleaned))
    if not drop_stopwords:
        return [t for t in tokens if len(t) >= 2]
    filtered = [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]
    return filtered or [t for t in tokens if len(t) >= 2]


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class TfidfEngine:
    """In-memory sparse TF-IDF inverted index with L2-normalized document vectors."""

    def __init__(self, songs: list[dict[str, Any]] | None = None) -> None:
        self.songs: list[dict[str, Any]] = []
        self.by_id: dict[str, int] = {}
        self.idf: dict[str, float] = {}
        self.postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        self.doc_vectors: list[dict[str, float]] = []
        self.title_tokens: list[set[str]] = []
        self.artist_tokens: list[set[str]] = []
        if songs:
            self.build(songs)

    def build(self, songs: list[dict[str, Any]]) -> None:
        self.songs = list(songs)
        self.by_id = {}
        self.idf = {}
        self.postings = defaultdict(list)
        self.doc_vectors = []
        self.title_tokens = []
        self.artist_tokens = []

        n_docs = len(self.songs)
        if n_docs == 0:
            return

        doc_tfs: list[Counter[str]] = []
        df: Counter[str] = Counter()

        for idx, song in enumerate(self.songs):
            vid = song.get("video_id", "")
            if vid:
                self.by_id[vid] = idx
            lyrics_lines = [
                line
                for line in (song.get("lyrics") or "").splitlines()
                if not _META_TAG_RE.match(line.strip())
            ]
            tokens = tokenize("\n".join(lyrics_lines), drop_stopwords=True)
            if not tokens:
                tokens = tokenize(
                    f"{song.get('track') or song.get('title') or ''} {song.get('artist') or ''}",
                    drop_stopwords=False,
                )
            counts = Counter(tokens)
            doc_tfs.append(counts)
            for term in counts:
                df[term] += 1
            self.title_tokens.append(set(tokenize(song.get("track") or song.get("title") or "", drop_stopwords=False)))
            self.artist_tokens.append(set(tokenize(song.get("artist") or "", drop_stopwords=False)))

        for term, doc_freq in df.items():
            self.idf[term] = math.log10((n_docs + 1.0) / (doc_freq + 1.0)) + 1.0

        for idx, counts in enumerate(doc_tfs):
            if not counts:
                self.doc_vectors.append({})
                continue
            raw: dict[str, float] = {}
            sq_norm = 0.0
            for term, tf in counts.items():
                weight = (1.0 + math.log10(tf)) * self.idf[term]
                raw[term] = weight
                sq_norm += weight * weight
            norm = math.sqrt(sq_norm) or 1.0
            normed: dict[str, float] = {}
            for term, weight in raw.items():
                val = weight / norm
                normed[term] = val
                self.postings[term].append((idx, val))
            self.doc_vectors.append(normed)

    def _query_vector(self, query: str) -> dict[str, float]:
        tokens = tokenize(query, drop_stopwords=True)
        if not tokens:
            tokens = tokenize(query, drop_stopwords=False)
        counts = Counter(tokens)
        raw: dict[str, float] = {}
        sq_norm = 0.0
        for term, tf in counts.items():
            idf = self.idf.get(term)
            if idf is None:
                continue
            weight = (1.0 + math.log10(tf)) * idf
            raw[term] = weight
            sq_norm += weight * weight
        if not raw or sq_norm <= 0.0:
            return {}
        norm = math.sqrt(sq_norm)
        return {term: weight / norm for term, weight in raw.items()}

    def search(self, query: str, limit: int = 20) -> dict[str, Any]:
        cleaned = (query or "").strip()
        limite = max(1, min(int(limit or 20), 100))
        if not cleaned or not self.songs:
            return {"query": query, "results": [], "engine": "tfidf"}

        q_vec = self._query_vector(cleaned)
        q_tokens = set(tokenize(cleaned, drop_stopwords=False))
        cosines: dict[int, float] = defaultdict(float)
        for term, q_w in q_vec.items():
            for doc_idx, d_w in self.postings.get(term, ()):
                cosines[doc_idx] += q_w * d_w

        # Include exact/partial title or artist hits even if lyrics don't match
        candidate_indices = set(cosines.keys())
        if q_tokens:
            for idx in range(len(self.songs)):
                if idx not in candidate_indices and (
                    (q_tokens & self.title_tokens[idx]) or (q_tokens & self.artist_tokens[idx])
                ):
                    candidate_indices.add(idx)

        results: list[dict[str, Any]] = []
        for idx in candidate_indices:
            song = self.songs[idx]
            lyrics_cos = max(0.0, min(1.0, cosines.get(idx, 0.0)))
            name_j = _jaccard(q_tokens, self.title_tokens[idx])
            artist_j = _jaccard(q_tokens, self.artist_tokens[idx])
            score = (
                WEIGHTS["lyrics"] * lyrics_cos
                + WEIGHTS["name"] * name_j
                + WEIGHTS["artist"] * artist_j
            )
            if score <= 0.0:
                continue
            results.append(
                {
                    "video_id": song["video_id"],
                    "title": song.get("track") or song.get("title") or "",
                    "artist": song.get("artist") or "",
                    "language": song.get("language") or "",
                    "score": round(float(score), 6),
                    "lyrics_similarity": round(float(lyrics_cos), 6),
                    "name_similarity": round(float(name_j), 6),
                    "artist_similarity": round(float(artist_j), 6),
                    "weights": WEIGHTS,
                    "engine": "tfidf",
                }
            )

        results.sort(key=lambda row: (-row["score"], row["video_id"]))
        return {"query": cleaned, "results": results[:limite], "engine": "tfidf"}

    def recommend(self, video_id: str, limit: int = 10) -> dict[str, Any]:
        limite = max(1, min(int(limit or 10), 50))
        seed_idx = self.by_id.get(video_id)
        if seed_idx is None:
            return {"seed_video_id": video_id, "recommendations": [], "engine": "tfidf"}

        seed_vec = self.doc_vectors[seed_idx]
        cosines: dict[int, float] = defaultdict(float)
        for term, s_w in seed_vec.items():
            for doc_idx, d_w in self.postings.get(term, ()):
                if doc_idx != seed_idx:
                    cosines[doc_idx] += s_w * d_w

        seed_title = self.title_tokens[seed_idx]
        seed_artist = self.artist_tokens[seed_idx]
        ranked: list[dict[str, Any]] = []
        for idx, cos_val in cosines.items():
            song = self.songs[idx]
            lyrics_cos = max(0.0, min(1.0, cos_val))
            name_j = _jaccard(seed_title, self.title_tokens[idx])
            artist_j = _jaccard(seed_artist, self.artist_tokens[idx])
            score = (
                WEIGHTS["lyrics"] * lyrics_cos
                + WEIGHTS["name"] * name_j
                + WEIGHTS["artist"] * artist_j
            )
            ranked.append(
                {
                    "video_id": song["video_id"],
                    "title": song.get("track") or song.get("title") or "",
                    "artist": song.get("artist") or "",
                    "language": song.get("language") or "",
                    "score": round(float(score), 6),
                    "lyrics_similarity": round(float(lyrics_cos), 6),
                    "name_similarity": round(float(name_j), 6),
                    "artist_similarity": round(float(artist_j), 6),
                    "weights": WEIGHTS,
                }
            )

        ranked.sort(key=lambda row: (-row["score"], row["video_id"]))
        return {
            "seed_video_id": video_id,
            "recommendations": ranked[:limite],
            "engine": "tfidf",
            "weights": WEIGHTS,
        }
