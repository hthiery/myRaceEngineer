"""Kommandozeile: `mre live` zeigt Live-Daten an und zeichnet Runden auf."""

from __future__ import annotations

import argparse
import sys
import time
import webbrowser
from pathlib import Path

from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.voice import list_voices, make_speaker
from myraceengineer.recorder import SessionRecorder
from myraceengineer.telemetry.source import TelemetrySource

__all__ = ["LiveSession", "main"]


_STATUS_WIDTH = 100  # Zeilenbreite, damit \r alte Ausgaben vollständig überschreibt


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

        return SimulatedSource(laps=args.laps, realtime=not args.fast, seed=args.seed)
    from myraceengineer.telemetry.iracing import IRacingSource

    return IRacingSource()


def run_live(args: argparse.Namespace) -> int:
    source = _make_source(args)
    print("Warte auf iRacing …" if not args.sim else "Starte Simulator …", flush=True)
    while not source.connect():
        time.sleep(1.0)

    info = source.session_info()
    print(f"Verbunden: {info.track} | {info.car} | {info.session_type or ''}")
    recorder = None if args.no_record else SessionRecorder(Path(args.data_dir), info)
    if recorder:
        print(f"Aufzeichnung nach: {recorder.path}")

    engineer = None
    speaker = None
    if args.voice:
        speaker = make_speaker(args.speaker, lang=args.voice_lang, voice=args.voice_name, rate=args.voice_rate)
        engineer = RaceEngineer(
            speaker,
            lang=args.voice_lang,
            sectors=args.sectors,
            callouts=_parse_callouts(args.callouts),
            track_length_m=info.track_length_m,
        )
        print(f"Sprachansagen: {getattr(speaker, 'voice_name', args.speaker)} ({args.callouts})")
        engineer.greet()

    session = LiveSession(recorder, info=info, sectors=args.sectors, engineer=engineer)
    server = None
    if args.dashboard:
        from myraceengineer.dashboard import DashboardServer

        server = DashboardServer(Path(args.data_dir), port=args.port, live_snapshot=session.snapshot)
        server.start()
        print(f"Dashboard: {server.url}")
        if not args.no_browser:
            webbrowser.open(server.url + "#live")
    last_print = 0.0
    try:
        for s in source.samples():
            finished = session.process(s)
            if finished is not None:
                status = "gültig" if finished.valid else ("Box" if finished.pit else "unvollständig")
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
                )
                sys.stdout.write("\r" + status_line.ljust(_STATUS_WIDTH))
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        source.close()
        if server is not None:
            server.stop()
        if speaker is not None:
            speaker.close()
        print("\nBeendet.")
    return 0


def _parse_callouts(value: str) -> frozenset[str]:
    items = {v.strip() for v in value.split(",") if v.strip()}
    unknown = items - ALL_CALLOUTS
    if unknown:
        raise SystemExit(f"Unbekannte Ansagen: {', '.join(sorted(unknown))} (erlaubt: {', '.join(sorted(ALL_CALLOUTS))})")
    return frozenset(items)


def run_voices(args: argparse.Namespace) -> int:
    voices = list_voices()
    if not voices:
        print("Keine Windows-Stimmen gefunden.")
        return 1
    for v in voices:
        print(f"{v['name']:<32} {v['culture']:<8} {v['gender']}")
    return 0


def run_say(args: argparse.Namespace) -> int:
    speaker = make_speaker(args.speaker, lang=args.voice_lang, voice=args.voice_name, rate=args.voice_rate)
    speaker.say(" ".join(args.text))
    if hasattr(speaker, "wait_idle"):
        speaker.wait_idle()
    speaker.close()
    return 0


def _add_voice_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--voice-lang", choices=["de", "en"], default="de", help="Sprache der Ansagen")
    p.add_argument("--voice-name", default="", help="Teil des Stimmennamens, z. B. Hedda (siehe `mre voices`)")
    p.add_argument("--voice-rate", type=int, default=1, help="Sprechtempo -10..10")
    p.add_argument(
        "--speaker", choices=["auto", "windows", "print"], default="auto",
        help="auto = Windows-Stimme, sonst Konsole; print = nur in der Konsole ausgeben",
    )


def run_dashboard(args: argparse.Namespace) -> int:
    from myraceengineer.dashboard import DashboardServer

    server = DashboardServer(Path(args.data_dir), port=args.port)
    print(f"Dashboard: {server.url}  (Beenden mit Strg+C)")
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mre", description="myRaceEngineer – iRacing Telemetrie")
    sub = parser.add_subparsers(dest="command", required=True)

    live = sub.add_parser("live", help="Live-Anzeige und Aufzeichnung")
    live.add_argument("--sim", action="store_true", help="Simulator statt iRacing verwenden")
    live.add_argument("--laps", type=int, default=None, help="(Simulator) Anzahl Runden")
    live.add_argument("--fast", action="store_true", help="(Simulator) nicht in Echtzeit laufen")
    live.add_argument("--seed", type=int, default=None, help="(Simulator) Zufallsstartwert")
    live.add_argument("--no-record", action="store_true", help="nichts auf die Festplatte schreiben")
    live.add_argument("--data-dir", default="data/sessions", help="Zielordner für Aufzeichnungen")
    live.add_argument("--sectors", type=int, default=3, help="Anzahl Sektoren für die Live-Tabelle")
    live.add_argument("--dashboard", action="store_true", help="Web-Dashboard mit Live-Ansicht starten")
    live.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    live.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    live.add_argument("--voice", action="store_true", help="Sprachansagen des Renningenieurs einschalten")
    live.add_argument(
        "--callouts", default="sectors,laps,corners",
        help="Welche Ansagen, kommagetrennt: sectors, laps, corners",
    )
    _add_voice_options(live)
    live.set_defaults(func=run_live)

    voices = sub.add_parser("voices", help="Installierte Windows-Stimmen auflisten")
    voices.set_defaults(func=run_voices)

    say = sub.add_parser("say", help="Text zum Test sprechen lassen")
    say.add_argument("text", nargs="+", help="zu sprechender Text")
    _add_voice_options(say)
    say.set_defaults(func=run_say)

    dash = sub.add_parser("dashboard", help="Web-Dashboard für gespeicherte Sessions")
    dash.add_argument("--data-dir", default="data/sessions", help="Ordner mit Aufzeichnungen")
    dash.add_argument("--port", type=int, default=8765, help="Port des Dashboards")
    dash.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    dash.set_defaults(func=run_dashboard)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Δ/Umlaute auf alten Konsolen
    args = build_parser().parse_args(argv)
    return args.func(args)
