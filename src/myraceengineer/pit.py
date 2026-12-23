"""Boxenstopp: wann er fällig ist, wie viel zu tanken ist, wo du danach herauskommst, und die Boxengasse.

Der Zeitverlust stammt aus beobachteten Stopps im Rennen (aller Autos): Dauer in der Boxengasse minus
der Zeit, die dieses Stück auf der Strecke gekostet hätte. Ohne beobachteten Stopp gibt es keine Position.
"""

from __future__ import annotations

import math
from collections import deque
from statistics import median

from myraceengineer.fuel import MARGIN_LAPS
from myraceengineer.gaps import CarState
from myraceengineer.telemetry.models import TelemetrySample

RESERVE_LAPS = 0.2  # so viel muss für eine weitere Runde über die Runde hinaus im Tank sein
REMIND_PCT = 0.85  # ab hier noch einmal an die Box erinnern
SPEED_TOLERANCE = 0.6  # m/s über dem Limit
REPEAT_S = 5.0  # s zwischen zwei Warnungen vor zu hohem Tempo
SETTLE_S = 1.5  # s nach der Boxenausfahrt
STOP_RANGE = (8.0, 120.0)  # s in der Boxengasse: kürzer ist kein Stopp, länger eine Reparatur


def stage(fuel: dict | None, pct: float) -> str | None:
    """"box" = am Ende dieser Runde an die Box, "next" = eine später, None = noch nicht oder gar nicht."""
    left, goal = (fuel or {}).get("laps_left"), (fuel or {}).get("laps_to_go")
    if left is None or goal is None or left >= goal:
        return None
    at_line = left - (1.0 - pct)
    return "box" if at_line < 1 + RESERVE_LAPS else "next" if at_line < 2 + RESERVE_LAPS else None


