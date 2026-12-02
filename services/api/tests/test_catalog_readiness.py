import threading
from dataclasses import replace
import unittest
from unittest.mock import AsyncMock, patch

import grpc_server
import main


class CatalogReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_does_not_wait_for_catalog_storage(self):
        storage_available = threading.Event()
        load_finished = threading.Event()

        def load():
            storage_available.wait(timeout=1)
            load_finished.set()

        with patch.object(main, "CATALOG", replace(main.CATALOG, loaded=False)), patch.object(main, "load_state", side_effect=load), patch.object(
            grpc_server, "start_server", new_callable=AsyncMock
        ), patch.object(grpc_server, "stop_server", new_callable=AsyncMock):
            await main._startup()
            try:
                self.assertFalse(load_finished.is_set())
                self.assertEqual(main.health()["status"], "ok")
            finally:
                storage_available.set()
                await main._shutdown()

    async def test_catalog_without_grpc_is_not_ready(self):
        with patch.object(main, "CATALOG", replace(main.CATALOG, loaded=True)), patch.dict(
            "os.environ", {"GRPC_INPROCESS": "1"}
        ):
            with patch.dict(main.app.state._state, {"grpc_server": None}):
                self.assertEqual(main.readyz().status_code, 503)


class CatalogPublicationTests(unittest.TestCase):
    def test_readers_keep_the_previous_catalog_until_tfidf_is_built(self):
        previous = replace(main.CATALOG, revision=7, loaded=True)
        row = {"video_id": "fixture0001", "track": "Fixture title", "lyrics": "fixture verse"}
        with (
            patch.object(main, "CATALOG", previous),
            patch.object(main.STORE, "stats_revision", return_value=8),
            patch.object(main.STORE, "load_songs", return_value=[row]),
        ):
            build = main.TfidfEngine

            def build_index(songs):
                self.assertIs(main.CATALOG, previous)
                return build(songs)

            with patch.object(main, "TfidfEngine", side_effect=build_index):
                self.assertTrue(main.load_state())
            self.assertEqual(main.CATALOG.state["ids"], ["fixture0001"])
            self.assertEqual(main.CATALOG.tfidf.songs, main.CATALOG.state["songs"])
            self.assertEqual(main.CATALOG.revision, 8)

    def test_a_changed_revision_during_load_keeps_the_previous_catalog(self):
        previous = main.CATALOG
        with patch.object(main.STORE, "stats_revision", side_effect=[7, 8]):
            self.assertFalse(main.load_state())
        self.assertIs(main.CATALOG, previous)
