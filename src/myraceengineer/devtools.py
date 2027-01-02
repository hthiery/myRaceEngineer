"""Entwickler-Seite: Einblick in die laufende Anwendung und Auslöser zum Testen.

Eigener Webserver auf eigenem Port, nur auf diesem Rechner erreichbar und nur, wenn die Einstellung
app.developer an ist. Eingriffe in die Telemetrie gibt es nur in der Demo, nie in einer echten Session.
"""

from __future__ import annotations

import json
import os
import platform
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from myraceengineer import devlog, storage
from myraceengineer.alerts import MAX_SHOWN
from myraceengineer.buttons import ACTIONS, HOLD
from myraceengineer.cornertest import CornerTest
from myraceengineer.demo import FULL_RACE, SCENARIOS, example_session
from myraceengineer.live import LiveSession, press
from myraceengineer.phrasebook import forget, learn
from myraceengineer.samples import CALLOUTS, sample_text, sample_tone
from myraceengineer.settings import DEFAULTS, SECRET_FIELDS, public_view
from myraceengineer.tyretest import TyreTest
from myraceengineer.understanding import INTENTS, Heard, words
from myraceengineer.version import version
from myraceengineer.webserver import WebServer

HOST = "127.0.0.1"
STARTED = time.time()
STATIC = {"/": ("dev.html", "text/html"), "/dev.js": ("dev.js", "text/javascript"), "/dev-persons.js": ("dev-persons.js", "text/javascript"),
          "/dev-corners.js": ("dev-corners.js", "text/javascript"), "/dev-tyres.js": ("dev-tyres.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
          "/icons.svg": ("icons.svg", "image/svg+xml"), "/favicon.svg": ("favicon.svg", "image/svg+xml")}
_CAR = {"number": "9", "name": "Kai Sommer", "gap": 2.1}
# Meldungen fürs Warnband, wie sie alerts.choose liefert, nach Vorrang
ALERTS = {
    "penalty": {"kind": "penalty", "level": "red", "penalty": "drive_through", "count": 20},
    "dq": {"kind": "dq", "level": "red", "count": 25},
    "flag_yellow": {"kind": "flag_yellow", "level": "yellow", "number": "96", "name": "Test Dreher", "hazard": "stopped", "metres": 350.0}, "flag_debris": {"kind": "flag_debris", "level": "yellow"},
    "flag_blue": {"kind": "flag_blue", "level": "blue"}, "flag_green": {"kind": "flag_green", "level": "green"},
    "flag_white": {"kind": "flag_white", "level": "white"}, "flag_checkered": {"kind": "flag_checkered", "level": "white"},
    "flag_red": {"kind": "flag_red", "level": "red"}, "flag_black": {"kind": "flag_black", "level": "red"},
    "flag_furled": {"kind": "flag_furled", "level": "red"}, "flag_repair": {"kind": "flag_repair", "level": "red"},
    "flag_dq": {"kind": "flag_dq", "level": "red"},
    "leader": {"kind": "leader", "level": "blue", **_CAR},
    "lapping": {"kind": "lapping", "level": "blue", **_CAR},
    "faster_class": {"kind": "faster_class", "level": "blue", **_CAR},
    "car_repair": {"kind": "car_repair", "level": "red", "value": None},
    "car_repair_opt": {"kind": "car_repair_opt", "level": "yellow", "value": None},
    "car_water": {"kind": "car_water", "level": "red", "value": 124.0}, "car_oil": {"kind": "car_oil", "level": "red", "value": 142.0},
    "car_oil_pressure": {"kind": "car_oil_pressure", "level": "red", "value": None},
    "car_fuel_pressure": {"kind": "car_fuel_pressure", "level": "yellow", "value": None},
    "wrong_dry": {"kind": "wrong_dry", "level": "yellow", "wetness": 4},
    "wrong_wet": {"kind": "wrong_wet", "level": "yellow", "wetness": 1},
    "fuel": {"kind": "fuel", "level": "yellow", "laps_left": 1.8, "laps_to_go": 4.3},
    "box": {"kind": "box", "level": "yellow", "litres": 42, "full": False, "position": 8},
    "limit": {"kind": "limit", "level": "yellow", "penalty": "drive_through", "left": 2},
}


def settings_rows(settings: dict) -> list[dict]:
    """Alle gespeicherten Einstellungen mit ihrem Standardwert; Geheimes nur als "gesetzt" mit seinem Ende."""
    rows = []
    for section, values in public_view(settings).items():
        for key in settings[section]:
            value = values[key]
            if (section, key) in SECRET_FIELDS and values[f"{key}_set"]:
                value = f"gesetzt {values[f'{key}_hint']}".strip()
            rows.append({"section": section, "key": key, "value": value, "default": DEFAULTS.get(section, {}).get(key)})
    return rows


class DevError(ValueError):
    pass


class DevTools:
    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self._alerts: dict[str, float] = {}  # Testmeldungen: Art -> Ende
        self._example: LiveSession | None = None  # beantwortet Fragen und Knöpfe, solange nichts läuft
        self._example_lock = threading.Lock()
        self.corner_test = CornerTest(runtime.store, runtime.factory, self._driven_track)
        self._tyre_test: TyreTest | None = None

    @property
    def tyre_test(self) -> TyreTest:
        """Erst auf Abruf: Die Spracheingabe entsteht nach dieser Seite."""
        if self._tyre_test is None:
            runtime = self.runtime
            self._tyre_test = TyreTest(runtime.store, runtime.listener, lambda: runtime.current is not None, lambda: runtime.persons.running, runtime.voice_test)
        return self._tyre_test

    def _driven_track(self) -> str | None:
        current = self.runtime.current
        return current[1].info.track_name if current is not None else None

    # --- Einblick --------------------------------------------------------------------

    def overview(self) -> dict:
        rt = self.runtime
        current = rt.current
        live = rt.snapshot()
        live.pop("delta_trace", None)
        demo = rt.demo.status()
        result = {
            "app": {
                "Version": version_cached(), "Python": platform.python_version(), "System": platform.platform(),
                "Prozess": os.getpid(), "Läuft seit (s)": round(time.time() - STARTED), "Speicher (MB)": _memory_mb(),
                "Dashboard": rt.server.url if rt.server else None, "Offene Live-Ansichten": rt.server.streams if rt.server else 0,
                "Aufzeichnungen": str(rt.data_dir), "Einstellungen": str(rt.store.path) if rt.store.path else None,
                "Protokolldatei": str(rt.log) if rt.log else None,
                "Lenkradknöpfe": rt.buttons is not None,
                "Wächter": {None: "an" if rt.health else "aus", "crash": "an, Neustart nach Absturz", "hang": "an, Neustart nach Hänger"}[rt.restarted],
                "Threads": ", ".join(sorted(t.name for t in threading.enumerate())),
            },
            "source": ("demo" if demo["running"] else "iracing") if current is not None else None,
            "demo": demo, "session": None, "sample": None, "raw": None, "samples": None,
            "callouts": [], "log": list(devlog.LINES)[-200:],
            "live": live, "settings": settings_rows(rt.store.get()), "storage": storage.overview(rt),
        }
        if current is not None:
            session, controller = current
            speaker = controller.speaker
            sample, engineer = session.last_sample, controller.engineer
            contact = engineer.last_contact
            result |= {
                "session": {
                    "Strecke": controller.info.track, "Auto": controller.info.car, "Sessionart": controller.session_type,
                    "Modus": controller.mode, "Aktive Ansagen": ", ".join(sorted(engineer.callouts)),
                    "Stimme": type(speaker).__name__, "Stimmenname": getattr(speaker, "voice_name", None),
                    "Wartende Ansagen": getattr(getattr(speaker, "_queue", None), "unfinished_tasks", 0),
                    "Strafregeln": json.dumps(engineer.incident_rules, ensure_ascii=False),
                    "Letzter Kontakt": f"{contact.kind or 'unklar'}: {contact.reason}" if contact else None,
                    "Aufzeichnung": session.recorder.path.name if session.recorder else None,
                },
                "sample": asdict(sample) if sample else None, "raw": controller.raw, "samples": session.sample_count,
                "callouts": list(engineer.history)[::-1],
            }
        return result

    # --- Auslöser --------------------------------------------------------------------

    def apply(self, state: dict) -> dict:
        """Testmeldungen ins Warnband der Live-Ansicht setzen; sie haben Vorrang und ignorieren die Einstellungen."""
        now, active = time.monotonic(), self._alerts
        tests = [ALERTS[kind] for kind in ALERTS if active.get(kind, 0) > now]
        if not tests:
            return state
        real = [a for a in state.get("alerts") or [] if a["kind"] not in active]
        return {**state, "alerts": [*tests, *real][:MAX_SHOWN], "alert_test": True}

    def alert(self, kind: str | None, seconds: float) -> dict:
        """Testmeldung einblenden, höchstens so viele wie Platz haben (die älteste geht); None = alle weg."""
        if kind is None:
            self._alerts = {}
            return {"ok": True}
        if kind not in ALERTS:
            raise DevError(f"Unbekannte Meldung: {kind}")
        now = time.monotonic()
        kept = [(k, end) for k, end in self._alerts.items() if k != kind and end > now]
        self._alerts = dict([*kept, (kind, now + seconds)][-MAX_SHOWN:])
        return {"ok": True}

    def callout(self, kind: str | None, text: str | None) -> dict:
        """Beispielansage oder freien Text sprechen, unabhängig von den eingeschalteten Ansagen."""
        if kind is not None:
            if kind not in CALLOUTS:
                raise DevError(f"Unbekannte Ansage: {kind}")
            text = sample_text(kind, self.runtime.store.get())
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise DevError("Text fehlt oder ist zu lang")
        if self.runtime.voice_test(text, queue=True, **sample_tone(kind or "")) is False:
            raise DevError("Es läuft noch eine Ansage")
        if (current := self.runtime.current) is not None:
            current[1].engineer.history.append({"time": time.time(), "kind": "info", "text": text})
        return {"ok": True, "text": text}

    def simulate(self, event: str | None, value: object) -> dict:
        """In die Telemetrie der Demo eingreifen; durchläuft danach die ganze Verarbeitung."""
        source = self.runtime.demo.source
        if source is None:
            raise DevError("Nur während der Demo möglich")
        source.inject(event, value)
        return {"ok": True}

    def button(self, action: str | None) -> dict:
        if action is None or action not in ACTIONS or action in HOLD:
            raise DevError(f"Unbekannter Knopf: {action}")
        text = self.runtime.press_button(action)
        if text is not None:
            return {"ok": True, "text": text}
        return {"ok": True, "example": True, "text": self._on_example(lambda session: press(session, action))}

    def _on_example(self, ask: Callable[[LiveSession], str]) -> str:
        """Ohne Session und Demo: ein Beispielrennen fragen und die Antwort mit der Teststimme sprechen."""
        voice = self.runtime.store.get()["voice"]
        with self._example_lock:
            if self._example is None:
                self._example = example_session(self.runtime.store.get())
                self._example.ffb = self.runtime.maira.status
            assert self._example.engineer is not None  # example_session() setzt ihn
            self._example.engineer.configure(lang=voice["lang"], varied=voice["varied"], driver=voice["driver"], engineer_name=voice["engineer_name"])
            text = ask(self._example)
        self.runtime.voice_test(text, queue=True)  # spricht sie gerade noch, steht die Antwort nur auf der Seite
        return text

    def hear(self, text: object) -> dict:
        """Getippte Frage, als wäre sie gesprochen; dazu, was die App verstanden hat."""
        if not isinstance(text, str) or not text.strip() or len(text) > 200:
            raise DevError("Text fehlt oder ist zu lang")
        found: list[Heard] = []

        def ask(session: LiveSession) -> str:
            session.phrases = self.runtime.store.get()["listen"]["phrases"]
            heard, answer = session.on_spoken(text)
            found.append(heard)
            return answer

        current = self.runtime.current
        controller = self.runtime.controller
        if current is not None and controller is not None:  # wie mit der Sprechtaste, auch zum Umschalten
            heard, answer = controller.on_spoken(text)
        else:
            answer = ask(current[0]) if current is not None else self._on_example(ask)
            heard = found[0]
        return {"ok": True, "text": answer, "example": current is None, "heard": {"kind": heard.kind, "intents": heard.intents, "confidence": round(heard.confidence, 2)}}

    def speech(self) -> dict:
        """Alle Spracheingaben in der Sprache der Ansagen: worauf sie reagieren und was der Benutzer ergänzt hat."""
        settings, missing = self.runtime.store.get(), self.runtime.listener.missing
        lang = settings["voice"]["lang"]
        own = settings["listen"]["phrases"]

        def phrase(text: str) -> dict:
            return {"text": text, "missing": [w for w in words(text) if w in (missing or ())]}

        return {"lang": lang, "checked": missing is not None, "own": own, "intents": [
            {"intent": intent, "hints": [{"weight": weight, "phrases": [phrase(p) for p in phrases]} for weight, phrases in hints],
             "own": [phrase(p) for p in own[lang].get(intent, [])]} for intent, hints in INTENTS[lang].items()]}

    def phrase(self, intent: object, text: object, remove: bool) -> dict:
        """Eigene Wendung ergänzen oder entfernen; sie gilt sofort."""
        store = self.runtime.store
        if remove:
            forget(store, intent, text)
            return {"ok": True}
        added, others = learn(store, intent, text)
        return {"ok": True, "added": added, "others": others}

    def persons(self, action: object, body: dict) -> dict:
        """Personentest der Spracheingabe steuern."""
        test = self.runtime.persons
        if action == "start":
            test.start(body.get("person"), body.get("audio") is True)
        elif action == "go":
            test.go(body.get("index"))
        elif action == "press":
            test.press()
        elif action == "release":
            test.release()
        elif action == "discard":
            test.discard()
        elif action == "stop":
            test.stop()
        elif action == "delete":
            test.delete(body.get("id"), body.get("confirm") is True)
        else:
            raise DevError(f"Unbekannte Aktion: {action}")
        return {"ok": True}

    def corners(self, action: object, body: dict) -> dict:
        """Kurvennamen sprechen, siehe cornertest.py."""
        if action == "play":
            self.corner_test.play(body.get("track"), body.get("corner"))
        elif action == "stop":
            self.corner_test.stop()
        else:
            raise DevError(f"Unbekannte Aktion: {action}")
        return {"ok": True}

    def tyres(self, action: object, body: dict) -> dict:
        """Reifenbestellung per Sprache testen, siehe tyretest.py."""
        test = self.tyre_test
        if action == "press":
            test.press()
        elif action == "release":
            test.release()
        elif action == "text":
            test.text(body.get("text"))
        elif action == "reset":
            test.reset(body.get("wets") is not False)
        else:
            raise DevError(f"Unbekannte Aktion: {action}")
        return {"ok": True}

    def demo(self, running: bool, scenario: object = FULL_RACE) -> dict:
        if running:
            if scenario != FULL_RACE and scenario not in list(SCENARIOS):
                raise DevError("Unbekannter Ablauf")
            self.runtime.demo.start(scenario=scenario)
        else:
            self.runtime.demo.stop()
        return {"ok": True}

    def delete(self, kind: object, confirmed: bool) -> dict:
        """Gespeicherte Daten einer Art löschen, nur mit ausdrücklicher Bestätigung."""
        if kind not in storage.KINDS:
            raise DevError(f"Unbekannte Daten: {kind}")
        if not confirmed:
            raise DevError("Bestätigung fehlt")
        if self.runtime.info is not None:
            raise DevError("In einer echten Session gesperrt")
        try:
            storage.delete(self.runtime, kind)
        except OSError as exc:
            raise DevError(f"Nicht alles gelöscht: {exc}") from exc
        print(f"Gespeicherte Daten gelöscht: {kind}")
        return {"ok": True}

    def fault(self, kind: str | None) -> dict:
        """Fehler herbeiführen, um den Wächter zu testen."""
        if kind not in ("crash", "hang"):
            raise DevError(f"Unbekannter Fehler: {kind}")
        if self.runtime.health is None:
            raise DevError("Kein Wächter aktiv, die Anwendung würde nicht neu starten")
        if self.runtime.info is not None:
            raise DevError("In einer echten Session gesperrt")
        print(f"Testfehler von der Entwickler-Seite: {kind}")
        if kind == "hang":
            self.runtime.health.silent = True
        else:
            threading.Timer(0.3, os._exit, (1,)).start()  # erst noch antworten
        return {"ok": True}

    def post(self, path: str, body: dict) -> dict:
        if path == "/api/fault":
            return self.fault(body.get("kind"))
        if path == "/api/delete":
            return self.delete(body.get("kind"), body.get("confirm") is True)
        if path == "/api/alert":
            seconds = body.get("seconds", 10)
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= 600:
                raise DevError("seconds: 1 bis 600")
            return self.alert(body.get("kind"), seconds)
        if path == "/api/callout":
            return self.callout(body.get("kind"), body.get("text"))
        if path == "/api/simulate":
            return self.simulate(body.get("event"), body.get("value"))
        if path == "/api/button":
            return self.button(body.get("action"))
        if path == "/api/phrase":
            return self.phrase(body.get("intent"), body.get("text"), body.get("remove") is True)
        if path == "/api/persons":
            return self.persons(body.get("action"), body)
        if path == "/api/corners":
            return self.corners(body.get("action"), body)
        if path == "/api/tyres":
            return self.tyres(body.get("action"), body)
        if path == "/api/hear":
            return self.hear(body.get("text"))
        if path == "/api/demo":
            return self.demo(body.get("running") is True, body.get("scenario", FULL_RACE))
        raise KeyError(path)


_version: str | None = None


def version_cached() -> str:
    global _version
    _version = _version or version()
    return _version


def _memory_mb() -> int | None:
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1e6)  # type: ignore[attr-defined]  # fehlt unter Windows
    except (OSError, ValueError, AttributeError):
        return None  # Windows


