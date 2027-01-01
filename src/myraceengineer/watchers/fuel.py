"""Sprit: Verbrauch pro Runde, Reichweite und was bis zum Ziel fehlt."""

from __future__ import annotations

import math
from collections import deque

from myraceengineer.laps import Lap
from myraceengineer.telemetry.models import TelemetrySample

MARGIN_LAPS = 0.3  # Reserve beim Nachtanken
RESERVE_LAPS = 0.2  # so viel muss für eine weitere Runde über die Runde hinaus im Tank sein
FUEL_LOW_LAPS = 2.5  # darunter ist der Sprit knapp, wenn er nicht bis ins Ziel reicht


class FuelTracker:
    """Misst den Verbrauch gültiger Runden (ohne Box) und schätzt Reichweite und Bedarf."""

    def __init__(self, window: int = 5) -> None:
        self.usage: deque[float] = deque(maxlen=window)
        self.lap_times: deque[float] = deque(maxlen=window)
        self._last_in: int | None = None  # Runde, die schon als letzte erkannt ist

    def on_lap(self, lap: Lap) -> float | None:
        """Verbrauch der Runde in Litern, oder None (Box, Nachtanken, keine Daten)."""
        used = fuel_used(lap)
        if used is None:
            return None
        self.usage.append(used)
        if lap.valid and lap.lap_time is not None:
            self.lap_times.append(lap.lap_time)
        return used

    @property
    def per_lap(self) -> float | None:
        return sum(self.usage) / len(self.usage) if self.usage else None

    def status(self, s: TelemetrySample | None) -> dict | None:
        if s is None or s.fuel_level is None:
            return None
        per_lap = self.per_lap
        result: dict = {"level": s.fuel_level, "per_lap": per_lap, "laps_left": None, "laps_to_go": None,
                  "needed": None, "to_add": None, "warn": None}
        if not per_lap:
            return result
        result["laps_left"] = s.fuel_level / per_lap
        to_go = laps_to_go(s, self.lap_time)
        if to_go is not None:
            result["laps_to_go"] = to_go
            result["needed"] = to_go * per_lap
            result["to_add"] = max(0.0, (to_go + MARGIN_LAPS) * per_lap - s.fuel_level)
        result["warn"] = self._warn(s, result)
        return result

    def _warn(self, s: TelemetrySample, fuel: dict) -> str | None:
        """"low" = knapp, "last" = nach dieser Runde ist der Tank zu leer für eine weitere, None = reicht."""
        left, goal, add = fuel["laps_left"], fuel["laps_to_go"], fuel["to_add"]
        if add is not None and add <= 0:
            return None
        at_line = left - (1.0 - s.lap_dist_pct)
        # Einmal erkannt, gilt es für diese Runde, auch wenn der Verbrauch knapp schwankt
        limit = 1 + RESERVE_LAPS * (2 if self._last_in == s.lap else 1)
        if at_line < limit and (goal is None or left < goal) and not s.on_pit_road:
            self._last_in = s.lap
            return "last"
        return "low" if left < FUEL_LOW_LAPS else None

    @property
    def lap_time(self) -> float | None:
        return sum(self.lap_times) / len(self.lap_times) if self.lap_times else None


def tank_time(tank: float | None, per_lap: float | None, lap_time: float | None) -> float | None:
    """So viele Sekunden reicht ein voller Tank, in ganzen Runden."""
    if not tank or not per_lap or not lap_time:
        return None
    return max(1, math.floor(tank / per_lap - RESERVE_LAPS)) * lap_time


def time_to_empty(fuel: dict | None, lap_dist_pct: float, lap_time: float | None) -> float | None:
    """Sekunden bis zum Ende der letzten Runde, für die der Sprit reicht; inf = bis ins Ziel. fuel: FuelTracker.status()."""
    if fuel is None or fuel["laps_left"] is None or not lap_time:
        return None
    if fuel["to_add"] is not None and fuel["to_add"] <= 0:
        return math.inf
    rest = 1.0 - lap_dist_pct
    return (rest + max(0, math.floor(fuel["laps_left"] - rest - RESERVE_LAPS))) * lap_time


def fuel_used(lap: Lap) -> float | None:
    """Verbrauch einer vollständigen Runde ohne Box; None bei Nachtanken oder fehlenden Daten."""
    if not lap.samples or lap.pit or not lap.complete:
        return None
    start, end = lap.samples[0].fuel_level, lap.samples[-1].fuel_level
    if start is None or end is None or end >= start:
        return None
    return start - end


def laps_to_go(s: TelemetrySample, lap_time: float | None) -> float | None:
    """Verbleibende Runden inklusive des Rests der laufenden Runde.

    Rundenrennen: direkt aus iRacing. Zeitrennen: die laufende Runde zu Ende, dann jede
    Runde, die vor Ablauf der Uhr beginnt (sie wird noch zu Ende gefahren).
    """
    rest = 1.0 - s.lap_dist_pct
    if s.session_laps_remain is not None:
        return max(0.0, s.session_laps_remain - 1 + rest) if s.session_laps_remain > 0 else rest
    if s.session_time_remain is not None and lap_time:
        after_current = s.session_time_remain - rest * lap_time
        full = math.ceil(after_current / lap_time) if after_current > 0 else 0
        return rest + full
    return None