class PitWatcher:
    def __init__(self) -> None:
        self.losses: deque[float] = deque(maxlen=20)
        self.due: dict | None = None  # Box in dieser Runde: Angaben fürs Warnband
        self._in: dict[int, tuple[float, float] | None] = {}  # wer in der Boxengasse ist, seit wann und wo
        self._known: set[int] = set()
        self._cars: list[CarState] = []
        self._me: CarState | None = None
        self._lap_time: float | None = None
        self._was_on_road: bool | None = None
        self._entered = self._left = -math.inf
        self._fuel_in: float | None = None
        self._approached = self._limiter_told = self._exit_told = True
        self._speeding_at = -math.inf
        self._service = False
        self._told_lap: int | None = None  # "Box diese Runde" gesagt
        self._reminded = self._next_told = False
        self._window: bool | None = None

    # --- Zeitverlust und Position ------------------------------------------------------

    def on_cars(self, now: float, cars: list[CarState], player_idx: int, lap_time: float | None) -> None:
        self._me = next((c for c in cars if c.idx == player_idx), None)
        self._cars, self._lap_time = cars, lap_time
        inside: dict[int, tuple[float, float] | None] = {}
        for c in cars:
            if c.on_pit_road:
                # wer schon drin steht, wenn wir ihn zum ersten Mal sehen, zählt nicht
                inside[c.idx] = self._in.get(c.idx, (now, c.progress) if c.idx in self._known else None)
            elif (entry := self._in.get(c.idx)) is not None and c.position > 0 and lap_time:
                span, duration = c.progress - entry[1], now - entry[0]
                loss = duration - span * lap_time
                if 0 <= span < 0.5 and STOP_RANGE[0] <= duration <= STOP_RANGE[1] and loss > 0:
                    self.losses.append(loss)
        self._in = inside
        self._known = {c.idx for c in cars}

    @property
    def loss(self) -> float | None:
        return median(self.losses) if self.losses else None

    def position(self, loss: float) -> int | None:
        """Platz in der Klasse, wenn du loss Sekunden verlierst und alle anderen weiterfahren."""
        me = self._me
        if me is None or not self._lap_time or not me.position:
            return None
        mine = me.progress - loss / self._lap_time
        return 1 + sum(c.idx != me.idx and c.class_id == me.class_id and c.position > 0 and c.progress > mine
                       for c in self._cars)

    # --- Ablauf ------------------------------------------------------------------------

    def update(self, s: TelemetrySample, info: dict, fuel: dict | None, race: bool) -> list[dict]:
        """Mehrmals pro Sekunde; liefert, was der Renningenieur sagen soll."""
        now = s.session_time
        if now < max(self._entered, self._left, self._speeding_at):  # neue Session
            losses = self.losses
            self.__init__()
            self.losses = losses
        events = self._lane(now, s, info, fuel, race)
        self.due = None
        if race and not s.on_pit_road:
            events += self._strategy(s, info.get("tank"), fuel)
        return events

    def _lane(self, now: float, s: TelemetrySample, info: dict, fuel: dict | None, race: bool) -> list[dict]:
        events: list[dict] = []
        limit = info.get("limit")
        kmh = round(limit * 3.6) if limit else None
        on_road, before = s.on_pit_road, self._was_on_road
        self._was_on_road = on_road
        if on_road and before is False:
            self._entered, self._fuel_in = now, s.fuel_level
        elif before and not on_road:
            self._left = now
            self._limiter_told = False
            self._exit_told = not race or now - self._entered < STOP_RANGE[0]
            self._told_lap, self._reminded, self._next_told = None, False, False

        if info.get("approaching") and not on_road:
            if not self._approached and now - self._left > 20 and kmh:  # hinter der Ausfahrt gilt dieselbe Zone
                events.append({"kind": "approach", "limit": kmh})
            self._approached = True
        elif not on_road:
            self._approached = False
        if on_road and limit and s.speed > limit + SPEED_TOLERANCE and now - self._speeding_at >= REPEAT_S:
            self._speeding_at = now
            events.append({"kind": "speeding", "limit": kmh})
        if not on_road and not self._limiter_told and now - self._left >= SETTLE_S:
            self._limiter_told = True
            if info.get("limiter"):
                events.append({"kind": "limiter_off"})

        service = bool(info.get("service") and info.get("in_stall"))
        if service and not self._service:
            if (info.get("repair") or 0) >= 1:
                events.append({"kind": "repair", "seconds": math.ceil(info["repair"])})
            if (info.get("repair_opt") or 0) >= 1:
                events.append({"kind": "repair_opt", "seconds": math.ceil(info["repair_opt"])})
        elif self._service and not service and info.get("in_stall"):
            events.append({"kind": "go"})
        self._service = service

        if not on_road and not self._exit_told and now - self._left >= SETTLE_S:
            self._exit_told = True
            left, goal = (fuel or {}).get("laps_left"), (fuel or {}).get("laps_to_go")
            short = None  # nur nach dem Tanken etwas zum Sprit sagen
            if (left is not None and goal is not None and self._fuel_in is not None
                    and s.fuel_level is not None and s.fuel_level > self._fuel_in):
                short = 0 if left >= goal else math.ceil(fuel["to_add"])
            events.append({"kind": "exit", "position": self.position(0.0), "short": short})
        return events

    def _strategy(self, s: TelemetrySample, tank: float | None, fuel: dict | None) -> list[dict]:
        events: list[dict] = []
        now_stage = stage(fuel, s.lap_dist_pct)
        if self._told_lap == s.lap and (fuel or {}).get("laps_left") is not None and fuel["laps_left"] < (fuel["laps_to_go"] or 0):
            now_stage = "box"  # einmal gesagt, gilt es für diese Runde, auch wenn der Verbrauch knapp schwankt
        if now_stage == "box":
            level_in = max(0.0, fuel["level"] - (1 - s.lap_dist_pct) * fuel["per_lap"])
            full = bool(tank) and fuel["to_add"] > tank - level_in
            loss = self.loss
            self.due = {"litres": math.ceil(fuel["to_add"]), "full": full,
                        "position": self.position(loss) if loss is not None else None}
            if self._told_lap != s.lap:
                self._told_lap, self._reminded = s.lap, s.lap_dist_pct > REMIND_PCT - 0.3
                events.append({"kind": "box", **self.due})
            elif s.lap_dist_pct >= REMIND_PCT and not self._reminded:
                self._reminded = True
                events.append({"kind": "box_again"})
        elif now_stage == "next" and not self._next_told:
            self._next_told = True
            events.append({"kind": "next"})
        if tank and fuel and fuel.get("laps_to_go") is not None:
            after = fuel["laps_to_go"] - (1 - s.lap_dist_pct)  # Runden nach einem Stopp am Ende dieser Runde
            is_open = (after + MARGIN_LAPS) * fuel["per_lap"] <= tank
            if is_open and self._window is False and now_stage is None and fuel["laps_left"] < fuel["laps_to_go"]:
                events.append({"kind": "window"})
            self._window = is_open
        return events
