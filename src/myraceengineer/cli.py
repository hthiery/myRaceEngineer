"""Kommandozeile: `mre live` zeigt Live-Daten an und zeichnet Runden auf."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from myraceengineer.laps import Lap, LapDetector, ReferenceLap
from myraceengineer.recorder import SessionRecorder
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.telemetry.source import TelemetrySource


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


class LiveSession:
    """Verarbeitet den Sample-Strom: Runden erkennen, speichern, Delta zur Bestzeit."""

    def __init__(self, recorder: SessionRecorder | None = None) -> None:
        self.detector = LapDetector()
        self.recorder = recorder
        self.best: ReferenceLap | None = None
        self.last_lap: Lap | None = None
        self.delta: float | None = None

    def process(self, s: TelemetrySample) -> Lap | None:
        finished = self.detector.feed(s)
        if finished is not None:
            self.last_lap = finished
            if self.recorder is not None and len(finished.samples) > 1:
                self.recorder.save_lap(finished)
            if finished.valid and (self.best is None or finished.lap_time < self.best.lap_time):
                self.best = ReferenceLap(finished)
        elapsed = self.detector.elapsed(s)
        self.delta = self.best.delta(s.lap_dist_pct, elapsed) if self.best and elapsed is not None else None
        return finished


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

    session = LiveSession(recorder)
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
    live.set_defaults(func=run_live)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Δ/Umlaute auf alten Konsolen
    args = build_parser().parse_args(argv)
    return args.func(args)
