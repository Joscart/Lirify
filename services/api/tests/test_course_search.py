import unittest

import course_search
import player_api


def song(number, lyrics, language="es", title=None):
    return {
        "video_id": f"video{number:06d}",
        "track": title or f"Canción {number}",
        "title": title or f"Canción {number}",
        "artist": "Artista de prueba",
        "lyrics": lyrics,
        "language": language,
        "backend": "fixture",
    }


def state_for(songs):
    return {
        "songs": songs,
        "ids": [item["video_id"] for item in songs],
        "by_id": {item["video_id"]: item for item in songs},
        "stats": {},
        "matrices": {},
        "build": {},
    }


def enriched(item_song, score):
    return {
        "id": item_song["video_id"],
        "video_id": item_song["video_id"],
        "title": item_song["track"],
        "artist": item_song["artist"],
        "language": item_song["language"],
        "score": score,
    }


class SimilarityTests(unittest.TestCase):
    def test_cosine_is_bounded_and_symmetric(self):
        left = "mi amor es eterno"
        right = "el amor eterno de mi vida"
        score = course_search.lyrics_similarity(left, right)
        self.assertGreater(score, 0)
        self.assertLessEqual(score, 1)
        self.assertAlmostEqual(score, course_search.lyrics_similarity(right, left))

    def test_unrelated_or_empty_texts_score_zero(self):
        self.assertEqual(course_search.lyrics_similarity("amor", "mountain snow"), 0.0)
        self.assertEqual(course_search.lyrics_similarity("", "amor"), 0.0)
        self.assertEqual(course_search.lyrics_similarity("amor", "  "), 0.0)

    def test_more_relevant_lyrics_score_higher(self):
        self.assertGreater(
            course_search.lyrics_similarity("amor", "amor amor amor"),
            course_search.lyrics_similarity("amor", "amor " + " ".join(f"palabra{i}" for i in range(40))),
        )


