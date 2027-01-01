"""Freunde auf der Strecke: Rundenzeiten, Platz, Abstand, Box und Ausritte als Ereignisse.

Wer ein Freund ist, entscheidet `friends.find`; beobachtet werden nur Einträge mit "callouts". Der
`FriendWatcher` spricht nicht selbst und merkt sich nichts über die Session hinaus.
"""

from __future__ import annotations

from dataclasses import dataclass

from myraceengineer import friends
from myraceengineer.events import FriendEvent, FriendKind, FriendLap
from myraceengineer.watchers.gaps import CarState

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
    fresh: bool = False  # bisher nur aus der Fahrerliste bekannt, noch nicht auf der Strecke gesehen
    position: int = 0  # zuletzt gemeldet oder gültig
    pending: tuple[int, float] | None = None  # neuer Platz, seit wann
    lap: tuple[float, float, bool] | None = None  # wartende Runde: ab wann ansagen, Zeit, Bestzeit


class FriendWatcher:
    def __init__(self) -> None:
        self._seen: dict[int, _Seen] = {}  # Auto -> Stand
        self._t = float("-inf")

    def update(self, t: float, known: list[dict], cars: list[CarState], player_idx: int, lap_time: float | None,
               race: bool) -> list[FriendEvent | FriendLap]:
        """`known` sind die Einträge, zu denen es Ansagen geben soll."""
        if t < self._t:  # neue Session (z. B. Training -> Rennen): alte Zeiten gelten nicht mehr
            self._new_session(cars)
        self._t = t
        if not known:
            self._seen = {}
            return []
        me = next((c for c in cars if c.idx == player_idx), None)
        events: list[FriendEvent | FriendLap] = []
        present = set()
        for car in cars:
            who = {"user_id": car.user_id, "name": car.name}
            entry = None if car.idx == player_idx else friends.find(known, who)
            if entry is None:
                self._seen.pop(car.idx, None)
                continue
            present.add(car.idx)
            name = friends.short_name(entry, car.name)
            seen = self._seen.get(car.idx)
            if seen is None or seen.who != who:
                self._seen[car.idx] = _Seen(who, t, car.on_pit_road, car.last_lap, car.best_lap, car.off_track, position=_place(car))
                events.append(FriendEvent("here", car.idx, name))
                continue
            events += self._follow(seen, name, t, car, me, lap_time, race)
        for idx, seen in list(self._seen.items()):
            entry = friends.find(known, seen.who)
            if entry is None:
                del self._seen[idx]
            elif idx not in present and not seen.gone and t - seen.at >= GONE_S:
                seen.gone, seen.lap = True, None
                if not seen.in_pit:  # von der Box in die Garage ist nichts Besonderes
                    events.append(FriendEvent("gone", idx, friends.short_name(entry, seen.who["name"])))
        return events

    def present(self, known: list[dict], drivers: list[dict]) -> list[FriendEvent]:
        """Freunde aus der Fahrerliste, die noch nicht gemeldet sind; geht auch, solange niemand im Auto sitzt."""
        events = []
        for d in drivers:
            who = {"user_id": d.get("user_id") or 0, "name": d["name"]}
            entry = None if d.get("me") else friends.find(known, who)
            seen = self._seen.get(d["idx"])
            if entry is None or (seen is not None and seen.who == who):
                continue
            self._seen[d["idx"]] = _Seen(who, float("-inf"), True, None, None, gone=True, fresh=True)
            events.append(FriendEvent("here", d["idx"], friends.short_name(entry, d["name"])))
        return events

    def _new_session(self, cars: list[CarState]) -> None:
        now = {c.idx: c for c in cars}
        for idx, seen in self._seen.items():
            car = now.get(idx)
            # gone + in_pit: wer erst später auf die Strecke kommt, wird nicht als Rückkehrer gemeldet
            self._seen[idx] = _Seen(seen.who, float("-inf"), True, car.last_lap if car else None, None, gone=True, fresh=seen.fresh)

    def _follow(self, seen: _Seen, name: str, t: float, car: CarState, me: CarState | None, lap_time: float | None,
                race: bool) -> list[FriendEvent | FriendLap]:
        events: list[FriendEvent | FriendLap] = []
        if seen.fresh:  # ab hier wird beobachtet; was vorher war, ist nichts Neues
            self._seen[car.idx] = _Seen(seen.who, t, car.on_pit_road, car.last_lap, car.best_lap, car.off_track, position=_place(car))
            return []
        if seen.gone:
            if not seen.in_pit and not car.on_pit_road:
                events.append(FriendEvent("back", car.idx, name))
            seen.gone, seen.in_pit = False, car.on_pit_road
        seen.at = t
        if car.on_pit_road != seen.in_pit:
            seen.in_pit = car.on_pit_road
            events.append(FriendEvent("pit_in" if car.on_pit_road else "pit_out", car.idx, name))
        if car.off_track and not seen.off and not car.on_pit_road and t - seen.off_told >= OFF_REARM_S:
            seen.off_told = t
            events.append(FriendEvent("off", car.idx, name))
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
            gap, laps = gap_to(car, me, lap_time) if race and not car.on_pit_road else (None, 0)
            events.append(FriendLap(car.idx, name, time, best, _place(car) if race else 0, gap, laps))
        elif race and (car.on_pit_road or car.lap <= 1):  # Boxenstopp und Startgetümmel: der Platz kommt mit der nächsten Runde
            seen.position, seen.pending = _place(car), None
        elif race:
            events += self._places(seen, name, t, car)
        return events

    @staticmethod
    def _places(seen: _Seen, name: str, t: float, car: CarState) -> list[FriendEvent | FriendLap]:
        position = _place(car)
        if not position or position == seen.position:
            seen.pending = None
        elif not seen.position:
            seen.position = position
        elif seen.pending is None or seen.pending[0] != position:
            seen.pending = (position, t)
        elif t - seen.pending[1] >= STEADY_S:
            kind: FriendKind = "up" if position < seen.position else "down"
            seen.position, seen.pending = position, None
            return [FriendEvent(kind, car.idx, name, position)]
        return []


def _place(car: CarState) -> int:
    return car.class_position or car.position


def gap_to(car: CarState, me: CarState | None, lap_time: float | None) -> tuple[float | None, int]:
    """Abstand im Rennen in Sekunden (positiv = vor dir) und in ganzen Runden."""
    if me is None or not lap_time:
        return None, 0
    diff = car.progress - me.progress
    return diff * lap_time, int(abs(diff))
