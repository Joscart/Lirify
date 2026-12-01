import importlib.util
import os
import pathlib
import unittest
from unittest.mock import patch

from fastapi import HTTPException

import cloud_import
import player_api


class CloudImportUnitTests(unittest.TestCase):
    def test_parse_youtube_url_accepts_tracks_and_playlists(self):
        self.assertEqual(
            cloud_import.parse_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            ("track", "dQw4w9WgXcQ"),
        )
        self.assertEqual(
            cloud_import.parse_youtube_url("https://youtu.be/dQw4w9WgXcQ"),
            ("track", "dQw4w9WgXcQ"),
        )
        self.assertEqual(
            cloud_import.parse_youtube_url("https://music.youtube.com/playlist?list=PL1234567890"),
            ("playlist", "PL1234567890"),
        )
        self.assertEqual(
            cloud_import.parse_youtube_url(
                "https://music.youtube.com/watch?v=5wwhkhT_wEs&list=RDAMVMIDpEc3ST-pw"
            ),
            ("track", "5wwhkhT_wEs"),
        )

    def test_enabled_defaults_true_and_respects_flag(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLOUD_SINGLE_IMPORT", None)
            self.assertTrue(cloud_import.enabled())
        with patch.dict(os.environ, {"CLOUD_SINGLE_IMPORT": "0"}):
            self.assertFalse(cloud_import.enabled())

    def test_parse_kpoe_lines_formats_lrc_timestamps(self):
        parsed = cloud_import._parse_kpoe_lines(
            [{"time": 9390, "text": "Es tan lindo"}, {"text": "Sin tiempo"}]
        )
        self.assertEqual(parsed, "[00:09.39]Es tan lindo\nSin tiempo")

    def test_parse_youtube_url_rejects_non_youtube(self):
        with self.assertRaises(ValueError):
            cloud_import.parse_youtube_url("https://evil.example.com/watch?v=dQw4w9WgXcQ")

    def test_dedup_returns_existing_track_without_dialling_indexer(self):
        song = {
            "video_id": "dQw4w9WgXcQ",
            "track": "Never Gonna Give You Up",
            "artist": "Rick Astley",
            "language": "en",
            "lyrics": "We're no strangers to love",
            "backend": "lrclib",
        }
        state = {"songs": [song], "ids": ["dQw4w9WgXcQ"], "by_id": {"dQw4w9WgXcQ": song}}
        router = player_api.build_router(
            lambda: state,
            lambda q, limit=20, mode="auto": {"results": []},
            lambda vid, limit=10, mode="auto": {"recommendations": []},
        )
        endpoint = next(
            r.endpoint for r in router.routes if getattr(r, "path", "") == "/api/player/import"
        )
        res = endpoint(player_api.ImportIn(url="https://youtu.be/dQw4w9WgXcQ"))
        self.assertEqual(res["status"], "exists")
        self.assertEqual(res["added"], 0)
        self.assertEqual(res["track"]["video_id"], "dQw4w9WgXcQ")

    def test_rate_limit_blocks_excessive_imports(self):
        cloud_import._IP_HITS.clear()
        for _ in range(5):
            cloud_import.check_rate_and_quota("1.2.3.4", window_sec=300, max_hits=5)
        with self.assertRaises(PermissionError):
            cloud_import.check_rate_and_quota("1.2.3.4", window_sec=300, max_hits=5)

    def test_import_without_lyrics_persists_metadata_only(self):
        import main as api_main
        from tfidf_engine import TfidfEngine

        cloud_import._IP_HITS.clear()
        with patch.object(cloud_import, "_fetch_noembed", return_value=("Instrumental Track - Artist", "Instrumental Track", "Artist")), \
             patch.object(cloud_import, "_fetch_lyrics_http", return_value=("", "")), \
             patch.object(api_main, "_embed_query_cloudflare", return_value=None), \
             patch.object(api_main, "load_state", return_value=None):
            res = cloud_import.import_single_track("_m7G72tOZ0U", client_ip="127.0.0.1")

        self.assertEqual(res["video_id"], "_m7G72tOZ0U")
        self.assertEqual(res["backend"], "metadata_only")
        self.assertEqual(res["lyrics"], "")
        song = api_main._song_like(res)
        self.assertIsNotNone(song)
        engine = TfidfEngine([song])
        hits = engine.search("Instrumental Track", 5)["results"]
        self.assertEqual(hits[0]["video_id"], "_m7G72tOZ0U")


class LocalIndexerSingleTrackUrlTests(unittest.TestCase):
    def test_ingest_validar_url_playlist_accepts_single_video(self):
        root = pathlib.Path(__file__).resolve().parents[3]
        ingest_path = root / "services" / "local-indexer" / "ingest.py"
        spec = importlib.util.spec_from_file_location("local_ingest", ingest_path)
        mod = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"lyrics_sources": type("M", (), {"fetch_lyrics": lambda *a, **kw: ("", None)})()}):
            spec.loader.exec_module(mod)
        self.assertEqual(
            mod.validar_url_playlist("https://youtu.be/dQw4w9WgXcQ"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        self.assertEqual(
            mod.validar_url_playlist("https://music.youtube.com/playlist?list=PL1234567890"),
            "https://www.youtube.com/playlist?list=PL1234567890",
        )


if __name__ == "__main__":
    unittest.main()
