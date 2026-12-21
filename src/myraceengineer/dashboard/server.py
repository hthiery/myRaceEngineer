"""Lokaler Webserver für das Dashboard (nur Standardbibliothek).

API:
  GET /api/sessions                              Liste aller Sessions
  GET /api/sessions/<id>?sectors=3               Runden, Sektorzeiten, theoretische Bestzeit
  GET /api/sessions/<id>/laps/<n>?points=500     Kanäle einer Runde über die Distanz
  GET /api/compare?session=<id>&a=<n>&b=<n>[&session_b=<id>]   Delta-Kurve b gegen a
  GET /api/live                                  Live-Zustand (nur mit `mre live --dashboard`)
"""

from __future__ import annotations

import json
import mimetypes
import threading
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from myraceengineer.analysis import DEFAULT_SECTORS, SessionStore, compare

STATIC_FILES = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/style.css": "style.css",
                "/i18n.js": "i18n.js"}


class _ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _int_param(query: dict, name: str, default: int | None = None, lo: int = 1, hi: int = 5000) -> int:
    raw = query.get(name, [None])[0]
    if raw is None:
        if default is None:
            raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' fehlt")
        return default
    try:
        value = int(raw)
    except ValueError:
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' muss eine Zahl sein") from None
    if not lo <= value <= hi:
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' außerhalb {lo}..{hi}")
    return value


class DashboardServer:
    """Startet den HTTP-Server in einem Hintergrund-Thread."""

    def __init__(
        self,
        data_dir: Path,
        host: str = "127.0.0.1",
        port: int = 8765,
        live_snapshot: Callable[[], dict] | None = None,
    ) -> None:
        self.store = SessionStore(data_dir)
        self.live_snapshot = live_snapshot
        handler = self._make_handler()
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/"

    def start(self) -> None:
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="dashboard", daemon=True)
        self._thread.start()

    def serve_forever(self) -> None:
        self.httpd.serve_forever()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    # --- Routing -----------------------------------------------------------------

    def handle_api(self, path: str, query: dict) -> object:
        parts = [p for p in path.split("/") if p][1:]  # ohne "api"
        store = self.store
        try:
            if parts == ["sessions"]:
                return store.list_sessions()
            if len(parts) == 2 and parts[0] == "sessions":
                sectors = _int_param(query, "sectors", DEFAULT_SECTORS, 1, 20)
                return store.session_detail(parts[1], sectors)
            if len(parts) == 4 and parts[0] == "sessions" and parts[2] == "laps":
                points = _int_param(query, "points", 500, 10, 5000)
                trace = store.trace(parts[1], _lap_number(parts[3]))
                return {"lap_time": trace.lap_time, **trace.resample(points)}
            if parts == ["compare"]:
                session_a = query.get("session", [None])[0]
                if not session_a:
                    raise _ApiError(HTTPStatus.BAD_REQUEST, "Parameter 'session' fehlt")
                session_b = query.get("session_b", [session_a])[0]
                a = store.trace(session_a, _int_param(query, "a"))
                b = store.trace(session_b, _int_param(query, "b"))
                points = _int_param(query, "points", 500, 10, 5000)
                return {"lap_time_a": a.lap_time, "lap_time_b": b.lap_time, **compare(a, b, points)}
            if parts == ["live"]:
                if self.live_snapshot is None:
                    return {"available": False}
                return {"available": True, **self.live_snapshot()}
        except KeyError as exc:
            raise _ApiError(HTTPStatus.NOT_FOUND, f"Nicht gefunden: {exc.args[0]}") from None
        except ValueError as exc:
            raise _ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from None
        raise _ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (http.server-API)
                url = urlparse(self.path)
                if url.path.startswith("/api/"):
                    try:
                        payload = server.handle_api(url.path, parse_qs(url.query))
                        self._send_json(HTTPStatus.OK, payload)
                    except _ApiError as exc:
                        self._send_json(exc.status, {"error": str(exc)})
                    return
                name = STATIC_FILES.get(url.path)
                if name is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Nicht gefunden"})
                    return
                body = resources.files("myraceengineer.dashboard").joinpath("static", name).read_bytes()
                ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or name.endswith(".js"):
                    ctype = ("text/javascript" if name.endswith(".js") else ctype) + "; charset=utf-8"
                self._send(HTTPStatus.OK, body, ctype)

            def _send_json(self, status: HTTPStatus, payload: object) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send(status, body, "application/json; charset=utf-8")

            def _send(self, status: HTTPStatus, body: bytes, ctype: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass  # Konsole frei halten für die Live-Anzeige

        return Handler


def _lap_number(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise _ApiError(HTTPStatus.BAD_REQUEST, "Rundennummer muss eine Zahl sein") from None
