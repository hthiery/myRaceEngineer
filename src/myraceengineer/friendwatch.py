"""Freunde auf der Strecke: Rundenzeiten, Platz, Abstand, Box und Ausritte als Ereignisse.

Wer ein Freund ist, entscheidet `friends.find`; beobachtet werden nur Einträge mit "callouts". Der
`FriendWatcher` spricht nicht selbst und merkt sich nichts über die Session hinaus.
"""

from __future__ import annotations

from dataclasses import dataclass

from myraceengineer import friends
from myraceengineer.gaps import CarState

LAP_DELAY_S = 1.5  # nach der Linie kommen Bestzeit und Platz etwas später als die Rundenzeit
GONE_S = 10.0  # so lange nicht mehr zu sehen, bis jemand als weg gilt
OFF_REARM_S = 20.0  # zwischen zwei Meldungen "neben der Strecke"
STEADY_S = 5.0  # so lange muss ein neuer Platz halten


@dataclass
class _Seen:
    who: dict  # wie in der Fahrerliste: user_id, name
    at: float  # zuletzt auf der Strecke
    in_pit: bool
    last: float | None  # letzte Rundenzeit
    best: float | None  # Bestzeit vor der letzten Runde
    off: bool = False
    off_told: float = float("-inf")
    gone: bool = False
    position: int = 0  # zuletzt gemeldet oder gültig
    pending: tuple[int, float] | None = None  # neuer Platz, seit wann
    lap: tuple[float, float, bool] | None = None  # wartende Runde: ab wann ansagen, Zeit, Bestzeit


class FriendWatcher:
    def __init__(self) -> None:
        self._seen: dict[int, _Seen] = {}  # Auto -> Stand
        self._t = float("-inf")

    def update(self, t: float, known: list[dict], cars: list[CarState], player_idx: int, lap_time: float | None,
               race: bool) -> list[dict]:
        """Ereignisse {"kind", "name", "idx", …}; `known` sind die Einträge, zu denen es Ansagen geben soll."""
        if t < self._t:  # neue Session (z. B. Training -> Rennen): alte Zeiten gelten nicht mehr
            self._new_session(cars)
        self._t = t
        if not known:
            self._seen = {}
            return []
        me = next((c for c in cars if c.idx == player_idx), None)
        events, present = [], set()
        for car in cars:
            who = {"user_id": car.user_id, "name": car.name}
            entry = None if car.idx == player_idx else friends.find(known, who)
            if entry is None:
                self._seen.pop(car.idx, None)
                continue
            present.add(car.idx)
            base = {"idx": car.idx, "name": friends.short_name(entry, car.name)}
            seen = self._seen.get(car.idx)
            if seen is None or seen.who != who:
                self._seen[car.idx] = _Seen(who, t, car.on_pit_road, car.last_lap, car.best_lap, car.off_track, position=_place(car))
                events.append({**base, "kind": "here"})
                continue
            events += [{**base, **e} for e in self._follow(seen, t, car, me, lap_time, race)]
        for idx, seen in list(self._seen.items()):
            entry = friends.find(known, seen.who)
            if entry is None:
                del self._seen[idx]
            elif idx not in present and not seen.gone and t - seen.at >= GONE_S:
                seen.gone, seen.lap = True, None
                if not seen.in_pit:  # von der Box in die Garage ist nichts Besonderes
                    events.append({"kind": "gone", "idx": idx, "name": friends.short_name(entry, seen.who["name"])})
        return events

    def _new_session(self, cars: list[CarState]) -> None:
        now = {c.idx: c for c in cars}
        for idx, seen in self._seen.items():
            car = now.get(idx)
            # gone + in_pit: wer erst später auf die Strecke kommt, wird nicht als Rückkehrer gemeldet
            self._seen[idx] = _Seen(seen.who, float("-inf"), True, car.last_lap if car else None, None, gone=True)

    def _follow(self, seen: _Seen, t: float, car: CarState, me: CarState | None, lap_time: float | None, race: bool) -> list[dict]:
        events: list[dict] = []
        if seen.gone:
            if not seen.in_pit and not car.on_pit_road:
                events.append({"kind": "back"})
            seen.gone, seen.in_pit = False, car.on_pit_road
        seen.at = t
        if car.on_pit_road != seen.in_pit:
            seen.in_pit = car.on_pit_road
            events.append({"kind": "pit_in" if car.on_pit_road else "pit_out"})
        if car.off_track and not seen.off and not car.on_pit_road and t - seen.off_told >= OFF_REARM_S:
            seen.off_told = t
            events.append({"kind": "off"})
        seen.off = car.off_track

        if car.last_lap != seen.last:
            seen.last = car.last_lap
            if car.last_lap:
                seen.lap = (t + LAP_DELAY_S, car.last_lap, seen.best is not None and car.last_lap < seen.best)
                seen.best = min(car.last_lap, seen.best or car.last_lap)
        if seen.lap is not None and t >= seen.lap[0]:
            _, time, best = seen.lap
            seen.lap = None
            if race and _place(car):
                seen.position, seen.pending = _place(car), None  # wird gleich mitgesagt
            events.append({"kind": "lap", "time": time, "best": best, "position": _place(car) if race else 0,
                           **(_gap(car, me, lap_time) if race and not car.on_pit_road else {"gap": None, "laps": 0})})
        elif race and (car.on_pit_road or car.lap <= 1):  # Boxenstopp und Startgetümmel: der Platz kommt mit der nächsten Runde
            seen.position, seen.pending = _place(car), None
        elif race:
            events += self._places(seen, t, _place(car))
        return events

    @staticmethod
    def _places(seen: _Seen, t: float, position: int) -> list[dict]:
        if not position or position == seen.position:
            seen.pending = None
        elif not seen.position:
            seen.position = position
        elif seen.pending is None or seen.pending[0] != position:
            seen.pending = (position, t)
        elif t - seen.pending[1] >= STEADY_S:
            kind = "up" if position < seen.position else "down"
            seen.position, seen.pending = position, None
            return [{"kind": kind, "position": position}]
        return []


def _place(car: CarState) -> int:
    return car.class_position or car.position


def _gap(car: CarState, me: CarState | None, lap_time: float | None) -> dict:
    """Abstand im Rennen; positiv = vor dir."""
    if me is None or not lap_time:
        return {"gap": None, "laps": 0}
    diff = car.progress - me.progress
    return {"gap": diff * lap_time, "laps": int(abs(diff))}
