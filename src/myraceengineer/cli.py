"""Kommandozeile: `mre` startet die Tray-Anwendung, `mre live` begleitet eine Session in der Konsole."""

from __future__ import annotations

import argparse
import sys
import time
import webbrowser

from myraceengineer import folders
from myraceengineer.controller import LiveController
from myraceengineer.engineer import ALL_CALLOUTS
from myraceengineer.garage61 import Garage61Service
from myraceengineer.imports import ImportStore
from myraceengineer.live import LiveSession
from myraceengineer.voice import list_voices, make_speaker
from myraceengineer.runtime import Runtime, voice_tester
from myraceengineer.settings import CALLOUT_KINDS, MODE_NAMES, MODES, SettingsError, SettingsStore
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
            rain=args.sim_rain,
        )
    from myraceengineer.telemetry.iracing import IRacingSource

    try:
        return IRacingSource()
    except RuntimeError as exc:
        raise SystemExit(f"{exc} – ohne iRacing: mre live --sim") from None


def _folders(args: argparse.Namespace) -> folders.Folders:
    """Ordner dieses Aufrufs, einmal bestimmt."""
    if getattr(args, "folders", None) is None:
        args.folders = folders.resolve(getattr(args, "config", None) or None, getattr(args, "data_dir", None) or None)
    return args.folders


def _load_settings(args: argparse.Namespace) -> SettingsStore:
    """Einstellungen aus der Datei laden; Kommandozeilen-Optionen gelten nur für diesen Lauf."""
    store = SettingsStore(_folders(args).settings)
    overrides: dict = {"voice": {}, "engineer": {}, "mode": {}}
    if getattr(args, "voice", None) is not None:
        overrides["voice"]["enabled"] = args.voice
    for attr, key in (("voice_lang", "lang"), ("voice_name", "name"), ("voice_rate", "rate")):
        if getattr(args, attr, None) is not None:
            overrides["voice"][key] = getattr(args, attr)
    if getattr(args, "callouts", None) is not None:
        overrides["callouts"] = {"training": sorted(_parse_callouts(args.callouts))}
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
                                  radio=v["radio"], piper_dir=_folders(args).voices)


def _garage61(store: SettingsStore, args: argparse.Namespace) -> Garage61Service:
    found = _folders(args)
    return Garage61Service(lambda: store.get()["garage61"]["token"], cache_dir=found.garage61, imports=ImportStore(found.imports))


def make_runtime(args: argparse.Namespace, store: SettingsStore) -> Runtime:
    found = _folders(args)
    return Runtime(store, _speaker_factory(args), _garage61(store, args), found.sessions, found.voices,
                   record=not getattr(args, "no_record", False), log=found.log, speech_dir=found.speech)


def _print_dashboard_urls(server) -> None:
    urls = server.urls()
    print(f"Dashboard: {urls[0]}")
    for url in urls[1:]:
        print(f"           {url}  (im Netzwerk)")
    if server.public:
        print("Hinweis: Das Dashboard ist ohne Passwort für alle Geräte im Netzwerk erreichbar.")


def run_live(args: argparse.Namespace) -> int:
    """Eine Session in der Konsole begleiten; endet, wenn iRacing die Session beendet."""
    runtime = make_runtime(args, _load_settings(args))
    source = _make_source(args)
    try:
        if args.dashboard:
            server = runtime.open_dashboard(args.host, args.port)
            _print_dashboard_urls(server)
            if not args.no_browser:
                webbrowser.open(server.url + "#live")
        print("Warte auf iRacing …" if not args.sim else "Starte Simulator …", flush=True)
        while not source.connect():
            time.sleep(1.0)
        session, controller = runtime.begin(source)
        _print_session(runtime, controller, args.speaker)
        _show_live(runtime.feed(source), session)
    except KeyboardInterrupt:
        pass
    finally:
        source.close()
        runtime.close()
        print("\nBeendet.")
    return 0


def _print_session(runtime: Runtime, controller: LiveController, speaker_kind: str) -> None:
    info, settings = controller.info, runtime.store.get()
    print(f"Verbunden: {info.track} | {info.car} | {info.session_type or ''}")
    if runtime.recorder:
        print(f"Aufzeichnung nach: {runtime.recorder.path}")
    if settings["voice"]["enabled"]:
        callouts = ",".join(c for c in CALLOUT_KINDS if c in controller.engineer.callouts)
        print(f"Sprachansagen: {getattr(controller.speaker, 'voice_name', None) or speaker_kind} ({callouts})")
    auto = " (automatisch nach Sessionart)" if settings["mode"]["active"] == "auto" else ""
    print(f"Modus: {MODE_NAMES[controller.mode]}{auto}")
    if settings["garage61"]["reference"] == "garage61":
        print("Garage61-Referenz wird geladen …")


