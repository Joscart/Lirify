import importlib.util
import os
import pathlib
import unittest
import requests
from unittest.mock import patch

from fastapi import HTTPException

import cloud_import
import player_api
from player_ingest import ImportIn
from store import MemoryStore


class CloudImportUnitTests(unittest.TestCase):
    def setUp(self):
        store = patch.object(cloud_import, "get_store", return_value=MemoryStore())
        store.start()
        self.addCleanup(store.stop)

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
            lambda vid, limit=10, seeds="", *, mode="auto": {"recommendations": []},
        )
        endpoint = next(
            r.endpoint for r in router.routes if getattr(r, "path", "") == "/api/player/import"
        )
        res = endpoint(ImportIn(url="https://youtu.be/dQw4w9WgXcQ"))
        self.assertEqual(res["status"], "exists")
        self.assertEqual(res["added"], 0)
        self.assertEqual(res["track"]["video_id"], "dQw4w9WgXcQ")

    def test_rate_limit_blocks_excessive_imports(self):
        for _ in range(5):
            cloud_import.check_rate_and_quota("1.2.3.4", window_sec=300, max_hits=5)
        with self.assertRaises(PermissionError):
            cloud_import.check_rate_and_quota("1.2.3.4", window_sec=300, max_hits=5)

    def test_import_without_lyrics_persists_metadata_only(self):
        import main as api_main
        from tfidf_engine import TfidfEngine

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

    def test_parse_import_url_accepts_external_tracks_and_rejects_external_playlists(self):
        kind, val = cloud_import.parse_import_url("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(kind, "external_track")
        self.assertIn("open.spotify.com/track/", val)
        with self.assertRaises(ValueError):
            cloud_import.parse_import_url("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M")
        with self.assertRaises(ValueError):
            cloud_import.parse_import_url("https://example.com/song/123")

    def test_redirect_to_unapproved_destination_is_rejected_before_request(self):
        redirect = requests.Response()
        redirect.status_code = 302
        redirect.headers["Location"] = "https://outside-provider.example/track/fixture"
        redirect._content_consumed = True
        with patch.object(cloud_import.requests, "get", return_value=redirect) as fetch:
            with self.assertRaises(ValueError):
                cloud_import._external_page("https://soundcloud.com/fixture/track", {"soundcloud.com"})
        self.assertEqual(fetch.call_count, 1)
        self.assertFalse(fetch.call_args.kwargs["allow_redirects"])

    def test_failed_turnstile_stops_before_external_metadata_requests(self):
        router = player_api.build_router(lambda: {"by_id": {}}, lambda **kwargs: {}, lambda **kwargs: {})
        endpoint = next(route.endpoint for route in router.routes if getattr(route, "path", "") == "/api/player/import")
        with (
            patch.object(cloud_import, "verify_turnstile", return_value=False),
            patch.object(cloud_import, "resolve_external_to_youtube") as resolve,
            self.assertRaises(HTTPException) as failure,
        ):
            endpoint(ImportIn(url="https://open.spotify.com/track/fixture"))
        self.assertEqual(failure.exception.status_code, 429)
        resolve.assert_not_called()

    def test_resolve_external_to_youtube_returns_video_id(self):
        class FakeYdl:
            def __init__(self, opts):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, q, download=False):
                return {"entries": [{"id": "dQw4w9WgXcQ"}]}

        with patch.object(cloud_import, "_extract_external_query", return_value=("spotify", "Never Gonna Give You Up Rick Astley")), \
             patch.dict("sys.modules", {"yt_dlp": type("M", (), {"YoutubeDL": FakeYdl})()}):
            vid, query = cloud_import.resolve_external_to_youtube("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(vid, "dQw4w9WgXcQ")
        self.assertIn("Never Gonna Give You Up", query)

    def test_import_route_returns_youtube_search_url_when_external_match_missing(self):
        from fastapi import HTTPException
        import indexer_client

        router = player_api.build_router(
            lambda: {"songs": [], "ids": [], "by_id": {}},
            lambda q, limit=20, mode="auto": {"results": []},
            lambda vid, limit=10, seeds="", *, mode="auto": {"recommendations": []},
        )
        endpoint = next(
            r.endpoint for r in router.routes if getattr(r, "path", "") == "/api/player/import"
        )
        with patch.object(
            cloud_import,
            "resolve_external_to_youtube",
            side_effect=cloud_import.ExternalTrackNotFoundError("Rare Song Artist", platform="spotify"),
        ), patch.object(indexer_client, "queue_playlist"):
            with self.assertRaises(HTTPException) as ctx:
                endpoint(ImportIn(url="https://open.spotify.com/track/abc123"))
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.detail["code"], "youtube_match_not_found")
        self.assertIn("youtube.com/results?search_query=", ctx.exception.detail["youtube_search_url"])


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
