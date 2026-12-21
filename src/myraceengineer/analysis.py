"""Auswertung gespeicherter Runden: Sektorzeiten, Resampling über die Distanz, Rundenvergleich."""

from __future__ import annotations

import json
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

from myraceengineer.laps import Lap
from myraceengineer.recorder import load_lap

DEFAULT_SECTORS = 3

# Kanäle, die für Diagramme über die Distanz gemittelt werden
CHANNELS = ("speed_kmh", "throttle", "brake", "gear", "steering", "rpm")


def _monotonic_samples(lap: Lap) -> list:
    """Samples mit streng steigender Position (Ausreißer/Stillstand entfernt)."""
    out = []
    last = -1.0
    for s in lap.samples:
        if s.lap_dist_pct > last:
            out.append(s)
            last = s.lap_dist_pct
    return out


@dataclass
class LapTrace:
    """Eine Runde als Funktionen der Position (0..1): Zeit und Kanäle."""

    pct: list[float]
    time: list[float]
    channels: dict[str, list[float]]
    lap_time: float

    @classmethod
    def from_lap(cls, lap: Lap) -> LapTrace:
        if not lap.valid:
            raise ValueError("Nur vollständige, gültige Runden lassen sich auswerten")
        samples = _monotonic_samples(lap)
        start = lap.start_time if lap.start_time is not None else samples[0].session_time
        channels: dict[str, list[float]] = {name: [] for name in CHANNELS}
        for s in samples:
            channels["speed_kmh"].append(s.speed_kmh)
            channels["throttle"].append(s.throttle * 100)
            channels["brake"].append(s.brake * 100)
            channels["gear"].append(float(s.gear))
            channels["steering"].append(s.steering)
            channels["rpm"].append(s.rpm)
        return cls(
            pct=[s.lap_dist_pct for s in samples],
            time=[s.session_time - start for s in samples],
            channels=channels,
            lap_time=float(lap.lap_time),
        )

    def time_at(self, pct: float) -> float:
        """Interpolierte Rundenzeit an Position pct; 0 an der Linie, lap_time bei 1."""
        p, t = self.pct, self.time
        if pct <= p[0]:
            return t[0] * (pct / p[0]) if p[0] > 0 else t[0]
        if pct >= p[-1]:
            if p[-1] >= 1:
                return t[-1]
            return t[-1] + (self.lap_time - t[-1]) * (pct - p[-1]) / (1 - p[-1])
        i = bisect_left(p, pct)
        return _lerp(p[i - 1], p[i], t[i - 1], t[i], pct)

    def channel_at(self, name: str, pct: float) -> float:
        p, v = self.pct, self.channels[name]
        if pct <= p[0]:
            return v[0]
        if pct >= p[-1]:
            return v[-1]
        i = bisect_left(p, pct)
        return _lerp(p[i - 1], p[i], v[i - 1], v[i], pct)

    def sector_times(self, sectors: int = DEFAULT_SECTORS) -> list[float]:
        bounds = [i / sectors for i in range(sectors + 1)]
        marks = [0.0] + [self.time_at(b) for b in bounds[1:-1]] + [self.lap_time]
        return [b - a for a, b in zip(marks, marks[1:])]

    def resample(self, points: int = 500) -> dict[str, list[float]]:
        grid = [i / (points - 1) for i in range(points)]
        out: dict[str, list[float]] = {"pct": grid, "time": [self.time_at(x) for x in grid]}
        for name in CHANNELS:
            out[name] = [self.channel_at(name, x) for x in grid]
        return out


def _lerp(x0: float, x1: float, y0: float, y1: float, x: float) -> float:
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def compare(a: LapTrace, b: LapTrace, points: int = 500) -> dict[str, list[float]]:
    """Delta von b gegenüber a über die Runde (positiv = b langsamer)."""
    grid = [i / (points - 1) for i in range(points)]
    return {"pct": grid, "delta": [b.time_at(x) - a.time_at(x) for x in grid]}


class SessionStore:
    """Zugriff auf alle Sessions in einem Datenordner."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)

    def list_sessions(self) -> list[dict]:
        if not self.base_dir.is_dir():
            return []
        sessions = []
        for d in sorted(self.base_dir.iterdir(), reverse=True):
            meta_file = d / "session.json"
            if not meta_file.is_file():
                continue
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            sessions.append(
                {
                    "id": d.name,
                    "track": meta.get("track"),
                    "car": meta.get("car"),
                    "started": meta.get("started"),
                    "session_type": meta.get("session_type"),
                    "best_lap": meta.get("best_lap"),
                    "laps": len(meta.get("laps", [])),
                }
            )
        return sessions

    def session_dir(self, session_id: str) -> Path:
        """Nur echte Unterordner zulassen (kein Pfad-Trick über die URL)."""
        valid = {s["id"] for s in self.list_sessions()}
        if session_id not in valid:
            raise KeyError(session_id)
        return self.base_dir / session_id

    def load_lap(self, session_id: str, number: int) -> Lap:
        path = self.session_dir(session_id) / f"lap_{int(number):03d}.csv"
        if not path.is_file():
            raise KeyError(f"{session_id}/{number}")
        return load_lap(path)

    def trace(self, session_id: str, number: int) -> LapTrace:
        return LapTrace.from_lap(self.load_lap(session_id, number))

    def session_detail(self, session_id: str, sectors: int = DEFAULT_SECTORS) -> dict:
        d = self.session_dir(session_id)
        meta = json.loads((d / "session.json").read_text(encoding="utf-8"))
        laps = []
        for entry in meta.get("laps", []):
            row = dict(entry)
            row["sectors"] = None
            if entry.get("valid"):
                row["sectors"] = self.trace(session_id, entry["number"]).sector_times(sectors)
            laps.append(row)
        return {"id": session_id, **{k: v for k, v in meta.items() if k != "laps"}, **sector_summary(laps, sectors)}


def sector_summary(laps: list[dict], sectors: int = DEFAULT_SECTORS) -> dict:
    """Beste Sektoren und theoretische Bestzeit aus einer Liste von Runden mit 'sectors'."""
    best: list[float | None] = [None] * sectors
    for lap in laps:
        for i, t in enumerate(lap.get("sectors") or []):
            if best[i] is None or t < best[i]:
                best[i] = t
    theoretical = sum(best) if laps and all(b is not None for b in best) else None
    return {"sector_count": sectors, "laps": laps, "best_sectors": best, "theoretical_best": theoretical}
