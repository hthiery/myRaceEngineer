"""Teamkollege im Auto: Platz, Abstände und seine Runden, während du auf deinen Stint wartest.

Ohne dich am Steuer liefert iRacing keine Messpunkte vom Auto, wohl aber die Positionen aller Autos und die letzte
Rundenzeit. Daraus entsteht einmal pro Sekunde der Stand für die Warteansicht. Angesagt wird davon nichts; die Abstände
haben deshalb ihren eigenen GapTracker und stören die der eigenen Fahrt nicht.
"""

from __future__ import annotations

from myraceengineer.watchers.gaps import CarState, Gap, GapTracker

LAPS_SHOWN = 6


def mate_driving(info: dict) -> bool:
    """Sitzt laut iRacing ein anderer als du im Auto? Die ID entscheidet; ohne sie der Name."""
    driver, user = info.get("car_driver"), info.get("user") or {}
    if not driver:
        return False
    if info.get("car_driver_id") and user.get("id"):
        return info["car_driver_id"] != user["id"]
    return driver != user.get("name")


class TeammateWatcher:
    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        """Du fährst selbst, oder die Session ist vorbei."""
        self.view: dict | None = None  # Stand fürs Dashboard
        self._gaps = GapTracker()
        self._driver: str | None = None
        self._session: object = None
        self._time = 0.0
        self._last_lap: float | None = None
        self._inherited = True
        self._laps: list[dict] = []  # Runden des jetzigen Fahrers, neueste zuerst
        self._best: float | None = None  # seine schnellste, auch wenn sie nicht mehr in der Liste steht

    def update(self, info: dict, cars: list[CarState], player_idx: int | None, planned: bool) -> None:
        """planned: Es gilt ein Stintplan mit Fahrern; dann wartest du auch, bevor der Kollege eingestiegen ist."""
        mate, now = mate_driving(info), info.get("time") or 0.0
        if not mate and not planned:
            if self.view is not None:
                self.clear()
            return
        if info.get("session_num") != self._session or now < self._time - 5:  # Qualifying -> Rennen
            self.clear()
            self._session = info.get("session_num")
        self._time = now
        me = next((c for c in cars if c.idx == player_idx), None)
        driver = info.get("car_driver") if mate else None
        if driver != self._driver:
            self._driver, self._laps, self._best = driver, [], None
            self._inherited = True
        if me is not None and self._inherited:  # diese Runde ist noch von seinem Vorgänger
            self._last_lap, self._inherited = me.last_lap, False
        elif me is not None and me.last_lap and me.last_lap != self._last_lap:
            self._last_lap = me.last_lap
            if mate:
                self._laps = [{"lap": max(0, me.lap - 1), "time": me.last_lap}, *self._laps][:LAPS_SHOWN]
                self._best = min(me.last_lap, self._best or me.last_lap)
        if me is not None:  # außerhalb der Strecke fehlt das Auto; dann gibt es auch keine Abstände
            self._gaps.update(cars, me.idx, me.best_lap or me.class_lap_time or me.last_lap)
        gaps = self._gaps if me is not None else None
        in_class = gaps is not None and gaps.class_position > 0
        same = [c for c in cars if me is not None and c.class_id == me.class_id]
        self.view = {
            "driver": driver,
            "driver_id": info.get("car_driver_id") if mate else None,
            "in_pits": bool(info.get("car_in_pits")),
            "on_track": me is not None,
            "position": (gaps.class_position or gaps.position or None) if gaps is not None else None,
            "field": (info.get("class_size") or len(same)) if in_class else info.get("field_size"),
            "ahead": _gap(gaps.ahead) if gaps is not None else None,
            "behind": _gap(gaps.behind) if gaps is not None else None,
            "laps": list(self._laps),
            "best": self._best,
        }


def _gap(gap: Gap | None) -> dict | None:
    return gap.as_dict() if gap is not None else None
