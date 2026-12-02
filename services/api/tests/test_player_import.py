import unittest
from unittest.mock import patch

from fastapi import HTTPException

import indexer_client
import player_api
from player_ingest import ImportIn


def route(router, path):
    return next(
        item.endpoint for item in router.routes if getattr(item, "path", "") == path
    )


class PlayerImportRouteTests(unittest.TestCase):
    def setUp(self):
        self.router = player_api.build_router(
            lambda: {"songs": [], "ids": [], "by_id": {}}, lambda q, limit=20: {"results": []},
            lambda video_id, limit=10, seeds="", *, mode="auto": {"recommendations": []},
        )
        self.import_playlist = route(self.router, "/api/player/import")
        self.import_status = route(self.router, "/api/player/import/{job_id}")

    def test_import_queues_on_the_local_indexer(self):
        with patch.object(
            indexer_client,
            "queue_playlist",
            return_value={"job_id": "job-test", "status": "queued"},
        ) as queue:
            result = self.import_playlist(
                ImportIn(url="https://music.youtube.com/playlist?list=PLfixture123")
            )
        self.assertEqual(result, {"job_id": "job-test", "status": "queued"})
        queue.assert_called_once_with("https://music.youtube.com/playlist?list=PLfixture123", None)

    def test_empty_url_is_rejected_before_dialling(self):
        with patch.object(indexer_client, "queue_playlist") as queue:
            with self.assertRaises(HTTPException) as raised:
                self.import_playlist(ImportIn(url="  "))
        self.assertEqual(raised.exception.status_code, 400)
        queue.assert_not_called()

    def test_unconfigured_indexer_answers_503(self):
        with (
            patch.dict("os.environ", {"CLOUD_SINGLE_IMPORT": "0"}),
            patch.object(
                indexer_client,
                "queue_playlist",
                side_effect=indexer_client.IndexerUnavailable("LOCAL_INDEXER_TARGET is not configured"),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                self.import_playlist(ImportIn(url="https://youtu.be/video000001"))
        self.assertEqual(raised.exception.status_code, 503)

    def test_rejected_playlist_answers_400(self):
        with patch.object(
            indexer_client,
            "queue_playlist",
            side_effect=indexer_client.IndexerRejected("playlist URL must be YouTube"),
        ):
            with self.assertRaises(HTTPException) as raised:
                self.import_playlist(ImportIn(url="https://example.com/list"))
        self.assertEqual(raised.exception.status_code, 400)

    def test_status_returns_only_progress_fields(self):
        job = {"job_id": "job-test", "status": "committed", "stage": "commit", "added": 3, "error": None}
        with patch.object(indexer_client, "job_status", return_value=job):
            result = self.import_status("job-test")
        self.assertEqual(result, {"status": "committed", "stage": "commit", "added": 3, "error": None})

    def test_unknown_job_answers_404(self):
        with patch.object(
            indexer_client, "job_status", side_effect=indexer_client.IndexerRejected("Unknown job id")
        ):
            with self.assertRaises(HTTPException) as raised:
                self.import_status("missing")
        self.assertEqual(raised.exception.status_code, 404)


class IndexerClientTests(unittest.TestCase):
    def test_configured_reads_the_target(self):
        with patch.object(indexer_client, "TARGET", "local-indexer:50051"):
            self.assertTrue(indexer_client.configured())
        with patch.object(indexer_client, "TARGET", ""):
            self.assertFalse(indexer_client.configured())

    def test_job_payload_only_reports_added_when_committed(self):
        queued = indexer_client._job_payload(
            type("Job", (), {"job_id": "j", "status": "queued", "stage": "queue", "added": 0, "error": ""})
        )
        self.assertIsNone(queued["added"])
        self.assertIsNone(queued["error"])
        committed = indexer_client._job_payload(
            type("Job", (), {"job_id": "j", "status": "committed", "stage": "commit", "added": 4, "error": ""})
        )
        self.assertEqual(committed["added"], 4)


if __name__ == "__main__":
    unittest.main()