def _show_live(stream, session: LiveSession) -> None:
    """Runden und eine laufende Statuszeile in der Konsole."""
    last_print = 0.0
    for s, finished in stream:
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


def run_app(args: argparse.Namespace) -> int:
    from myraceengineer.app import run

    return run(args)


def _parse_callouts(value: str) -> frozenset[str]:
    items = {v.strip() for v in value.split(",") if v.strip()}
    unknown = items - ALL_CALLOUTS
    if unknown:
        raise SystemExit(f"Unbekannte Ansagen: {', '.join(sorted(unknown))} (erlaubt: {', '.join(sorted(ALL_CALLOUTS))})")
    return frozenset(items)


def run_voices(args: argparse.Namespace) -> int:
    voices = list_voices(_folders(args).voices)
    if not voices:
        print("Keine Stimmen gefunden.")
        return 1
    for v in voices:
        print(f"{v['name']:<32} {v['culture']:<8} {v['gender']}")
    return 0


def run_say(args: argparse.Namespace) -> int:
    speaker = make_speaker(args.speaker, lang=args.voice_lang, voice=args.voice_name, rate=args.voice_rate,
                           piper_dir=_folders(args).voices)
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
        help="auto = Piper-Stimme, sonst Windows bzw. eSpeak NG (Linux), sonst Konsole; windows = nur Windows-Stimmen; print = nur in der Konsole ausgeben",
    )


def run_dashboard(args: argparse.Namespace) -> int:
    store = _load_settings(args)
    from myraceengineer.dashboard import DashboardServer

    server = DashboardServer(
        _folders(args).sessions, host=args.host, port=args.port, settings=store, garage61=_garage61(store, args),
        voices=lambda: list_voices(_folders(args).voices), voice_test=voice_tester(store, _speaker_factory(args)))
    _print_dashboard_urls(server)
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


_CONFIG_HELP = "Einstellungsdatei (wird von der Einstellungsseite geschrieben; Standard: Datenordner)"

_HOST_HELP = (
    "Adresse des Dashboards: 127.0.0.1 = nur dieser Rechner (Standard), "
    "0.0.0.0 = alle Netzwerkschnittstellen, oder eine bestimmte IP dieses Rechners"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mre", description="myRaceEngineer – iRacing Telemetrie")
    sub = parser.add_subparsers(dest="command")

    app = sub.add_parser("app", help="Tray-Anwendung (Standard ohne Befehl): läuft im Hintergrund, Anzeige im Browser")
    app.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    app.add_argument("--no-browser", action="store_true", help="Browser nicht öffnen")
    app.add_argument("--data-dir", default=None, help="Ordner mit Aufzeichnungen")
    app.add_argument("--config", default=None, help=_CONFIG_HELP)
    app.add_argument("--no-watchdog", action="store_true", help="ohne Wächter: nach einem Fehler nicht neu starten")
    app.set_defaults(func=run_app)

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
    live.add_argument("--sim-rain", action="store_true", help="(Simulator) nach zwei Minuten ein Regenschauer")
    live.add_argument("--no-record", action="store_true", help="nichts auf die Festplatte schreiben")
    live.add_argument("--data-dir", default=None, help="Zielordner für Aufzeichnungen (Standard: Datenordner)")
    live.add_argument("--sectors", type=int, default=None,
                      help="Anzahl gleich langer Sektoren, falls iRacing keine meldet (Standard: Einstellungen, sonst 3)")
    live.add_argument("--dashboard", action="store_true", help="Web-Dashboard mit Live-Ansicht starten")
    live.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    live.add_argument("--host", default="127.0.0.1", help=_HOST_HELP)
    live.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    live.add_argument("--voice", action=argparse.BooleanOptionalAction, default=None,
                      help="Sprachansagen des Renningenieurs ein/aus (Standard: Einstellungen, sonst an)")
    live.add_argument(
        "--callouts", default=None,
        help="Welche Ansagen, im Training, kommagetrennt: sectors, laps, fuel, incidents, gaps, weather (Standard: Einstellungen)",
    )
    live.add_argument("--config", default=None, help=_CONFIG_HELP)
    live.add_argument(
        "--mode", choices=MODES, default=None,
        help="Training (Zeiten), Qualifying, Rennen (wenige Ansagen) oder Coaching (Kurven-Tipps zur Referenz); auto = nach iRacing-Sessionart",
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
    dash.add_argument("--data-dir", default=None, help="Ordner mit Aufzeichnungen (Standard: Datenordner)")
    dash.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    dash.add_argument("--host", default="127.0.0.1", help=_HOST_HELP)
    dash.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    dash.add_argument("--config", default=None, help=_CONFIG_HELP)
    dash.set_defaults(func=run_dashboard)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Δ/Umlaute auf alten Konsolen
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv or ["app"])
    return args.func(args)
