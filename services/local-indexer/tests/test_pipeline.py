import asyncio
import unittest
from unittest.mock import patch

import numpy as np

from test_core import DOCS, _install_stubs

_install_stubs()

import pipeline


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    def test_matrix_preview_matches_the_full_cosine_with_global_idf(self):
        pipe = pipeline.Pipeline()
        pipe.indexer.indexar_canciones(DOCS, calcular_embeddings=False)
        preview = pipe.matriz_preview(2)
        self.assertIsNone(pipe.indexer.matriz_tfidf)
        full = pipe.indexer.construir_matriz_similaridad_coseno()
        ids = preview["ids"]
        np.testing.assert_allclose(preview["matriz"], full[np.ix_(ids, ids)], atol=1e-12)

    async def test_oversized_batch_has_no_partial_submissions(self):
        pipe = pipeline.Pipeline()
        with patch.object(pipeline, "MAX_PENDING_JOBS", 2):
            with self.assertRaises(pipeline.QueueFull):
                await pipe.encolar_varias(["one", "two", "three"])
        self.assertEqual(pipe.en_espera(), 0)
        self.assertEqual(pipe.jobs, {})

    async def test_failed_publish_can_be_retried_with_the_same_playlist(self):
        pipe = pipeline.Pipeline()
        pipe.auto_publicar = True
        pipe.publish_batch = 1

        def ingest(_url, _limit, _batch, on_batch, _on_progress):
            on_batch([DOCS[0]])
            return 1

        with (
            patch.object(pipeline.ingest, "cargar_playlist_por_lotes", side_effect=ingest),
            patch.object(pipe, "publicar", side_effect=[RuntimeError("storage offline"), {}]) as publish,
        ):
            failed = await pipe.encolar("fixture")
            await asyncio.gather(*pipe.tareas)
            self.assertEqual(pipe.trabajo(failed["job_id"])["status"], "error")
            retry = await pipe.encolar("fixture")
            await asyncio.gather(*pipe.tareas)
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(pipe.trabajo(retry["job_id"])["added"], 1)

    async def test_queue_releases_capacity_and_retains_only_recent_finished_jobs(self):
        pipe = pipeline.Pipeline()
        finish = asyncio.Event()

        async def process(job_id, _url, _limit):
            await finish.wait()
            pipe._finalizar_job(pipe.jobs[job_id])

        with patch.object(pipe, "_procesar", side_effect=process), patch.object(pipeline, "MAX_PENDING_JOBS", 2), patch.object(pipeline, "MAX_FINISHED_JOBS", 1):
            older, latest = await pipe.encolar_varias(["one", "two"])
            with self.assertRaises(pipeline.QueueFull):
                await pipe.encolar("three")
            finish.set()
            await asyncio.gather(*pipe.tareas)
            self.assertIsNone(pipe.trabajo(older["job_id"]))
            self.assertIsNotNone(pipe.trabajo(latest["job_id"]))
            self.assertEqual(pipe.en_espera(), 0)
            await pipe.encolar("three")
            await asyncio.gather(*pipe.tareas)
