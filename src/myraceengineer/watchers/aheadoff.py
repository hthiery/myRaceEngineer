"""Dein Vordermann im Rennen ist von der Strecke und verliert dabei Zeit, außerhalb deiner Sichtweite.

Zeitverlust: wie lange er seit dem Verlassen der Strecke gebraucht hat, verglichen mit der Referenzrunde auf demselben
Stück. Der Abstand taugt dafür nicht, er schwankt auch ohne Fehler, wenn einer in der Kurve ist und der andere auf der Geraden.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from myraceengineer.watchers.gaps import CarState, Gap

SIGHT_S = 3.0  # s: näher siehst du es selbst
LOST_S = 1.5  # s: erst so viel verlorene Zeit ist eine Ansage wert, ein Rad neben der Strecke nicht
LOST_ROUGH_S = 3.0  # s: ohne Referenzrunde ist das Tempo auf dem Stück nur geschätzt
BACK_S = 5.0  # s nach der Rückkehr zählt der Verlust noch, dann war es nichts
REARM_S = 20.0  # s bis zur nächsten Ansage über dasselbe Auto
MAX_PACE = 1.3  # so viel langsamer als die Referenz darf er üblicherweise sein (Regen, volle Tanks)


@dataclass
class _Off:
    at: float  # letzter Punkt vor dem Ausritt: Zeit und Rundenanteil
    pct: float
    last: float  # zuletzt neben der Strecke
    told: bool = False


class AheadOffWatcher:
    def __init__(self) -> None:
        self._now = float("-inf")
        self._idx: int | None = None
        self._on: tuple[float, float] | None = None  # letzter Punkt auf der Strecke
        self._off: _Off | None = None
        self._told: dict[int, float] = {}  # Auto -> letzte Ansage

    @property
    def watching(self) -> int | None:
        """Auto, dessen Ausritt gerade beobachtet wird oder angesagt ist."""
        return self._idx if self._off is not None else None

    def update(self, now: float, ahead: Gap | None, cars: list[CarState], lap_time: float | None,
               time_at: Callable[[float], float] | None = None, ref_time: float | None = None) -> CarState | None:
        """ahead: Vordermann in der Wertung, None = gerade nichts ansagen. Liefert ihn einmal je Ausritt."""
        if now < self._now:  # neue Session
            self.__init__()  # type: ignore[misc]
        self._now = now
        car = next((c for c in cars if ahead is not None and c.idx == ahead.idx), None)
        if car is None or ahead is None or not lap_time or car.pct < 0 or car.on_pit_road or ahead.laps:
            self._idx = self._on = self._off = None
            return None
        if car.idx != self._idx:
            self._idx, self._on, self._off = car.idx, None, None
        if not car.off_track:
            self._on = now, car.pct
            if self._off is not None and now - self._off.last > BACK_S:
                self._off = None
        elif self._off is not None:
            self._off.last = now
        elif self._on is not None and ahead.gap >= SIGHT_S:  # wer schon neben der Strecke war, als er Vordermann wurde, zählt nicht
            self._off = _Off(*self._on, now)
        off = self._off
        if off is None or off.told or ahead.gap < SIGHT_S or now - self._told.get(car.idx, float("-inf")) < REARM_S:
            return None
        way = (car.pct - off.pct + 0.5) % 1.0 - 0.5  # nach einem Dreher auch rückwärts
        if time_at is not None and ref_time:
            usual = (time_at(car.pct) - time_at(off.pct)) % ref_time if way > 0 else 0.0
            usual *= min(MAX_PACE, max(1.0, (car.best_lap or ref_time) / ref_time))
            limit = LOST_S
        else:
            usual, limit = max(0.0, way) * lap_time, LOST_ROUGH_S
        if now - off.at - usual < limit:
            return None
        off.told, self._told[car.idx] = True, now
        return car
