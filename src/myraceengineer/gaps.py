"""Abstände zu Vorder- und Hintermann.

Im Rennen zählen die Rennpositionen (in der eigenen Klasse): Vordermann ist P-1, Hintermann
P+1, egal wo sie auf der Strecke sind. Ohne Rennpositionen (Training) zählen die Autos, die
auf der Strecke direkt vor bzw. hinter dir fahren.

Der Abstand in Sekunden ist der Abstand in Runden (Runde + Anteil) mal einer Rundenzeit
(eigene Bestzeit, sonst die letzte Runde). Das ist auf Geraden und in Kurven gleich genau
genug für Ansagen; iRacing rechnet für die Zeitenliste ähnlich.
"""

from __future__ import annotations

from dataclasses import dataclass

CLOSE_BEHIND = 0.8  # s: darunter "Auto direkt hinter dir"
CLOSE_RESET = 1.5  # s: erst wenn der Abstand wieder größer ist, wird erneut gewarnt
SIDE_BY_SIDE = 0.1  # s: darunter fahrt ihr nebeneinander – keine Ansage nötig


@dataclass(frozen=True, slots=True)
class CarState:
    idx: int
    number: str
    name: str
    lap: int  # aktuelle Runde laut Sim (Rundenzähler)
    pct: float  # 0..1 Position auf der Runde
    position: int = 0  # Rennposition gesamt, 0 = unbekannt
    class_position: int = 0  # Position in der Klasse, 0 = unbekannt
    class_id: int = 0
    on_pit_road: bool = False

    @property
    def progress(self) -> float:
        return self.lap + self.pct


@dataclass(frozen=True, slots=True)
class Gap:
    idx: int
    number: str
    name: str
    gap: float  # s, immer positiv
    laps: int  # ganze Runden Abstand (überrundet / Überrundung)
    trend: float | None  # s pro Runde: positiv = Abstand wächst
    position: int

    def as_dict(self) -> dict:
        return {"number": self.number, "name": self.name, "gap": self.gap, "laps": self.laps,
                "trend": self.trend, "position": self.position}


class GapTracker:
    def __init__(self) -> None:
        self.ahead: Gap | None = None
        self.behind: Gap | None = None
        self.position: int = 0
        self.class_position: int = 0
        self.race: bool = False
        # Abstand beim letzten Überfahren der Linie, je Auto: idx -> s
        self._at_line: dict[int, float] = {}
        self._trend: dict[int, float] = {}
        self._close_warned = False
        self._last_player_lap: int | None = None
        self._first_lap: int | None = None

    def update(self, cars: list[CarState], player_idx: int, lap_time: float | None) -> dict:
        """Neue Positionen aller Autos; liefert Ereignisse für den Renningenieur."""
        events = {"close_behind": None, "line": False}
        me = next((c for c in cars if c.idx == player_idx), None)
        if me is None or not lap_time or me.pct < 0:
            self.ahead = self.behind = None
            return events
        others = [c for c in cars if c.idx != player_idx and c.pct >= 0]
        self.position, self.class_position = me.position, me.class_position
        self.race = me.position > 0
        if self.race:
            same = [c for c in others if c.class_id == me.class_id and c.class_position > 0]
            pos_key = (lambda c: c.class_position) if me.class_position > 0 else (lambda c: c.position)
            mine = pos_key(me)
            ahead = next((c for c in same if pos_key(c) == mine - 1), None)
            behind = next((c for c in same if pos_key(c) == mine + 1), None)
        else:
            ahead, behind = _track_neighbours(me, [c for c in others if not c.on_pit_road])

        self.ahead = self._gap(ahead, me, lap_time, ahead=True)
        self.behind = self._gap(behind, me, lap_time, ahead=False)

        # Trend: Änderung des Abstands seit der letzten eigenen Linienüberfahrt
        if self._last_player_lap is not None and me.lap > self._last_player_lap:
            events["line"] = True
            at_line, trend = {}, {}
            for g in (self.ahead, self.behind):
                if g is None:
                    continue
                prev = self._at_line.get(g.idx)  # nur wenn es in der Vorrunde derselbe Nachbar war
                trend[g.idx] = g.gap - prev if prev is not None else None
                at_line[g.idx] = g.gap
            self._at_line, self._trend = at_line, trend
            # Trendwerte in die aktuellen Abstände übernehmen
            self.ahead = self._with_trend(self.ahead)
            self.behind = self._with_trend(self.behind)
        self._last_player_lap = me.lap
        if self._first_lap is None:
            self._first_lap = me.lap

        b = self.behind
        if b is not None and b.laps == 0 and me.lap > self._first_lap:  # nicht im Startgetümmel
            if SIDE_BY_SIDE <= b.gap < CLOSE_BEHIND and not self._close_warned:
                self._close_warned = True
                events["close_behind"] = b
            elif b.gap > CLOSE_RESET:
                self._close_warned = False
        return events

    def _gap(self, car: CarState | None, me: CarState, lap_time: float, ahead: bool) -> Gap | None:
        if car is None:
            return None
        diff = car.progress - me.progress if ahead else me.progress - car.progress
        if not self.race:
            diff %= 1.0  # auf der Strecke: nur der Abstand innerhalb einer Runde
        laps = int(diff) if diff >= 1 else 0
        return Gap(car.idx, car.number, car.name, abs(diff) * lap_time, laps, self._trend.get(car.idx),
                   car.class_position or car.position)

    def _with_trend(self, g: Gap | None) -> Gap | None:
        if g is None:
            return None
        return Gap(g.idx, g.number, g.name, g.gap, g.laps, self._trend.get(g.idx), g.position)

    def status(self) -> dict | None:
        if self.ahead is None and self.behind is None and not self.position:
            return None
        return {
            "race": self.race,
            "position": self.class_position or self.position or None,
            "ahead": self.ahead.as_dict() if self.ahead else None,
            "behind": self.behind.as_dict() if self.behind else None,
        }


def _track_neighbours(me: CarState, others: list[CarState]) -> tuple[CarState | None, CarState | None]:
    """Nächstes Auto vor bzw. hinter dir auf der Strecke (ohne Rundenzähler)."""
    ahead = min(others, key=lambda c: (c.pct - me.pct) % 1.0, default=None)
    behind = min(others, key=lambda c: (me.pct - c.pct) % 1.0, default=None)
    return ahead, behind


def best_lap_ranking(drivers: list[dict]) -> dict | None:
    """Platz nach Bestzeit in der eigenen Klasse und die Nachbarn, mit Abstand der Bestzeiten in s.

    So wertet iRacing Training und Qualifying. None, solange du keine Zeit hast.
    """
    timed = sorted((d for d in drivers if d.get("best") and (d["me"] or d["same_class"])), key=lambda d: d["best"])
    mine = next((i for i, d in enumerate(timed) if d["me"]), None)
    if mine is None:
        return None
    best = timed[mine]["best"]

    def neighbour(i: int) -> dict | None:
        if not 0 <= i < len(timed):
            return None
        return {"idx": timed[i]["idx"], "name": timed[i]["name"], "gap": abs(timed[i]["best"] - best)}

    return {"position": mine + 1, "count": len(timed), "best": best,
            "ahead": neighbour(mine - 1), "behind": neighbour(mine + 1)}
