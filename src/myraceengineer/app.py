"""Tray-Anwendung: läuft im Hintergrund, verbindet sich mit jeder iRacing-Session, Anzeige im Browser."""

from __future__ import annotations

import argparse
import http.client
import json
import signal
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

from myraceengineer import devlog, watchdog
from myraceengineer.runtime import Runtime
from myraceengineer.settings import MODES
from myraceengineer.tray import Item, make_tray
from myraceengineer.voice import list_voices

LOG_MAX = 1_000_000  # Bytes, danach fängt das Protokoll neu an
RETRY_S = 1.0
FEED_LIMIT = 20.0  # s ohne Messpunkt oder Lebenszeichen der Quelle während einer Session
IDLE_LIMIT = 60.0  # s beim Verbinden und Starten (Stimme laden)
NOTICE_DELAY = 5.0  # s: beginnt bis dahin eine Session, spricht ihr Renningenieur den Hinweis

_TEXT = {
    "de": {
        "waiting": "Wartet auf iRacing", "live": "Verbunden: {track}", "demo": "Demo läuft",
        "unavailable": "iRacing-Anbindung nicht verfügbar",
        "dashboard": "Dashboard öffnen", "settings": "Alle Einstellungen …",
        "mode": "Modus", "m_auto": "Auto", "m_training": "Training", "m_qualifying": "Qualifying", "m_coaching": "Coaching", "m_race": "Rennen",
        "voice": "Sprachansagen", "voice_menu": "Stimme", "voice_auto": "Automatisch", "radio": "Funkeffekt",
        "test": "Testansage", "volume": "Lautstärke", "lang": "Sprache der Ansagen",
        "demo_menu": "Demo starten", "demo_stop": "Demo stoppen", "invented": "Erfundene Strecke",
        "lan": "Im Netzwerk freigeben (ohne Passwort)", "browser": "Dashboard beim Start öffnen", "quit": "Beenden",
    },
    "en": {
        "waiting": "Waiting for iRacing", "live": "Connected: {track}", "demo": "Demo running",
        "unavailable": "iRacing connection unavailable",
        "dashboard": "Open dashboard", "settings": "All settings …",
        "mode": "Mode", "m_auto": "Auto", "m_training": "Practice", "m_qualifying": "Qualifying", "m_coaching": "Coaching", "m_race": "Race",
        "voice": "Voice callouts", "voice_menu": "Voice", "voice_auto": "Automatic", "radio": "Radio effect",
        "test": "Test callout", "volume": "Volume", "lang": "Callout language",
        "demo_menu": "Start demo", "demo_stop": "Stop demo", "invented": "Made-up track",
        "lan": "Share on the network (no password)", "browser": "Open dashboard on start", "quit": "Quit",
    },
}


def home_dir() -> Path:
    """Ordner mit data/: der aktuelle, sonst der des Quellcodes, sonst ein eigener im Benutzerordner."""
    source = Path(__file__).resolve().parents[2]
    if (Path.cwd() / "data").is_dir():
        return Path.cwd()
    return source if (source / "pyproject.toml").is_file() else Path.home() / "myRaceEngineer"