class BuildPayloadTests(unittest.TestCase):
    def setUp(self):
        self.songs = {item["video_id"]: item for item in (
            song(1, "Mi amor es eterno\nOtra línea"),
            song(2, "Mi amor es eterno, lejos"),
            song(3, "La noche tiene un eco eterno"),
            song(4, "Cielo azul"),
            song(5, "Otra canción tranquila"),
            song(6, "Amor"),
        )}
        self.found = {
            "results": [
                enriched(self.songs["video000001"], 6.0),
                enriched(self.songs["video000002"], 4.5),
                enriched(self.songs["video000006"], 2.0),
                enriched(self.songs["video000003"], 0.0),
            ]
        }

    def build(self, found=None):
        return course_search.build_payload(
            "amor",
            6,
            found or self.found,
            lookup=self.songs.get,
            similar=lambda video_id, limit: [
                enriched(self.songs[key], 9.0)
                for key in (
                    "video000001", "video000003", "video000004",
                    "video000002", "video000005",
                )
            ][:limit],
            snippet=lambda item_song, query: "Mi amor es eterno",
        )

    def test_scores_are_real_cosines_not_backend_relevance(self):
        payload = self.build()
        self.assertEqual(payload["query"], "amor")
        self.assertEqual(payload["scanned"], 6)
        for row in payload["results"]:
            self.assertLessEqual(row["score"], 1.0)
            self.assertGreater(row["score"], 0)
            self.assertEqual(row["match"], round(row["score"] * 100))
            self.assertEqual(row["snippet"], "Mi amor es eterno")
        self.assertNotIn(6.0, [row["score"] for row in payload["results"]])

    def test_results_are_ranked_by_lyric_cosine(self):
        payload = self.build()
        scores = [row["score"] for row in payload["results"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        # "Amor" alone is the shortest, densest match for the query.
        self.assertEqual(payload["results"][0]["id"], "video000006")

    def test_recommendations_use_lyrics_cosine_and_skip_results(self):
        payload = self.build()
        top_ids = {row["id"] for row in payload["results"]}
        for row in payload["results"]:
            ids = [item["id"] for item in row["recommendations"]]
            self.assertEqual(len(ids), course_search.RECOMMENDATION_LIMIT)
            self.assertTrue(top_ids.isdisjoint(ids))
            scores = [item["score"] for item in row["recommendations"]]
            self.assertEqual(scores, sorted(scores, reverse=True))
            for item in row["recommendations"]:
                self.assertLessEqual(item["score"], 1.0)

    def test_weighted_backend_score_is_used_when_embeddings_ranked(self):
        found = {
            "results": [
                {
                    **enriched(self.songs["video000002"], 0.42),
                    "lyrics_similarity": 0.44,
                    "name_similarity": 0.0,
                    "artist_similarity": 0.4,
                    "weights": {"name": 0.1, "artist": 0.05, "lyrics": 0.85},
                },
                {
                    **enriched(self.songs["video000001"], 0.71),
                    "lyrics_similarity": 0.78,
                    "name_similarity": 0.25,
                    "artist_similarity": 0.0,
                    "weights": {"name": 0.1, "artist": 0.05, "lyrics": 0.85},
                },
            ]
        }
        payload = self.build(found)
        self.assertEqual([row["id"] for row in payload["results"]], ["video000001", "video000002"])
        self.assertEqual([row["score"] for row in payload["results"]], [0.71, 0.42])
        self.assertEqual([row["match"] for row in payload["results"]], [71, 42])
        # The individual comparisons stay available for the UI tooltip/docs.
        self.assertEqual(payload["results"][0]["lyrics_similarity"], 0.78)
        self.assertEqual(payload["results"][0]["name_similarity"], 0.25)
        self.assertEqual(payload["results"][0]["artist_similarity"], 0.0)

    def test_exact_title_keeps_the_weighted_score(self):
        found = {
            "results": [
                {
                    **enriched(self.songs["video000001"], 0.622),
                    "lyrics_similarity": 0.614,
                    "name_similarity": 1.0,
                    "artist_similarity": 0.0,
                    "exact": True,
                },
                {**enriched(self.songs["video000002"], 0.9), "lyrics_similarity": 0.9},
            ]
        }
        payload = self.build(found)
        first = payload["results"][0]
        self.assertEqual(first["id"], "video000002")
        self.assertEqual(first["score"], 0.9)
        exact = payload["results"][1]
        self.assertEqual(exact["id"], "video000001")
        self.assertEqual(exact["score"], 0.622)
        self.assertEqual(exact["match"], 62)
        self.assertTrue(exact["exact"])
        self.assertEqual(exact["lyrics_similarity"], 0.614)

    def test_candidate_limit_and_title_only_fallback(self):
        found = {"results": [enriched(self.songs["video000001"], 1.0)] * (course_search.CANDIDATE_LIMIT + 5)}
        self.assertEqual(len(self.build(found)["results"]), course_search.RESULT_LIMIT)
        only_title = {"results": [enriched(self.songs["video000004"], 3.0)]}
        payload = course_search.build_payload(
            "canción", 6, only_title, lookup=self.songs.get,
            similar=lambda video_id, limit: [], snippet=lambda item_song, query: "",
        )
        self.assertEqual([row["id"] for row in payload["results"]], ["video000004"])
        self.assertEqual(payload["results"][0]["score"], 0.0)

    def test_empty_query_returns_nothing(self):
        payload = course_search.build_payload(
            "zzz", 0, {"results": []}, lookup=self.songs.get,
            similar=lambda video_id, limit: [], snippet=lambda item_song, query: "",
        )
        self.assertEqual(payload, {"query": "zzz", "scanned": 0, "results": []})


class CourseSearchRouteTests(unittest.TestCase):
    def setUp(self):
        self.songs = [
            song(1, "[00:02.50]Mi amor es eterno"),
            song(2, "Mi amor es eterno, lejos"),
            song(3, "La noche tiene un eco eterno"),
            song(4, "Cielo azul"),
        ]
        self.state = state_for(self.songs)

        def search(query, limit=20, *, mode="auto"):
            words = [word for word in query.lower().split() if len(word) > 2]
            results = []
            for item in self.songs:
                hits = sum(1 for word in words if word in (item["lyrics"] + " " + item["track"]).lower())
                if hits:
                    results.append(enriched(item, 6.0 * hits))
            results.sort(key=lambda row: -row["score"])
            return {"query": query, "results": results[:limit]}

        def recommend(video_id, limit=10, seeds="", *, mode="auto"):
            return {
                "video_id": video_id,
                "recommendations": [
                    enriched(item, 4.0)
                    for item in self.songs
                    if item["video_id"] != video_id
                ][:limit],
            }

        self.router = player_api.build_router(lambda: self.state, search, recommend)
        self.endpoint = next(
            route.endpoint for route in self.router.routes
            if getattr(route, "path", "") == "/api/player/course-search"
        )

    def test_lazy_recommendations_match_the_eager_result(self):
        requested = next(
            route.endpoint for route in self.router.routes
            if getattr(route, "path", "") == "/api/player/course-recommendations/{video_id}"
        )
        eager = self.endpoint("amor")
        deferred = self.endpoint("amor", include_recommendations=False)
        self.assertTrue(deferred["recommendations_deferred"])
        self.assertTrue(all(not row["recommendations"] for row in deferred["results"]))
        exclude = ",".join(row["id"] for row in deferred["results"])
        for row in eager["results"]:
            self.assertEqual(requested(row["id"], exclude)["recommendations"], row["recommendations"])

    def test_engine_type_errors_are_not_retried(self):
        calls = []

        def broken_search(query, limit, *, mode="auto"):
            calls.append((query, limit, mode))
            raise TypeError("fixture failure inside the search engine")

        router = player_api.build_router(lambda: self.state, broken_search, lambda *args, **kwargs: {})
        endpoint = next(route.endpoint for route in router.routes
                        if getattr(route, "path", "") == "/api/player/course-search")
        with self.assertRaisesRegex(TypeError, "inside the search engine"):
            endpoint("amor")
        self.assertEqual(len(calls), 1)

    def test_route_returns_percentages_within_bounds(self):
        payload = self.endpoint("amor")
        self.assertEqual(payload["scanned"], 4)
        self.assertEqual(payload["results"][0]["id"], "video000001")
        self.assertEqual(payload["results"][0]["snippet"], "Mi amor es eterno")
        ids = {row["id"] for row in payload["results"]}
        for row in payload["results"]:
            self.assertGreater(row["score"], 0)
            self.assertLessEqual(row["score"], 1)
            self.assertEqual(row["match"], round(row["score"] * 100))
            self.assertEqual(len(row["recommendations"]), 2)
            self.assertTrue(ids.isdisjoint(item["id"] for item in row["recommendations"]))

    def test_empty_query_does_not_rank(self):
        self.assertEqual(self.endpoint("  "), {"query": "", "scanned": 4, "results": []})

    def test_route_is_registered_for_get(self):
        route = next(
            route for route in self.router.routes
            if getattr(route, "path", "") == "/api/player/course-search"
        )
        self.assertEqual(route.methods, {"GET"})


if __name__ == "__main__":
    unittest.main()
