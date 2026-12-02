import threading
import unittest
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient

import cloud_import
import main


class AudioUploadTests(unittest.TestCase):
    def test_oversized_body_is_rejected_without_transcribing(self):
        with patch.dict("os.environ", {"GRPC_INPROCESS": "0"}), TestClient(main.app) as client, patch.object(cloud_import, "transcribe_audio") as transcribe:
            response = client.post(
                "/api/player/transcribe",
                content=iter([b"x" * (5 * 1024 * 1024), b"x"]),
                headers={"Content-Type": "audio/webm"},
            )
        self.assertEqual(response.status_code, 413)
        transcribe.assert_not_called()

    def test_transcription_runs_outside_the_application_event_loop(self):
        thread_ids = []
        with patch.object(cloud_import, "transcribe_audio", side_effect=lambda *_a, **_kw: thread_ids.append(threading.get_ident()) or "fixture"):
            with patch.dict("os.environ", {"GRPC_INPROCESS": "0"}), TestClient(main.app) as client:
                event_loop_thread = client.portal.call(threading.get_ident)
                response = client.post("/api/player/transcribe", content=b"fixture", headers={"Content-Type": "audio/webm"})
        self.assertEqual(response.json(), {"text": "fixture"})
        self.assertNotEqual(thread_ids, [event_loop_thread])

    def test_provider_failure_is_reported_as_unavailable(self):
        with (
            patch.dict("os.environ", {"CF_ACCOUNT_ID": "fixture", "CF_API_TOKEN": "fixture"}),
            patch.object(cloud_import, "check_rate_and_quota"),
            patch.object(cloud_import.requests, "post", side_effect=requests.Timeout),
        ):
            response = TestClient(main.app).post(
                "/api/player/transcribe", content=b"fixture", headers={"Content-Type": "audio/webm"}
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Speech transcription service is unavailable"})
