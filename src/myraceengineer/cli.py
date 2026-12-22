"""Kommandozeile: `mre live` zeigt Live-Daten an und zeichnet Runden auf."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

from myraceengineer.analysis import SessionStore
from myraceengineer.buttons import ACTIONS, make_watcher
from myraceengineer.controller import LiveController
from myraceengineer.demo import DemoRunner
from myraceengineer.engineer import ALL_CALLOUTS
from myraceengineer.feed import feed, make_engineer
from myraceengineer.garage61 import Garage61Service
from myraceengineer.imports import ImportStore
from myraceengineer.live import LiveSession
from myraceengineer.voice import list_voices, make_speaker
from myraceengineer.voice.speaker import NullSpeaker
from myraceengineer.recorder import SessionRecorder
from myraceengineer.settings import MODE_NAMES, MODES, SettingsError, SettingsStore
from myraceengineer.telemetry.source import TelemetrySource

__all__ = ["LiveSession", "main"]


_STATUS_WIDTH = 115  # Zeilenbreite, damit \r alte Ausgaben vollständig überschreibt


def fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return "--:--.---"
    minutes, sec = divmod(seconds, 60)
    return f"{int(minutes)}:{sec:06.3f}"


def fmt_delta(delta: float | None) -> str:
    if delta is None:
        return "  ---  "
    return f"{delta:+.3f}"


def _make_source(args: argparse.Namespace) -> TelemetrySource:
    if args.sim:
        from myraceengineer.telemetry.simulated import SimulatedSource

        return SimulatedSource(
            laps=args.laps, realtime=not args.fast, seed=args.seed, fuel=args.sim_fuel,
            race_seconds=args.sim_minutes * 60 if args.sim_minutes else None,
            incident_rate=args.sim_incidents, session_type=args.sim_session, opponents=args.sim_opponents,
        )
    from myraceengineer.telemetry.iracing import IRacingSource

    return IRacingSource()


def _load_settings(args: argparse.Namespace) -> SettingsStore:
    """Einstellungen aus der Datei laden; Kommandozeilen-Optionen gelten nur für diesen Lauf."""
    store = SettingsStore(Path(args.config) if args.config else None)
    overrides: dict = {"voice": {}, "engineer": {}, "mode": {}}
    if getattr(args, "voice", False):
        overrides["voice"]["enabled"] = True
    for attr, key in (("voice_lang", "lang"), ("voice_name", "name"), ("voice_rate", "rate")):
        if getattr(args, attr, None) is not None:
            overrides["voice"][key] = getattr(args, attr)
    if getattr(args, "callouts", None) is not None:
        overrides["voice"]["callouts"] = sorted(_parse_callouts(args.callouts))
    if getattr(args, "sectors", None) is not None:
        overrides["engineer"]["sectors"] = args.sectors
    if getattr(args, "mode", None) is not None:
        overrides["mode"] = {"active": args.mode}
    overrides = {k: v for k, v in overrides.items() if v}
    if overrides:
        try:
            store.update(overrides, persist=False)
        except SettingsError as exc:
            raise SystemExit(str(exc)) from None
    return store


def _speaker_factory(args: argparse.Namespace):
    kind = getattr(args, "speaker", None) or "auto"
    return lambda v: make_speaker(kind, lang=v["lang"], voice=v["name"], rate=v["rate"], volume=v["volume"],
                                  radio=v["radio"], piper_dir=_voices_dir(args))


def _voices_dir(args: argparse.Namespace) -> Path:
    """Ordner mit Piper-Stimmen, neben der Einstellungsdatei."""
    return Path(getattr(args, "config", None) or _CONFIG).parent / "voices"


def _garage61(store: SettingsStore, args: argparse.Namespace) -> Garage61Service:
    cache = Path(args.config).parent / "garage61" if args.config else None
    imports = ImportStore(Path(args.data_dir).parent / "imports")
    return Garage61Service(lambda: store.get()["garage61"]["token"], cache_dir=cache, imports=imports)


def _voice_tester(store: SettingsStore, factory, current_speaker=lambda: None):
    """Testansage: über die laufende Stimme, sonst mit einer kurzlebigen eigenen."""
    def test(text: str | None) -> None:
        v = store.get()["voice"]
        text = text or ("Funkcheck." if v["lang"] == "de" else "Radio check.")
        speaker = current_speaker()
        if speaker is not None and not isinstance(speaker, NullSpeaker):
            speaker.say(text, priority=3)
            return

        def run() -> None:
            tmp = factory(v)
            try:
                tmp.say(text, priority=3)
                if hasattr(tmp, "wait_idle"):
                    tmp.wait_idle()
            finally:
                tmp.close()

        threading.Thread(target=run, name="voice-test", daemon=True).start()
    return test


def _start_dashboard(args: argparse.Namespace, store: SettingsStore, garage61: Garage61Service,
                     live_snapshot=None, voice_test=None, briefing=None, demo=None,
                     ask_corner=None, buttons=None, live_fast=None, live_access=None):
    from myraceengineer.dashboard import DashboardServer

    server = DashboardServer(
        Path(args.data_dir), host=args.host, port=args.port, live_snapshot=live_snapshot,
        settings=store, garage61=garage61, voices=lambda: list_voices(_voices_dir(args)), voice_test=voice_test, briefing=briefing,
        demo=demo, ask_corner=ask_corner, buttons=buttons, live_fast=live_fast,
        live_access=live_access,
    )
    _print_dashboard_urls(server)
    return server


def _print_dashboard_urls(server) -> None:
    urls = server.urls()
    print(f"Dashboard: {urls[0]}")
    for url in urls[1:]:
        print(f"           {url}  (im Netzwerk)")
    if server.public:
        print("Hinweis: Das Dashboard ist ohne Passwort für alle Geräte im Netzwerk erreichbar.")


def run_live(args: argparse.Namespace) -> int:
    store = _load_settings(args)
    factory = _speaker_factory(args)
    garage61 = _garage61(store, args)
    source = _make_source(args)
    holder: dict = {}
    demo = DemoRunner(store, factory, sessions=SessionStore(Path(args.data_dir)))  # per Knopf im Dashboard, solange iRacing nicht läuft
    server = None

    def active_controller() -> LiveController | None:
        return holder.get("controller") or demo.controller

    def ask_corner() -> str | None:
        controller = active_controller()
        return controller.ask_next_corner() if controller is not None else None

    def on_button(action: str) -> None:
        controller = active_controller()
        if controller is not None:
            controller.on_button(action)

    def bindings() -> dict[str, str]:
        engineer = store.get()["engineer"]
        return {action: engineer[key] for action, key in ACTIONS.items()}

    buttons = make_watcher(bindings, on_button)
    if buttons is not None:
        buttons.start()
    if args.dashboard:
        # Dashboard sofort starten; bis zur Verbindung zeigt die Live-Ansicht "Warte auf Telemetrie".
        def snapshot() -> dict:
            if "session" not in holder:
                return {**demo.snapshot(), "demo": demo.status()}
            return {**holder["session"].snapshot(), **holder["controller"].status(), "demo": demo.status()}

        def fast_snapshot() -> dict:
            return (holder["session"] if "session" in holder else demo).fast_snapshot()

        def repeat_briefing() -> str | None:
            controller = active_controller()
            return controller.repeat_briefing() if controller is not None else None

        server = _start_dashboard(
            args, store, garage61, snapshot,
            voice_test=_voice_tester(store, factory, lambda: getattr(active_controller(), "speaker", None)),
            briefing=repeat_briefing, demo=demo, ask_corner=ask_corner, buttons=buttons,
            live_fast=fast_snapshot,
            live_access=lambda: (holder["session"], holder["controller"]) if "session" in holder else None,
        )
        server.start()
        if not args.no_browser:
            webbrowser.open(server.url + "#live")

    print("Warte auf iRacing …" if not args.sim else "Starte Simulator …", flush=True)
    try:
        while not source.connect():
            time.sleep(1.0)
    except KeyboardInterrupt:
        demo.block()
        if server is not None:
            server.stop()
        print("\nBeendet.")
        return 0
    demo.block()  # echte Telemetrie hat Vorrang

    info = source.session_info()
    print(f"Verbunden: {info.track} | {info.car} | {info.session_type or ''}")
    recorder = None if args.no_record else SessionRecorder(Path(args.data_dir), info)
    if recorder:
        print(f"Aufzeichnung nach: {recorder.path}")

    settings = store.get()
    # Der Ingenieur läuft immer mit; ohne Sprachausgabe spricht er in einen NullSpeaker und
    # kann über die Einstellungsseite jederzeit eingeschaltet werden.
    engineer = make_engineer(settings, info)
    session = LiveSession(recorder, info=info, sectors=settings["engineer"]["sectors"], engineer=engineer)

    controller = LiveController(store, session, engineer, info, factory, garage61,
                                history=SessionStore(Path(args.data_dir)))
    controller.start()
    holder["controller"] = controller
    holder["session"] = session
    if settings["voice"]["enabled"]:
        callouts = ",".join(c for c in ("sectors", "laps", "corners", "fuel", "incidents", "gaps", "briefing") if c in engineer.callouts)
        print(f"Sprachansagen: {getattr(controller.speaker, 'voice_name', None) or args.speaker} ({callouts})")
        engineer.greet()
    auto = " (automatisch nach Sessionart)" if settings["mode"]["active"] == "auto" else ""
    print(f"Modus: {MODE_NAMES[controller.mode]}{auto}")
    if settings["garage61"]["reference"] == "garage61":
        print("Garage61-Referenz wird geladen …")
    last_print = 0.0
    try:
        for s, finished in feed(source, session, controller):
            if finished is not None:
                if finished.valid:
                    status = "gültig"
                elif finished.incidents:
                    status = f"Incident {finished.incidents}x"
                else:
                    status = "Box" if finished.pit else "unvollständig"
                best = session.best.lap_time if session.best else None
                line = (
                    f"Runde {finished.number:3d}: {fmt_time(finished.lap_time)} ({status})"
                    f"   Bestzeit: {fmt_time(best)}"
                )
                print("\r" + line.ljust(_STATUS_WIDTH))
            now = time.monotonic()
            if now - last_print >= 0.2:
                last_print = now
                elapsed = session.detector.elapsed(s)
                status_line = (
                    f"L{s.lap:3d} {s.lap_dist_pct * 100:5.1f}%  {fmt_time(elapsed)}  "
                    f"Δ {fmt_delta(session.delta)}  {s.speed_kmh:5.1f} km/h  G{s.gear}  "
                    f"Gas {s.throttle * 100:3.0f}%  Bremse {s.brake * 100:3.0f}%"
                    + (f"  Sprit {s.fuel_level:4.1f} l" if s.fuel_level is not None else "")
                )
                sys.stdout.write("\r" + status_line.ljust(_STATUS_WIDTH))
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        source.close()
        if server is not None:
            server.stop()
        controller.close()
        print("\nBeendet.")
    return 0


def _parse_callouts(value: str) -> frozenset[str]:
    items = {v.strip() for v in value.split(",") if v.strip()}
    unknown = items - ALL_CALLOUTS
    if unknown:
        raise SystemExit(f"Unbekannte Ansagen: {', '.join(sorted(unknown))} (erlaubt: {', '.join(sorted(ALL_CALLOUTS))})")
    return frozenset(items)


def run_voices(args: argparse.Namespace) -> int:
    voices = list_voices(_voices_dir(args))
    if not voices:
        print("Keine Stimmen gefunden.")
        return 1
    for v in voices:
        print(f"{v['name']:<32} {v['culture']:<8} {v['gender']}")
    return 0


def run_say(args: argparse.Namespace) -> int:
    speaker = make_speaker(args.speaker, lang=args.voice_lang, voice=args.voice_name, rate=args.voice_rate,
                           piper_dir=_voices_dir(args))
    speaker.say(" ".join(args.text))
    if hasattr(speaker, "wait_idle"):
        speaker.wait_idle()
    speaker.close()
    return 0


def _add_voice_options(p: argparse.ArgumentParser, defaults: bool = True) -> None:
    # Bei `mre live` sind die Standardwerte None: dann gelten die gespeicherten Einstellungen.
    p.add_argument("--voice-lang", choices=["de", "en"], default="de" if defaults else None, help="Sprache der Ansagen")
    p.add_argument("--voice-name", default="" if defaults else None,
                   help="Teil des Stimmennamens, z. B. Hedda (siehe `mre voices`)")
    p.add_argument("--voice-rate", type=int, default=1 if defaults else None, help="Sprechtempo -10..10")
    p.add_argument(
        "--speaker", choices=["auto", "windows", "print"], default="auto",
        help="auto = Piper-Stimme, sonst Windows, sonst Konsole; windows = nur Windows-Stimmen; print = nur in der Konsole ausgeben",
    )


def run_dashboard(args: argparse.Namespace) -> int:
    store = _load_settings(args)
    server = _start_dashboard(args, store, _garage61(store, args),
                              voice_test=_voice_tester(store, _speaker_factory(args)))
    print("Beenden mit Strg+C")
    if not args.no_browser:
        webbrowser.open(server.url + "#analysis")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.server_close()
        print("\nBeendet.")
    return 0


_CONFIG = "data/settings.json"
_CONFIG_HELP = "Einstellungsdatei (wird von der Einstellungsseite geschrieben)"

_HOST_HELP = (
    "Adresse des Dashboards: 127.0.0.1 = nur dieser Rechner (Standard), "
    "0.0.0.0 = alle Netzwerkschnittstellen, oder eine bestimmte IP dieses Rechners"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mre", description="myRaceEngineer – iRacing Telemetrie")
    sub = parser.add_subparsers(dest="command", required=True)

    live = sub.add_parser("live", help="Live-Anzeige und Aufzeichnung")
    live.add_argument("--sim", action="store_true", help="Simulator statt iRacing verwenden")
    live.add_argument("--laps", type=int, default=None, help="(Simulator) Anzahl Runden")
    live.add_argument("--fast", action="store_true", help="(Simulator) nicht in Echtzeit laufen")
    live.add_argument("--seed", type=int, default=None, help="(Simulator) Zufallsstartwert")
    live.add_argument("--sim-fuel", type=float, default=60.0, help="(Simulator) Liter im Tank zu Beginn")
    live.add_argument("--sim-minutes", type=float, default=None, help="(Simulator) Session-Dauer in Minuten")
    live.add_argument("--sim-incidents", type=float, default=0.0,
                      help="(Simulator) Wahrscheinlichkeit pro Runde für einen Incident, 0..1")
    live.add_argument("--sim-session", default="Practice", help="(Simulator) Sessionart, z. B. Race")
    live.add_argument("--sim-opponents", type=int, default=0, help="(Simulator) Anzahl Gegner auf der Strecke")
    live.add_argument("--no-record", action="store_true", help="nichts auf die Festplatte schreiben")
    live.add_argument("--data-dir", default="data/sessions", help="Zielordner für Aufzeichnungen")
    live.add_argument("--sectors", type=int, default=None,
                      help="Anzahl Sektoren (Standard: Einstellungen, sonst 3)")
    live.add_argument("--dashboard", action="store_true", help="Web-Dashboard mit Live-Ansicht starten")
    live.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    live.add_argument("--host", default="127.0.0.1", help=_HOST_HELP)
    live.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    live.add_argument("--voice", action="store_true", help="Sprachansagen des Renningenieurs einschalten")
    live.add_argument(
        "--callouts", default=None,
        help="Welche Ansagen, im Training, kommagetrennt: sectors, laps, fuel, incidents, gaps (Standard: Einstellungen)",
    )
    live.add_argument("--config", default=_CONFIG, help=_CONFIG_HELP)
    live.add_argument(
        "--mode", choices=MODES, default=None,
        help="Training (Zeiten), Coaching (Kurven-Tipps zur Referenz) oder Rennen (wenige Ansagen); auto = nach iRacing-Sessionart",
    )
    _add_voice_options(live, defaults=False)
    live.set_defaults(func=run_live)

    voices = sub.add_parser("voices", help="Verfügbare Stimmen auflisten")
    voices.set_defaults(func=run_voices)

    say = sub.add_parser("say", help="Text zum Test sprechen lassen")
    say.add_argument("text", nargs="+", help="zu sprechender Text")
    _add_voice_options(say)
    say.set_defaults(func=run_say)

    dash = sub.add_parser("dashboard", help="Web-Dashboard für gespeicherte Sessions")
    dash.add_argument("--data-dir", default="data/sessions", help="Ordner mit Aufzeichnungen")
    dash.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    dash.add_argument("--host", default="127.0.0.1", help=_HOST_HELP)
    dash.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    dash.add_argument("--config", default=_CONFIG, help=_CONFIG_HELP)
    dash.set_defaults(func=run_dashboard)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Δ/Umlaute auf alten Konsolen
    args = build_parser().parse_args(argv)
    return args.func(args)
