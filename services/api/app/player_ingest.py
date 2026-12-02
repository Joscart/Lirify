"""Import jobs and audio transcription for the player."""

from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

import cloud_import
import indexer_client


class ImportIn(BaseModel):
    url: str
    limit: Optional[int] = None
    turnstile_token: Optional[str] = None


def register_ingest_routes(
    router: APIRouter,
    song_by_id: Callable[[str], Optional[dict[str, Any]]],
    format_track: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    @router.post("/import", status_code=202)
    def import_playlist(inp: ImportIn, request: Request = None):  # type: ignore[assignment]
        url = inp.url.strip()
        if inp.limit is not None and not 1 <= inp.limit <= 500:
            raise HTTPException(400, "Invalid song limit")

        try:
            kind, target_id = cloud_import.parse_import_url(url)
            if kind == "track" and (existing := song_by_id(target_id)) is not None:
                return {"status": "exists", "added": 0, "track": format_track(existing)}
            if kind == "external_track" and not cloud_import.enabled():
                raise HTTPException(503, "Single-track cloud import is disabled")

            client_ip = request.client.host if request and request.client else ""
            with cloud_import.admit_import(client_ip, inp.turnstile_token or ""):
                if kind == "external_track":
                    target_id, _query = cloud_import.resolve_external_to_youtube(target_id)
                    if (existing := song_by_id(target_id)) is not None:
                        return {"status": "exists", "added": 0, "track": format_track(existing)}
                    url = f"https://www.youtube.com/watch?v={target_id}"
                    kind = "track"

                try:
                    job = indexer_client.queue_playlist(url, inp.limit)
                    return {"job_id": job["job_id"], "status": job["status"]}
                except indexer_client.IndexerUnavailable:
                    if indexer_client.configured():
                        raise
                    if kind == "playlist":
                        raise RuntimeError("Full playlists run on the local indexer.")
                    if not cloud_import.enabled():
                        raise
                    song = cloud_import.import_admitted_track(target_id)
                    return {"status": "committed", "added": 1, "track": format_track(song)}
        except cloud_import.ExternalTrackNotFoundError as exc:
            raise HTTPException(
                404,
                {
                    "code": "youtube_match_not_found",
                    "message": f"No encontramos '{exc.query}' automáticamente en YouTube." if exc.query else "No encontramos esta canción automáticamente en YouTube.",
                    "query": exc.query,
                    "platform": exc.platform,
                    "youtube_search_url": exc.youtube_search_url,
                },
            ) from exc
        except (PermissionError, indexer_client.IndexerBusy) as exc:
            raise HTTPException(429, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, indexer_client.IndexerRejected) as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.post("/transcribe")
    async def transcribe_clip(request: Request):
        """Transcribe a short audio clip via Cloudflare Workers AI Whisper."""
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in cloud_import.AUDIO_CONTENT_TYPES:
            raise HTTPException(415, "Unsupported audio content type")
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdecimal() and int(content_length) > cloud_import.MAX_AUDIO_BYTES:
            raise HTTPException(413, "Audio clip exceeds 5 MiB")

        audio = bytearray()
        async for chunk in request.stream():
            if len(audio) + len(chunk) > cloud_import.MAX_AUDIO_BYTES:
                raise HTTPException(413, "Audio clip exceeds 5 MiB")
            audio.extend(chunk)

        client_ip = request.client.host if request.client else ""
        try:
            transcript = await run_in_threadpool(cloud_import.transcribe_audio, bytes(audio), client_ip=client_ip)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(429, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"text": transcript}

    @router.get("/import/{job_id}")
    def import_status(job_id: str):
        try:
            job = indexer_client.job_status(job_id)
        except indexer_client.IndexerRejected as error:
            raise HTTPException(404, str(error)) from error
        except indexer_client.IndexerUnavailable as error:
            raise HTTPException(503, str(error)) from error
        return {key: job.get(key) for key in ("status", "stage", "added", "error")}