class DevServer:
    def __init__(self, tools: DevTools, port: int) -> None:
        self.tools = tools
        try:
            self.httpd = WebServer((HOST, port), self._handler())
        except OSError:  # belegt: irgendein freier Port
            self.httpd = WebServer((HOST, 0), self._handler())
        self.url = f"http://{HOST}:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, name="developer", daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        tools = self.tools

        class Handler(BaseHTTPRequestHandler):
            def _allowed(self) -> bool:
                """Nur dieser Rechner und keine fremde Webseite, auch nicht über einen umgebogenen Namen."""
                host = self.headers.get("Host", "")
                origin = self.headers.get("Origin")
                if host.rpartition(":")[0] in (HOST, "localhost") and (not origin or urlparse(origin).netloc == host):
                    return True
                length = self.headers.get("Content-Length") or ""
                if length.isdecimal() and int(length) <= 4096:
                    self.rfile.read(int(length))  # sonst bricht Windows die Verbindung ab, bevor die Antwort ankommt
                self._json(HTTPStatus.FORBIDDEN, {"error": "Nur von diesem Rechner"})
                return False

            def do_GET(self) -> None:  # noqa: N802
                if not self._allowed():
                    return
                path = urlparse(self.path).path
                if path == "/api/overview":
                    self._json(HTTPStatus.OK, tools.overview())
                    return
                if path == "/api/speech":
                    self._json(HTTPStatus.OK, tools.speech())
                    return
                if path == "/api/persons":
                    self._json(HTTPStatus.OK, tools.runtime.persons.status())
                    return
                if path == "/api/tyres":
                    self._json(HTTPStatus.OK, tools.tyre_test.status())
                    return
                if path == "/api/corners/status":
                    self._json(HTTPStatus.OK, tools.corner_test.status())
                    return
                if path == "/api/corners":
                    track = parse_qs(urlparse(self.path).query).get("track")
                    try:
                        self._json(HTTPStatus.OK, tools.corner_test.corners(track[0]) if track else tools.corner_test.tracks())
                    except ValueError as exc:
                        self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return
                if path == "/api/persons/export":
                    try:
                        self._send(HTTPStatus.OK, tools.runtime.persons.export(parse_qs(urlparse(self.path).query).get("id", [""])[0]), "application/zip")
                    except ValueError as exc:
                        self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return
                name, ctype = STATIC.get(path, (None, ""))
                if name is None and path.startswith("/barlow-") and path.endswith(".woff2") and "/" not in path[1:]:
                    name, ctype = path[1:], "font/woff2"
                file = resources.files("myraceengineer.dashboard").joinpath("static", name) if name else None
                if file is None or not file.is_file():
                    self._json(HTTPStatus.NOT_FOUND, {"error": "Nicht gefunden"})
                    return
                body = file.read_bytes()
                theme = tools.runtime.store.get()["display"]["theme"]
                if name == "dev.html" and theme:
                    body = body.replace(b'<html lang="de"', f'<html lang="de" data-theme="{theme}"'.encode(), 1)
                self._send(HTTPStatus.OK, body, ctype)

            def do_POST(self) -> None:  # noqa: N802
                if not self._allowed():
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if not (self.headers.get("Content-Type") or "").startswith("application/json") or not 0 <= length <= 4096:
                        raise DevError("JSON erwartet")
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(body, dict):
                        raise DevError("JSON-Objekt erwartet")
                    self._json(HTTPStatus.OK, tools.post(urlparse(self.path).path, body))
                except KeyError:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "Nicht gefunden"})
                except (ValueError, RuntimeError) as exc:
                    self._json(HTTPStatus.CONFLICT, {"error": str(exc)})

            def _json(self, status: HTTPStatus, payload: object) -> None:
                self._send(status, json.dumps(payload, ensure_ascii=False, default=str).encode(), "application/json")

            def _send(self, status: HTTPStatus, body: bytes, ctype: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype if ctype in ("font/woff2", "application/zip") else f"{ctype}; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

        return Handler
