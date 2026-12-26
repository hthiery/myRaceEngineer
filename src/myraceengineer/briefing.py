"""Start-Briefing: in der Startaufstellung Startplatz, Sprit, Renndauer und Fahrhilfen ansagen.

Die Quelle (iRacing oder Simulator) liefert mit ``briefing_info()`` die Rohdaten, siehe
``IRacingSource.briefing_info``. ``BriefingWatcher`` erkennt die Startaufstellung, ``build``
rechnet Reichweite und Spritbedarf aus.
"""

from __future__ import annotations

import math

from myraceengineer.watchers.fuel import MARGIN_LAPS

# iRacing SessionState: 1 = ins Auto steigen, 2 = Aufwärmen/Startaufstellung,
# 3 = Einführungsrunde, 4 = Rennen läuft, 5 = Zielflagge, 6 = Auslaufen
STATE_GET_IN_CAR = 1
STATE_WARMUP = 2
STATE_PARADE = 3
STATE_RACING = 4
GRID_STATES = frozenset({STATE_GET_IN_CAR, STATE_WARMUP, STATE_PARADE})
STANDING_MAX = 1.0  # m/s; schneller heißt: die Einführungsrunde läuft schon


def is_race(session_type: str | None) -> bool:
    return "race" in (session_type or "").lower()


def on_grid(raw: dict) -> bool:
    """Steht das Auto vor dem Rennstart im Grid? Nicht in der Box und nicht mehr in der Einführungsrunde."""
    return (is_race(raw.get("session_type")) and raw.get("state") in GRID_STATES and not raw.get("on_pit_road")
            and (raw.get("speed") or 0.0) <= STANDING_MAX)


class BriefingWatcher:
    """Meldet einmal pro Rennsession, sobald du in der Startaufstellung stehst."""

    def __init__(self) -> None:
        self._done: set = set()

    def check(self, raw: dict | None) -> bool:
        if not raw or not on_grid(raw):
            return False
        key = raw.get("session_num")
        if key in self._done:
            return False
        self._done.add(key)
        return True


def race_laps(raw: dict, lap_time: float | None) -> float | None:
    """Erwartete Rundenzahl: fest bei Rundenrennen, bei Zeitrennen aus der Rundenzeit.

    Zeitrennen: Nach Ablauf der Zeit wird die laufende Runde zu Ende gefahren, also aufrunden.
    """
    if raw.get("laps_total"):
        return float(raw["laps_total"])
    if raw.get("time_total") and lap_time:
        return float(math.ceil(raw["time_total"] / lap_time))
    return None


def build(raw: dict, fuel_per_lap: float | None, lap_time: float | None) -> dict:
    """Briefing-Daten für Ansage und Dashboard."""
    fuel = raw.get("fuel_level")
    laps = race_laps(raw, lap_time)
    fuel_laps = fuel / fuel_per_lap if fuel is not None and fuel_per_lap else None
    to_add = None
    if fuel is not None and fuel_per_lap and laps:
        to_add = max(0.0, (laps + MARGIN_LAPS) * fuel_per_lap - fuel)
    multiclass = bool(raw.get("class_size") and raw.get("field_size") and raw["class_size"] < raw["field_size"])
    return {
        "grid_position": raw.get("grid_position"),
        "grid_class_position": raw.get("grid_class_position") if multiclass else None,
        "field_size": raw.get("field_size"),
        "class_size": raw.get("class_size") if multiclass else None,
        "fuel_level": fuel,
        "fuel_per_lap": fuel_per_lap,
        "fuel_laps": fuel_laps,
        "race_laps": laps,
        "laps_total": raw.get("laps_total"),
        "time_total": raw.get("time_total"),
        "lap_time": lap_time,
        "to_add": to_add,
        "brake_bias": raw.get("brake_bias"),
        "tc": raw.get("tc"),
        "abs": raw.get("abs"),
        "track_temp": raw.get("track_temp"),
        "air_temp": raw.get("air_temp"),
    }
