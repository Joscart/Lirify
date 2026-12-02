"""Verify the built Astro app against the real FastAPI route with fixture data."""

from contextlib import contextmanager
import json
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
import os
import socket
import subprocess
import sys
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "services" / "web"

# Deterministic client-side YouTube player: the test never reaches youtube.com,
# so playback state must not depend on the network or on a Google session.
YT_STUB = """
window.YT = {
  PlayerState: { PLAYING: 1, PAUSED: 2, ENDED: 0 },
  Player: class {
    constructor(element, options) {
      const target = {
        setVolume() {}, mute() {}, unMute() {}, seekTo() {}, playVideo() {},
        pauseVideo() {}, setSize() {}, destroy() {},
        getCurrentTime() { return 3; }, getDuration() { return 200; },
      };
      setTimeout(() => {
        options.events.onReady({ target });
        setTimeout(() => options.events.onStateChange({ data: 1 }), 120);
      }, 20);
    }
    destroy() {}
  },
};
"""

# Stub the Web Speech API so dictation is deterministic and offline.
SPEECH_STUB = """
class FakeSpeechRecognition {
  constructor() {
    this.lang = "";
    this.continuous = false;
    this.interimResults = false;
    window.__speech = this;
  }
  start() {
    this.onstart?.();
    setTimeout(() => {
      const result = [{ transcript: "amor" }];
      result.isFinal = true;
      this.onresult?.({ resultIndex: 0, results: [result] });
      this.onend?.();
    }, 80);
  }
  stop() { this.onend?.(); }
}
window.SpeechRecognition = FakeSpeechRecognition;
window.webkitSpeechRecognition = FakeSpeechRecognition;
"""


@contextmanager
def running(command, cwd, url, env=None):
    process = subprocess.Popen(command, cwd=cwd, env=env)
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Server exited with status {process.returncode}: {command[0]}")
            try:
                with urlopen(url, timeout=1) as response:
                    if response.status == 200:
                        break
            except (URLError, TimeoutError):
                time.sleep(0.2)
        else:
            raise RuntimeError(f"Server did not respond at {url}")
        yield
    finally:
        process.terminate()
        process.wait(timeout=10)


