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
from dataclasses import asdict, replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import urlparse

from myraceengineer import devlog
from myraceengineer.alerts import MAX_SHOWN
from myraceengineer.buttons import ACTIONS
from myraceengineer.contact import Verdict
from myraceengineer.demo import FULL_RACE, SCENARIOS
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.gaps import Gap, Traffic
from myraceengineer.settings import DEFAULTS, SECRET_FIELDS, public_view
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.version import version
from myraceengineer.voice.speaker import CallbackSpeaker

HOST = "127.0.0.1"
STARTED = time.time()
STATIC = {"/": ("dev.html", "text/html"), "/dev.js": ("dev.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
          "/icons.svg": ("icons.svg", "image/svg+xml")}
_CAR = {"number": "9", "name": "Kai Sommer", "gap": 2.1}
# Meldungen fürs Warnband, wie sie alerts.choose liefert, nach Vorrang
ALERTS = {
    "penalty": {"kind": "penalty", "level": "red", "penalty": "drive_through", "count": 20},
    "dq": {"kind": "dq", "level": "red", "count": 25},
    "leader": {"kind": "leader", "level": "blue", **_CAR},
    "lapping": {"kind": "lapping", "level": "blue", **_CAR},
    "faster_class": {"kind": "faster_class", "level": "blue", **_CAR},
    "wrong_dry": {"kind": "wrong_dry", "level": "yellow", "wetness": 4},
    "wrong_wet": {"kind": "wrong_wet", "level": "yellow", "wetness": 1},
    "fuel": {"kind": "fuel", "level": "yellow", "laps_left": 1.8, "laps_to_go": 4.3},
    "box": {"kind": "box", "level": "yellow", "litres": 42, "full": False, "position": 8},
    "limit": {"kind": "limit", "level": "yellow", "penalty": "drive_through", "left": 2},
}


def _traffic(side: str, kind: str) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_traffic([(side, Traffic(9, "9", "Kai Sommer", 2.1, kind))])


def _weather(event: str, wetness: int, rain: float) -> Callable[[RaceEngineer], None]:
    return lambda e: e.announce_weather([event], {"wetness": wetness, "rain": rain})


def _incident(before: int, after: int) -> Callable[[RaceEngineer], None]:
    def run(e: RaceEngineer) -> None:
        s = replace(next(SimulatedSource().samples()), session_time=0.0, incidents=before)
        e.on_sample(s, None)
        e.set_incident_rules({"first": 20, "every": 10, "kind": "drive_through", "dq": None})
        e.on_sample(replace(s, session_time=60.0, incidents=after), None)
    return run


def _contact(kind: str, count: int, style: str) -> Callable[[RaceEngineer], None]:
    return lambda e: e.comment_contact(Verdict(kind, "", "9", "Kai Sommer", count), style)


def _pit(kind: str, **values) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_pit([{"kind": kind, **values}])


def _gaps(**kwargs) -> Callable[[RaceEngineer], None]:
    def car(name: str, gap: float, trend: float, position: int) -> dict:
        return {"number": str(position), "name": name, "gap": gap, "laps": 0, "trend": trend, "position": position}
    status = {"race": True, "position": 5, "ahead": car("Lena Vogel", 1.2, -0.3, 4), "behind": car("Tim Keller", 2.5, 0.2, 6)}
    return lambda e: e.on_gaps(status, **kwargs)


# Beispiele, formuliert vom echten Renningenieur
CALLOUTS: dict[str, Callable[[RaceEngineer], None]] = {
    "leader": _traffic("behind", "leader"), "lapping": _traffic("behind", "lapping"),
    "faster_class": _traffic("behind", "faster_class"), "lapped": _traffic("ahead", "lapped"),
    "slower_class": _traffic("ahead", "slower_class"),
    "gaps": _gaps(line=True), "close_behind": _gaps(close_behind=Gap(6, "6", "Tim Keller", 0.6, 0, None, 6)),
    "incident": _incident(3, 4), "limit": _incident(17, 18), "penalty": _incident(18, 20),
    "contact_hit_dry": _contact("hit", 1, "dry"),
    "contact_hit_strong": _contact("hit", 1, "strong"),
    "contact_again_strong": _contact("hit", 2, "strong"),
    "contact_own_dry": _contact("own", 0, "dry"),
    "contact_own_strong": _contact("own", 0, "strong"),
    "fuel": lambda e: e._fuel_callout({"laps_left": 1.8, "to_add": 4.2}),
    "pit_window": _pit("window"), "pit_next": _pit("next"), "pit_box": _pit("box", litres=42, full=False, position=8),
    "pit_box_again": _pit("box_again"), "pit_approach": _pit("approach", limit=72), "pit_speeding": _pit("speeding", limit=72),
    "pit_stall": _pit("stall", metres=180), "pit_stall_mark": _pit("stall_mark", metres=50),
    "pit_repair": _pit("repair", seconds=40), "pit_go": _pit("go"), "pit_exit": _pit("exit", position=8, short=0),
    "pit_limiter_off": _pit("limiter_off"),
    "wrong_dry": _weather("wrong_dry", 4, 0.4), "wrong_wet": _weather("wrong_wet", 1, 0.0),
    "rain_start": _weather("rain_start", 1, 0.3), "rain_stop": _weather("rain_stop", 4, 0.0),
    "briefing": lambda e: e.announce_briefing({"grid_position": 5, "field_size": 12, "fuel_level": 30.0, "laps_total": 14,
                                              "brake_bias": 54.5, "tc": 3, "abs": 2, "track_temp": 31, "air_temp": 19}),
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

    # --- Einblick --------------------------------------------------------------------

    def overview(self) -> dict:
        rt = self.runtime
        session, controller = rt.current or (None, None)
        live = rt.snapshot()
        live.pop("delta_trace", None)
        demo = rt.demo.status()
        result = {
            "app": {
                "Version": version_cached(), "Python": platform.python_version(), "System": platform.platform(),
                "Prozess": os.getpid(), "Läuft seit (s)": round(time.time() - STARTED), "Speicher (MB)": _memory_mb(),
                "Dashboard": rt.server.url if rt.server else None, "Offene Live-Ansichten": rt.server.streams if rt.server else 0,
                "Aufzeichnungen": str(rt.data_dir), "Einstellungen": str(rt.store.path) if rt.store.path else None,
                "Lenkradknöpfe": rt.buttons is not None,
                "Wächter": {None: "an" if rt.health else "aus", "crash": "an, Neustart nach Absturz", "hang": "an, Neustart nach Hänger"}[rt.restarted],
                "Threads": ", ".join(sorted(t.name for t in threading.enumerate())),
            },
            "source": ("demo" if demo["running"] else "iracing") if session is not None else None,
            "demo": demo, "session": None, "sample": None, "raw": None, "samples": None,
            "callouts": [], "log": list(devlog.LINES)[-200:],
            "live": live, "settings": settings_rows(rt.store.get()),
        }
        if session is not None:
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
            v, said = self.runtime.store.get()["voice"], []
            engineer = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=v["lang"], callouts=ALL_CALLOUTS)
            engineer.configure(varied=v["varied"], driver=v["driver"],
                               contact_texts=self.runtime.store.get()["engineer"]["contact_texts"])
            CALLOUTS[kind](engineer)
            text = " ".join(said)
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise DevError("Text fehlt oder ist zu lang")
        self.runtime.voice_test(text, upset=kind is not None and kind.endswith("_strong"))
        if (current := self.runtime.current) is not None:
            current[1].engineer.history.append({"time": time.time(), "kind": "info", "text": text})
        return {"ok": True, "text": text}

    def simulate(self, event: str, value: object) -> dict:
        """In die Telemetrie der Demo eingreifen; durchläuft danach die ganze Verarbeitung."""
        source = self.runtime.demo.source
        if source is None:
            raise DevError("Nur während der Demo möglich")
        source.inject(event, value)
        return {"ok": True}

    def button(self, action: str) -> dict:
        if action not in ACTIONS:
            raise DevError(f"Unbekannter Knopf: {action}")
        text = self.runtime.press_button(action)
        if text is None:
            raise DevError("Nur während einer Session oder Demo möglich")
        return {"ok": True, "text": text}

    def demo(self, running: bool, scenario: object = FULL_RACE) -> dict:
        if running:
            if scenario != FULL_RACE and scenario not in list(SCENARIOS):
                raise DevError("Unbekannter Ablauf")
            self.runtime.demo.start(scenario=scenario)
        else:
            self.runtime.demo.stop()
        return {"ok": True}

    def fault(self, kind: str) -> dict:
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
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1e6)
    except (OSError, ValueError, AttributeError):
        return None  # Windows


class DevServer:
    def __init__(self, tools: DevTools, port: int) -> None:
        self.tools = tools
        try:
            self.httpd = ThreadingHTTPServer((HOST, port), self._handler())
        except OSError:  # belegt: irgendein freier Port
            self.httpd = ThreadingHTTPServer((HOST, 0), self._handler())
        self.httpd.daemon_threads = True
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
                self._json(HTTPStatus.FORBIDDEN, {"error": "Nur von diesem Rechner"})
                return False

            def do_GET(self) -> None:  # noqa: N802
                if not self._allowed():
                    return
                path = urlparse(self.path).path
                if path == "/api/overview":
                    self._json(HTTPStatus.OK, tools.overview())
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
                self.send_header("Content-Type", ctype if ctype == "font/woff2" else f"{ctype}; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

        return Handler
