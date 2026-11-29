import unittest
from unittest.mock import Mock, patch

import main


class QueryInstructionTests(unittest.TestCase):
    def test_instruction_wraps_only_the_query_side(self):
        wrapped = main.query_text("amor completo")
        self.assertTrue(wrapped.startswith("Instruct: "))
        self.assertTrue(wrapped.endswith("\nQuery: amor completo"))

    def test_instruction_can_be_disabled(self):
        with patch.object(main, "QUERY_INSTRUCT", ""):
            self.assertEqual(main.query_text("amor"), "amor")

    def test_local_embedder_sends_the_instructed_text(self):
        response = Mock()
        response.json.return_value = {"vectors": [[0.1, 0.2]]}
        with patch.object(main, "QUERY_EMBED_URL", "http://embed:8080"), patch.object(
            main.requests, "post", return_value=response
        ) as post:
            vector = main._embed_query_local("amor completo")
        self.assertEqual(vector, [0.1, 0.2])
        sent = post.call_args.kwargs["json"]["texts"][0]
        self.assertTrue(sent.startswith("Instruct: "))
        self.assertTrue(sent.endswith("\nQuery: amor completo"))

    def test_cloudflare_embedder_sends_the_instructed_text(self):
        response = Mock()
        response.json.return_value = {"success": True, "result": {"data": [[0.3, 0.4]]}}
        with patch.object(main, "CF_ACCOUNT_ID", "account"), patch.object(
            main, "CF_API_TOKEN", "token"
        ), patch.object(main.requests, "post", return_value=response) as post:
            vector = main._embed_query_cloudflare("amor completo")
        self.assertEqual(vector, [0.3, 0.4])
        sent = post.call_args.kwargs["json"]["text"][0]
        self.assertTrue(sent.startswith("Instruct: "))
        self.assertTrue(sent.endswith("\nQuery: amor completo"))


if __name__ == "__main__":
    unittest.main()
