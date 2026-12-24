"""Andere Fahrer der laufenden Session: Zeitenliste und mitgeschriebene Runden.

iRacing liefert von fremden Autos die Position auf der Runde, aber weder Geschwindigkeit noch Pedale.
Aus Position und Zeit entsteht eine Referenzrunde: Zeiten sind genau, das Tempo ist abgeleitet, der
Bremspunkt aus der Verzögerung geschätzt, zum Gas gibt es nichts.

Alles bleibt im Arbeitsspeicher. Auf die Festplatte kommt eine Runde nur, wenn der Nutzer sie im
Dashboard ausdrücklich speichert (`ImportStore.add_recorded`).

Behalten wird je Auto die schnellste saubere Runde: durchgehend gemessen, ohne Box, ohne Verlassen der
Strecke und von iRacing mit einer passenden Rundenzeit bestätigt.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

from myraceengineer import friends
from myraceengineer.laps import Lap
from myraceengineer.telemetry.models import TelemetrySample

OFF_TRACK, IN_PIT_STALL, APPROACHING_PITS, ON_TRACK = 0, 1, 2, 3  # CarIdxTrackSurface
MAX_STEP = 0.01  # Anteil der Runde zwischen zwei Messpunkten; mehr ist ein Sprung
CONFIRM_S = 6.0  # so lange auf die offizielle Rundenzeit warten
MAX_TIME_DIFF = 0.1  # s zwischen gemessener und offizieller Zeit
SPEED_WINDOW_S = 0.1  # halbe Fensterbreite beim Ableiten
BRAKE_DECEL = 7.0  # m/s², ab hier wird gebremst und nicht nur gerollt
BRAKE_SHIFT_M = 7.0  # die Verzögerung wird so viel später sichtbar als der Bremsdruck


@dataclass
class RivalLap:
    lap_time: float
    times: list[float]  # s seit der Ziellinie
    pcts: list[float]  # 0..1


@dataclass
class _Car:
    times: list[float] = field(default_factory=list)
    pcts: list[float] = field(default_factory=list)
    start: float | None = None  # Zeitpunkt der letzten Linienüberfahrt
    clean: bool = False
    last_official: float | None = None
    pending: tuple[float, float, list[float], list[float]] | None = None  # fertig um, Zeit, Punkte
    best: RivalLap | None = None
    saved_id: str | None = None


class RivalTracker:
    """Wird aus der Telemetrie-Schleife gefüttert und vom Dashboard gelesen."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cars: dict[int, _Car] = {}
        self._drivers: dict[int, dict] = {}

    # --- Eingang ------------------------------------------------------------------------

    def set_drivers(self, drivers: list[dict]) -> None:
        """Zeitenliste: je Fahrer idx, user_id, name, car, … ; ein neuer Fahrer im Auto fängt neu an."""
        with self._lock:
            new = {d["idx"]: d for d in drivers}
            for idx, d in new.items():
                old = self._drivers.get(idx)
                if old is not None and old.get("user_id") != d.get("user_id"):
                    self._cars.pop(idx, None)
            self._drivers = new

    def update(self, t: float, pcts: Sequence[float], surfaces: Sequence[int], last_times: Sequence[float]) -> None:
        with self._lock:
            for idx, d in self._drivers.items():
                if not d.get("me") and idx < len(pcts):
                    self._feed(self._cars.setdefault(idx, _Car()), t, pcts[idx], surfaces[idx], last_times[idx])

    def _feed(self, car: _Car, t: float, pct: float, surface: int, official: float) -> None:
        self._confirm(car, t, official)
        if pct < 0 or surface < 0 or (car.times and t < car.times[-1]):  # nicht in der Welt, neue Session
            car.times, car.pcts, car.start, car.clean = [], [], None, False
            return
        if car.pcts:
            prev_t, prev = car.times[-1], car.pcts[-1]
            if prev > 1 - MAX_STEP and pct < MAX_STEP:
                crossing = prev_t + (t - prev_t) * (1 - prev) / (1 - prev + pct)
                if car.clean and car.start is not None:
                    car.pending = (t, crossing - car.start, [x - car.start for x in car.times], car.pcts)
                car.times, car.pcts, car.start, car.clean = [], [], crossing, True
            elif pct == prev:
                return
            elif not 0 < pct - prev <= MAX_STEP:
                car.clean = False
                if pct < prev:
                    car.times, car.pcts = [], []
        if surface != ON_TRACK:
            car.clean = False
        car.times.append(t)
        car.pcts.append(pct)

    @staticmethod
    def _confirm(car: _Car, t: float, official: float) -> None:
        """Die offizielle Zeit kommt kurz nach der Linie; ohne sie zählt die Runde nicht."""
        fresh = official != car.last_official
        car.last_official = official
        if car.pending is None:
            return
        done, measured, times, pcts = car.pending
        if fresh and official > 0 and abs(official - measured) <= MAX_TIME_DIFF:
            car.pending = None
            if car.best is None or official < car.best.lap_time:
                scale = official / measured
                car.best, car.saved_id = RivalLap(official, [x * scale for x in times], pcts), None
        elif t - done > CONFIRM_S or t < done:
            car.pending = None

    # --- Ausgang ------------------------------------------------------------------------

    def rows(self, known: list[dict] | None = None) -> list[dict]:
        """Zeitenliste fürs Dashboard, schnellste zuerst; mit `known` (Freundesliste) auch, wer dazugehört."""
        with self._lock:
            rows = []
            for idx, d in self._drivers.items():
                car = self._cars.get(idx)
                best = car.best if car else None
                rows.append({**{k: v for k, v in d.items() if k != "user_id"},
                             "recorded": best.lap_time if best else None, "saved_id": car.saved_id if car else None})
                if known is not None and not d.get("me"):
                    friend = friends.find(known, d)
                    rows[-1]["friend"] = None if friend is None else "team" if friend["team"] else "friend"
                    rows[-1]["nickname"] = friend["nickname"] if friend else ""
        return sorted(rows, key=lambda r: (r["best"] is None, r["best"] or 0, r["name"]))

    def drivers(self) -> list[dict]:
        """Alle Fahrer mit ihrer iRacing-ID; nur für die Anwendung selbst, nicht für den Browser."""
        with self._lock:
            return list(self._drivers.values())

    def lap(self, idx: int) -> tuple[dict, RivalLap]:
        """Fahrer und seine mitgeschriebene Runde; KeyError, wenn es keine gibt."""
        with self._lock:
            car = self._cars.get(idx)
            if idx not in self._drivers or car is None or car.best is None:
                raise KeyError(idx)
            return self._drivers[idx], car.best

    def forget_saved(self, lap_id: str) -> None:
        """Gespeicherte Runde wurde gelöscht: sie lässt sich wieder speichern."""
        with self._lock:
            for car in self._cars.values():
                if car.saved_id == lap_id:
                    car.saved_id = None

    def mark_saved(self, idx: int, lap: RivalLap, lap_id: str) -> None:
        with self._lock:
            car = self._cars.get(idx)
            if car is not None and car.best is lap:
                car.saved_id = lap_id


