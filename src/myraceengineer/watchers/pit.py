"""Boxenstopp: wann er fällig ist, wie viel zu tanken ist, wo du danach herauskommst, und die Boxengasse.

Der Zeitverlust stammt aus beobachteten Stopps im Rennen (aller Autos): Dauer in der Boxengasse minus
der Zeit, die dieses Stück auf der Strecke gekostet hätte. Ohne beobachteten Stopp gibt es keine Position.
"""

from __future__ import annotations

import math
from collections import deque
from statistics import median

from myraceengineer.events import PitBox, PitEvent, PitExit
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.watchers.fuel import MARGIN_LAPS
from myraceengineer.watchers.gaps import CarState
from myraceengineer.watchers.stopclock import StopClock

RESERVE_LAPS = 0.2  # so viel muss für eine weitere Runde über die Runde hinaus im Tank sein
REMIND_PCT = 0.85  # ab hier noch einmal an die Box erinnern
SPEED_TOLERANCE = 0.6  # m/s über dem Limit
REPEAT_S = 5.0  # s zwischen zwei Warnungen vor zu hohem Tempo
SETTLE_S = 1.5  # s nach der Boxenausfahrt
ENTRY_MARKS = (500, 100, 50)  # m bis zur Boxeneinfahrt, die angesagt werden; die erste nur, wenn du an die Box musst
ENTRY_MIN_M = 60  # näher dran lohnt bei der Anfahrt keine Zahl mehr
ENTRY_PAUSE_S = 3.0  # s zwischen zwei Ansagen zur Einfahrt, sonst reden sie ineinander
LIMITER_S = 1.0  # s nach der Ausfahrt: ab hier ist der Limiter zu spät dran
LIMITER_AGAIN_S = 4.0  # s, dann noch einmal
LIMITER_TIMES = 3  # so oft höchstens
LIMITER_MAX_S = 30.0  # danach fährst du wohl absichtlich so, etwa mit einem Schaden
STALL_MARKS = (100, 50)  # m bis zum Standplatz, die angesagt werden
FIRST_MARK_M = 150  # ab dieser Entfernung kommt schon bei der Einfahrt eine Ansage
LANE_GUESS_M = 150.0  # von der Box bis Ein- und Ausfahrt, solange die Stellen unbekannt sind
JUMP = 0.01  # Rundenanteil: ein weiterer Sprung ist Abschleppen, keine Fahrt
LEAD_S = 0.7  # s, so viel früher ansagen: bis die Zahl ausgesprochen ist, bist du schon weiter
TELL_AFTER_S = 2.5  # s: so lange misst die Uhr, bevor die Standzeit angesagt wird
TELL_MIN_S = 7.0  # kürzere Standzeiten lohnen keine Ansage
TELL_AGAIN_S = 8.0  # s länger als gesagt: noch einmal ansagen, etwa weil du mehr Sprit bestellt hast
SOON_S = 4.0  # s vor dem Ende: "Gleich fertig"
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
        self._last_cars: list[CarState] = []
        self._me: CarState | None = None
        self._lap_time: float | None = None
        self._was_on_road: bool | None = None
        self._entered = self._left = -math.inf
        self._fuel_in: float | None = None
        self._approached = self._exit_told = True
        self._limiter_left = 0  # so oft darf noch an den Limiter erinnert werden
        self._limiter_at: float | None = None  # letzte Erinnerung nach dieser Ausfahrt
        self._entry_marks: list[int] = []  # noch nicht angesagte Entfernungen bis zur Einfahrt
        self._entry_said = -math.inf
        self._speeding_at = -math.inf
        self._service = False
        self._clock = StopClock()
        self._working = 0.0  # Sitzungszeit, seit der gearbeitet wird
        self._ready_at: float | None = None  # angesagtes Ende der Arbeiten
        self._soon_told = False
        self._left_s: float | None = None  # geschätzte Sekunden bis dahin
        self._told_lap: int | None = None  # "Box diese Runde" gesagt
        self._reminded = self._next_told = False
        self._window: bool | None = None
        self.view: dict | None = None  # Anzeige in der Boxengasse, None auf der Strecke
        self._from: float | None = None  # m bis zum Standplatz bei der Einfahrt
        self._lane_ends: dict[str, float] = {}  # Rundenanteile von Ein- ("in") und Ausfahrt ("out")
        self._own_ends: set[str] = set()  # davon selbst gefahren, genauer als bei anderen beobachtet
        self._pct: float | None = None  # letzter eigener Messpunkt
        self._own_stall: float | None = None  # wo du zuletzt standest, falls iRacing den Platz nicht meldet
        self._marks: list[int] = []  # noch nicht angesagte Entfernungen
        self._stopped = self._serviced = False

    # --- Zeitverlust und Position ------------------------------------------------------

    @property
    def entry_pct(self) -> float | None:
        """Rundenanteil der Boxeneinfahrt; bekannt, sobald du einmal hineingefahren bist."""
        return self._lane_ends.get("in")

    @property
    def exit_pct(self) -> float | None:
        """Rundenanteil der Boxenausfahrt; bekannt, sobald du oder ein anderer einmal hinausgefahren ist."""
        return self._lane_ends.get("out")

    @property
    def lane_ends(self) -> dict[str, dict]:
        """Was über Ein- und Ausfahrt bekannt ist, zum Merken für die nächste Session (siehe pitlanes.py)."""
        return {end: {"pct": round(pct, 5), "own": end in self._own_ends} for end, pct in self._lane_ends.items()}

    @lane_ends.setter
    def lane_ends(self, known: dict[str, dict]) -> None:
        self._lane_ends = {end: e["pct"] for end, e in known.items()}
        self._own_ends = {end for end, e in known.items() if e["own"]}

    def on_cars(self, now: float, cars: list[CarState], player_idx: int, lap_time: float | None) -> None:
        self._me = next((c for c in cars if c.idx == player_idx), None)
        self._cars, self._lap_time = cars, lap_time
        inside: dict[int, tuple[float, float] | None] = {}
        before = {c.idx: c for c in self._last_cars}
        self._last_cars = cars
        for c in cars:
            if (old := before.get(c.idx)) is not None and old.on_pit_road != c.on_pit_road and min(old.pct, c.pct) >= 0:
                self._learn_end("in" if c.on_pit_road else "out", old.pct, c.pct, own=False)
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

    def update(self, s: TelemetrySample, info: dict, fuel: dict | None, race: bool,
               called: bool = False) -> list[PitEvent | PitBox | PitExit]:
        """Mehrmals pro Sekunde; liefert, was der Renningenieur sagen soll. called: eine Flagge ruft dich an die Box."""
        now = s.session_time
        if now < max(self._entered, self._left, self._speeding_at):  # neue Session
            kept = self.losses, self._lane_ends, self._own_ends, self._own_stall, self._clock
            self.__init__()
            self.losses, self._lane_ends, self._own_ends, self._own_stall, self._clock = kept
            self._clock.stop()
        if self._was_on_road is not None and self._pct is not None and self._was_on_road != s.on_pit_road:
            self._learn_end("in" if s.on_pit_road else "out", self._pct, s.lap_dist_pct, own=True)
        self._pct = s.lap_dist_pct
        ahead = self._to_entry(s, info)
        events = self._lane(now, s, info, fuel, race, ahead)
        events += self._stall(s, info)
        self.due = None
        if race and not s.on_pit_road:
            events += self._strategy(s, info.get("tank"), fuel, ahead)
        if any(e.kind in ("approach", "box", "box_again") for e in events):
            self._entry_said = now
        elif not s.on_pit_road:
            events += self._entry(now, s, ahead, bool(info.get("approaching")),
                                  called or self.due is not None or self._last_drops(s, fuel))
        return events

    @staticmethod
    def _last_drops(s: TelemetrySample, fuel: dict | None) -> bool:
        """Der Sprit reicht nicht mehr für die nächste Runde, und das Ziel ist noch nicht in Reichweite."""
        left, goal = (fuel or {}).get("laps_left"), (fuel or {}).get("laps_to_go")
        return left is not None and left - (1.0 - s.lap_dist_pct) < RESERVE_LAPS and (goal is None or left < goal)

    def _to_entry(self, s: TelemetrySample, info: dict) -> float | None:
        """Meter bis zur Boxeneinfahrt, gemessen entlang der Strecke; None, wenn sie unbekannt oder schon vorbei ist."""
        entry, length = self._lane_ends.get("in", info.get("entry_pct")), info.get("length")
        if entry is None or not length or s.on_pit_road:
            return None
        ahead = (entry - s.lap_dist_pct) % 1.0
        return ahead * length if ahead < 0.5 else None

    def _entry(self, now: float, s: TelemetrySample, ahead: float | None, approaching: bool, wanted: bool) -> list[PitEvent | PitBox | PitExit]:
        """Countdown bis zur Einfahrt: auf der Zufahrt immer, davor nur, wenn du an die Box musst."""
        if ahead is None or ahead > 1.5 * ENTRY_MARKS[0]:
            self._entry_marks = list(ENTRY_MARKS)
            return []
        reached = [m for m in self._entry_marks if ahead - s.speed * LEAD_S <= m]
        self._entry_marks = [m for m in self._entry_marks if m not in reached]
        if (not reached or not (wanted or approaching) or now - self._left <= 20  # hinter der Ausfahrt gilt dieselbe Zone
                or ahead < 0.7 * min(reached) or now - self._entry_said < ENTRY_PAUSE_S):
            return []
        self._entry_said = now
        return [PitEvent("entry_mark", metres=min(reached))]

    def _lane(self, now: float, s: TelemetrySample, info: dict, fuel: dict | None, race: bool,
              ahead: float | None) -> list[PitEvent | PitBox | PitExit]:
        events: list[PitEvent | PitBox | PitExit] = []
        limit = info.get("limit")
        kmh = round(limit * 3.6) if limit else None
        on_road, before = s.on_pit_road, self._was_on_road
        self._was_on_road = on_road
        if on_road and before is False:
            self._entered, self._fuel_in = now, s.fuel_level
        elif before and not on_road:
            self._left = now
            self._limiter_left, self._limiter_at = LIMITER_TIMES, None
            self._exit_told = not race or now - self._entered < STOP_RANGE[0]
            self._told_lap, self._reminded, self._next_told = None, False, False

        if info.get("approaching") and not on_road:
            if not self._approached and now - self._left > 20 and kmh:  # hinter der Ausfahrt gilt dieselbe Zone
                # kurz nach der letzten Entfernung reicht das Limit
                metres = (None if ahead is None or now - self._entry_said < ENTRY_PAUSE_S else
                          round((ahead - s.speed * LEAD_S) / 10) * 10)
                events.append(PitEvent("approach", limit=kmh, metres=metres if metres and metres >= ENTRY_MIN_M else None))
            self._approached = True
        elif not on_road:
            self._approached = False
        if on_road and limit and s.speed > limit + SPEED_TOLERANCE and now - self._speeding_at >= REPEAT_S:
            self._speeding_at = now
            events.append(PitEvent("speeding", limit=kmh))
        events += self._limiter(now, on_road, info.get("limiter"))

        service = bool(info.get("service") and info.get("in_stall"))
        if service and not self._service:
            self._working, self._ready_at, self._soon_told = now, None, False
            if (info.get("repair") or 0) >= 1:
                events.append(PitEvent("repair", seconds=math.ceil(info["repair"])))
                self._ready_at = now + info["repair"]
            if (info.get("repair_opt") or 0) >= 1:
                events.append(PitEvent("repair_opt", seconds=math.ceil(info["repair_opt"])))
        elif self._service and not service and info.get("in_stall"):
            events.append(PitEvent("go"))
        events += self._stop_time(now, info, s.fuel_level) if service else []
        if not service:
            self._clock.stop()
            self._left_s = None
        self._service = service

        if not on_road and not self._exit_told and now - self._left >= SETTLE_S:
            self._exit_told = True
            left, goal = (fuel or {}).get("laps_left"), (fuel or {}).get("laps_to_go")
            short = None  # nur nach dem Tanken etwas zum Sprit sagen
            if (left is not None and goal is not None and self._fuel_in is not None
                    and s.fuel_level is not None and s.fuel_level > self._fuel_in):
                short = 0 if left >= goal else math.ceil(fuel["to_add"])
            events.append(PitExit(self.position(0.0), short))
        return events

    def _limiter(self, now: float, on_road: bool, limiter: bool | None) -> list[PitEvent | PitBox | PitExit]:
        """Nach der Ausfahrt noch eingeschaltet: erinnern, und danach sagen, wie spät er ausging."""
        late = now - self._left
        if on_road or late < LIMITER_S or not self._limiter_left and self._limiter_at is None:
            return []
        if not limiter:
            told, self._limiter_left, self._limiter_at = self._limiter_at, 0, None
            return [] if told is None or limiter is None or late > LIMITER_MAX_S else [PitEvent("limiter_late", seconds=late)]
        if self._limiter_left and (self._limiter_at is None or now - self._limiter_at >= LIMITER_AGAIN_S):
            self._limiter_left, self._limiter_at = self._limiter_left - 1, now
            return [PitEvent("limiter_off")]
        return []

    def _stop_time(self, now: float, info: dict, level: float | None) -> list[PitEvent | PitBox | PitExit]:
        """Geschätzte Standzeit und der Hinweis kurz vor ihrem Ende."""
        self._left_s = left = self._clock.update(now, info, level)
        if left is None or now - self._working < TELL_AFTER_S:
            return []
        if left >= TELL_MIN_S and (self._ready_at is None or now + left > self._ready_at + TELL_AGAIN_S):
            self._ready_at, self._soon_told = now + left, False
            return [PitEvent("service", seconds=round(left))]
        if left <= SOON_S and self._ready_at is not None and not self._soon_told:
            self._soon_told = True
            return [PitEvent("soon_optional" if (info.get("repair_opt") or 0) > left + 1 else "soon")]
        return []

    def _learn_end(self, end: str, before: float, now: float, own: bool) -> None:
        """Ein- oder Ausfahrt der Boxengasse, wie sie du oder ein anderer gerade passiert hat."""
        if abs((now - before + 0.5) % 1.0 - 0.5) <= JUMP and (own or end not in self._own_ends):
            self._lane_ends[end] = now
            if own:
                self._own_ends.add(end)

    def _along(self, pct: float, stall: float, length: float, info: dict) -> tuple[float, float, float | None]:
        """Lage auf der Linie von der Ein- bis zur Ausfahrt (0..1): du und deine Box; dazu m bis zur Ausfahrt."""
        def metres(x: float) -> float:
            return ((x - stall + 0.5) % 1.0 - 0.5) * length

        first = self._lane_ends.get("in")
        last = self._lane_ends.get("out", info.get("exit_pct"))
        begin = metres(first) if first is not None else 0.0
        end = metres(last) if last is not None else 0.0
        known = end > 0
        begin, end = begin if begin < 0 else -LANE_GUESS_M, end if known else LANE_GUESS_M
        here = metres(pct)
        return (min(1.0, max(0.0, (here - begin) / (end - begin))), -begin / (end - begin),
                max(0.0, end - here) if known else None)

    def _stall(self, s: TelemetrySample, info: dict) -> list[PitEvent | PitBox | PitExit]:
        """Weg bis zum Standplatz: Anzeige und Ansagen. Gemessen entlang der Strecke, also ungefähr."""
        if not s.on_pit_road:
            # auf der Ausfahrtsspur bleibt die Anzeige, bis du wieder auf der Strecke bist
            self.view = {**self.view, "phase": "exit", "distance": None, "way": 1.0, "limit": None, "speeding": False,
                         "limiter": info.get("limiter")} if self.view and info.get("approaching") else None
            self._from, self._marks = None, list(STALL_MARKS)
            self._stopped = self._serviced = False
            return []
        events: list[PitEvent | PitBox | PitExit] = []
        here, stall, length = bool(info.get("in_stall")), info.get("stall_pct"), info.get("length")
        if stall is None:
            if here:
                self._own_stall = s.lap_dist_pct
            stall = self._own_stall
        self._stopped |= here
        self._serviced |= bool(here and info.get("service"))
        distance = None
        if not self._stopped and stall is not None and length:
            ahead = (stall - s.lap_dist_pct) % 1.0
            distance = ahead * length if ahead < 0.5 else None  # sonst schon vorbei
        if distance is not None:
            if self._from is None:
                self._from = distance
                self._marks = [m for m in self._marks if m < distance]
                if distance >= FIRST_MARK_M:
                    events.append(PitEvent("stall", metres=round(distance / 10) * 10))
            reached = [m for m in self._marks if distance - s.speed * LEAD_S <= m]
            if reached:
                self._marks = [m for m in self._marks if m not in reached]
                events.append(PitEvent("stall_mark", metres=min(reached)))
        limit = info.get("limit")
        missed = distance is None and stall is not None and bool(length)
        phase = "stall" if here else "exit" if self._stopped or missed else "entry"
        way, box, to_exit = 0.0, 0.5, None
        if stall is not None and length:
            way, box, to_exit = self._along(s.lap_dist_pct, stall, length, info)
        if phase == "exit":
            distance = to_exit  # jetzt zählt der Weg bis zur Ausfahrt
        self.view = {
            "phase": phase,
            "distance": None if distance is None else round(distance),
            "way": box if phase == "stall" else way,
            "box": box,
            "limit": round(limit * 3.6) if limit else None,
            "speeding": bool(limit and s.speed > limit + SPEED_TOLERANCE),
            "limiter": info.get("limiter"),
            "service": bool(here and info.get("service")),
            "serviced": self._serviced,
            "remaining": None if self._left_s is None else math.ceil(self._left_s),
            "repair": math.ceil((info.get("repair") or 0) + (info.get("repair_opt") or 0)),
        }
        return events

    def _strategy(self, s: TelemetrySample, tank: float | None, fuel: dict | None, ahead: float | None) -> list[PitEvent | PitBox | PitExit]:
        events: list[PitEvent | PitBox | PitExit] = []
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
                events.append(PitBox(**self.due))
            elif not self._reminded and (s.lap_dist_pct >= REMIND_PCT if ahead is None else
                                         ahead - s.speed * LEAD_S <= ENTRY_MARKS[0]):
                self._reminded = True
                metres = None if ahead is None else round((ahead - s.speed * LEAD_S) / 50) * 50
                events.append(PitEvent("box_again", metres=metres or None))
        elif now_stage == "next" and not self._next_told:
            self._next_told = True
            events.append(PitEvent("next"))
        if tank and fuel and fuel.get("laps_to_go") is not None:
            after = fuel["laps_to_go"] - (1 - s.lap_dist_pct)  # Runden nach einem Stopp am Ende dieser Runde
            is_open = (after + MARGIN_LAPS) * fuel["per_lap"] <= tank
            if is_open and self._window is False and now_stage is None and fuel["laps_left"] < fuel["laps_to_go"]:
                events.append(PitEvent("window"))
            self._window = is_open
        return events
