"""gRPC client for the laptop ``local-indexer``.

The cloud replica is read-only, but the player still needs a way to queue a
playlist. The only service that may scrape and embed is ``local-indexer``, so
``/api/player/import`` forwards to it over the same contract every other service
speaks. When ``LOCAL_INDEXER_TARGET`` is unset (Cloud Run) importing is simply
unavailable; the UI explains that indexing is a local operation.

Nothing here writes to Atlas or Qdrant: the indexer owns that path.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, Optional

import grpc

from lirifypb import lirify_pb2, lirify_pb2_grpc

TARGET = (os.environ.get("LOCAL_INDEXER_TARGET") or "").strip()
TIMEOUT_SECONDS = float(os.environ.get("LOCAL_INDEXER_TIMEOUT", "15"))

_CHANNEL: Optional[grpc.Channel] = None
_LOCK = threading.Lock()


class IndexerUnavailable(RuntimeError):
    """The local indexer is not configured or cannot be reached."""


class IndexerRejected(RuntimeError):
    """The indexer rejected the request (invalid URL, unknown job)."""


class IndexerBusy(RuntimeError):
    """The local indexer has no space for this submission."""


def configured() -> bool:
    return bool(TARGET)


def _channel() -> grpc.Channel:
    global _CHANNEL
    if not configured():
        raise IndexerUnavailable(
            "LOCAL_INDEXER_TARGET is not configured; indexing runs on the laptop"
        )
    with _LOCK:
        if _CHANNEL is None:
            _CHANNEL = grpc.insecure_channel(TARGET)
        return _CHANNEL


def _stub() -> lirify_pb2_grpc.LirifyServiceStub:
    return lirify_pb2_grpc.LirifyServiceStub(_channel())


def _translate(error: grpc.RpcError) -> Exception:
    code = error.code() if hasattr(error, "code") else None
    detail = error.details() if hasattr(error, "details") else str(error)
    if code in (grpc.StatusCode.INVALID_ARGUMENT, grpc.StatusCode.NOT_FOUND):
        return IndexerRejected(detail or "playlist rejected")
    if code == grpc.StatusCode.RESOURCE_EXHAUSTED:
        return IndexerBusy(detail or "Indexer queue is full")
    return IndexerUnavailable(f"local-indexer unreachable: {detail}")


def _job_payload(job: Any) -> Dict[str, Any]:
    return {
        "job_id": job.job_id,
        "status": job.status,
        "stage": job.stage,
        "added": int(job.added or 0) if job.status == "committed" else None,
        "error": job.error or None,
    }


def queue_playlist(url: str, limit: Optional[int] = None, source: str = "astro-webui") -> Dict[str, Any]:
    """Queue one playlist and return its job id and initial status."""
    request = lirify_pb2.QueuePlaylistsRequest(
        playlist_urls=[url], limit=int(limit or 0), source=source
    )
    try:
        response = _stub().QueuePlaylists(request, timeout=TIMEOUT_SECONDS)
    except grpc.RpcError as error:
        raise _translate(error) from error
    jobs = list(response.jobs)
    if not jobs:
        raise IndexerRejected("the playlist URL was rejected")
    return _job_payload(jobs[0])


def job_status(job_id: str) -> Dict[str, Any]:
    """Return the job's progress in the shape the player polls for."""
    try:
        response = _stub().GetJob(
            lirify_pb2.GetJobRequest(job_id=job_id), timeout=TIMEOUT_SECONDS
        )
    except grpc.RpcError as error:
        raise _translate(error) from error
    return _job_payload(response.job)
