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


class BuildPayloadTests(unittest.TestCase):
    def setUp(self):
        self.songs = {item["video_id"]: item for item in (
            song(1, "[00:02.50]Mi amor es eterno\nOtra línea"),
            song(2, "Mi amor es eterno, lejos"),
            song(3, "La noche tiene un eco eterno"),
            song(4, "Cielo azul"),
            song(5, "Otra canción tranquila"),
        )}
        self.found = {
            "results": [
                enriched(self.songs["video000001"], 0.9),
                enriched(self.songs["video000002"], 0.5),
            ]
        }

    def build(self, found=None):
        return course_search.build_payload(
            "amor",
            4,
            found or self.found,
            lookup=self.songs.get,
            similar=lambda video_id, limit: [
                enriched(self.songs[key], 0.4 - position / 10)
                for position, key in enumerate(
                    ["video000001", "video000003", "video000004", "video000002", "video000005"]
                )
            ][:limit],
            snippet=lambda item_song, query: "Mi amor es eterno",
        )

    def test_results_keep_score_and_snippet(self):
        payload = self.build()
        self.assertEqual(payload["query"], "amor")
        self.assertEqual(payload["scanned"], 4)
        self.assertEqual([row["id"] for row in payload["results"]], ["video000001", "video000002"])
        self.assertEqual(payload["results"][0]["score"], 0.9)
        self.assertEqual(payload["results"][0]["snippet"], "Mi amor es eterno")

    def test_recommendations_never_repeat_a_result(self):
        payload = self.build()
        top_ids = {row["id"] for row in payload["results"]}
        for row in payload["results"]:
            ids = [item["id"] for item in row["recommendations"]]
            self.assertEqual(len(ids), course_search.RECOMMENDATION_LIMIT)
            self.assertTrue(top_ids.isdisjoint(ids))
            self.assertEqual([item["score"] for item in row["recommendations"]], sorted(
                [item["score"] for item in row["recommendations"]], reverse=True
            ))

    def test_result_limit_and_empty_search(self):
        found = {"results": [enriched(self.songs["video000001"], 1.0)] * 15}
        self.assertEqual(len(self.build(found)["results"]), course_search.RESULT_LIMIT)
        empty = course_search.build_payload(
            "zzz", 0, {"results": []}, lookup=self.songs.get,
            similar=lambda video_id, limit: [], snippet=lambda item_song, query: "",
        )
        self.assertEqual(empty, {"query": "zzz", "scanned": 0, "results": []})


class CourseSearchRouteTests(unittest.TestCase):
    def setUp(self):
        self.songs = [
            song(1, "[00:02.50]Mi amor es eterno"),
            song(2, "Mi amor es eterno, lejos"),
            song(3, "La noche tiene un eco eterno"),
            song(4, "Cielo azul"),
        ]
        self.state = state_for(self.songs)

        def search(query, limit=20):
            words = [word for word in query.lower().split() if len(word) > 2]
            results = []
            for item in self.songs:
                hits = sum(1 for word in words if word in (item["lyrics"] + " " + item["track"]).lower())
                if hits:
                    results.append(enriched(item, float(hits)))
            results.sort(key=lambda row: -row["score"])
            return {"query": query, "results": results[:limit]}

        def recommend(video_id, limit=10, seeds=""):
            return {
                "video_id": video_id,
                "recommendations": [
                    enriched(item, 1.0)
                    for item in self.songs
                    if item["video_id"] != video_id
                ][:limit],
            }

        self.router = player_api.build_router(lambda: self.state, search, recommend)
        self.endpoint = next(
            route.endpoint for route in self.router.routes
            if getattr(route, "path", "") == "/api/player/course-search"
        )

    def test_route_returns_ranked_results_with_recommendations(self):
        payload = self.endpoint("amor")
        self.assertEqual(payload["scanned"], 4)
        self.assertEqual(payload["results"][0]["id"], "video000001")
        self.assertEqual(payload["results"][0]["snippet"], "Mi amor es eterno")
        ids = {row["id"] for row in payload["results"]}
        for row in payload["results"]:
            self.assertGreater(row["score"], 0)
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