def check_browser(browser, base_url):
    page = browser.new_page(viewport={"width": 1280, "height": 800}, color_scheme="dark")
    recommendation_requests = []
    page.on("request", lambda request: recommendation_requests.append(request.url)
            if "/course-recommendations/" in request.url else None)
    page.add_init_script(YT_STUB)
    page.add_init_script(SPEECH_STUB)
    page.route("https://**/*", lambda route: route.abort())
    page.goto(base_url)
    heading = page.get_by_role("heading", name="Encuentra una canción por su letra")
    expect(heading).to_be_visible()
    expect(page.locator("#course-catalogue-content .track-row")).to_have_count(8)
    expect(page).to_have_title("UPSpotify · Busca canciones por su letra")
    theme = page.get_by_role("button", name="Modo oscuro")
    expect(theme).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Ir al contenido")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#view")).to_be_focused()

    theme.click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.reload()
    expect(theme).to_have_attribute("aria-pressed", "false")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")

    query = page.get_by_role("searchbox", name="Palabra o frase de la canción")
    query.fill("amor")
    query.press("Enter")
    expect(page.get_by_role("heading", name="“amor”")).to_be_visible()
    expect(page.get_by_text("10 resultados", exact=True)).to_be_visible()
    rows = page.locator(".course-result-list > li")
    expect(rows).to_have_count(10)
    expect(rows.first.locator("blockquote")).to_contain_text("Mi amor es eterno")
    # Real cosine: never the backend's unbounded relevance (e.g. 600 %).
    score = page.evaluate(
        """() => parseFloat(document.querySelector('.course-score').textContent
            .replace('de similitud', '').replace(',', '.'))"""
    )
    assert 0 < score <= 100, f"similarity out of range: {score}"
    breakdown = rows.first.locator(".course-score").get_attribute("title") or ""
    assert "0.85" in breakdown or "0,85" in breakdown, f"missing weights in tooltip: {breakdown}"
    expect(rows.first.locator("details:not(.score-explain) li")).to_have_count(3)
    expect(rows.first.locator("details:not(.score-explain) li .course-score-inline")).to_have_count(3)
    assert len(recommendation_requests) == 1
    toggle = rows.nth(1).locator("details:not(.score-explain) summary")
    toggle.focus()
    toggle.press("Enter")
    expect(rows.nth(1).locator("details:not(.score-explain)[open] li")).to_have_count(3)
    assert len(recommendation_requests) == 2
    expect(rows.nth(1).get_by_role("button", name="Reproducir Canción 10")).to_be_visible()
    page.route("**/api/player/stream/**", lambda route: route.fulfill(status=404, body="{}"))
    rows.first.get_by_role("button", name="Reproducir Canción 0", exact=True).click()
    # Wide viewports open the lyrics panel on boot; narrow ones need the toggle.
    if page.locator("#lyrics-panel").get_attribute("aria-hidden") == "true":
        page.locator("#btn-lyrics-top").click()
    expect(page.locator("#lyrics-panel")).to_have_attribute("aria-hidden", "false")
    # The transport switches to Pause while the IFrame player is playing.
    expect(page.locator("#btn-play")).to_have_attribute("aria-label", "Pausar")
    expect(page.locator("#btn-play .icon-pause")).to_be_visible()
    expect(page.locator("#btn-play .icon-play")).to_be_hidden()
    expect(page.locator("#lyrics-list .lyric-line").first).to_contain_text("Mi amor es eterno")
    expect(page.locator("#lyrics-sync")).to_contain_text("Sincronizada")
    check_theater_focus(page)
    # Queue and lyrics share one panel with tabs.
    page.locator("#btn-queue").click()
    expect(page.locator("#side-panel-queue")).to_be_visible()
    expect(page.locator("#side-panel-lyrics")).to_be_hidden()
    expect(page.get_by_role("tab", name="Cola de reproducción")).to_have_attribute("aria-selected", "true")
    page.get_by_role("tab", name="Letra").click()
    expect(page.locator("#side-panel-lyrics")).to_be_visible()
    expect(page.locator("#side-panel-queue")).to_be_hidden()
    page.locator("#lyrics-expand").click()
    expect(page.locator("#lyrics-panel")).to_have_class("lyrics-panel is-expanded")
    page.locator("#lyrics-close").click()
    page.locator("#lyrics-close").click()
    expect(page.locator("#lyrics-panel")).to_have_attribute("aria-hidden", "true")

    page.set_viewport_size({"width": 360, "height": 780})
    expect(rows.first.get_by_role("button", name="Reproducir Canción 0")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), "Mobile page overflows"
    assert page.locator("#view-scroll").evaluate(
        "(element) => element.scrollWidth <= element.clientWidth"
    ), "Mobile results overflow"
    theme.click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")

    topbar = page.get_by_role("searchbox", name="Busca una canción por su letra")
    topbar.fill("sincoincidencia")
    topbar.press("Enter")
    expect(page.get_by_text("No encontramos coincidencias en las letras.", exact=False)).to_be_visible()
    request = "**/api/player/course-search?*"
    page.route(request, lambda route: route.abort())
    topbar.fill("fuego")
    topbar.press("Enter")
    expect(page.get_by_role("alert")).to_contain_text("El buscador no respondió")
    page.unroute(request)
    page.get_by_role("button", name="Reintentar").click()
    expect(page.get_by_text("No encontramos coincidencias en las letras.", exact=False)).to_be_visible()

    page.goto(base_url)
    expect(heading).to_be_visible()
    page.get_by_role("link", name="Ver todas").click()
    expect(page.locator("#library-body .track-row")).to_have_count(14)
    page.get_by_role("searchbox", name="Filtrar por título o artista").fill("Canción 13")
    expect(page.locator("#library-body .track-row")).to_have_count(1)
    page.goto(base_url)
    page.get_by_role("link", name="Agregar una canción o playlist al catálogo").click()
    expect(page.get_by_role("heading", name="Agregar canciones")).to_be_visible()
    page.get_by_label("Enlace de canción o playlist").fill("https://music.youtube.com/playlist?list=PLfixture123456789")
    page.get_by_role("button", name="Importar", exact=True).click()
    expect(page.locator("#import-status")).to_contain_text("En cola")
    page.goto(base_url)
    # Dictation fills the search box live and submits the transcript. The
    # landing owns the search box, so its mic is the visible one.
    page.locator("#course-dictate").click()
    expect(page.locator("#course-query")).to_have_value("amor")
    expect(page.get_by_role("heading", name="“amor”")).to_be_visible()
    page.goto(base_url)
    page.locator("#language-toggle").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.get_by_role("heading", name="Find a song by its lyrics")).to_be_visible()
    expect(page.get_by_role("link", name="Add a song or playlist to the catalogue")).to_have_attribute(
        "href", "#/import"
    )
    page.reload()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.close()


