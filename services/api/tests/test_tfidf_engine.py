import unittest
from unittest.mock import patch

import main
import player_api
from tfidf_engine import TfidfEngine


class TfidfEngineTests(unittest.TestCase):
    def setUp(self):
        self.songs = [
            {
                "video_id": "vid00000001",
                "track": "Vivo por amarte",
                "title": "Vivo por amarte",
                "artist": "Artista Uno",
                "language": "es",
                "lyrics": "[00:10.00]Vivo por amarte cada mañana\nEres mi luz en la ventana",
            },
            {
                "video_id": "vid00000002",
                "track": "Noche de luna",
                "title": "Noche de luna",
                "artist": "Artista Dos",
                "language": "es",
                "lyrics": "Bajo la luz de la luna\nVivo por amarte sin fortuna",
            },
            {
                "video_id": "vid00000003",
                "track": "Midnight Fire",
                "title": "Midnight Fire",
                "artist": "Band Three",
                "language": "en",
                "lyrics": "Burning bright in the midnight sky\nNever saying goodbye",
            },
        ]
        self.engine = TfidfEngine(self.songs)

    def test_search_ranks_matching_lyrics_with_bounded_scores(self):
        out = self.engine.search("vivo por amarte", limit=10)
        self.assertEqual(out["engine"], "tfidf")
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(out["results"][0]["video_id"], "vid00000001")
        for row in out["results"]:
            self.assertGreater(row["score"], 0.0)
            self.assertLessEqual(row["score"], 1.0)
            self.assertIn("lyrics_similarity", row)
            self.assertIn("name_similarity", row)
            self.assertIn("artist_similarity", row)

    def test_recommend_returns_similar_songs_excluding_seed(self):
        out = self.engine.recommend("vid00000001", limit=5)
        self.assertEqual(out["engine"], "tfidf")
        ids = [row["video_id"] for row in out["recommendations"]]
        self.assertNotIn("vid00000001", ids)
        self.assertIn("vid00000002", ids)


class LexicalFallbackAndSnippetTests(unittest.TestCase):
    def test_main_search_lexical_fallback_does_not_raise_name_error(self):
        songs = [
            {
                "video_id": "vid00000010",
                "track": "Corazón de fuego",
                "title": "Corazón de fuego",
                "artist": "Los Pruebas",
                "language": "es",
                "lyrics": "Enciende el corazón con fuego",
                "backend": "fixture",
                "duration": 180.0,
            }
        ]
        state_backup = dict(main.STATE)
        try:
            main.STATE.update(
                songs=songs,
                ids=[s["video_id"] for s in songs],
                by_id={s["video_id"]: s for s in songs},
            )
            main.TFIDF.build([])
            with patch.object(main, "QUERY_EMBEDDINGS", False), patch.object(
                main, "ensure_fresh_index"
            ):
                # Force empty TFIDF to exercise the basic lexical fallback branch
                with patch.object(main.TFIDF, "search", return_value={"query": "corazon", "results": [], "engine": "tfidf"}):
                    out = main.search("Corazón de fuego", limit=5)
            self.assertEqual(len(out["results"]), 1)
            self.assertEqual(out["results"][0]["video_id"], "vid00000010")
        finally:
            main.STATE.clear()
            main.STATE.update(state_backup)

    def test_course_search_always_returns_non_empty_snippet(self):
        songs = [
            {
                "video_id": "vid00000011",
                "track": "I Live My Life For You",
                "title": "I Live My Life For You",
                "artist": "Firehouse",
                "language": "en",
                "lyrics": "[00:05.00]You are the one I'm living for\nI'll be there forevermore",
                "backend": "fixture",
            }
        ]
        state = {"songs": songs, "ids": ["vid00000011"], "by_id": {"vid00000011": songs[0]}}
        router = player_api.build_router(
            lambda: state,
            lambda q, limit=20, mode="auto": {
                "query": q,
                "engine": "embeddings",
                "results": [
                    {
                        "video_id": "vid00000011",
                        "title": "I Live My Life For You",
                        "artist": "Firehouse",
                        "language": "en",
                        "score": 0.46,
                        "lyrics_similarity": 0.54,
                        "name_similarity": 0.0,
                        "artist_similarity": 0.0,
                    }
                ],
            },
            lambda vid, limit=10, mode="auto": {"recommendations": []},
        )
        endpoint = next(
            r.endpoint for r in router.routes if getattr(r, "path", "") == "/api/player/course-search"
        )
        # Cross-lingual query "Vivo por amarte" has no English word overlap, yet snippet must be non-empty
        payload = endpoint("Vivo por amarte")
        self.assertEqual(len(payload["results"]), 1)
        self.assertTrue(payload["results"][0]["snippet"])


if __name__ == "__main__":
    unittest.main()