def lap_table(lap: RivalLap, track_length_m: float) -> list[tuple[float, float, float, float]]:
    """Zeilen (Zeit, Position, Tempo m/s, Bremse 0/1) von Linie zu Linie."""
    times = [0.0, *lap.times, lap.lap_time]
    pcts = [0.0, *lap.pcts, 1.0]
    keep = [0] + [i for i in range(1, len(times)) if times[i] > times[i - 1] and pcts[i] > pcts[i - 1]]
    times, pcts = [times[i] for i in keep], [pcts[i] for i in keep]
    speed = _slope(times, [p * track_length_m for p in pcts])
    decel = _slope(times, speed)
    shift = BRAKE_SHIFT_M / track_length_m
    zones: list[list[float]] = []
    for p, a in zip(pcts, decel):
        if a > -BRAKE_DECEL:
            continue
        if zones and p - zones[-1][1] < 2 * MAX_STEP / 10:
            zones[-1][1] = p
        else:
            zones.append([p, p])
    zones = [[a - shift, b] for a, b in zones if b > a]
    brake = [1.0 if any(a <= p <= b for a, b in zones) else 0.0 for p in pcts]
    return list(zip(times, pcts, speed, brake))


def to_lap(lap: RivalLap, track_length_m: float) -> Lap:
    """Als Referenzrunde; Gas, Lenkung und Seitenkraft sind unbekannt und bleiben 0."""
    samples = [TelemetrySample(session_time=t, lap=0, lap_dist_pct=p, speed=v, throttle=0.0, brake=b, clutch=1.0,
                               steering=0.0, gear=0, rpm=0.0, lat_accel=0.0, long_accel=0.0)
               for t, p, v, b in lap_table(lap, track_length_m)]
    return Lap(number=0, samples=samples, start_time=0.0, lap_time=lap.lap_time, complete=True)


def _slope(x: list[float], y: list[float]) -> list[float]:
    """Steigung als Ausgleichsgerade in einem kleinen Zeitfenster; unempfindlich gegen ruckelnde Positionen."""
    out, lo, hi, n = [], 0, 0, len(x)
    for c in x:
        while x[lo] < c - SPEED_WINDOW_S:
            lo += 1
        while hi < n and x[hi] <= c + SPEED_WINDOW_S:
            hi += 1
        a, b = (lo, hi) if hi - lo >= 2 else (max(0, lo - 1), min(n, hi + 1))
        xs, ys = x[a:b], y[a:b]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        var = sum((v - mx) ** 2 for v in xs)
        out.append(sum((v - mx) * (w - my) for v, w in zip(xs, ys)) / var if var else 0.0)
    return out
