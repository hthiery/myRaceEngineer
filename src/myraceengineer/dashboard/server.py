"""Lokaler Webserver für das Dashboard (nur Standardbibliothek).

API:
  GET  /api/sessions                              Liste aller Sessions
  GET  /api/sessions/<id>?sectors=3               Runden, Sektorzeiten, theoretische Bestzeit
  GET  /api/sessions/<id>/laps/<n>?points=500     Kanäle einer Runde über die Distanz
  GET  /api/compare?session=<id>&a=<n>&b=<n>[&session_b=<id>]   Delta-Kurve b gegen a
  GET  /api/setups[?session=<id>]                 Setups für Auto/Strecke der Session mit Rundenzeiten und Reifen
  GET  /api/setups/compare?session=<id>&a=<id>&b=<id>   Unterschiede von Setup b gegenüber a
  GET  /api/live                                  Live-Zustand (nur mit `mre live --dashboard`)
  GET  /api/live/stream                           Live-Zustand als Datenstrom (Server-Sent Events)
  GET  /api/rivals                                Fahrer der laufenden Session mit Zeiten
  POST /api/rivals/reference                      Runde eines Fahrers als Referenz, nur im Speicher: {"idx"}, null = beenden
  POST /api/rivals/save                           Diese Runde dauerhaft speichern: {"idx"}
  POST /api/rivals/friend                         Diesen Fahrer in die Freundesliste aufnehmen: {"idx"}
  GET  /api/settings                              Einstellungen (Token maskiert)
  PUT  /api/settings                              Einstellungen ändern (JSON, auch teilweise)
  GET  /api/voices                                Installierte Windows-Stimmen
  POST /api/voice-test                            Testansage mit den aktuellen Einstellungen, text oder callout (Ansageart); busy, solange noch eine läuft
  POST /api/briefing                              Start-Briefing nochmal ansagen (nur Live)
  POST /api/demo                                  Simulationsdemo: {"action": "start"|"stop", "track": ID, "scenario": Ablauf} (nur Live)
  GET  /api/demo                                  Echte Strecken aus den Aufzeichnungen und Abläufe für die Demo
  GET  /api/imports[?session=<id>]                Importierte Runden (für Auto/Strecke der Session)
  POST /api/imports                               CSV/JSON importieren: {"session", "filename", "text", "driver"}
  GET  /api/iracing                               Prüfung der iRacing-Anbindung: Dienst, Simulator, Session, Telemetrie
  GET  /api/asetek                                Preset der Asetek-Wheelbase: Urteil, RaceHub, Wheelbase;
                                                  POST {"loaded": NAME} bestätigt das geladene Preset
  GET  /api/update                                Läuft die neueste Version? POST fragt jetzt bei GitHub nach
  GET  /api/discord                               Verbindung zum lokalen Discord-Client; POST verbindet neu
  POST /api/next-corner                           Tipp für die nächste Kurve ansagen
  POST /api/button                                Abfrage auslösen: {"action": "corner"|"ahead"|"behind"|"quiet"}
  POST /api/button/learn                          Nächsten gedrückten Knopf für diese Abfrage festlegen; {"cancel": true} bricht ab
  POST /api/imports/delete                        Importierte Runde löschen: {"id"}
  GET  /api/garage61/drivers                      Fahrer der eigenen Garage61-Teams mit iRacing-Name und ID
  GET  /api/garage61/status[?refresh=1]           Verbindung zu Garage61 prüfen
  GET  /api/garage61/laps?session=<id>            Schnellste Garage61-Runden für Auto/Strecke der Session
  GET  /api/garage61/laps/<lapId>?lap_time=<s>    Kanäle einer Garage61-Runde über die Distanz
  GET  /api/garage61/compare?session=<id>&b=<n>&lap=<lapId>&lap_time=<s>   Delta eigene Runde gegen Garage61
"""

from __future__ import annotations

import html
import json
import mimetypes
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from myraceengineer import asetek, friends, iracing_check
from myraceengineer.analysis import DEFAULT_SECTORS, LapTrace, SessionStore, compare
from myraceengineer.demo import FULL_RACE, SCENARIOS, DemoRunner, DemoUnavailable
from myraceengineer.discord import DiscordLink
from myraceengineer.garage61 import Garage61Error, Garage61Service
from myraceengineer.buttons import ACTIONS, ButtonWatcher, describe
from myraceengineer.imports import find_session, is_import
from myraceengineer.samples import KINDS, kind_sample
from myraceengineer.settings import CALLOUT_KINDS, SettingsError, SettingsStore, public_view
from myraceengineer.updates import Updates
from myraceengineer.version import short, version
from myraceengineer.setups import compare_setups, overview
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


