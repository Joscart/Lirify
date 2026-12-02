"""Safe cloud single-track import and Whisper audio transcription.

Enables visitors to import individual YouTube tracks directly on the cloud
replica without yt-dlp or GPU, protected by deduplication,
a concurrency semaphore, per-IP rate limiting, a daily admission quota, and optional Cloudflare Turnstile verification.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import html
import os
import re
import threading
from typing import Any
from urllib.parse import ParseResult, parse_qs, quote_plus, urljoin, urlparse

from store import get_store

import requests

ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}
EXTERNAL_HOSTS = {
    "open.spotify.com": "spotify",
    "play.spotify.com": "spotify",
    "soundcloud.com": "soundcloud",
    "m.soundcloud.com": "soundcloud",
    "on.soundcloud.com": "soundcloud",
    "music.apple.com": "apple_music",
    "deezer.com": "deezer",
    "www.deezer.com": "deezer",
    "deezer.page.link": "deezer",
}
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
OG_DESC_RE = re.compile(
    r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


class ExternalPlaylistError(ValueError):
    """Raised when an external platform playlist/album URL is pasted."""


class ExternalTrackNotFoundError(LookupError):
    """Raised when an external track URL cannot be matched on YouTube."""

    def __init__(self, query: str, platform: str = "external") -> None:
        self.query = (query or "").strip()
        self.platform = platform
        self.youtube_search_url = (
            f"https://www.youtube.com/results?search_query={quote_plus(self.query)}"
            if self.query
            else "https://www.youtube.com/"
        )
        super().__init__(f"No YouTube match found for '{self.query}'")
TIME_TAG_RE = re.compile(r"\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]")
UA = "Lirify v2.0 (https://github.com/Joscart/Lirify)"
MAX_AUDIO_BYTES = 5 * 1024 * 1024
AUDIO_CONTENT_TYPES = {"audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav"}

MAX_CLOUD_IMPORTS_PER_DAY = max(
    0, int(os.environ.get("MAX_CLOUD_IMPORTS_PER_DAY", "50"))
)
TURNSTILE_SECRET = (os.environ.get("TURNSTILE_SECRET_KEY") or "").strip()

_SEMAPHORE = threading.Semaphore(2)


def _validated_destination(raw: str, hosts: set[str], schemes: set[str]) -> ParseResult:
    value = (raw or "").strip()
    if not value or len(value) > 2048 or "\\" in value or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        raise ValueError("Malformed import URL")
    parsed = urlparse(value)
    if (
        parsed.scheme not in schemes
        or parsed.hostname not in hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443 if parsed.scheme == "https" else 80)
    ):
        raise ValueError("Provide a valid YouTube, Spotify, SoundCloud, Apple Music, or Deezer song link.")
    return parsed


def parse_youtube_url(raw: str) -> tuple[str, str]:
    """Return ('track', video_id) or ('playlist', playlist_id)."""
    parsed = _validated_destination(raw, ALLOWED_HOSTS, {"http", "https"})
    host = parsed.hostname
    qs = parse_qs(parsed.query)
    playlist_id = (qs.get("list") or [""])[0]
    video_id = (qs.get("v") or [""])[0]
    if not video_id and host == "youtu.be":
        video_id = parsed.path.lstrip("/").split("/")[0]
    if not video_id and parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2:
            video_id = parts[1]

    if parsed.path.rstrip("/") == "/playlist" and playlist_id:
        if not PLAYLIST_ID_RE.fullmatch(playlist_id):
            raise ValueError("Malformed playlist id")
        return "playlist", playlist_id
    if video_id and VIDEO_ID_RE.fullmatch(video_id):
        return "track", video_id
    if playlist_id:
        if not PLAYLIST_ID_RE.fullmatch(playlist_id):
            raise ValueError("Malformed playlist id")
        return "playlist", playlist_id

    raise ValueError("Provide a valid YouTube song or playlist link")


def parse_import_url(raw: str) -> tuple[str, str]:
    """Return ('track', vid), ('playlist', pid), or ('external_track', url)."""
    value = (raw or "").strip()
    try:
        return parse_youtube_url(value)
    except ValueError as yt_err:
        parsed = _validated_destination(value, set(EXTERNAL_HOSTS), {"https"})
        path_lower = (parsed.path or "").lower()
        if any(seg in path_lower for seg in ("/playlist", "/album", "/sets/", "/artist/")):
            raise ExternalPlaylistError(
                "Full playlists are only supported from YouTube; paste an individual song link from Spotify, SoundCloud, Apple Music, or Deezer."
            ) from yt_err
        return "external_track", value


def _clean_external_title(raw: str) -> str:
    text = html.unescape(raw or "").strip()
    text = re.sub(r"\s*[|\-]\s*(Spotify|Apple Music|Deezer|SoundCloud)\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*-\s*(?:Song|Canción)\s+by\s+", " ", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def _external_page(url: str, hosts: set[str]) -> str:
    for _ in range(4):
        _validated_destination(url, hosts, {"https"})
        with requests.get(
            url, headers={"User-Agent": UA}, timeout=6, allow_redirects=False, stream=True
        ) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            if response.status_code != 200:
                break
            return response.raw.read(150000, decode_content=True).decode(
                response.encoding or "utf-8", errors="replace"
            )
    raise ValueError("External platform did not return an approved track page")


def _extract_external_query(url: str) -> tuple[str, str]:
    parsed = _validated_destination(url, set(EXTERNAL_HOSTS), {"https"})
    platform = EXTERNAL_HOSTS[parsed.hostname]
    oembed_endpoints = {
        "spotify": ("https://open.spotify.com/oembed", {"url": url}),
        "soundcloud": ("https://soundcloud.com/oembed", {"format": "json", "url": url}),
    }
    if platform in oembed_endpoints:
        endpoint, params = oembed_endpoints[platform]
        try:
            resp = requests.get(endpoint, params=params, headers={"User-Agent": UA}, timeout=6, allow_redirects=False)
            if resp.status_code == 200:
                data = resp.json() or {}
                title = _clean_external_title(str(data.get("title") or ""))
                author = _clean_external_title(str(data.get("author_name") or ""))
                query = f"{title} {author}".strip() if author and author.lower() not in title.lower() else title
                if query:
                    return platform, query
        except (requests.RequestException, ValueError):
            pass

    provider_hosts = {host for host, provider in EXTERNAL_HOSTS.items() if provider == platform}
    try:
        body = _external_page(url, provider_hosts)
    except (requests.RequestException, ValueError) as exc:
        raise ExternalTrackNotFoundError("", platform=platform) from exc
    title = OG_TITLE_RE.search(body) or HTML_TITLE_RE.search(body)
    if title and (query := _clean_external_title(title.group(1))):
        return platform, query

    raise ExternalTrackNotFoundError("", platform=platform)


def resolve_external_to_youtube(url: str) -> tuple[str, str]:
    """Resolve an external track URL (Spotify/SoundCloud/Apple/Deezer) to a YouTube video_id."""
    platform, query = _extract_external_query(url)
    try:
        import yt_dlp

        opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "socket_timeout": 8,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query} audio", download=False) or {}
        entries = info.get("entries") or []
        if entries:
            vid = str((entries[0] or {}).get("id") or "").strip()
            if VIDEO_ID_RE.fullmatch(vid):
                return vid, query
    except Exception:
        pass
    raise ExternalTrackNotFoundError(query, platform=platform)


def check_rate_and_quota(client_ip: str, window_sec: int = 300, max_hits: int = 5, scope: str = "import") -> None:
    identity = sha256((client_ip or "unknown").encode()).hexdigest()
    store = get_store()
    if not store.reserve_player_quota(f"{scope}:{identity}", max_hits, window_sec):
        raise PermissionError("Too many requests; wait a few minutes")
    if scope == "import" and MAX_CLOUD_IMPORTS_PER_DAY and not store.reserve_player_quota(
        "import:daily", MAX_CLOUD_IMPORTS_PER_DAY, 86400
    ):
        raise PermissionError("Daily cloud import quota reached; try again tomorrow")


@contextmanager
def admit_import(client_ip: str, turnstile_token: str):
    check_rate_and_quota(client_ip)
    if not verify_turnstile(turnstile_token, client_ip):
        raise PermissionError("Turnstile verification failed")
    if not _SEMAPHORE.acquire(timeout=2):
        raise RuntimeError("Server is busy processing other imports; try again in a moment")
    try:
        yield
    finally:
        _SEMAPHORE.release()


def verify_turnstile(token: str, client_ip: str = "") -> bool:
    if not TURNSTILE_SECRET:
        return True
    if not token:
        return False
    try:
        resp = requests.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": TURNSTILE_SECRET, "response": token, "remoteip": client_ip},
            timeout=5,
        )
        payload = resp.json()
        return isinstance(payload, dict) and payload.get("success") is True
    except (requests.RequestException, ValueError):
        return False


def _parse_title(title: str, author: str) -> tuple[str, str]:
    cleaned = re.sub(
        r"\s*[\(\[](?:official\s*)?(?:lyric|lyrics|audio|video|music)[^\)\]]*[\)\]]",
        "",
        title or "",
        flags=re.I,
    ).strip()
    if " - " in cleaned:
        artist, track = cleaned.split(" - ", 1)
    else:
        artist, track = author or "", cleaned
    artist = re.sub(r"\s*-\s*topic$", "", artist, flags=re.I).strip()
    return artist.strip(), track.strip()


def _fetch_noembed(video_id: str) -> tuple[str, str, str]:
    try:
        resp = requests.get(
            "https://noembed.com/embed",
            params={"url": f"https://www.youtube.com/watch?v={video_id}"},
            headers={"User-Agent": UA},
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json() or {}
    except (requests.RequestException, ValueError) as exc:
        raise ValueError("Could not resolve track metadata from YouTube") from exc
    if data.get("error"):
        raise ValueError(str(data.get("error")))
    raw_title = str(data.get("title") or "")
    author = str(data.get("author_name") or "")
    if not raw_title:
        raise ValueError("Could not resolve track metadata from YouTube")
    artist, track = _parse_title(raw_title, author)
    return raw_title, track or raw_title, artist or author


def _lrc_time(ms: float) -> str:
    seconds = max(ms, 0.0) / 1000.0
    return f"[{int(seconds // 60):02d}:{seconds % 60:05.2f}]"


def _parse_kpoe_lines(items: list[Any]) -> str:
    out: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        line = str(item.get("text") or item.get("words") or item.get("line") or "").strip()
        if not line:
            continue
        stamp = None
        for key in ("time_ms", "timeMs", "time", "startTime", "start"):
            val = item.get(key)
            if isinstance(val, (int, float)):
                stamp = float(val)
                break
        out.append((_lrc_time(stamp) + line) if stamp is not None else line)
    return "\n".join(out)


def _fetch_netease_lyrics(track: str, artist: str) -> str:
    headers = {"User-Agent": UA, "Referer": "https://music.163.com/"}
    r = requests.post(
        "https://music.163.com/api/search/get",
        data={"s": f"{track} {artist}".strip(), "type": "1", "limit": "5", "offset": "0"},
        headers=headers,
        timeout=6,
    )
    if r.status_code >= 400:
        return ""
    songs = ((r.json() or {}).get("result") or {}).get("songs") or []
    if not songs:
        return ""
    song_id = songs[0].get("id")
    if not song_id:
        return ""
    lyric = requests.get(
        "https://music.163.com/api/song/lyric",
        params={"id": song_id, "lv": 1, "kv": 1, "tv": -1},
        headers=headers,
        timeout=6,
    )
    if lyric.status_code >= 400:
        return ""
    return str((((lyric.json() or {}).get("lrc") or {}).get("lyric")) or "").strip()


def _fetch_lyrics_http(track: str, artist: str, video_id: str) -> tuple[str, str]:
    """Best-effort lightweight HTTP lyrics lookup (no yt-dlp)."""
    clean_track = re.sub(r"\s*[\(\[].*?[\)\]]", "", track or "").strip() or track
    providers = [
        (
            "lrclib",
            "https://lrclib.net/api/get",
            {"track_name": track, "artist_name": artist},
        ),
        (
            "lyricsplus",
            "https://lyricsplus.binimum.org/v2/lyrics/get",
            {"title": clean_track, "artist": artist},
        ),
        (
            "lrclib_search",
            "https://lrclib.net/api/search",
            {"q": f"{track} {artist}".strip()},
        ),
        (
            "unison",
            "https://unison.betterlyrics.org/lyrics",
            {"v": video_id},
        ),
        (
            "netease",
            "",
            {},
        ),
        (
            "boidu",
            "https://lyrics-api.boidu.dev/getLyrics",
            {"s": track, "a": artist},
        ),
    ]
    for name, url, params in providers:
        try:
            if name == "netease":
                raw = _fetch_netease_lyrics(clean_track, artist)
                if raw:
                    return raw, name
                continue
            r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=6)
            if r.status_code >= 400:
                continue
            data = r.json()
            if isinstance(data, list):
                for item in data:
                    raw = item.get("syncedLyrics") or item.get("plainLyrics")
                    if raw and str(raw).strip():
                        return str(raw).strip(), name
            elif isinstance(data, dict):
                if isinstance(data.get("lyrics"), list):
                    parsed = _parse_kpoe_lines(data["lyrics"])
                    if parsed:
                        return parsed, name
                if isinstance(data.get("data"), dict):
                    inner = data["data"]
                    raw = inner.get("lyrics")
                    if isinstance(raw, list):
                        parsed = _parse_kpoe_lines(raw)
                        if parsed:
                            return parsed, name
                    if raw and str(raw).strip():
                        return str(raw).strip(), name
                for key in ("syncedLyrics", "plainLyrics", "lyrics", "lrc"):
                    raw = data.get(key)
                    if raw and str(raw).strip():
                        return str(raw).strip(), name
        except (requests.RequestException, ValueError):
            continue
    return "", ""


def enabled() -> bool:
    return os.environ.get("CLOUD_SINGLE_IMPORT", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _guess_language(text: str) -> str:
    sample = (text or "").lower()
    if re.search(r"[áéíóúñü¿¡]", sample):
        return "es"
    es_hits = len(re.findall(r"\b(?:que|de|la|el|en|y|por|para|con|te|me|tu|mi|amor|corazón|vida)\b", sample))
    en_hits = len(re.findall(r"\b(?:the|and|you|that|with|for|this|your|love|heart|night|my)\b", sample))
    if es_hits > en_hits and es_hits >= 2:
        return "es"
    if en_hits > es_hits and en_hits >= 2:
        return "en"
    return "unknown"


def import_single_track(video_id: str, client_ip: str = "", turnstile_token: str = "") -> dict[str, Any]:
    with admit_import(client_ip, turnstile_token):
        return import_admitted_track(video_id)


def import_admitted_track(video_id: str) -> dict[str, Any]:
    import main as api_main
    from vector import point_id

    raw_title, track, artist = _fetch_noembed(video_id)
    lyrics, backend = _fetch_lyrics_http(track, artist, video_id)
    plain = TIME_TAG_RE.sub("", lyrics).strip()[:6000] if lyrics else ""
    embed_text = plain or lyrics or f"{track} {artist}".strip() or raw_title
    try:
        vector = api_main._embed_query_cloudflare(embed_text) if embed_text else None
    except Exception:
        vector = None
    if not vector and os.environ.get("REQUIRE_CLOUD_EMBEDDING") == "1":
        raise RuntimeError("Could not compute embedding for lyrics")

    now = datetime.now(timezone.utc)
    lang = _guess_language(embed_text)
    resolved_backend = backend or ("metadata_only" if not lyrics else "cloud")
    doc = {
        "videoId": video_id,
        "title": track,
        "youtubeTitle": raw_title,
        "artist": artist,
        "language": lang,
        "lyrics": lyrics,
        "backend": resolved_backend,
        "schemaVersion": 1,
        "updatedAt": now,
    }
    if vector and api_main.VECTORS.backend == "qdrant":
        written = api_main.VECTORS.upsert_points(
            [
                {
                    "id": point_id(video_id),
                    "vector": vector,
                    "payload": {
                        "video_id": video_id,
                        "title": track,
                        "artist": artist,
                        "language": lang,
                    },
                }
            ]
        )
        if written != 1:
            raise RuntimeError("Could not publish the song vector; retry the import")

    if api_main.STORE.backend == "memory":
        api_main.STORE._songs[video_id] = {
            "video_id": video_id,
            "track": track,
            "title": raw_title or track,
            "artist": artist,
            "language": lang,
            "lyrics": lyrics,
            "backend": resolved_backend,
            "duration": None,
        }
    else:
        from pymongo import UpdateOne

        api_main.STORE.db["songs"].bulk_write(
            [
                UpdateOne(
                    {"videoId": video_id},
                    {"$set": doc, "$setOnInsert": {"createdAt": now}},
                    upsert=True,
                )
            ],
            ordered=False,
        )
        api_main.STORE.db["index_stats"].update_one(
            {"_id": "global"},
            {"$inc": {"revision": 1}, "$set": {"updatedAt": now}},
            upsert=True,
        )

    api_main.load_state()
    return {
        "video_id": video_id,
        "track": track,
        "title": raw_title,
        "artist": artist,
        "language": lang,
        "lyrics": lyrics,
        "backend": resolved_backend,
    }


def transcribe_audio(audio_bytes: bytes, client_ip: str = "") -> str:
    """Transcribe an uploaded/recorded audio clip via Cloudflare Workers AI Whisper."""
    cf_id = (os.environ.get("CF_ACCOUNT_ID") or os.environ.get("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    cf_tok = (os.environ.get("CF_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN") or "").strip()
    if not (cf_id and cf_tok):
        raise RuntimeError("Speech transcription service is not configured")
    if not audio_bytes or len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio clip must be between 1 byte and 5 MB")
    check_rate_and_quota(client_ip, window_sec=60, max_hits=8, scope="whisper")

    try:
        response = requests.post(
            f"https://api.cloudflare.com/client/v4/accounts/{cf_id}/ai/run/@cf/openai/whisper",
            headers={"Authorization": f"Bearer {cf_tok}"},
            json={"audio": base64.b64encode(audio_bytes).decode("ascii")},
            timeout=25,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RuntimeError("Speech transcription service is unavailable") from exc
    if not isinstance(payload, dict) or payload.get("success") is False:
        raise RuntimeError("Speech transcription service is unavailable")
    result = payload.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("text"), str):
        raise RuntimeError("Speech transcription returned no transcript")
    return result["text"].strip()
