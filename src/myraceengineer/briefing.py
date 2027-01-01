"""Start-Briefing: in der Startaufstellung Startplatz, Nachbarn, Sprit, Renndauer, Wetter und Fahrhilfen ansagen.

Die Quelle (iRacing oder Simulator) liefert mit ``briefing_info()`` die Rohdaten, siehe
``IRacingSource.briefing_info``. ``BriefingWatcher`` erkennt die Startaufstellung, ``build``
rechnet Reichweite und Spritbedarf aus. Welche Teile gesagt werden, steht in den Einstellungen (Bereich "briefing").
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
SAME_FUEL_L = 0.5  # so nah gilt die Spritmenge als dieselbe wie im Qualifying
STANDING_MAX = 1.0  # m/s; schneller heißt: die Einführungsrunde läuft schon


def is_race(session_type: str | None) -> bool:
    return "race" in (session_type or "").lower()


def is_alone(session_type: str | None) -> bool:
    """Einzel-Qualifying ("Lone Qualify"): Jeder fährt für sich, die anderen Autos sind nicht auf deiner Strecke."""
    return "lone" in (session_type or "").lower()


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


class QualifyingFuel:
    """Merkt sich den Sprit des Qualifyings: wer danach nicht umstellt, startet mit derselben Menge ins Rennen."""

    def __init__(self) -> None:
        self._session: int | None = None
        self._filled: float | None = None
        self._last: float | None = None

    def update(self, raw: dict) -> None:
        level = raw.get("fuel_level")
        if "qual" not in (raw.get("session_type") or "").lower() or not level:
            return
        if raw.get("session_num") != self._session or self._last is None or level > self._last + SAME_FUEL_L:
            self._session, self._filled = raw.get("session_num"), level
        self._last = level

    def same(self, level: float | None) -> bool:
        """Gleich viel wie beim Losfahren oder wie am Ende des Qualifyings?"""
        return level is not None and any(x is not None and abs(level - x) <= SAME_FUEL_L for x in (self._filled, self._last))


def grid_neighbours(places: dict[int, int], drivers: list[dict], player: int | None) -> dict:
    """Vorder- und Hintermann im Grid. places: CarIdx -> Startplatz, drivers: Fahrer aus DriverInfo."""
    known = {d.get("CarIdx"): d for d in drivers}
    order = sorted((idx for idx in places if idx in known), key=lambda idx: places[idx])
    at = order.index(player) if player in order else None

    def driver(i: int) -> dict | None:
        if at is None or not 0 <= i < len(order):
            return None
        d = known[order[i]]
        return {"name": d.get("UserName", ""), "user_id": d.get("UserID") or 0}

    return {"grid_ahead": driver(at - 1) if at else None, "grid_behind": driver(at + 1) if at is not None else None}


def race_laps(raw: dict, lap_time: float | None) -> float | None:
    """Erwartete Rundenzahl: fest bei Rundenrennen, bei Zeitrennen aus der Rundenzeit.

    Zeitrennen: Nach Ablauf der Zeit wird die laufende Runde zu Ende gefahren, also aufrunden.
    """
    if raw.get("laps_total"):
        return float(raw["laps_total"])
    if raw.get("time_total") and lap_time:
        return float(math.ceil(raw["time_total"] / lap_time))
    return None


def build(raw: dict, fuel_per_lap: float | None, lap_time: float | None, quali_fuel: bool = False) -> dict:
    """Briefing-Daten für Ansage und Dashboard; quali_fuel: Es ist gleich viel im Tank wie im Qualifying."""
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
        "quali_fuel": quali_fuel and to_add != 0,  # reicht es ohnehin bis ins Ziel, ist nichts vergessen
        "brake_bias": raw.get("brake_bias"),
        "tc": raw.get("tc"),
        "abs": raw.get("abs"),
        "track_temp": raw.get("track_temp"),
        "air_temp": raw.get("air_temp"),
    }
