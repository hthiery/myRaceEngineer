"""Gefahrenstelle bei gelber Flagge: das nächste Auto vor dir, das steht, schleicht oder neben der Strecke ist.

iRacing meldet nicht, wo eine Flagge gilt. Die Stelle ist deshalb aus den Positionen der anderen Autos
geschlossen; Trümmer ohne Auto lassen sich so nicht finden.
"""

from __future__ import annotations

from myraceengineer.watchers.gaps import CarState

MEASURE_S = 0.5  # über diese Zeit wird das Tempo der anderen gemessen
STOPPED, SLOW = 3.0, 10.0  # m/s
OFF_TRACK_SLOW = 25.0  # m/s: neben der Strecke gilt auch das noch als Gefahr
AHEAD_M = 2500.0
REMIND_M = 300.0  # hier kommt die Erinnerung


class HazardWatcher:
    def __init__(self) -> None:
        self._now = 0.0
        self._length = 0.0
        self._seen: dict[int, tuple[float, float]] = {}  # Auto -> (Zeit, Rundenanteil) der letzten Messung
        self._found: dict[int, tuple[CarState, str]] = {}
        self._told: set[int] = set()

    def on_cars(self, now: float, cars: list[CarState], player_idx: int, length: float | None) -> None:
        if not length:
            return
        if now < self._now:  # neue Session
            HazardWatcher.__init__(self)
        self._now, self._length = now, length
        others = {c.idx: c for c in cars if c.idx != player_idx and c.pct >= 0 and not c.on_pit_road}
        self._seen = {i: x for i, x in self._seen.items() if i in others}
        self._found = {i: (others[i], kind) for i, (_, kind) in self._found.items() if i in others}
        for i, c in others.items():
            then, pct = self._seen.setdefault(i, (now, c.pct))
            if now - then < MEASURE_S:
                continue
            speed = abs((c.pct - pct + 0.5) % 1.0 - 0.5) * length / (now - then)
            self._seen[i] = now, c.pct
            kind = ("off" if c.off_track and speed < OFF_TRACK_SLOW else "stopped" if speed < STOPPED
                    else "slow" if speed < SLOW else None)
            if kind:
                self._found[i] = c, kind
            else:
                self._found.pop(i, None)

    def ahead(self, pct: float) -> dict | None:
        """Nächste Gefahr vor dir mit der Entfernung in m."""
        reach = min(AHEAD_M, self._length / 2)
        near = [((c.pct - pct) % 1.0 * self._length, c, kind) for c, kind in self._found.values()]
        metres, car, kind = min(near, key=lambda x: x[0], default=(reach, None, ""))
        if car is None or metres >= reach:
            return None
        return {"idx": car.idx, "number": car.number, "name": car.name, "hazard": kind, "metres": metres}

    def told(self, hazard: dict | None) -> None:
        """Mit der Flagge schon angesagt; aus der Nähe braucht es keine Erinnerung mehr."""
        if hazard and hazard["metres"] <= REMIND_M * 1.5:
            self._told.add(hazard["idx"])

    def remind(self, hazard: dict | None, yellow: bool) -> bool:
        """Kurz vor der Stelle, je Auto einmal, solange Gelb gilt."""
        if not yellow:
            self._told.clear()
        if not yellow or hazard is None or hazard["metres"] > REMIND_M or hazard["idx"] in self._told:
            return False
        self._told.add(hazard["idx"])
        return True