class App:
    def __init__(self, runtime: Runtime, make_source, port: int) -> None:
        self.runtime, self.store = runtime, runtime.store
        self.make_source = make_source
        self.port = port
        self.tray = None
        self._stop = threading.Event()
        self._source = None
        self._unavailable = False  # Telemetriequelle lässt sich nicht anlegen, z. B. ohne pyirsdk
        self._thread: threading.Thread | None = None
        self._voices: list[dict] = []
        self._server_lock = threading.Lock()
        self._tick = time.monotonic()  # letzter Fortschritt im Thread sessions
        self._feeding = False
        self._unanswered = 0

    # --- Ablauf ----------------------------------------------------------------------

    def start(self) -> None:
        self._serve(self.store.get()["app"]["lan"])
        self.store.subscribe(self._on_settings)
        self._thread = threading.Thread(target=self._sessions, name="sessions", daemon=True)
        self._thread.start()
        threading.Thread(target=self._load_voices, name="voices", daemon=True).start()
        if self.runtime.notice is not None:
            threading.Thread(target=self._announce_restart, name="notice", daemon=True).start()

    def _announce_restart(self) -> None:
        if not self._stop.wait(NOTICE_DELAY) and (text := self.runtime.take_notice()) is not None:
            self.runtime.voice_test(text)

    # --- Selbstprüfung -----------------------------------------------------------------

    def health(self) -> str | None:
        """Was nicht mehr arbeitet und nur ein Neustart behebt, sonst None."""
        if self._stop.is_set():
            return None
        if self._thread is not None and not self._unavailable:
            if not self._thread.is_alive():
                return "Die Verarbeitung der Sessions ist beendet"
            idle = time.monotonic() - max(self._tick, getattr(self._source, "last_loop", 0.0))
            if idle > (FEED_LIMIT if self._feeding else IDLE_LIMIT):
                return f"Die Verarbeitung der Telemetrie steht seit {idle:.0f} s"
        self._unanswered = 0 if self._answers() else self._unanswered + 1
        if self._unanswered >= 3:
            return "Das Dashboard antwortet nicht mehr"
        self.runtime.revive_voice()
        return None

    def forgive(self) -> None:
        """Der Rechner hat geschlafen: Wartezeiten zählen neu."""
        self._tick, self._unanswered = time.monotonic(), 0

    def _answers(self) -> bool:
        if self.runtime.server is None:  # startet gerade neu
            return True
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/live")
            return conn.getresponse().status == 200
        except (OSError, http.client.HTTPException):
            return False
        finally:
            conn.close()

    def quit(self) -> None:
        self._stop.set()
        if self._source is not None:
            self._source.stopping = True
        if self.tray is not None:
            self.tray.stop()

    def close(self) -> None:
        self.quit()
        if self._thread is not None:
            self._thread.join(5)
        self.store.unsubscribe(self._on_settings)
        with self._server_lock:
            self.runtime.close()

    def wait(self) -> None:
        """Ohne Tray (Linux): läuft bis Strg+C."""
        while not self._stop.wait(0.5):
            pass

    def _sessions(self) -> None:
        """Eine Session nach der anderen; Fehler beenden die App nicht."""
        while not self._stop.is_set():
            self._tick = time.monotonic()
            try:
                source = self._source = self.make_source()
            except RuntimeError as exc:  # hilft erst nach einem Neustart; Dashboard und Demo laufen weiter
                self._unavailable = True
                print(f"iRacing-Anbindung nicht verfügbar: {exc}")
                return
            try:
                while not self._stop.is_set() and not source.connect():
                    self._stop.wait(RETRY_S)
                    self._tick = time.monotonic()
                if self._stop.is_set():
                    return
                info = source.session_info()
                if info.track == "unbekannt":  # iRacing lädt noch
                    self._stop.wait(RETRY_S)
                    continue
                print(f"Verbunden: {info.track} | {info.car}")
                try:
                    self.runtime.begin(source)
                    for _ in self.runtime.feed(source):
                        self._tick, self._feeding = time.monotonic(), True
                        if self._stop.is_set():
                            break
                finally:
                    self._feeding = False
                    self.runtime.end()
                print("Session beendet")
            except Exception as exc:
                print(f"Session abgebrochen: {type(exc).__name__}: {exc}")
                traceback.print_exc()
                self._stop.wait(RETRY_S)
            finally:
                source.close()

    def _serve(self, lan: bool) -> None:
        with self._server_lock:
            if self._stop.is_set():
                return
            self.runtime.close_dashboard()
            try:
                server = self.runtime.open_dashboard("0.0.0.0" if lan else "127.0.0.1", self.port)
            except OSError as exc:
                if not lan:
                    raise
                print(f"Freigabe im Netzwerk nicht möglich: {exc}")
                server = self.runtime.open_dashboard("127.0.0.1", self.port)
            self.port = server.port
        print("Dashboard: " + " ".join(server.urls()))

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["app"]["lan"] != new["app"]["lan"]:  # nicht im Thread der Anfrage: der Server startet neu
            threading.Thread(target=self._serve, args=(new["app"]["lan"],), name="rebind", daemon=True).start()

    def _load_voices(self) -> None:
        try:
            self._voices = list_voices(self.runtime.voices_dir)
        except Exception as exc:
            print(f"Stimmen nicht lesbar: {exc}")

    # --- Tray ------------------------------------------------------------------------

    def browse(self, view: str = "live") -> None:
        webbrowser.open(f"http://127.0.0.1:{self.port}/#{view}")

    def status(self) -> tuple[str, str]:
        t = _TEXT[self.store.get()["voice"]["lang"]]
        info = self.runtime.info
        if info is not None:
            return "live", "myRaceEngineer – " + t["live"].format(track=info.track)
        if self.runtime.demo.running:
            return "demo", "myRaceEngineer – " + t["demo"]
        return "waiting", "myRaceEngineer – " + t["unavailable" if self._unavailable else "waiting"]

    def _set(self, section: str, key: str, value):
        return lambda: self.store.update({section: {key: value}})

    def _start_demo(self, track: str | None):
        def run() -> None:
            self.runtime.demo.start(track)
            self.browse()
        return run

    def menu(self) -> list[Item]:
        st = self.store.get()
        v, t = st["voice"], _TEXT[st["voice"]["lang"]]
        server, demo = self.runtime.server, self.runtime.demo
        voices = [Item(t["voice_auto"], self._set("voice", "name", ""), v["name"] == "", radio=True)]
        voices += [Item(x.get("label") or x["name"], self._set("voice", "name", x["name"]), v["name"] == x["name"], radio=True)
                   for x in self._voices if x["culture"].startswith(v["lang"])]
        levels = sorted({20, 40, 60, 80, 100, v["volume"]}, reverse=True)
        if demo.running:
            demo_item = Item(t["demo_stop"], demo.stop)
        else:
            tracks = [Item(" · ".join(x for x in (d["track"], d["config"], d["car"]) if x), self._start_demo(d["id"]))
                      for d in demo.tracks()]
            demo_item = Item(t["demo_menu"], enabled=self.runtime.info is None,
                             children=[*tracks, Item(t["invented"], self._start_demo(None))])
        urls = server.urls()[1:] if server is not None else []
        return [
            Item(self.status()[1].split(" – ", 1)[1], enabled=False),
            Item(t["dashboard"], self.browse, default=True),
            Item(t["settings"], lambda: self.browse("settings")),
            Item(),
            Item(t["mode"], children=[Item(t[f"m_{m}"], self._set("mode", "active", m), st["mode"]["active"] == m, radio=True)
                                      for m in MODES]),
            Item(t["voice"], self._set("voice", "enabled", not v["enabled"]), v["enabled"]),
            Item(t["voice_menu"], children=[*voices, Item(), Item(t["radio"], self._set("voice", "radio", not v["radio"]), v["radio"]),
                                            Item(t["test"], self.runtime.voice_test)]),
            Item(t["volume"], children=[Item(f"{n} %", self._set("voice", "volume", n), v["volume"] == n, radio=True)
                                        for n in levels]),
            Item(t["lang"], children=[Item(name, self._set("voice", "lang", code), v["lang"] == code, radio=True)
                                      for code, name in (("de", "Deutsch"), ("en", "English"))]),
            Item(),
            demo_item,
            Item(),
            Item(t["lan"], self._set("app", "lan", not st["app"]["lan"]), st["app"]["lan"]),
            *[Item(f"    {url}", enabled=False) for url in urls],
            Item(t["browser"], self._set("app", "open_browser", not st["app"]["open_browser"]), st["app"]["open_browser"]),
            Item(),
            Item(t["quit"], self.quit),
        ]


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/live", timeout=2) as res:
            return "available" in json.load(res)
    except (OSError, ValueError):
        return False


