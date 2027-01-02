"""Lokaler Webserver für das Dashboard (nur Standardbibliothek): Seite, Datenstrom und die JSON-API aus api.py."""

from __future__ import annotations

import html
import json
import mimetypes
import socket
import threading
import time
from collections.abc import Callable, Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from myraceengineer.analysis import SessionStore
from myraceengineer.buttons import ButtonWatcher
from myraceengineer.dashboard import api
from myraceengineer.dashboard.api import ApiError
from myraceengineer.demo import DemoRunner
from myraceengineer.discord import DiscordLink
from myraceengineer.garage61 import Garage61Service
from myraceengineer.housekeeping import Housekeeping
from myraceengineer.listening import Listener
from myraceengineer.maira import MairaLink
from myraceengineer.settings import SettingsStore
from myraceengineer.teamlink import TeamLink
from myraceengineer.update_install import SetupInstaller
from myraceengineer.updates import Updates
from myraceengineer.version import short, version
from myraceengineer.voice.meter import MicrophoneMeter
from myraceengineer.setup_advice import SetupAdvisor
from myraceengineer.trackmap import TrackMap
from myraceengineer.setupfiles import SetupFiles
from myraceengineer.setupsync import SetupSync
from myraceengineer.voice.piper_install import PiperInstaller
from myraceengineer.watchers.position import Route
from myraceengineer.webserver import WebServer

STATIC_FILES = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/style.css": "style.css",
                "/i18n.js": "i18n.js", "/sw.js": "sw.js", "/icons.svg": "icons.svg",
                **{f"/{name}": name for name in (
                    "favicon.svg", "tray.svg", "barlow-400.woff2", "barlow-600.woff2", "barlow-700.woff2",
                    "barlow-condensed-600.woff2", "barlow-condensed-700.woff2")}}
STREAM_HZ = 30  # schnelle Werte (Delta, Zeit, Geschwindigkeit) pro Sekunde
STREAM_STATE_S = 0.25  # so oft der ganze Zustand, wenn er sich geändert hat
STREAM_IDLE_S = 2.0  # Lebenszeichen, damit getrennte Browser auffallen
MAX_BODY = 16 * 1024
MAX_IMPORT = 24 * 1024 * 1024  # Telemetrie einer Runde als Text


