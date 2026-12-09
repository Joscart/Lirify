#!/usr/bin/env python3
"""Reproducible retrieval verification for UPSpotify sparse TF-IDF engine.

Evaluates a 40-song multilingual verification set across 35 annotated lyric
queries (literal fragments, partial/unaccented verses, title/artist queries,
and paraphrase/semantic queries), reporting Hit@1, Hit@10, P@10, R@10, MRR@10,
NDCG@10 with 95% bootstrap confidence intervals, p50/p95 query latency, corpus
statistics, and 3-recommendation disjointness.

Can also inspect the production MongoDB Atlas catalog when --from-mongo is
passed with MONGODB_URI set in the environment.

Usage:
  PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py
  MONGODB_URI="mongodb+srv://..." PYTHONPATH=services/api/app python3 scripts/eval_retrieval.py --from-mongo
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
import random
import statistics
import time
from typing import Callable, Iterable

from course_search import CANDIDATE_LIMIT, RECOMMENDATION_LIMIT, build_payload
from tfidf_engine import TfidfEngine, tokenize


def precision_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    top = ranked[:k]
    return sum(1 for doc_id in top if doc_id in relevant) / max(1, k)


def recall_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    if not relevant:
        return 0.0
    top = ranked[:k]
    return sum(1 for doc_id in top if doc_id in relevant) / len(relevant)


def hit_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    return 1.0 if any(doc_id in relevant for doc_id in ranked[:k]) else 0.0


def reciprocal_rank(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    for idx, doc_id in enumerate(ranked[:k], start=1):
        if doc_id in relevant:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    dcg = sum(
        1.0 / math.log2(idx + 1)
        for idx, doc_id in enumerate(ranked[:k], start=1)
        if doc_id in relevant
    )
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def bootstrap_ci(values: list[float], n_boot: int = 1000, seed: int = 42) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    means = sorted(
        statistics.mean(rng.choices(values, k=len(values))) for _ in range(n_boot)
    )
    low = means[int(0.025 * n_boot)]
    high = means[int(0.975 * n_boot)]
    return round(low, 4), round(high, 4)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[idx], 3)


def evaluate_queries(
    queries: list[dict],
    rank_fn: Callable[[str], list[str]],
    k: int = 10,
    repeats: int = 10,
) -> dict[str, object]:
    hit1_list, hit10_list, p_list, r_list, mrr_list, ndcg_list, latencies = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    for item in queries:
        relevant = set(item["relevant_ids"])
        ranked = rank_fn(item["query"])
        for _ in range(repeats):
            t0 = time.perf_counter()
            rank_fn(item["query"])
            latencies.append((time.perf_counter() - t0) * 1000.0)
        hit1_list.append(hit_at_k(ranked, relevant, 1))
        hit10_list.append(hit_at_k(ranked, relevant, k))
        p_list.append(precision_at_k(ranked, relevant, k))
        r_list.append(recall_at_k(ranked, relevant, k))
        mrr_list.append(reciprocal_rank(ranked, relevant, k))
        ndcg_list.append(ndcg_at_k(ranked, relevant, k))

    return {
        "n_queries": len(queries),
        "Hit@1": round(statistics.mean(hit1_list), 4),
        "Hit@10": round(statistics.mean(hit10_list), 4),
        f"P@{k}": round(statistics.mean(p_list), 4),
        f"R@{k}": round(statistics.mean(r_list), 4),
        "MRR@10": round(statistics.mean(mrr_list), 4),
        "MRR@10_ci95": bootstrap_ci(mrr_list),
        f"NDCG@{k}": round(statistics.mean(ndcg_list), 4),
        f"NDCG@{k}_ci95": bootstrap_ci(ndcg_list),
        "latency_ms_p50": percentile(latencies, 50),
        "latency_ms_p95": percentile(latencies, 95),
    }


CORPUS: list[dict[str, str]] = [
    {"video_id": "s01", "track": "Lo Que Siento", "artist": "Cuco", "language": "es", "lyrics": "Oye carino solo pienso en ti\nDreaming of you when I'm alone\nCuando despierto pienso en tu sonrisa y tu calor"},
    {"video_id": "s02", "track": "Amor Completo", "artist": "Mon Laferte", "language": "es", "lyrics": "Hay tantas cosas que me gustan de ti\nQuiero probar un primer beso en la tarde\nAmor completo sin miedo a perder"},
    {"video_id": "s03", "track": "Fuimos Amor", "artist": "Caloncho", "language": "es", "lyrics": "Recuerdo poco a poco cuando fuimos amor\nBajo la sombra de aquel arbol de limon\nCaminando lento junto al mar"},
    {"video_id": "s04", "track": "La Ingrata", "artist": "Cafe Tacvba", "language": "es", "lyrics": "No me digas que me quieres\nNo me digas que me adoras\nIngrata no me digas que me amas"},
    {"video_id": "s05", "track": "Vivo Por Amarte", "artist": "Andrea Bocelli", "language": "es", "lyrics": "Vivo por ella sin saber si la encontre\nVivo por amarte cada noche en mi cancion\nMusica y pasion en el corazon"},
    {"video_id": "s06", "track": "Epifania", "artist": "El Kuelgue", "language": "es", "lyrics": "Es tan lindo y tan redondo que es hermoso\nEl encuentro que se da entre dos humanos\nEsos chicos con bolsitas que eran novios\nHoy se miran y se rien de la mano"},
    {"video_id": "s07", "track": "Rayando el Sol", "artist": "Mana", "language": "es", "lyrics": "Rayando el sol desesperacion\nEs mas facil llegar al sol que a tu corazon\nMe muero por ti viviendo sin ti"},
    {"video_id": "s08", "track": "Despacito", "artist": "Luis Fonsi", "language": "es", "lyrics": "Sabes que ya llevo un rato mirandote\nTengo que bailar contigo hoy\nTu eres el iman y yo soy el metal\nQuiero respirar tu cuello despacito"},
    {"video_id": "s09", "track": "Ojos Color Sol", "artist": "Calle 13", "language": "es", "lyrics": "Hoy el sol salio diferente\nLa luna se escondio en tu mirada\nCuando abres los ojos ilumina el cielo"},
    {"video_id": "s10", "track": "Me Rehuso", "artist": "Danny Ocean", "language": "es", "lyrics": "Para que te voy a mentir si aun te extrano\nBaby no me rehuso a darte un ultimo beso\nDime como le hago para olvidarte"},
    {"video_id": "s11", "track": "Limon y Sal", "artist": "Julieta Venegas", "language": "es", "lyrics": "Tengo que confesar que a veces no me gusta tu forma de ser\nYo te quiero con limon y sal\nTe quiero tal y como estas"},
    {"video_id": "s12", "track": "De Musica Ligera", "artist": "Soda Stereo", "language": "es", "lyrics": "Ella durmio al calor de las masas\nY yo desperte queriendo sonarla\nNada mas queda de musica ligera"},
    {"video_id": "s13", "track": "La Bicicleta", "artist": "Carlos Vives", "language": "es", "lyrics": "Lleva llevame en tu bicicleta\nOyeme Carlos llevame en tu bicicleta\nPor la costa y la arena del mar"},
    {"video_id": "s14", "track": "Rosas", "artist": "La Oreja de Van Gogh", "language": "es", "lyrics": "Por eso esperaba con la carita empapada\nA que llegaras con rosas mil rosas para mi\nCada viernes en el mismo lugar"},
    {"video_id": "s15", "track": "Corazon Espinado", "artist": "Santana", "language": "es", "lyrics": "Esa mujer me esta matando\nMe ha espinado el corazon\nAy como me duele el alma"},
    {"video_id": "s16", "track": "Eres", "artist": "Cafe Tacvba", "language": "es", "lyrics": "Eres lo que mas quiero en este mundo\nEso eres mi pensamiento mas profundo\nCuando te miro brillar"},
    {"video_id": "s17", "track": "Colgando en tus manos", "artist": "Carlos Baute", "language": "es", "lyrics": "Quizas no fue coincidencia encontrarme contigo\nTe envio poemas de mi puno y letra\nEstoy colgando en tus manos"},
    {"video_id": "s18", "track": "Te Vi", "artist": "Piso 21", "language": "es", "lyrics": "Te vi con el sol en la cara\nBailando en la madrugada\nNunca imagine enamorarme asi"},
    {"video_id": "s19", "track": "Shape of You", "artist": "Ed Sheeran", "language": "en", "lyrics": "The club isn't the best place to find a lover\nSo the bar is where I go\nI am in love with the shape of you"},
    {"video_id": "s20", "track": "Perfect", "artist": "Ed Sheeran", "language": "en", "lyrics": "I found a love for me\nDarling just dive right in and follow my lead\nDancing in the dark with you between my arms"},
    {"video_id": "s21", "track": "Bohemian Rhapsody", "artist": "Queen", "language": "en", "lyrics": "Is this the real life is this just fantasy\nCaught in a landslide no escape from reality\nOpen your eyes look up to the skies"},
    {"video_id": "s22", "track": "Smells Like Teen Spirit", "artist": "Nirvana", "language": "en", "lyrics": "Load up on guns bring your friends\nWith the lights out it is less dangerous\nHere we are now entertain us"},
    {"video_id": "s23", "track": "Shallow", "artist": "Lady Gaga", "language": "en", "lyrics": "Tell me something girl\nAre you happy in this modern world\nI am off the deep end watch as I dive in"},
    {"video_id": "s24", "track": "Faded", "artist": "Alan Walker", "language": "en", "lyrics": "You were the shadow to my light\nDid you feel us another star you fade away\nWhere are you now under the sea"},
    {"video_id": "s25", "track": "See You Again", "artist": "Wiz Khalifa", "language": "en", "lyrics": "It has been a long day without you my friend\nAnd I will tell you all about it when I see you again\nWe have come a long way"},
    {"video_id": "s26", "track": "Sugar", "artist": "Maroon 5", "language": "en", "lyrics": "I am hurting baby I am broken down\nI need your loving loving I need it now\nSugar yes please put it down on me"},
    {"video_id": "s27", "track": "Sweet Child O Mine", "artist": "Guns N Roses", "language": "en", "lyrics": "She has got a smile that reminds me of childhood memories\nWhere everything was as fresh as the bright blue sky\nSweet child o mine"},
    {"video_id": "s28", "track": "I Live My Life For You", "artist": "Firehouse", "language": "en", "lyrics": "You are the one I am living for\nI live my life for you every single day\nNever want to be apart"},
    {"video_id": "s29", "track": "Yellow", "artist": "Coldplay", "language": "en", "lyrics": "Look at the stars look how they shine for you\nAnd everything you do yeah they were all yellow\nI drew a line for you"},
    {"video_id": "s30", "track": "Blinding Lights", "artist": "The Weeknd", "language": "en", "lyrics": "I have been tryna call I have been on my own for long enough\nI said ooh I am blinded by the lights\nNo I cannot sleep until I feel your touch"},
    {"video_id": "s31", "track": "Counting Stars", "artist": "OneRepublic", "language": "en", "lyrics": "Lately I have been losing sleep\nDreaming about the things that we could be\nNo more counting dollars we will be counting stars"},
    {"video_id": "s32", "track": "Someone Like You", "artist": "Adele", "language": "en", "lyrics": "I heard that you are settled down\nNever mind I will find someone like you\nI wish nothing but the best for you"},
    {"video_id": "s33", "track": "Hotel California", "artist": "Eagles", "language": "en", "lyrics": "On a dark desert highway cool wind in my hair\nWelcome to the Hotel California\nSuch a lovely place"},
    {"video_id": "s34", "track": "Fix You", "artist": "Coldplay", "language": "en", "lyrics": "When you try your best but you do not succeed\nLights will guide you home and ignite your bones\nAnd I will try to fix you"},
    {"video_id": "s35", "track": "Gangnam Style", "artist": "PSY", "language": "ko", "lyrics": "Oppa Gangnam Style\n커피 한잔의 여유를 아는 품격 있는 여자\n밤이 오면 심장이 뜨거워지는 여자"},
    {"video_id": "s36", "track": "Dynamite", "artist": "BTS", "language": "en", "lyrics": "Cos I am in the stars tonight\nSo watch me bring the fire and set the night alight\nShining through the city with a little funk and soul"},
    {"video_id": "s37", "track": "La Vie En Rose", "artist": "Edith Piaf", "language": "fr", "lyrics": "Quand il me prend dans ses bras\nIl me parle tout bas je vois la vie en rose\nDes mots de tous les jours"},
    {"video_id": "s38", "track": "Alors On Danse", "artist": "Stromae", "language": "fr", "lyrics": "Qui dit etude dit travail\nQui dit argent dit depenses\nAlors on danse quand la vie devient difficile"},
    {"video_id": "s39", "track": "Garota de Ipanema", "artist": "Tom Jobim", "language": "pt", "lyrics": "Olha que coisa mais linda mais cheia de graca\nE ela menina que vem e que passa\nNum doce balanco a caminho do mar"},
    {"video_id": "s40", "track": "Ai Se Eu Te Pego", "artist": "Michel Telo", "language": "pt", "lyrics": "Nossa nossa assim voce me mata\nAi se eu te pego ai ai se eu te pego\nDelicia delicia na balada"},
]

QUERIES: list[dict[str, object]] = [
    # 20 literal / partial lyric queries
    {"query": "Oye cariño solo pienso en ti", "relevant_ids": ["s01"], "category": "literal"},
    {"query": "probar un primer beso", "relevant_ids": ["s02"], "category": "literal"},
    {"query": "recuerdo poco a poco arbol de limon", "relevant_ids": ["s03"], "category": "literal"},
    {"query": "no me digas que me quieres", "relevant_ids": ["s04"], "category": "literal"},
    {"query": "vivo por amarte cada noche en mi cancion", "relevant_ids": ["s05"], "category": "literal"},
    {"query": "tan lindo y tan redondo encuentro entre dos humanos", "relevant_ids": ["s06"], "category": "literal"},
    {"query": "mas facil llegar al sol que a tu corazon", "relevant_ids": ["s07"], "category": "literal"},
    {"query": "eres el iman y yo soy el metal", "relevant_ids": ["s08"], "category": "literal"},
    {"query": "luna se escondio en tu mirada", "relevant_ids": ["s09"], "category": "literal"},
    {"query": "no me rehuso a darte un ultimo beso", "relevant_ids": ["s10"], "category": "literal"},
    {"query": "te quiero con limon y sal", "relevant_ids": ["s11"], "category": "literal"},
    {"query": "ella durmio al calor de las masas", "relevant_ids": ["s12"], "category": "literal"},
    {"query": "llegaras con mil rosas cada viernes", "relevant_ids": ["s14"], "category": "literal"},
    {"query": "poemas de mi puno y letra en tus manos", "relevant_ids": ["s17"], "category": "literal"},
    {"query": "best place to find a lover at the bar", "relevant_ids": ["s19"], "category": "literal"},
    {"query": "dancing in the dark with you between my arms", "relevant_ids": ["s20"], "category": "literal"},
    {"query": "caught in a landslide no escape from reality", "relevant_ids": ["s21"], "category": "literal"},
    {"query": "lights out less dangerous entertain us", "relevant_ids": ["s22"], "category": "literal"},
    {"query": "tell me something girl modern world deep end", "relevant_ids": ["s23"], "category": "literal"},
    {"query": "blinded by the lights feel your touch", "relevant_ids": ["s30"], "category": "literal"},
    # 10 title / artist / multilingual literal queries
    {"query": "Cafe Tacvba", "relevant_ids": ["s04", "s16"], "category": "title_artist"},
    {"query": "Coldplay stars yellow", "relevant_ids": ["s29"], "category": "title_artist"},
    {"query": "Ed Sheeran", "relevant_ids": ["s19", "s20"], "category": "title_artist"},
    {"query": "Hotel California dark desert highway", "relevant_ids": ["s33"], "category": "title_artist"},
    {"query": "lights will guide you home fix you", "relevant_ids": ["s34"], "category": "title_artist"},
    {"query": "counting stars losing sleep", "relevant_ids": ["s31"], "category": "title_artist"},
    {"query": "Oppa Gangnam Style", "relevant_ids": ["s35"], "category": "title_artist"},
    {"query": "je vois la vie en rose", "relevant_ids": ["s37"], "category": "title_artist"},
    {"query": "alors on danse argent depenses", "relevant_ids": ["s38"], "category": "title_artist"},
    {"query": "garota de ipanema doce balanco", "relevant_ids": ["s39"], "category": "title_artist"},
    # 5 paraphrase / semantic queries (expected limitation of sparse TF-IDF)
    {"query": "caminando por la costa y el oceano", "relevant_ids": ["s13", "s39"], "category": "paraphrase"},
    {"query": "sombras y estrellas brillantes en el cielo", "relevant_ids": ["s24", "s29", "s36"], "category": "paraphrase"},
    {"query": "recuerdos de infancia bajo un cielo azul", "relevant_ids": ["s27"], "category": "paraphrase"},
    {"query": "deseo que encuentres a alguien como yo", "relevant_ids": ["s32"], "category": "paraphrase"},
    {"query": "bailar toda la noche bajo las luces", "relevant_ids": ["s30", "s36", "s40"], "category": "paraphrase"},
]


def corpus_stats(songs: list[dict[str, object]], engine: TfidfEngine) -> dict[str, object]:
    lang_counts = Counter(str(s.get("language") or "unknown") for s in songs)
    word_lengths = [len(tokenize(str(s.get("lyrics") or ""), drop_stopwords=False)) for s in songs]
    char_lengths = [len(str(s.get("lyrics") or "")) for s in songs]
    term_freq: Counter[str] = Counter()
    for s in songs:
        term_freq.update(tokenize(str(s.get("lyrics") or ""), drop_stopwords=True))
    return {
        "n_songs": len(songs),
        "languages": dict(sorted(lang_counts.items())),
        "vocab_size": len(engine.idf),
        "mean_tokens_per_song": round(statistics.mean(word_lengths), 1) if word_lengths else 0.0,
        "mean_chars_per_song": round(statistics.mean(char_lengths), 1) if char_lengths else 0.0,
        "top_terms": term_freq.most_common(25),
    }


def check_disjoint_recommendations(engine: TfidfEngine, queries: list[dict]) -> dict[str, object]:
    """Verify disjointness through the production ``course_search.build_payload`` assembler."""
    by_id = {song["video_id"]: song for song in engine.songs if song.get("video_id")}
    checked = 0
    all_disjoint = True
    all_three = True
    for item in queries:
        query = str(item["query"])
        payload = build_payload(
            query,
            len(engine.songs),
            engine.search(query, CANDIDATE_LIMIT),
            lookup=by_id.get,
            similar=lambda vid, lim: engine.recommend(vid, lim)["recommendations"],
            snippet=lambda _song, _q: "",
        )
        results = payload["results"]
        top_ids = {r["video_id"] for r in results}
        for row in results:
            recs = row.get("recommendations") or []
            checked += 1
            if {r["video_id"] for r in recs} & top_ids:
                all_disjoint = False
            if len(recs) != RECOMMENDATION_LIMIT:
                all_three = False
    return {
        "checked_top_results": checked,
        "all_disjoint": all_disjoint,
        "all_exact_3_recs": all_three,
    }


def run_from_mongo() -> dict[str, object]:
    uri = os.environ.get("MONGODB_URI", "").strip()
    if not uri:
        raise SystemExit("MONGODB_URI environment variable is required with --from-mongo")
    from store import MongoStore

    db_name = os.environ.get("MONGODB_DB", "lirify").strip() or "lirify"
    store = MongoStore(uri, db_name=db_name)
    songs = store.load_songs()
    engine = TfidfEngine(songs)

    # Probe latency on sample queries + literal snippets from the live catalog
    sample_queries = [
        {"query": "No me mires no me mires", "category": "paper_q"},
        {"query": "No me mires", "category": "paper_q"},
        {"query": "Hoy no me puedo levantar", "category": "paper_q"},
        {"query": "The one that I love", "category": "paper_q"},
        {"query": "En la puerta de al lado", "category": "paper_q"},
        {"query": "Cuando estoy con vos me siento", "category": "paper_q"},
        {"query": "En el borde del abismo", "category": "paper_q"},
    ]
    latencies_ms: list[float] = []
    q_top: list[dict[str, object]] = []
    for item in sample_queries:
        t0 = time.perf_counter()
        res = engine.search(item["query"], 20)["results"]
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        q_top.append(
            {
                "query": item["query"],
                "top1": (
                    f"{res[0].get('artist', '')} - {res[0].get('track', '')}"
                    if res
                    else None
                ),
                "hits": len(res),
            }
        )
    lat_sorted = sorted(latencies_ms)
    return {
        "source": "mongodb_atlas",
        "db_name": db_name,
        "corpus": corpus_stats(songs, engine),
        "tfidf_sample_latency_ms": {
            "p50": round(lat_sorted[len(lat_sorted) // 2], 3) if lat_sorted else 0.0,
            "p95": round(lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))], 3) if lat_sorted else 0.0,
            "mean": round(statistics.mean(lat_sorted), 3) if lat_sorted else 0.0,
        },
        "paper_queries_tfidf_top1": q_top,
        "recommendations_check": check_disjoint_recommendations(engine, sample_queries),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="UPSpotify sparse TF-IDF verification benchmark")
    parser.add_argument(
        "--from-mongo",
        action="store_true",
        help="Inspect the live MongoDB Atlas catalog instead of the 40-song verification set",
    )
    args = parser.parse_args()

    if args.from_mongo:
        print(json.dumps(run_from_mongo(), indent=2, ensure_ascii=False))
        return

    engine = TfidfEngine(CORPUS)
    rank_fn = lambda q: [row["video_id"] for row in engine.search(q, 20)["results"]]

    overall = evaluate_queries(QUERIES, rank_fn, k=10, repeats=15)
    by_category = {}
    for cat in ("literal", "title_artist", "paraphrase"):
        subset = [q for q in QUERIES if q["category"] == cat]
        by_category[cat] = evaluate_queries(subset, rank_fn, k=10, repeats=15)

    out = {
        "corpus": corpus_stats(CORPUS, engine),
        "tfidf_overall": overall,
        "tfidf_by_category": by_category,
        "recommendations_check": check_disjoint_recommendations(engine, QUERIES),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