def _log_to_file(path: Path) -> None:
    """Ohne Konsole (pythonw) gehen Meldungen in data/app.log."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if path.is_file() and path.stat().st_size < LOG_MAX else "w"
    sys.stdout = sys.stderr = path.open(mode, encoding="utf-8", errors="replace", buffering=1)


def run(args: argparse.Namespace) -> int:
    data = home_dir() / "data"
    args.config = args.config or str(data / "settings.json")
    args.data_dir = args.data_dir or str(data / "sessions")
    log = Path(args.config).parent / "app.log"
    if watchdog.start_reason() is None:
        if _already_running(args.port):  # zweiter Start: nur das Dashboard zeigen
            print("myRaceEngineer läuft schon")
            if not args.no_browser:
                webbrowser.open(f"http://127.0.0.1:{args.port}/#live")
            return 0
        if not args.no_watchdog:
            return _supervise(args, log)
    if sys.stdout is None:
        _log_to_file(log)
    with devlog.captured():
        return _run(args)


def _supervise(args: argparse.Namespace, log: Path) -> int:
    """Diese Instanz wird zum Wächter; die Anwendung läuft in einem eigenen Prozess."""
    def command(restarted: bool) -> list[str]:
        quiet = ["--no-browser"] if args.no_browser or restarted else []  # die Seite verbindet sich von selbst
        return [sys.executable, "-m", "myraceengineer", "app", "--port", str(args.port), "--config", args.config,
                "--data-dir", args.data_dir, *quiet]

    supervisor = watchdog.Supervisor(command, log)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: supervisor.stop())
    return supervisor.run()


def _run(args: argparse.Namespace) -> int:
    from myraceengineer.cli import make_runtime
    from myraceengineer.settings import SettingsStore
    from myraceengineer.telemetry.iracing import IRacingSource

    store = SettingsStore(Path(args.config))
    runtime = make_runtime(args, store)
    reason = watchdog.start_reason()
    if reason in ("crash", "hang"):
        runtime.restarted_after(reason)
    app = App(runtime, IRacingSource, args.port)
    health = watchdog.Health(app.health, app.forgive, app.quit) if reason is not None else None
    wanted = False
    try:
        app.start()
        if health is not None:
            health.start()
            runtime.health = health
        app.tray = make_tray(app.status, app.menu, app.browse)
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: app.quit())
        if store.get()["app"]["open_browser"] and not args.no_browser:
            app.browse()
        if app.tray is not None:
            app.tray.run()
        else:
            app.wait()
        wanted = app._stop.is_set() or app.tray is not None
    finally:
        if health is not None:
            health.stop(wanted)
        app.close()
        print("Beendet.")
    return 0


def main() -> int:
    """Einstieg ohne Konsolenfenster (gui-scripts)."""
    from myraceengineer.cli import main as cli_main

    return cli_main(sys.argv[1:] or ["app"])
