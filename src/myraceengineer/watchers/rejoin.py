"""Boxenausfahrt: Ist die Strecke frei, oder kommt ein Auto, und fährt es im Rennen um deinen Platz?

Verglichen wird, wann du und wann die anderen an der Ausfahrt seid. Wo sie liegt, ist bekannt, sobald du oder
ein anderer einmal hinausgefahren ist (siehe pit.PitWatcher). Die Anzeige beginnt kurz davor, gesprochen wird erst,
sobald du die Zone mit dem Tempolimit verlassen hast: Dann beschleunigst du und kannst dich einordnen.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from myraceengineer.events import RejoinCar, RejoinClear, RejoinRole
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.watchers.gaps import CLASS_DIFF, CarState

SHOW_S = 6.0  # s vor der Ausfahrt beginnt die Anzeige
MERGE_S = 2.0  # s nach der Zone mit dem Tempolimit gilt es mindestens, auch ohne Ausfahrtsspur
WINDOW_S = 5.0  # s: wer höchstens so lange nach dir an der Ausfahrt ist, holt dich beim Beschleunigen ein
KEEP_S = 1.0  # s: ein angesagtes Auto gilt so viel länger als nah, damit die Lage nicht flackert
BESIDE_S = 0.7  # s: so knapp vor dir ist noch neben dir
MIN_SPEED = 3.0  # m/s: im Stand fährst du nicht hinaus
CRAWL = 0.15  # Anteil des üblichen Tempos: langsamer kommt niemand, der steht oder rollt aus
STEADY = 2  # Meldungen in Folge: Runde und Position springen an der Linie nicht immer gleichzeitig
SPEED_SPAN_S = 1.0  # s, über die das Tempo der anderen gemessen wird


def role(me: CarState, car: CarState, here: float) -> RejoinRole:
    """Wer da von hinten kommt: "class", "lapping" (eine Runde vor dir), "lapped" oder "rival" (hinter dir platziert).

    here: wo du auf die Strecke kommst (Rundenanteil).
    """
    if car.class_id != me.class_id:
        pace = me.class_lap_time / car.class_lap_time - 1 if me.class_lap_time > 0 and car.class_lap_time > 0 else 0.0
        return "class" if pace > -CLASS_DIFF else "class_slow"
    mine = me.progress + (here - me.pct + 0.5) % 1.0 - 0.5
    laps_up = round(car.progress - mine + ((here - car.pct + 0.5) % 1.0 - 0.5))
    return "lapping" if laps_up > 0 else "lapped" if laps_up < 0 else "rival"


class RejoinWatcher:
    def __init__(self) -> None:
        self.view: dict | None = None  # Anzeige in der Boxengasse: {"clear": bool, "gap": s, "role": ...}
        self.told: set[int] = set()  # bei der letzten Ausfahrt angesagte Autos
        self._active = self._stopped = False  # in der Boxengasse oder auf der Ausfahrtsspur; am Standplatz gewesen
        self._said: int | str | None = None  # idx des zuletzt angesagten Autos oder "clear"
        self._seen: tuple[object, int] = (None, 0)  # Lage und wie oft in Folge
        self._track: dict[int, list[tuple[float, float]]] = {}  # letzte Positionen, für das Tempo
        self._last = self._inside = -math.inf  # letzte Meldung; zuletzt in der Zone mit dem Tempolimit

    def update(self, s: TelemetrySample, info: dict, cars: list[CarState], player_idx: int, lap_time: float | None,
               exit_pct: float | None, race: bool, time_at: Callable[[float], float] | None = None) -> list[RejoinClear | RejoinCar]:
        """Bei jeder Meldung der Positionen; liefert, was der Renningenieur sagen soll.

        info: wie pit_info() der Quelle, dazu "length" (m). time_at: Zeit der Referenzrunde bis zu einem Rundenanteil.
        """
        now = s.session_time
        if now < self._last:  # neue Session
            RejoinWatcher.__init__(self)
        self._last = now
        crawling = self._crawling(now, cars)
        me = next((c for c in cars if c.idx == player_idx), None)
        lap_time = lap_time or (me.class_lap_time if me else 0.0)
        if s.on_pit_road:
            self._inside = now
            if not self._active:
                self._active, self.told = True, set()
        elif not info.get("approaching") and now - self._inside > MERGE_S:  # auf der Ausfahrtsspur gilt es weiter
            self._active = False
        if not self._active or info.get("in_stall"):
            self.view, self._said, self._seen = None, None, (None, 0)
            self._stopped = self._active
            return []
        here, eta = self._merge(s, info, exit_pct)
        if me is None or not lap_time or here is None or eta > SHOW_S or s.speed < MIN_SPEED:
            self.view = None
            return []
        coming = []
        for c in cars:
            if c.idx == player_idx or c.pct < 0 or c.on_pit_road or c.idx in crawling:
                continue
            gap = self._time(c, me, here, lap_time, time_at) - eta
            if -BESIDE_S <= gap <= WINDOW_S + KEEP_S * (c.idx == self._said):
                coming.append((max(0.0, gap), c))
        target: int | str = "clear"
        state: object = "clear"
        event: RejoinClear | RejoinCar
        if not coming:
            self.view = {"clear": True}
            event = RejoinClear(again=self._said not in (None, "clear"))
        else:
            gap, car = min(coming, key=lambda x: x[0])
            kind = role(me, car, here) if race else None
            self.view = {"clear": False, "gap": gap, "role": kind}
            target, state = car.idx, (car.idx, kind)
            event = RejoinCar(gap, kind, car.name, car.class_position or None, more=len(coming) - 1)
        self._seen = state, self._seen[1] + 1 if self._seen[0] == state else 1
        if s.on_pit_road or self._seen[1] < STEADY or target == self._said or target in self.told:
            return []
        self._said = target
        if isinstance(target, int):
            self.told.add(target)
        return [event]

    def _merge(self, s: TelemetrySample, info: dict, exit_pct: float | None) -> tuple[float | None, float]:
        """Wo du auf die Strecke kommst und in wie vielen Sekunden; None = noch nicht absehbar."""
        if not s.on_pit_road:
            return s.lap_dist_pct, 0.0
        length, stall = info.get("length"), info.get("stall_pct")
        if exit_pct is None or not length:
            return None, math.inf
        way = (exit_pct - s.lap_dist_pct) % 1.0
        if way > 0.5:  # schon vorbei
            return s.lap_dist_pct, 0.0
        if stall is not None and not self._stopped and (stall - s.lap_dist_pct) % 1.0 < way:
            return None, math.inf  # erst noch zum Standplatz
        return exit_pct, way * length / max(s.speed, 0.8 * (info.get("limit") or 0.0), MIN_SPEED)

    def _time(self, car: CarState, me: CarState, here: float, lap_time: float, time_at) -> float:
        """Sekunden, bis das Auto bei `here` ist; negativ, wenn es gerade vorbei ist."""
        way = (here - car.pct) % 1.0
        past = way > 0.5
        a, b = (here, car.pct) if past else (car.pct, here)
        t = (time_at(b) - time_at(a)) % time_at(1.0) if time_at else ((b - a) % 1.0) * lap_time
        if car.class_lap_time > 0 and me.class_lap_time > 0:
            t *= car.class_lap_time / me.class_lap_time
        return -t if past else t

    def _crawling(self, now: float, cars: list[CarState]) -> set[int]:
        """Autos, die stehen oder fast stehen; sie melden Flaggen und Gefahrenstellen."""
        slow, track = set(), {}
        for c in cars:
            if c.pct < 0:
                continue
            points = [p for p in self._track.get(c.idx, []) if now - p[0] <= SPEED_SPAN_S + 0.5] + [(now, c.pct)]
            track[c.idx] = points
            span = now - points[0][0]
            usual = 1 / (c.class_lap_time or 100.0)  # Runden pro Sekunde
            if span >= SPEED_SPAN_S * 0.5 and ((c.pct - points[0][1] + 0.5) % 1.0 - 0.5) / span < CRAWL * usual:
                slow.add(c.idx)
        self._track = track
        return slow
