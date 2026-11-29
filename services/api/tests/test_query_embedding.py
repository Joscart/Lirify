import unittest
from unittest.mock import Mock, patch

import main


class QueryInstructionTests(unittest.TestCase):
    def test_instruction_wraps_only_the_query_side(self):
        wrapped = main.query_text("amor completo", "Retrieve the song that contains this lyric fragment")
        self.assertTrue(wrapped.startswith("Instruct: "))
        self.assertTrue(wrapped.endswith("\nQuery: amor completo"))

    def test_empty_instruction_leaves_the_query_plain(self):
        self.assertEqual(main.query_text("amor", ""), "amor")

    def test_default_has_two_tasks_and_mentions_order(self):
        self.assertGreaterEqual(len(main.QUERY_INSTRUCTS), 2)
        self.assertIn("order", " ".join(main.QUERY_INSTRUCTS).lower())

    def test_local_embedder_sends_the_text_it_receives(self):
        response = Mock()
        response.json.return_value = {"vectors": [[0.1, 0.2]]}
        prefixed = main.query_text("amor completo", "task")
        with patch.object(main, "QUERY_EMBED_URL", "http://embed:8080"), patch.object(
            main.requests, "post", return_value=response
        ) as post:
            vector = main._embed_query_local(prefixed)
        self.assertEqual(vector, [0.1, 0.2])
        self.assertEqual(post.call_args.kwargs["json"]["texts"][0], prefixed)

    def test_cloudflare_embedder_sends_the_text_it_receives(self):
        response = Mock()
        response.json.return_value = {"success": True, "result": {"data": [[0.3, 0.4]]}}
        prefixed = main.query_text("amor completo", "task")
        with patch.object(main, "CF_ACCOUNT_ID", "account"), patch.object(
            main, "CF_API_TOKEN", "token"
        ), patch.object(main.requests, "post", return_value=response) as post:
            vector = main._embed_query_cloudflare(prefixed)
        self.assertEqual(vector, [0.3, 0.4])
        self.assertEqual(post.call_args.kwargs["json"]["text"][0], prefixed)


class QueryVectorTests(unittest.TestCase):
    def test_one_vector_per_instruction(self):
        sent = []

        def fake_local(prefixed):
            sent.append(prefixed)
            return [float(len(sent)), 0.0]

        with patch.object(main, "QUERY_EMBED_URL", "http://embed"), patch.object(
            main, "QUERY_INSTRUCTS", ("task one", "task two")
        ), patch.object(main, "_embed_query_local", side_effect=fake_local):
            vectors = main._query_vectors("amor")
        self.assertEqual(vectors, [[1.0, 0.0], [2.0, 0.0]])
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[0].startswith("Instruct: task one\nQuery: amor"))
        self.assertTrue(sent[1].startswith("Instruct: task two\nQuery: amor"))

    def test_a_failing_task_does_not_drop_the_other(self):
        def flaky(prefixed):
            if "one" in prefixed:
                raise main.requests.RequestException("boom")
            return [0.5, 0.5]

        with patch.object(main, "QUERY_EMBED_URL", "http://embed"), patch.object(
            main, "QUERY_INSTRUCTS", ("task one", "task two")
        ), patch.object(main, "_embed_query_local", side_effect=flaky):
            vectors = main._query_vectors("amor")
        self.assertEqual(vectors, [[0.5, 0.5]])


if __name__ == "__main__":
    unittest.main()