class DashboardServer:
    """Startet den HTTP-Server in einem Hintergrund-Thread."""

    def __init__(
        self,
        data_dir: Path,
        host: str = "127.0.0.1",
        port: int = 8765,
        live_snapshot: Callable[[], dict] | None = None,
        settings: SettingsStore | None = None,
        garage61: Garage61Service | None = None,
        voices: Callable[[], list[dict]] | None = None,
        voice_test: Callable[..., None] | None = None,
        briefing: Callable[[], str | None] | None = None,
        demo: DemoRunner | None = None,
        ask_corner: Callable[[], str | None] | None = None,
        practise: Callable[[float | None], str | None] | None = None,
        buttons: ButtonWatcher | None = None,
        live_fast: Callable[[], dict] | None = None,
        live_route: Callable[[Route], None] | None = None,
        live_access: Callable[[], tuple | None] | None = None,
        dev_url: Callable[[], str | None] = lambda: None,
        discord: DiscordLink | None = None,
        maira: MairaLink | None = None,
        team: TeamLink | None = None,
        updates: Updates | None = None,
        update_install: SetupInstaller | None = None,
        listener: Listener | None = None,
        piper: PiperInstaller | None = None,
        setup_sync: SetupSync | None = None,
        housekeeping: Housekeeping | None = None,
    ) -> None:
        self.store = SessionStore(data_dir)
        self.live_snapshot = live_snapshot
        self.live_fast = live_fast
        self.live_route = live_route
        self.live_access = live_access  # (LiveSession, LiveController) der echten Session
        self._stopping = threading.Event()
        self.settings = settings
        self.updates = updates
        self.update_install = update_install
        self.listener = listener
        self.piper = piper
        self.setup_sync = setup_sync
        self.housekeeping = housekeeping
        self.setup_files = SetupFiles()
        self.advisor = SetupAdvisor(self.store, lambda car: settings.get()["setups"]["stops"].get(car, {}) if settings is not None else {})
        self.advisor_lock = threading.Lock()
        cache = garage61.cache_dir if garage61 is not None else None
        self.track_map = TrackMap(self.store, cache_dir=cache.parent / "fahrbahnen" if cache is not None else None)
        self.meter = MicrophoneMeter()
        self.version = updates.version if updates is not None else version()
        self.garage61 = garage61
        self.voices = voices
        self.voices_cache: list[dict] | None = None
        self.voice_test = voice_test
        self.sample_steps: dict[str, int] = {}  # Ansageart -> zuletzt gespieltes Beispiel
        self.briefing = briefing
        self.demo = demo
        self.ask_corner = ask_corner
        self.practise = practise
        self.buttons = buttons
        self.dev_url = dev_url
        self.discord = discord
        self.maira = maira
        self.team = team
        self.streams = 0  # offene Live-Ansichten
        self._streams_lock = threading.Lock()
        handler = self._make_handler()
        self.httpd = WebServer((host, port), handler)
        self._thread: threading.Thread | None = None

    @property
    def host(self) -> str:
        return str(self.httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    @property
    def public(self) -> bool:
        """True, wenn der Server nicht nur auf diesem Rechner erreichbar ist."""
        return not self.host.startswith("127.") and self.host not in ("localhost", "::1")

    @property
    def url(self) -> str:
        """Adresse für den Browser auf diesem Rechner."""
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return f"http://{host}:{self.port}/"

    def urls(self) -> list[str]:
        """Lokale Adresse zuerst, danach die Adressen für andere Geräte im Netzwerk."""
        urls = [self.url]
        if self.host in ("0.0.0.0", ""):
            urls += [f"http://{ip}:{self.port}/" for ip in lan_addresses()]
        return list(dict.fromkeys(urls))

    def start(self) -> None:
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="dashboard", daemon=True)
        self._thread.start()

    def serve_forever(self) -> None:
        self.httpd.serve_forever()

    def stop(self) -> None:
        self._stopping.set()
        self.meter.stop()
        self.httpd.shutdown()
        self.httpd.server_close()

    def handle_api(self, method: str, path: str, query: dict, body: object = None, local: bool = False) -> object:
        return api.handle(self, method, path, query, body, local)

    def live_state(self) -> dict:
        if self.live_snapshot is None:
            return {"available": False}
        return {"available": True, **self.live_snapshot()}

    def live_events(self) -> Iterator[str]:
        """Endloser Datenstrom: "state" = ganzer Zustand, "fast" = nur die schnellen Werte dazwischen.

        Gesendet wird nur, was sich geändert hat.
        """
        def event(name: str, payload: str) -> str:
            return f"event: {name}\ndata: {payload}\n\n"

        last_state = last_fast = ""
        next_state = 0.0
        last_sent = due = time.monotonic()
        while not self._stopping.is_set():
            now = time.monotonic()
            out = ""
            if now >= next_state:
                next_state = now + STREAM_STATE_S
                state = json.dumps(self.live_state(), ensure_ascii=False)
                if state != last_state:
                    last_state = state
                    out += event("state", state)
            if self.live_fast is not None:
                fast = json.dumps(self.live_fast())
                if fast != last_fast:
                    last_fast = fast
                    out += event("fast", fast)
            if not out and now - last_sent >= STREAM_IDLE_S:
                out = event("ping", "0")  # daran erkennt die Seite, dass die Anwendung nicht hängt
            if out:
                last_sent = now
                yield out
            due = max(due + 1 / STREAM_HZ, time.monotonic())  # nach einer Pause nichts nachholen
            time.sleep(max(0.001, due - time.monotonic()))

    def with_display(self, page: bytes) -> bytes:
        """Version und Anzeige-Einstellungen in die Seite schreiben, damit sie gleich beim ersten Bild stimmen."""
        page = page.replace(b'id="app-version">', b'id="app-version">' + short(self.version).encode(), 1)
        if self.settings is None:
            return page
        display = self.settings.get()["display"]
        attrs = f' data-display="{html.escape(json.dumps(display))}"'
        if display["theme"]:
            attrs += f' data-theme="{display["theme"]}"'
        return page.replace(b'<html lang="de"', b'<html lang="de"' + attrs.encode(), 1)

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (http.server-API)
                url = urlparse(self.path)
                if url.path == "/api/live/stream":
                    self._stream()
                    return
                if url.path.startswith("/api/"):
                    self._api("GET", url)
                    return
                if url.path.startswith("/avatars/"):
                    image = server.discord.avatars.image(url.path.removeprefix("/avatars/")) if server.discord is not None else None
                    if image is not None:
                        self._send(HTTPStatus.OK, image, "image/png", cache="private, max-age=86400")
                        return
                name = STATIC_FILES.get(url.path)
                if name is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Nicht gefunden"})
                    return
                body = resources.files("myraceengineer.dashboard").joinpath("static", name).read_bytes()
                if name == "index.html":
                    body = server.with_display(body)
                ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
                if name.endswith(".woff2"):
                    self._send(HTTPStatus.OK, body, "font/woff2", cache="max-age=604800")
                    return
                if name.endswith(".js"):
                    ctype = "text/javascript"
                elif name.endswith(".svg"):  # wie bei .js: Windows kennt den Typ nicht immer
                    ctype = "image/svg+xml"
                self._send(HTTPStatus.OK, body, ctype + "; charset=utf-8")

            def _stream(self) -> None:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # kleine Pakete sofort senden
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                with server._streams_lock:
                    server.streams += 1
                try:
                    for chunk in server.live_events():
                        self.wfile.write(chunk.encode("utf-8"))
                except OSError:
                    pass  # Browser hat die Seite geschlossen
                finally:
                    with server._streams_lock:
                        server.streams -= 1

            def do_PUT(self) -> None:  # noqa: N802
                self._write("PUT")

            def do_POST(self) -> None:  # noqa: N802
                self._write("POST")

            def _write(self, method: str) -> None:
                url = urlparse(self.path)
                if not url.path.startswith("/api/"):
                    self._refuse(HTTPStatus.NOT_FOUND, "Nicht gefunden")
                    return
                # Schutz gegen fremde Webseiten (CSRF): nur JSON und nur vom eigenen Ursprung
                origin = self.headers.get("Origin")
                if origin and urlparse(origin).netloc != self.headers.get("Host"):
                    self._refuse(HTTPStatus.FORBIDDEN, "Fremder Ursprung")
                    return
                if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                    self._refuse(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "JSON erwartet")
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                limit = MAX_IMPORT if url.path == "/api/imports" else MAX_BODY
                if not 0 <= length <= limit:
                    self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Anfrage zu groß"})
                    return
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Ungültiges JSON"})
                    return
                self._api(method, url, body)

            def _refuse(self, status: HTTPStatus, error: str) -> None:
                """Ablehnen, ohne den Inhalt anzusehen. Gelesen wird er trotzdem: Schließt der Server vorher, bricht Windows
                die Verbindung ab, und die Antwort kommt manchmal nicht an."""
                length = self.headers.get("Content-Length") or ""
                if length.isdecimal() and int(length) <= MAX_BODY:
                    self.rfile.read(int(length))
                self._send_json(status, {"error": error})

            def _api(self, method: str, url, body: object = None) -> None:
                local = self.client_address[0] == self.connection.getsockname()[0]  # auch über die eigene Netzwerkadresse
                try:
                    payload = server.handle_api(method, url.path, parse_qs(url.query), body, local)
                    self._send_json(HTTPStatus.OK, payload)
                except ApiError as exc:
                    self._send_json(exc.status, {"error": str(exc)})

            def _send_json(self, status: HTTPStatus, payload: object) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send(status, body, "application/json; charset=utf-8")

            def _send(self, status: HTTPStatus, body: bytes, ctype: str, cache: str = "no-store") -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass  # Konsole frei halten für die Live-Anzeige

        return Handler


def lan_addresses() -> list[str]:
    """IPv4-Adressen dieses Rechners im lokalen Netz (ohne Loopback).

    Der UDP-"connect" sendet keine Daten; er fragt nur das Betriebssystem, über welche
    Schnittstelle ausgehender Verkehr liefe – das ist in der Regel die WLAN/LAN-Adresse.
    """
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1, wird nie kontaktiert
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(str(info[4][0]))
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(found) if not ip.startswith("127.") and not ip.startswith("169.254.")]