def check_theater_focus(page):
    opener = page.locator("#btn-theater")
    opener.focus()
    opener.press("Enter")
    theater = page.get_by_role("dialog", name="Modo cine")
    dismiss = theater.get_by_role("button", name="Salir del modo cine")
    expect(dismiss).to_be_focused()
    page.keyboard.press("Shift+Tab")
    assert theater.evaluate("(dialog) => dialog.contains(document.activeElement)")
    expect(dismiss).not_to_be_focused()
    page.keyboard.press("Tab")
    expect(dismiss).to_be_focused()
    page.keyboard.press("Escape")
    expect(theater).to_be_hidden()
    expect(opener).to_be_focused()

    now_playing = page.locator("#pb-title")
    now_playing.focus()
    now_playing.press("Enter")
    expect(dismiss).to_be_focused()
    dismiss.click()
    expect(now_playing).to_be_focused()


def check_grpc_search(base_url):
    with urlopen(f"{base_url}api/player/search?q=amor", timeout=10) as response:
        assert response.headers["x-lirify-transport"] == "cloudflare-ai+grpc"
        payload = json.load(response)
    assert payload["query"] == "amor", payload
    assert payload["tracks"], payload
    assert {track["video_id"] for track in payload["tracks"]} <= {
        f"video{number:06d}" for number in range(10)
    }, payload


def available_ports():
    with socket.socket() as web, socket.socket() as http, socket.socket() as grpc:
        for server in (web, http, grpc):
            server.bind(("127.0.0.1", 0))
        return [server.getsockname()[1] for server in (web, http, grpc)]


if __name__ == "__main__":
    web_port, http_port, grpc_port = available_ports()
    base_url = f"http://127.0.0.1:{web_port}/"
    backend_url = f"http://127.0.0.1:{http_port}"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "services" / "api" / "app")}
    env.update({
        "MONGODB_URI": "", "MONGO_URI": "", "QDRANT_URL": "",
        "CF_ACCOUNT_ID": "", "CLOUDFLARE_ACCOUNT_ID": "",
        "QUERY_EMBED_URL": "", "GRPC_PORT": str(grpc_port), "GRPC_INPROCESS": "1",
        "GRPC_HOST": "127.0.0.1", "FIXTURE_HTTP_PORT": str(http_port),
        "MAX_INDEXED_SONGS": "-1",
    })
    backend = [sys.executable, "services/api/tests/serve_fixture.py"]
    frontend = ["node", "dist/server/entry.mjs"]
    web_env = {**env, "HOST": "127.0.0.1", "PORT": str(web_port),
               "PYTHON_BACKEND_URL": backend_url, "GRPC_TARGET": f"127.0.0.1:{grpc_port}",
               "GRPC_INSECURE": "true", "SEMANTIC_SEARCH": "true",
               "PROTO_PATH": str(ROOT / "proto" / "lirify.proto")}
    with running(backend, ROOT, f"{backend_url}/readyz", env):
        with running(frontend, WEB, f"{base_url}health", web_env):
            check_grpc_search(base_url)
            if "--smoke-only" not in sys.argv:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    try:
                        check_browser(browser, base_url)
                    finally:
                        browser.close()
