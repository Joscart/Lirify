import unittest

from fastapi.testclient import TestClient

import main


class PlaybackPrivacyTests(unittest.TestCase):
    def test_two_clients_cannot_store_or_read_a_server_playhead(self):
        first_client = TestClient(main.app)
        second_client = TestClient(main.app)
        playhead = {"video_id": "fixture0001", "position": 42, "state": "paused"}

        self.assertEqual(first_client.post("/api/player/session", json=playhead).status_code, 404)
        self.assertEqual(second_client.get("/api/player/session").status_code, 404)
        self.assertEqual(first_client.get("/api/player/session").status_code, 404)
