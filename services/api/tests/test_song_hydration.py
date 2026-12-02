import unittest
from unittest.mock import patch

import main
import player_api

ROW = {
    "video_id": "extra000001",
    "track": "Canción extra",
    "title": "Canción extra",
    "artist": "Artista extra",
    "language": "es",
    "lyrics": "Mi amor es eterno",
    "backend": "fixture",
    "duration": 120,
}
EMPTY_STATE = {"songs": [], "ids": [], "by_id": {}, "stats": {}, "matrices": {}, "build": {}}


class SongMetaTests(unittest.TestCase):
    def setUp(self):
        catalog = patch.object(main, "CATALOG", main.Catalog(dict(EMPTY_STATE), main.TfidfEngine()))
        catalog.start()
        self.addCleanup(catalog.stop)

    def test_transient_storage_failure_is_not_cached(self):
        with patch.object(main.STORE, "song_get", side_effect=[OSError("temporarily offline"), ROW]) as getter:
            with self.assertRaises(main.SongLookupUnavailable):
                main.song_meta("extra000001")
            self.assertEqual(main.song_meta("extra000001")["title"], ROW["title"])
        self.assertEqual(getter.call_count, 2)

    def test_transient_bulk_failure_is_not_cached(self):
        with patch.object(main.STORE, "songs_get", side_effect=[OSError("temporarily offline"), {"extra000001": ROW}]):
            with self.assertRaises(main.SongLookupUnavailable):
                main.hydrate_songs(["extra000001"])
            main.hydrate_songs(["extra000001"])
        self.assertEqual(main.song_meta("extra000001")["title"], ROW["title"])

    def test_song_meta_hydrates_from_atlas_and_caches(self):
        with patch.object(
            main.STORE, "song_get", return_value=dict(ROW)
        ) as getter:
            first = main.song_meta("extra000001")
            second = main.song_meta("extra000001")
        self.assertEqual(first["track"], "Canción extra")
        self.assertIs(first, second)
        getter.assert_called_once_with("extra000001")

    def test_song_meta_rejects_instrumentals(self):
        with patch.object(
            main.STORE, "song_get", return_value={**ROW, "backend": "instrumental"}
        ):
            self.assertIsNone(main.song_meta("extra000001"))

    def test_missing_song_is_cached_as_none(self):
        with patch.object(
            main.STORE, "song_get", return_value=None
        ) as getter:
            self.assertIsNone(main.song_meta("missing00001"))
            self.assertIsNone(main.song_meta("missing00001"))
        getter.assert_called_once()

    def test_hydrate_songs_uses_one_bulk_query(self):
        with patch.object(
            main.STORE, "songs_get", return_value={"extra000001": dict(ROW)}
        ) as bulk:
            main.hydrate_songs(["extra000001", "missing00001"])
            self.assertEqual(main.song_meta("extra000001")["title"], "Canción extra")
            self.assertIsNone(main.song_meta("missing00001"))
        bulk.assert_called_once()
        self.assertEqual(sorted(bulk.call_args.args[0]), ["extra000001", "missing00001"])


def enriched(video_id, score=0.6):
    return {
        "id": video_id,
        "video_id": video_id,
        "title": "Canción extra",
        "artist": "Artista extra",
        "language": "es",
        "score": score,
        "lyrics_similarity": 0.7,
        "name_similarity": 0.0,
        "artist_similarity": 0.0,
    }


class CourseSearchHydrationTests(unittest.TestCase):
    def test_result_outside_the_capped_state_is_not_dropped(self):
        state = dict(EMPTY_STATE)
        router = player_api.build_router(
            lambda: state,
            lambda query, limit=20, *, mode="auto": {"query": query, "results": [enriched("extra000001")]},
            lambda video_id, limit=10, seeds="", *, mode="auto": {"recommendations": []},
            lambda video_id: dict(ROW) if video_id == "extra000001" else None,
        )
        endpoint = next(
            route.endpoint for route in router.routes
            if getattr(route, "path", "") == "/api/player/course-search"
        )
        payload = endpoint("amor")
        self.assertEqual([row["id"] for row in payload["results"]], ["extra000001"])
        self.assertEqual(payload["results"][0]["snippet"], "Mi amor es eterno")
        self.assertEqual(payload["results"][0]["title"], "Canción extra")


if __name__ == "__main__":
    unittest.main()