def _float_param(query: dict, name: str, lo: float, hi: float) -> float:
    raw = query.get(name, [None])[0]
    if raw is None:
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' fehlt")
    try:
        value = float(raw)
    except ValueError:
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' muss eine Zahl sein") from None
    if not lo <= value <= hi:
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' außerhalb {lo}..{hi}")
    return value


def _str_param(query: dict, name: str) -> str:
    value = query.get(name, [None])[0]
    if not value:
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' fehlt")
    return value


_G61_STATUS = {401: HTTPStatus.BAD_GATEWAY, 403: HTTPStatus.FORBIDDEN, 404: HTTPStatus.NOT_FOUND,
               429: HTTPStatus.TOO_MANY_REQUESTS}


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
        buttons: ButtonWatcher | None = None,
        live_fast: Callable[[], dict] | None = None,
        live_access: Callable[[], tuple | None] | None = None,
        dev_url: Callable[[], str | None] = lambda: None,
        discord: DiscordLink | None = None,
        updates: Updates | None = None,
    ) -> None:
        self.store = SessionStore(data_dir)
        self.live_snapshot = live_snapshot
        self.live_fast = live_fast
        self.live_access = live_access  # (LiveSession, LiveController) der echten Session
        self._stopping = threading.Event()
        self.settings = settings
        self.updates = updates
        self.version = updates.version if updates is not None else version()
        self.garage61 = garage61
        self._voices_fn = voices
        self._voices_cache: list[dict] | None = None
        self.voice_test = voice_test
        self._sample_steps: dict[str, int] = {}  # Ansageart -> zuletzt gespieltes Beispiel
        self.briefing = briefing
        self.demo = demo
        self.ask_corner = ask_corner
        self.buttons = buttons
        self.dev_url = dev_url
        self.discord = discord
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
        self.httpd.shutdown()
        self.httpd.server_close()

    # --- Routing -----------------------------------------------------------------

    def handle_api(self, method: str, path: str, query: dict, body: object = None) -> object:
        parts = [p for p in path.split("/") if p][1:]  # ohne "api"
        store = self.store
        try:
            if method == "GET":
                if parts == ["sessions"]:
                    return store.list_sessions()
                if len(parts) == 2 and parts[0] == "sessions":
                    sectors = _int_param(query, "sectors", DEFAULT_SECTORS, 1, 20) if "sectors" in query else None
                    return store.session_detail(parts[1], sectors)
                if len(parts) == 4 and parts[0] == "sessions" and parts[2] == "laps":
                    points = _int_param(query, "points", 500, 10, 5000)
                    trace = store.trace(parts[1], _lap_number(parts[3]))
                    return {"lap_time": trace.lap_time, **trace.resample(points)}
                if parts == ["compare"]:
                    session_a = _str_param(query, "session")
                    session_b = query.get("session_b", [session_a])[0]
                    a = store.trace(session_a, _int_param(query, "a"))
                    b = store.trace(session_b, _int_param(query, "b"))
                    points = _int_param(query, "points", 500, 10, 5000)
                    return {"lap_time_a": a.lap_time, "lap_time_b": b.lap_time, **compare(a, b, points)}
                if parts == ["setups"]:
                    return overview(store, query.get("session", [None])[0])
                if parts == ["setups", "compare"]:
                    found = {s["id"]: s for s in overview(store, _str_param(query, "session"))["setups"]}
                    return compare_setups(found[_str_param(query, "a")], found[_str_param(query, "b")])
                if parts == ["live"]:
                    return self._live()
                if parts == ["demo"]:
                    return {"tracks": self.demo.tracks(), "scenarios": [FULL_RACE, *SCENARIOS]} if self.demo is not None else {
                        "tracks": [], "scenarios": []}
                if parts == ["rivals"]:
                    access = self.live_access() if self.live_access is not None else None
                    known = self.settings.get()["friends"]["list"] if self.settings is not None else None
                    return {"drivers": access[0].rivals.rows(known) if access else []}
                if parts == ["settings"]:
                    return self._settings_view()
                if parts == ["update"]:
                    return self.updates.status() if self.updates is not None else {"state": "off", "busy": False}
                if parts == ["discord"]:
                    return {**self.discord.status(), "people": self.discord.people(), "avatars": self.discord.avatars.urls()} if self.discord is not None else {"state": "off"}
                if parts == ["iracing"]:
                    access = self.live_access() if self.live_access is not None else None
                    return iracing_check.check(access[0] if access else None, available=self.live_access is not None)
                if parts == ["asetek"]:
                    return self._asetek()
                if parts == ["voices"]:
                    return self._voices()
                if parts == ["imports"]:
                    sid = query.get("session", [""])[0]
                    if not sid:
                        return {"laps": self._imports().list()}
                    meta = self._session_meta(sid)
                    return {"laps": self._imports().list(meta), "personal_best": store.personal_best(meta, exclude=sid)}
                if parts and parts[0] == "garage61":
                    return self._garage61_get(parts[1:], query)
            if method == "PUT" and parts == ["settings"]:
                if self.settings is None:
                    raise _ApiError(HTTPStatus.NOT_FOUND, "Einstellungen nicht verfügbar")
                if not isinstance(body, dict):
                    raise _ApiError(HTTPStatus.BAD_REQUEST, "JSON-Objekt erwartet")
                self.settings.update(body)
                return self._settings_view()
            if method == "POST" and parts == ["voice-test"]:
                if self.voice_test is None:
                    raise _ApiError(HTTPStatus.NOT_FOUND, "Sprachausgabe nicht verfügbar")
                kind = body.get("callout") if isinstance(body, dict) else None
                if kind is not None:  # Beispiel zu einer Ansageart, bei jedem Aufruf das nächste
                    if self.settings is None or not isinstance(kind, str) or kind not in KINDS:
                        raise _ApiError(HTTPStatus.BAD_REQUEST, "Unbekannte Ansage")
                    step = self._sample_steps.get(kind, 0)
                    text, upset = kind_sample(kind, step, self.settings.get())
                    if self.voice_test(text, **({"upset": True} if upset else {})) is False:
                        return {"ok": False, "busy": True}
                    self._sample_steps[kind] = step + 1
                    return {"ok": True, "text": text}
                text = body.get("text") if isinstance(body, dict) else None
                if text is not None and (not isinstance(text, str) or len(text) > 200):
                    raise _ApiError(HTTPStatus.BAD_REQUEST, "Text zu lang")
                upset = isinstance(body, dict) and body.get("upset") is True
                if self.voice_test(text, **({"upset": True} if upset else {})) is False:
                    return {"ok": False, "busy": True}
                return {"ok": True}
            if method == "POST" and parts == ["asetek"]:
                if self.settings is None:
                    raise _ApiError(HTTPStatus.NOT_FOUND, "Einstellungen nicht verfügbar")
                if not isinstance(body, dict) or body.keys() != {"loaded"}:
                    raise _ApiError(HTTPStatus.BAD_REQUEST, "Erwartet: loaded")
                self.settings.update({"asetek": body})
                return self._asetek()
            if method == "POST" and parts == ["update"] and self.updates is not None:
                return self.updates.status(now=True)
            if method == "POST" and parts == ["discord"]:
                if self.discord is None:
                    raise _ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
                self.discord.reconnect()
                return {"ok": True}
            if method == "POST" and parts == ["briefing"]:
                if self.briefing is None:
                    raise _ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
                text = self.briefing()
                if text is None:
                    raise _ApiError(HTTPStatus.CONFLICT, "Noch kein Start-Briefing – erst in der Startaufstellung")
                return {"ok": True, "text": text}
            if method == "POST" and parts == ["imports"]:
                fields = self._text_fields(body, "session", "filename", "text", "driver")
                imports, sid = self._imports(), fields["session"]
                selected = {"id": sid, **self._session_meta(sid)} if sid else None
                others = ({"id": s["id"], **self._session_meta(s["id"])} for s in store.list_sessions())
                meta = find_session(fields["filename"], selected, others)
                return {**imports.add(fields["filename"], fields["text"], meta, fields["driver"]),
                        "session": meta.get("id")}
            if method == "POST" and parts == ["imports", "delete"]:
                lap_id = self._text_fields(body, "id")["id"]
                self._imports().delete(lap_id)
                access = self.live_access() if self.live_access is not None else None
                if access:
                    access[0].rivals.forget_saved(lap_id)
                return {"ok": True}
            if method == "POST" and parts in (["rivals", "reference"], ["rivals", "save"], ["rivals", "friend"]):
                return self._rivals_post(parts[1], body)
            if method == "POST" and parts == ["next-corner"]:
                text = self.ask_corner() if self.ask_corner is not None else None
                if text is None:
                    raise _ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
                return {"ok": True, "text": text}
            if method == "POST" and parts in (["button"], ["button", "learn"]):
                if self.buttons is None or self.settings is None:
                    raise _ApiError(HTTPStatus.NOT_FOUND, "Knöpfe sind hier nicht lesbar")
                if parts == ["button", "learn"] and isinstance(body, dict) and body.get("cancel") is True:
                    self.buttons.cancel_learn()
                    return {"ok": True}
                action = body.get("action", "corner") if isinstance(body, dict) else "corner"
                if action not in ACTIONS:
                    raise _ApiError(HTTPStatus.BAD_REQUEST, f"action muss {', '.join(ACTIONS)} sein")
                if parts == ["button"]:
                    text = self.buttons.press(action)
                    if text is None:
                        raise _ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
                    return {"ok": True, "text": text}
                binding = self.buttons.learn()
                if binding is None:
                    raise _ApiError(HTTPStatus.CONFLICT, "Kein Knopf erkannt")
                engineer = self.settings.get()["engineer"]  # ein Knopf gehört immer nur zu einer Ansage
                freed = {key: "" for key in ACTIONS.values() if engineer[key] == binding}
                self.settings.update({"engineer": {**freed, ACTIONS[action]: binding}})
                return self._settings_view()
            if method == "POST" and parts == ["demo"]:
                return self._demo(body)
        except DemoUnavailable as exc:
            raise _ApiError(HTTPStatus.CONFLICT, str(exc)) from None
        except SettingsError as exc:
            raise _ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from None
        except Garage61Error as exc:
            raise _ApiError(_G61_STATUS.get(exc.status or 0, HTTPStatus.BAD_GATEWAY), str(exc)) from None
        except KeyError as exc:
            raise _ApiError(HTTPStatus.NOT_FOUND, f"Nicht gefunden: {exc.args[0]}") from None
        except ValueError as exc:
            raise _ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from None
        if method != "GET" and parts in (["settings"], ["voice-test"], ["briefing"], ["demo"], ["next-corner"], ["button"], ["button", "learn"]):
            raise _ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "Methode nicht erlaubt")
        raise _ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")

    def _asetek(self) -> dict:
        if self.settings is None:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Einstellungen nicht verfügbar")
        live = self.live_snapshot() if self.live_snapshot is not None else {}
        return asetek.status(self.settings.get()["asetek"], live.get("car"))  # das Auto steht fest, sobald die Session steht, auch vor dem Einsteigen

    def _live(self) -> dict:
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
                state = json.dumps(self._live(), ensure_ascii=False)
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

    def _imports(self):
        if self.garage61 is None or self.garage61.imports is None:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Import nicht verfügbar")
        return self.garage61.imports

    def _rivals_post(self, action: str, body: object) -> dict:
        access = self.live_access() if self.live_access is not None else None
        if access is None:
            raise _ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
        session, controller = access
        idx = body.get("idx") if isinstance(body, dict) else None
        if isinstance(idx, bool) or not (isinstance(idx, int) or (idx is None and action == "reference")):
            raise _ApiError(HTTPStatus.BAD_REQUEST, "Erwartet: idx")
        if action == "friend":
            return self._add_friend(session, idx)
        try:
            if action == "reference":
                controller.use_rival(idx)
                return {"ok": True}
            driver, lap = session.rivals.lap(idx)
        except KeyError:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Von diesem Fahrer gibt es noch keine Runde") from None
        entry = self._imports().add_recorded(lap, asdict(session.info), driver)
        session.rivals.mark_saved(idx, lap, entry["id"])
        return entry

    def _add_friend(self, session, idx: int) -> dict:
        driver = next((d for d in session.rivals.drivers() if d["idx"] == idx and not d.get("me")), None)
        if driver is None or self.settings is None:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Dieser Fahrer ist nicht mehr in der Session")
        self.settings.update({"friends": {"list": friends.add(self.settings.get()["friends"]["list"], driver)}})
        return {"ok": True}

    @staticmethod
    def _text_fields(body: object, *names: str) -> dict:
        values = {n: body.get(n, "") if isinstance(body, dict) else None for n in names}
        if not all(isinstance(v, str) for v in values.values()):
            raise _ApiError(HTTPStatus.BAD_REQUEST, f"Erwartet: {', '.join(names)}")
        return values

    def _demo(self, body: object) -> dict:
        if self.demo is None:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
        action = body.get("action") if isinstance(body, dict) else None
        if action == "start":
            track = body.get("track")
            if track is not None and not isinstance(track, str):
                raise _ApiError(HTTPStatus.BAD_REQUEST, "track muss eine ID aus GET /api/demo sein")
            scenario = body.get("scenario", FULL_RACE)
            if not isinstance(scenario, str):
                raise _ApiError(HTTPStatus.BAD_REQUEST, "scenario muss einer aus GET /api/demo sein")
            self.demo.start(track or None, scenario)
        elif action == "stop":
            self.demo.stop()
        else:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "action muss 'start' oder 'stop' sein")
        return self.demo.status()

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

    def _settings_view(self) -> dict:
        if self.settings is None:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Einstellungen nicht verfügbar")
        return {
            "settings": public_view(self.settings.get()),
            "callout_kinds": CALLOUT_KINDS,
            "live": self.live_snapshot is not None,
            "voice_test": self.voice_test is not None,
            "buttons": self.buttons is not None,
            "button_keys": sys.platform == "win32",  # Tasten der Tastatur gehen nur dort
            "button_labels": {a: describe(self.settings.get()["engineer"][key]) for a, key in ACTIONS.items()},
            "iracing": sys.platform == "win32",  # die Anbindung gibt es nur dort
            "dev_url": self.dev_url(),
            "version": self.version,
            "path": str(self.settings.path) if self.settings.path else None,
        }

    def _voices(self) -> list[dict]:
        if self._voices_fn is None:
            return []
        if self._voices_cache is None:
            self._voices_cache = self._voices_fn()
        return self._voices_cache

    def _garage61_get(self, parts: list[str], query: dict) -> object:
        if self.garage61 is None:
            raise _ApiError(HTTPStatus.NOT_FOUND, "Garage61 nicht verfügbar")
        if parts == ["status"]:
            return self.garage61.status(force=query.get("refresh", ["0"])[0] == "1")
        own_file = is_import(parts[1]) if len(parts) == 2 else is_import(query.get("lap", [""])[0])
        if not self.garage61.configured and not own_file:
            raise _ApiError(HTTPStatus.CONFLICT, "Kein Garage61-Token eingetragen")
        if parts == ["drivers"]:
            return self.garage61.team_drivers()
        if parts == ["laps"]:
            meta = self._session_meta(_str_param(query, "session"))
            g61 = self.settings.get()["garage61"] if self.settings else {"drivers": "visible", "team": ""}
            return self.garage61.reference_laps(meta, drivers=g61["drivers"], team=g61["team"])
        if len(parts) == 2 and parts[0] == "laps":
            lap_time = _float_param(query, "lap_time", 1, 3600)
            points = _int_param(query, "points", 500, 10, 5000)
            trace = LapTrace.from_lap(self.garage61.load_lap(parts[1], lap_time))
            return {"lap_time": trace.lap_time, **trace.resample(points)}
        if parts == ["compare"]:
            sid = _str_param(query, "session")
            meta = self._session_meta(sid)
            ref = LapTrace.from_lap(self.garage61.load_lap(
                _str_param(query, "lap"), _float_param(query, "lap_time", 1, 3600), meta.get("track_length_m")
            ))
            own = self.store.trace(sid, _int_param(query, "b"))
            points = _int_param(query, "points", 500, 10, 5000)
            return {"lap_time_a": ref.lap_time, "lap_time_b": own.lap_time, **compare(ref, own, points)}
        raise _ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")

    def _session_meta(self, session_id: str) -> dict:
        path = self.store.session_dir(session_id) / "session.json"
        return json.loads(path.read_text(encoding="utf-8"))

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
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Nicht gefunden"})
                    return
                # Schutz gegen fremde Webseiten (CSRF): nur JSON und nur vom eigenen Ursprung
                origin = self.headers.get("Origin")
                if origin and urlparse(origin).netloc != self.headers.get("Host"):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Fremder Ursprung"})
                    return
                if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                    self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON erwartet"})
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

            def _api(self, method: str, url, body: object = None) -> None:
                try:
                    payload = server.handle_api(method, url.path, parse_qs(url.query), body)
                    self._send_json(HTTPStatus.OK, payload)
                except _ApiError as exc:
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
                try:
                    self.end_headers()
                    self.wfile.write(body)
                except ConnectionError:
                    self.close_connection = True  # Browser hat die Seite geschlossen oder neu geladen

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
            found.append(info[4][0])
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(found) if not ip.startswith("127.") and not ip.startswith("169.254.")]


def _lap_number(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise _ApiError(HTTPStatus.BAD_REQUEST, "Rundennummer muss eine Zahl sein") from None
