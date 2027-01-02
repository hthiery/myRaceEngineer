"""Live-Verarbeitung: Runden erkennen, speichern, Delta berechnen, Zustand fürs Dashboard bereitstellen."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import replace

from myraceengineer import friends, pitorders, practice
from myraceengineer.analysis import DEFAULT_SECTORS, LapTrace, sector_summary
from myraceengineer.conditions import Conditions, difference, other_weather
from myraceengineer.engineer import RaceEngineer
from myraceengineer.events import FriendLap, NeighbourPit, RaceSummary, Side
from myraceengineer.laplog import LapLog
from myraceengineer.laps import Lap, LapDetector, ReferenceLap, sector_cuts
from myraceengineer.recorder import BackgroundRecorder, SessionRecorder
from myraceengineer.setups import LoadedSetup, SetupLog
from myraceengineer.settings import DEFAULTS
from myraceengineer.stintlog import StintLog
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.understanding import SMALL_TALK, Dialog, Heard, learned, understand, words
from myraceengineer.watchers.aheadoff import AheadOffWatcher
from myraceengineer.watchers.carlaps import CarLaps
from myraceengineer.watchers.damage import DamageWatcher
from myraceengineer.watchers.flags import FlagWatcher
from myraceengineer.watchers.start import PaceCarWatcher, StartWatcher
from myraceengineer.watchers.friendwatch import FriendWatcher, gap_to
from myraceengineer.watchers.fuel import FuelTracker, time_to_empty
from myraceengineer.watchers.gaps import SLOW, CarState, Gap, GapTracker, SlowFilter, Traffic, best_lap_ranking
from myraceengineer.watchers.hazard import HazardWatcher
from myraceengineer.watchers.pit import PitWatcher
from myraceengineer.watchers.pitstop import PitStop
from myraceengineer.watchers.position import PositionWatcher, Route
from myraceengineer.watchers.progress import ProgressWatcher
from myraceengineer.watchers.rejoin import RejoinWatcher
from myraceengineer.watchers.rivals import RivalTracker
from myraceengineer.watchers.spotter import MIN_SPEED as SPOTTER_MIN_SPEED, Spotter
from myraceengineer.watchers.straights import StraightWatcher
from myraceengineer.watchers.stints import StintWatcher, applies, planned_clock
from myraceengineer.watchers.teammate import TeammateWatcher, mate_driving

RANKING_DELAY_S = 4.0  # s nach der Linie: so lange braucht iRacing, bis die neue Zeit in der Liste steht
REJOIN_QUIET_S = 15.0  # s: so lange meldet der Verkehr kein Auto, das bei der Boxenausfahrt schon angesagt wurde
DRIVING_S = 3.0  # s ohne Messpunkt: du sitzt nicht mehr im Auto
RACING = 4  # irsdk_SessionState: das Rennen läuft
_DELTA_STEP = 0.005  # alle 0,5 % der Runde einen Punkt der Delta-Kurve merken


class LiveSession:
    """Verarbeitet den Sample-Strom und hält einen Schnappschuss für die Anzeige bereit.

    Das Live-Delta bezieht sich auf die Referenz: eine externe Runde (z. B. Garage61), wenn
    gesetzt, sonst die eigene Bestzeit dieser Session.
    """

    def __init__(
        self,
        recorder: SessionRecorder | BackgroundRecorder | None = None,
        info: SessionInfo | None = None,
        sectors: int = DEFAULT_SECTORS,
        engineer: RaceEngineer | None = None,
    ) -> None:
        self.detector = LapDetector()
        self.recorder = recorder
        self.info = info
        self.deviations: list[dict[str, str]] = []  # was iRacing anders liefert als erwartet, siehe telemetry/expected.py
        # Grenzen der Strecke; kennt die Quelle keine, zählt die Anzahl gleich langer Abschnitte
        self.sectors = sector_cuts((info.sector_starts if info else None) or sectors)
        self.engineer = engineer
        if engineer is not None:
            engineer.configure(sectors=self.sectors)
        self.best: ReferenceLap | None = None
        self.fair = True  # Bedingungen der Referenz berücksichtigen; setzt der LiveController
        self._best_in: dict[bool, ReferenceLap] = {}  # eigene Bestzeit im Nassen (True) und im Trockenen
        self._now = Conditions()  # Bedingungen, seit der letzten Linie; mitten in der Runde wechselt die Referenz nicht
        self.external: ReferenceLap | None = None
        self.external_info: dict | None = None
        self.last_lap: Lap | None = None
        self.alltime: dict | None = None  # Allzeit-Bestzeit mit diesem Auto auf dieser Strecke
        self.on_clean_lap: Callable[[], None] | None = None  # eine saubere Runde ist gespeichert; für den Setup-Assistenten
        self.find_alltime: Callable[[], dict | None] | None = None  # liest (und speichert) sie; ohne bleibt die Anzeige weg
        self.delta: float | None = None
        self.delta_best: float | None = None  # zur eigenen schnellsten Runde dieser Session
        self.laps: list[dict] = []
        self.dialog = Dialog()  # gesprochene Fragen und Rückfragen
        self.phrases: dict[str, dict[str, list[str]]] = {}  # Sprache -> eigene Wendungen, siehe listen.phrases
        self.fuel = FuelTracker()
        self.gaps = GapTracker()
        self._slow_filter = SlowFilter()
        self.pit = PitWatcher()
        self.pit_orders = False  # darf der Fahrer den Boxenstopp bestellen? Setzt der LiveController
        self.order_tyres: Callable[[pitorders.Order], bool] | None = None  # Befehl an die Quelle, setzt feed()
        self.order_fuel: Callable[[int], bool] | None = None  # ebenso, in Litern
        self.order_extra: Callable[[str, bool], bool] | None = None  # ebenso: Scheibe oder Schnellreparatur an oder ab
        self._extra_order, self._clear_order = pitorders.ExtraCheck(), pitorders.ClearCheck()
        self._order, self._fuel_order = pitorders.OrderCheck(), pitorders.FuelCheck()
        self._to_finish: pitorders.Fuel | None = None  # bis zum Ziel bestellt: bei der Einfahrt wird nachgerechnet
        self._reach = ""  # reicht die Bestellung bis zum Ziel? Siehe pitorders.to_finish(); leer = nicht gefragt
        self._in_lane = False
        self.stop = PitStop()  # Tanken, Reifen und Reparatur beim Stopp
        self.rejoin = RejoinWatcher()
        self._pit_info: dict | None = None
        self.ffb: Callable[[], dict] = lambda: {"state": "off"}  # Force Feedback aus MAIRA, für die Frage danach; setzen Runtime und Demo
        self.weather: dict | None = None  # für die Frage danach; setzt der LiveController
        self._rejoined = 0.0  # Sitzungszeit der letzten Ansage zur Boxenausfahrt
        self.spotter, self.flags, self.hazards = Spotter(), FlagWatcher(), HazardWatcher()
        self.damage, self.progress = DamageWatcher(), ProgressWatcher()
        self.start = StartWatcher()
        self.pace_car = PaceCarWatcher()
        self.stints = StintWatcher()
        self.stint_log: StintLog | None = None  # merkt sich gefahrene Stints über einen Neustart der App, setzt Runtime
        self.teammate = TeammateWatcher()
        self.car_laps = CarLaps()  # Runden des Autos, auch die der Teamkollegen
        self.lap_log: LapLog | None = None  # rettet sie über einen Neustart der App, setzt Runtime
        self._laps_event: int | None = None  # SubSessionID, zu der der gerettete Stand schon gelesen ist
        self._own_car: CarState | None = None
        self._green_at: float | None = None  # Sitzungszeit, für den Stintplan in Rennen nach Runden
        self.watch_cfg = {k: DEFAULTS[k] for k in ("spotter", "flags", "damage", "progress", "start")} | {"stints": {**DEFAULTS["stints"], "me": ""}}  # setzt der LiveController
        self.friend_watch = FriendWatcher()
        self.ahead_off = AheadOffWatcher()
        self.friends: list[dict] = []  # zu wem es Ansagen gibt, setzt der LiveController
        self.known_friends: list[dict] = []  # die ganze Liste, für Fragen nach ihnen
        self._field: dict[int, CarState] = {}  # alle Autos auf der Strecke oder an der Box
        self._race_places: dict[int, int] = {}  # Auto -> zuletzt bekannter Platz im Rennen; bleibt, wenn jemand aussteigt
        self.nicknames: dict[str, str] = {}  # für den Stintplan, auch von Freunden ohne Ansagen; siehe friends.nicknames()
        self._remain: tuple[float | None, int | None] = None, None  # Rest der Session vor dem ersten Messpunkt
        self.session_type: str | None = None  # wie iRacing sie nennt, für die Aufzeichnung; setzt der LiveController
        self.race: bool | None = None  # laut Sessionart, setzt der LiveController
        self.alone = False  # Einzel-Qualifying, setzt der LiveController
        self._timing: dict | None = None  # zuletzt von briefing_info(), auch wenn ein anderer fährt
        self._grid: int | None = None  # Startplatz (in der Klasse)
        self._race_total: tuple[float | None, int | None] = (None, None)  # Dauer in s, Runden
        self._ranking_due: float | None = None  # Sitzungszeit, ab der die Wertung angesagt wird
        self.setups = SetupLog()
        self.loaded_setup = LoadedSetup()  # für die Setup-Seite, auch bevor jemand fährt
        self.rivals = RivalTracker()
        self.straights = StraightWatcher()
        self.position = PositionWatcher()  # für die Karte beim Mitfahren
        self._valid_traces: dict[int, LapTrace] = {}  # für andere Sektorgrenzen; ohne Kanäle, sonst wüchse der Speicher um 2 MB je Runde
        self._delta_trace: list[tuple[float, float]] = []
        self._splits: list[float | None] = []  # Zeit an den Sektorgrenzen der laufenden Runde
        self._split_from: tuple[float, float] | None = None  # letzter Punkt (Anteil der Runde, Zeit)
        self._last: TelemetrySample | None = None
        self.last_seen: float | None = None  # time.monotonic() des letzten Messpunkts
        self.sample_count = 0
        self._lock = threading.Lock()

    @property
    def reference(self) -> ReferenceLap | None:
        """Externe Referenz; eine persönliche Bestzeit (alle Sessions) gilt nur, solange sie schneller ist.

        Ist es inzwischen nass und die Referenz im Trockenen gefahren (oder umgekehrt), zählen die eigenen Runden von jetzt.
        """
        ext, own = self.external, self.own_reference
        if ext is not None and self._unfit(ext):
            return own
        if ext is not None and self._external_source() == "alltime" and own is not None:
            return own if own.lap_time < ext.lap_time else ext
        return ext or own

    @property
    def own_reference(self) -> ReferenceLap | None:
        """Eigene Bestzeit dieser Session bei dieser Nässe; None, solange es dazu keine Runde gibt."""
        if self.best is None or not self._unfit(self.best):
            return self.best
        return self._best_in.get(bool(self._now.wet))

    def _unfit(self, ref: ReferenceLap) -> bool:
        return self.fair and other_weather(ref.lap.conditions, self._now)

    def _conditions(self, s: TelemetrySample) -> Conditions:
        return Conditions(self.setups.in_car.get("track_temp"), s.fuel_level, self.setups.in_car.get("wet"))

    def _external_source(self) -> str | None:
        if self.external is None:
            return None
        return (self.external_info or {}).get("source", "garage61")

    def process(self, s: TelemetrySample) -> Lap | None:
        self.sample_count += 1
        self.last_seen = time.monotonic()
        finished = self.detector.feed(s)
        with self._lock:
            if self.teammate.view is not None:  # du sitzt wieder selbst im Auto
                self.teammate.clear()
            if self._last is not None and s.session_time < self._last.session_time:
                self.gaps.new_session()
                self.stop.clear()
            if finished is not None:
                self._finish_lap(finished)
            elif self._now.wet is None or self._now.temp is None:  # gerade erst verbunden
                self._now = self._conditions(s)
            self.setups.on_sample(s)
            self.position.feed(s)
            straight = self.straights.feed(s, self._length)
            elapsed = self.detector.elapsed(s)
            self._track_splits(s.lap_dist_pct, elapsed)
            self.delta_best = (self.best.delta(s.lap_dist_pct, elapsed)
                               if self.best is not None and elapsed is not None else None)
            ref = self.reference
            if ref is not None and elapsed is not None:
                self.delta = ref.delta(s.lap_dist_pct, elapsed)
                if not self._delta_trace or s.lap_dist_pct - self._delta_trace[-1][0] >= _DELTA_STEP:
                    self._delta_trace.append((s.lap_dist_pct, self.delta))
            else:
                self.delta = None
            self._last = s
            if self.engineer is not None:
                self.engineer.on_sample(s, self.delta, ref)
                if straight is not None:
                    self.engineer.on_straight(straight, s.session_time)
        return finished

    def _track_splits(self, pct: float, elapsed: float | None) -> None:
        """Zeiten an den Sektorgrenzen der laufenden Runde mitschreiben."""
        if elapsed is None:
            self._splits, self._split_from = [], None
            return
        before = self._split_from
        if before is not None and elapsed < before[1]:  # neue Runde
            self._splits, before = [], (0.0, 0.0)
        while len(self._splits) < len(self.sectors) and pct >= self.sectors[len(self._splits)]:
            line = self.sectors[len(self._splits)]
            if before is None or pct <= before[0] or line < before[0]:
                self._splits.append(None)  # erst hinter der Grenze dazugekommen
            else:
                self._splits.append(before[1] + (elapsed - before[1]) * (line - before[0]) / (pct - before[0]))
        self._split_from = (pct, elapsed)

    def _split_times(self) -> list[float | None]:
        marks = [0.0, *self._splits]
        return [b - a if a is not None and b is not None else None for a, b in zip(marks, marks[1:])]

    def _finish_lap(self, lap: Lap) -> None:
        self.last_lap = lap
        self._delta_trace = []
        if lap.samples:
            lap.conditions = self._conditions(lap.samples[0])
            self._now = self._conditions(lap.samples[-1])
        own_before = self.own_reference  # passt zur Nässe von jetzt
        extra = self.setups.on_lap()
        if self.recorder is not None and len(lap.samples) > 1:
            self.recorder.save_lap(lap, extra, saved=lambda: self._on_saved(lap), session_type=self.session_type)
        used = self.fuel.on_lap(lap)
        sectors = None
        if lap.valid:
            trace = LapTrace.from_lap(lap)
            self._valid_traces[len(self.laps)] = trace.times_only()
            sectors = trace.sector_times(self.sectors)
        self.laps.append(
            {
                "number": lap.number,
                "lap_time": lap.lap_time,
                "valid": lap.valid,
                "pit": lap.pit,
                "incidents": lap.incidents,
                "complete": lap.complete,
                "sectors": sectors,
                "fuel": used,
            }
        )
        previous_best = self.best
        if lap.valid and lap.lap_time is not None and (self.best is None or lap.lap_time < self.best.lap_time):
            self.best = ReferenceLap(lap)
        if lap.valid and lap.lap_time is not None and lap.conditions is not None and (wet := lap.conditions.wet) is not None:
            if wet not in self._best_in or lap.lap_time < self._best_in[wet].lap_time:
                self._best_in[wet] = self.best if self.best is not None and self.best.lap is lap else ReferenceLap(lap)
        if self.engineer is not None and not self.progress.finished:  # die Auslaufrunde zählt nicht
            alltime = None
            if self.external is not None and self._external_source() == "alltime":  # die faire Runde ist nicht immer die schnellste
                alltime = (self.external_info or {}).get("personal_best") or self.external.lap_time
            corner_ref = self.reference if self.external is not None else None
            if corner_ref is self.own_reference and own_before is not None:
                corner_ref = own_before  # nicht mit sich selbst vergleichen
            if self.external is not None and self.fair:
                self.engineer.on_reference(self.external, self._now)
            fuel = self.fuel.status(lap.samples[-1] if lap.samples else None)
            to_go = (fuel or {}).get("laps_to_go")
            self.engineer.on_lap(lap, previous_best, corner_ref, personal_best=alltime, other_weather=own_before is not previous_best, own_best=own_before,
                                 fuel=None if to_go is not None and to_go < 0.05 else fuel)  # im Ziel egal

    def _on_saved(self, lap: Lap) -> None:
        """Die Runde liegt auf der Festplatte; läuft im Thread der Aufzeichnung, meist ohne Sperre."""
        if lap.valid and (self.alltime is None or lap.lap_time < self.alltime["lap_time"]):
            self.update_alltime(new=True)
        if lap.valid and self.on_clean_lap is not None:
            self.on_clean_lap()

    def update_alltime(self, new: bool = False) -> None:
        """Allzeit-Bestzeit lesen und sichern; ein Fehler dabei darf die Fahrt nicht stören."""
        if self.find_alltime is None:
            return
        try:
            best = self.find_alltime()
        except (OSError, ValueError, KeyError, StopIteration) as e:
            print(f"\nAllzeit-Bestzeit nicht gespeichert: {e}")
            return
        self.alltime = {**best, "new": new} if best else None

    def update_cars(self, cars: list[CarState], player_idx: int) -> None:
        """Positionen aller Autos (einige Male pro Sekunde): Abstände und Ansagen."""
        with self._lock:
            self._own_car = next((c for c in cars if c.idx == player_idx), None)
            self._field = {c.idx: c for c in cars}
            if self.gaps.race if self.race is None else self.race:
                self._race_places.update({c.idx: place for c in cars if (place := c.class_position or c.position)})
            else:
                self._race_places.clear()
            lap_time = self._gap_lap_time()
            near = [c for c in cars if c.idx == player_idx] if self.alone else cars  # wer wirklich um dich herum fährt
            events = self.gaps.update(near, player_idx, lap_time)
            self._check_rejoin(cars, player_idx, lap_time)
            if self._last is not None:
                self.pit.on_cars(self._last.session_time, cars, player_idx, lap_time)
                self.hazards.on_cars(self._last.session_time, near, player_idx, self._length)
                self.straights.on_gap(self._ahead_s(near, self._last))
            if self.engineer is not None:
                self.engineer.contacts.on_cars(near, player_idx)
                if not self.progress.finished:  # im Ziel kommt die Zusammenfassung
                    self.engineer.on_gaps(self.gaps.status(), line=events.line, close_behind=events.close_behind,
                                          close_ahead=self._with_nickname(events.close_ahead, cars))
                    self.engineer.on_traffic(self._with_nicknames(self._thin_out(events.traffic), cars))
                    self._watch_friends(cars, player_idx, lap_time, self._neighbour_pits(events.pit_in), self._watch_ahead_off(near, lap_time))
                self._announce_ranking(events.line)

    def _ahead_s(self, cars: list[CarState], s: TelemetrySample) -> float | None:
        """Sekunden bis zum nächsten Auto davor auf der Strecke, für den Windschatten."""
        ways = [(c.pct - s.lap_dist_pct) % 1.0 for c in cars if c is not self._own_car and c.pct >= 0 and not c.on_pit_road]
        return min(ways) * self._length / s.speed if ways and self._length and s.speed > 1.0 else None

    def _check_rejoin(self, cars: list[CarState], player_idx: int, lap_time: float | None) -> None:
        """Boxenausfahrt: Strecke frei oder wer kommt."""
        s, info = self._last, self._pit_info
        if self.alone:  # es kommt niemand
            self.rejoin.view, self.gaps.told = None, set()
            return
        if s is None or info is None:
            return
        race, ref = self.gaps.race if self.race is None else self.race, self.reference
        exit_pct = self.pit.exit_pct if self.pit.exit_pct is not None else info.get("exit_pct")
        events = self.rejoin.update(s, info, cars, player_idx, lap_time, exit_pct, race, ref.time_at if ref else None)
        if self.engineer is None or self.progress.finished:
            return
        self.engineer.on_rejoin(events)
        if events:
            self._rejoined = s.session_time
        spoken = "rejoin" in self.engineer.callouts and 0 <= s.session_time - self._rejoined < REJOIN_QUIET_S
        self.gaps.told = self.rejoin.told if spoken else set()

    def _with_nickname(self, gap: Gap | None, cars: list[CarState]) -> Gap | None:
        car = next((c for c in cars if gap is not None and c.idx == gap.idx), None)
        friend = friends.find(self.friends, {"user_id": car.user_id, "name": car.name}) if car is not None else None
        return replace(gap, nickname=friends.short_name(friend, gap.name)) if gap is not None and friend else gap

    def _thin_out(self, traffic: list[tuple[str, Traffic]]) -> list[tuple[str, Traffic]]:
        """Nach einem Unfall fährt das halbe Feld vorbei; angesagt wird dann nur das erste Auto."""
        s, near = self._last, self.gaps.traffic()
        if s is None:
            return traffic
        return self._slow_filter.update(s.session_time, s.speed < SLOW and not s.on_pit_road, traffic, bool(near and near["behind"]))

    def _with_nicknames(self, traffic: list[tuple[str, Traffic]], cars: list[CarState]) -> list[tuple[str, Traffic]]:
        """Freunde heißen in der Ansage so, wie sie in der Freundesliste stehen."""
        result = []
        for side, t in traffic:
            car = next(c for c in cars if c.idx == t.idx)
            friend = friends.find(self.friends, {"user_id": car.user_id, "name": car.name})
            result.append((side, replace(t, nickname=friends.short_name(friend, car.name)) if friend else t))
        return result

    def _neighbour_pits(self, pit_in: list[tuple[Side, CarState]]) -> set[int]:
        """Vorder- oder Hintermann fährt an die Box; liefert die Autos, die damit angesagt sind."""
        events = []
        for side, car in pit_in:
            friend = friends.find(self.friends, {"user_id": car.user_id, "name": car.name})
            events.append(NeighbourPit(side, car.name, friends.short_name(friend, car.name) if friend else ""))
        return {car.idx for _, car in pit_in} if events and self.engineer is not None and self.engineer.on_neighbour_pit(events) else set()

    def _watch_ahead_off(self, cars: list[CarState], lap_time: float | None) -> int | None:
        """Vordermann neben der Strecke; liefert ihn, solange diese Ansage für ihn zuständig ist."""
        s, me, ref = self._last, self._own_car, self.reference
        if s is None or me is None or self.engineer is None:
            return None
        fighting = self.gaps.race and not me.on_pit_road and not self.gaps.opening(me)
        car = self.ahead_off.update(s.session_time, self.gaps.ahead if fighting else None, cars, lap_time,
                                    ref.time_at if ref else None, ref.lap_time if ref else None)
        if car is not None:
            friend = friends.find(self.known_friends, {"user_id": car.user_id, "name": car.name})  # auch Freunde ohne eigene Ansagen
            self.engineer.on_ahead_off(friends.short_name(friend, car.name) if friend else "")
        return self.ahead_off.watching if "gaps" in self.engineer.callouts else None

    def _watch_friends(self, cars: list[CarState], player_idx: int, lap_time: float | None, told: set[int], off: int | None = None) -> None:
        """told: Autos, deren Fahrt an die Box schon als Vorder- oder Hintermann angesagt ist; off: ebenso neben der Strecke."""
        if self._last is None or self.engineer is None:
            return
        race = self.gaps.race if self.race is None else self.race
        events = self.friend_watch.update(self._last.session_time, self.friends, cars, player_idx, lap_time, race)
        if not race and any(isinstance(e, FriendLap) for e in events):  # im Training zählt der Platz nach Bestzeit
            timed = [r for r in self.rivals.rows() if r.get("best") and (r["me"] or r["same_class"])]
            places = {r["idx"]: i for i, r in enumerate(timed, start=1)}
            events = [replace(e, position=places.get(e.idx, 0)) if isinstance(e, FriendLap) else e for e in events]
        self.engineer.on_friends([e for e in events if not (e.kind == "pit_in" and e.idx in told or e.kind == "off" and e.idx == off)])

    def update_pit(self, info: dict | None) -> None:
        """Boxengasse und Boxenstrategie, einige Male pro Sekunde."""
        with self._lock:
            if info is None or self._last is None:
                return
            info = self._pit_info = {**info, "length": self.info.track_length_m if self.info else None}
            flag = (self.flags.alert(self.watch_cfg["flags"]) or {}).get("kind")
            events = self.pit.update(self._last, info, self.fuel.status(self._last), self.gaps.race,
                                     called=flag in ("flag_black", "flag_repair"))
            s, lane = self._last, self.pit.view or {}
            self.stop.update(s.session_time, s.lap, s.on_pit_road, s.fuel_level, info, lane.get("remaining"))
            if self.engineer is not None:
                self.engineer.on_pit(events)
                if (result := self._order.update(time.monotonic(), info.get("work"), info.get("compound"))) is not None:
                    self.engineer.on_tyre_order(*result, info)
                if (done := self._fuel_order.update(time.monotonic(), info, s.fuel_level)) is not None:
                    self.engineer.on_fuel_order(done, info, self._reach)
                for done, kind in self._extra_order.update(time.monotonic(), info):
                    self.engineer.on_extra_order(done, kind, info)
                if (done := self._clear_order.update(time.monotonic(), info)) is not None:
                    self.engineer.on_clear_order(done, info)
                if s.on_pit_road and not self._in_lane:
                    self._recheck_fuel(s, info)
            self._in_lane = s.on_pit_road

    def update_track(self, info: dict | None) -> None:
        """Spotter, Flaggen, Motorwarnungen und Rennverlauf; mehrmals pro Sekunde."""
        with self._lock:
            s, cfg = self._last, self.watch_cfg
            if info is None or s is None:
                return
            now, race = s.session_time, self.gaps.race if self.race is None else self.race
            moving = not s.on_pit_road and s.speed >= SPOTTER_MIN_SPEED
            sides = self.spotter.update(now, info.get("side"), moving, cfg["spotter"])
            flags = self.flags.update(now, info.get("flags"), race, cfg["flags"])
            hazard = self._hazard()
            if "yellow" in flags:
                self.hazards.told(hazard)
            if self.hazards.remind(hazard, self.flags.yellow and cfg["flags"]["yellow"]):
                flags.append("hazard")
            damage = self.damage.update(now, info, s.rpm, s.on_pit_road, cfg["damage"])
            progress = self.progress.update(
                now, race, s.lap, s.session_time_remain, s.session_laps_remain, self._race_total,
                self.gaps.class_position or self.gaps.position or 0, self._grid, s.on_pit_road, self.flags.checkered, cfg["progress"])
            if self.engineer is None:
                return
            if any(e.kind == "repair" for e in damage) or (info.get("engine") or 0) & 0x80 and cfg["damage"]["body"] \
                    and "damage" in self.engineer.callouts:
                flags = [f for f in flags if f != "repair"]  # dasselbe sagt schon die Schadensmeldung
            if any(isinstance(e, RaceSummary) for e in progress) and "progress" in self.engineer.callouts:
                flags = [f for f in flags if f != "checkered"]  # die Zusammenfassung sagt es auch
            self.engineer.on_spotter(sides)
            self.engineer.on_flags(flags, hazard)
            self.engineer.on_damage(damage)
            self.engineer.on_progress(progress, self.best.lap_time if self.best else None, s.incidents)

    @property
    def _length(self) -> float | None:
        return self.info.track_length_m if self.info else None

    def _hazard(self) -> dict | None:
        s = self._last
        return self.hazards.ahead(s.lap_dist_pct) if s is not None and self.watch_cfg["flags"]["distance"] and not s.on_pit_road else None

    def _flag_alert(self) -> dict | None:
        """Wichtigste Flagge mit dem, was dazu bekannt ist: Entfernung (m) oder das Auto hinter dir."""
        alert, s = self.flags.alert(self.watch_cfg["flags"]), self._last
        if alert is None or s is None or s.on_pit_road:
            return alert
        if alert["kind"] == "flag_yellow":
            return {**alert, **(self._hazard() or {})}
        if alert["kind"] == "flag_blue":
            car = min((c for c in self.gaps.nearby if c["role"] == "faster"), key=lambda c: c["gap"], default=None)
            return {**alert, **({k: car[k] for k in ("number", "name", "gap")} if car else {})}
        if alert["kind"] in ("flag_black", "flag_repair") and self.pit.entry_pct is not None and self._length:
            return {**alert, "metres": (self.pit.entry_pct - s.lap_dist_pct) % 1.0 * self._length}
        return alert

    def _announce_ranking(self, line: bool) -> None:
        """Außerhalb des Rennens kurz nach jeder Runde: Platz und Nachbarn nach Bestzeit."""
        if self._last is None:
            return
        now = self._last.session_time
        if line:
            self._ranking_due = None if self.gaps.race else now + RANKING_DELAY_S
        elif self._ranking_due is not None and now >= self._ranking_due:
            if self.engineer is not None and self.engineer.on_ranking(best_lap_ranking(self.rivals.rows())):
                self._ranking_due = None

    def update_car_state(self, info: dict | None) -> None:
        """Bremsbalance, ABS, TC und Streckentemperatur für die laufende Runde, dazu der Ablauf vor dem Start."""
        with self._lock:
            events = self.pace_car.update(info, self._length, self.watch_cfg["start"]) + self.start.update(info, self.watch_cfg["start"])
            if self.engineer is not None:
                self.engineer.on_start(events)
            self.setups.on_car_state(info)
            if info:
                self._log_lap(info, self._own_car)
                self._race_total = info.get("time_total"), info.get("laps_total")
                self._grid = info.get("grid_class_position") or info.get("grid_position")

    def update_stints(self, info: dict, driving: bool, tank_s: float | None = None) -> None:
        """Stintplan fortschreiben, einmal pro Sekunde; auch wenn ein Teamkollege fährt (driving = False).
        tank_s: so lange reicht ein voller Tank."""
        with self._lock:
            self._timing = info
            state, now = info.get("state"), info.get("time")
            if not self.race or now is None or state is not None and state > RACING:
                self.stints.clear()
                self._green_at = None
                return
            running = state in (RACING, None)
            fresh = running and self._green_at is None
            if not running or self._green_at is None or now < self._green_at:
                self._green_at = now
            lap_time, total, remain = self._gap_lap_time(), info.get("time_total"), info.get("time_remain")
            t = now - self._green_at
            if total:
                t = max(0.0, total - remain) if remain is not None and running else t
            elif info.get("laps_total") and lap_time:
                total = info["laps_total"] * lap_time
            s = self._last if driving else None  # den Tankinhalt kennt nur, wer selbst fährt
            left = time_to_empty(self.fuel.status(s), s.lap_dist_pct, lap_time) if s is not None else None
            cfg = self.watch_cfg["stints"]
            if not applies(cfg, info.get("event_ids") or ()):  # Plan für ein anderes Event
                cfg = {**cfg, "enabled": False}
            event = next(iter(info.get("event_ids") or ()), None)  # die SubSessionID: nur dieses eine Rennen
            log = self.stint_log if event is not None and self.stints.override is None else None
            if fresh and log is not None and event is not None and (saved := log.get(event)) is not None:
                self.stints.recall(saved, t)
            events = self.stints.update(cfg, t, total, lap_time, info.get("car_in_pits", False), driving,
                                        info.get("car_driver") or "", running, tank_s, left)
            if log is not None and event is not None and (memory := self.stints.memory()) is not None:
                log.put(event, memory)
            for row in self.stints.view["rows"] if self.stints.view else ():
                row["nickname"] = friends.nickname(self.nicknames, row["driver"])
            if self.engineer is not None:
                self.engineer.on_stints([replace(e, nickname=friends.nickname(self.nicknames, e.driver)) for e in events])

    def _log_lap(self, info: dict, car: CarState | None) -> None:
        """Einmal pro Sekunde, egal wer fährt: eine neue Runde des Autos in die Liste aufnehmen."""
        event = next(iter(info.get("event_ids") or ()), None)
        if self.lap_log is not None and event is not None and event != self._laps_event:
            self._laps_event = event
            if (saved := self.lap_log.get(event)) is not None:
                self.car_laps.recall(saved)
        if car is None:
            return
        added = self.car_laps.update(info.get("session_num"), info.get("time") or 0.0, car.lap, car.last_lap,
                                     info.get("car_driver") or "", not mate_driving(info))
        if added and self.lap_log is not None and event is not None:
            self.lap_log.put(event, self.car_laps.memory())

    def update_waiting(self, info: dict, cars: tuple[list[CarState], int] | None) -> None:
        """Einmal pro Sekunde, solange du nicht im Auto sitzt: Stand für die Warteansicht."""
        with self._lock:
            plan = self.stints.view
            planned = plan is not None and any(r["driver"] for r in plan["rows"])
            near, player_idx = cars or ([], None)
            self.teammate.update(info, near, player_idx, planned)
            self._own_car = None
            self._log_lap(info, next((c for c in near if c.idx == player_idx), None))
            if self.teammate.view is not None:
                self.teammate.view["best"] = self.car_laps.best
                self.teammate.view["laps"] = [{**x, "nickname": friends.nickname(self.nicknames, x["driver"])} for x in self.car_laps.laps]
                self.teammate.view["nickname"] = friends.nickname(self.nicknames, self.teammate.view["driver"])

    def update_remaining(self, time_remain: float | None, laps_remain: int | None) -> None:
        """Rest der Session, solange man nicht im Auto sitzt; alles andere bleibt beim letzten Messpunkt."""
        with self._lock:
            self._remain = time_remain, laps_remain
            self.start.view = None
            if self._last is not None:
                self._last = replace(self._last, session_time_remain=time_remain, session_laps_remain=laps_remain)

    def watch_presence(self) -> None:
        """Freunde ansagen, sobald sie in der Fahrerliste stehen, auch bevor jemand fährt."""
        with self._lock:
            events = self.friend_watch.present(self.friends, self.rivals.drivers())
            if self.engineer is not None:
                self.engineer.on_friends(events)

    def update_setup(self, info: dict | None, tyres: dict | None = None) -> None:
        """Geladenes Setup und (in der Box) Reifenwerte; gespeichert wird nur bei Änderungen."""
        with self._lock:
            self.loaded_setup.update(info, on_track=self._last is not None and not self._last.on_pit_road)
            changed = self.setups.on_setup(info)
            changed = self.setups.on_tyres(tyres) or changed
            if changed and self.recorder is not None:
                self.recorder.save_setups(self.setups.setups, self.setups.tyres)

    def see_setup(self, info: dict | None) -> None:
        """Geladenes Setup, solange man nicht im Auto sitzt: nur zum Anzeigen, aufgezeichnet wird erst beim Fahren."""
        with self._lock:
            self.loaded_setup.update(info)

    def current_setup(self) -> dict | None:
        with self._lock:
            return self.loaded_setup.view()

    def ask_next_corner(self) -> str:
        """Ansage für die nächste Kurve auf Knopfdruck."""
        with self._lock:
            return self.engineer.ask_next_corner() if self.engineer is not None else ""

    def practise(self, apex: float | None) -> str:
        """Nur die Kurve mit diesem Scheitel üben, None = wieder alle."""
        with self._lock:
            return self.engineer.practise(apex) if self.engineer is not None else ""

    def toggle_practice(self) -> str:
        """Auf Knopfdruck: die gerade gefahrene Kurve üben, an oder aus."""
        with self._lock:
            return self.engineer.toggle_practice() if self.engineer is not None else ""

    def toggle_corner_names(self) -> str:
        """Auf Knopfdruck: Kurvennamen ansagen, an oder aus."""
        with self._lock:
            return self.engineer.toggle_corner_names() if self.engineer is not None else ""

    def toggle_quiet(self) -> str:
        """Auf Knopfdruck: Funkstille an oder aus."""
        with self._lock:
            return self.engineer.toggle_quiet() if self.engineer is not None else ""

    def order_by_button(self, action: str) -> str:
        """Auf Knopfdruck für den nächsten Stopp bestellen oder abbestellen; ob es geklappt hat, sagt kurz darauf die Ansage."""
        with self._lock:
            if self.engineer is None:
                return ""
            wanted = pitorders.BUTTONS.get(action) or (self._extra_order.toggled(action, self._pit_info or {}),)
            return self._request_service(wanted, self.engineer)

    def _request_service(self, wanted: pitorders.Orders | str, engineer: RaceEngineer) -> str:
        """Beim nächsten Stopp Reifen wechseln, tanken, reparieren, Scheibe putzen; geht ein Teil nicht, wird nichts bestellt."""
        if not self.pit_orders:
            return engineer.reply("order_off")
        if self.order_tyres is None or self.order_fuel is None or self.order_extra is None or self.last_seen is None or time.monotonic() - self.last_seen > DRIVING_S:
            return engineer.reply("order_not_driving")
        info = self._pit_info or {}
        if wanted == pitorders.ASK:
            return engineer.answer_tyres(info)
        if wanted == pitorders.ASK_FUEL:
            return engineer.answer_refuel(info)
        if wanted == pitorders.ASK_ALL:
            return engineer.answer_service(info)
        if isinstance(wanted, str):
            return engineer.reply({pitorders.UNCLEAR_FUEL: "refuel_unclear", pitorders.UNCLEAR_ALL: "service_unclear"}.get(wanted, "order_unclear"))
        tyres = next((o for o in wanted if isinstance(o, pitorders.Order)), None)
        fuel = next((o for o in wanted if isinstance(o, pitorders.Fuel)), None)
        if tyres is not None and tyres.compound and tyres.compound not in info.get("compounds", ()):
            return engineer.reply(f"order_no_{tyres.compound}")
        extras = [o for o in wanted if isinstance(o, pitorders.Extra)]
        if info.get("fast_repairs") == 0 and any(e.kind == "fast_repair" and e.on for e in extras):
            return engineer.reply("fast_repair_gone")
        reach = ""
        if fuel is not None and fuel.finish:
            s = self._last
            if (found := pitorders.to_finish(self.fuel.status(s), info.get("tank"), 1.0 - s.lap_dist_pct if s else 0.0)) is None:
                return engineer.reply("refuel_no_usage" if self.fuel.per_lap is None or self.fuel.lap_time is None else "refuel_no_end")
            fuel, reach = found
        elif fuel is not None and (fuel := pitorders.amount(fuel, info.get("tank"))) is None:
            return engineer.reply("ans_no_data")
        self._clear_order = pitorders.ClearCheck()  # die neue Bestellung gilt
        if tyres is not None:
            if not self.order_tyres(tyres):
                return engineer.reply("order_not_driving")
            self._order.expect(tyres, time.monotonic())
        if fuel is not None:
            if not self.order_fuel(fuel.litres):
                return engineer.reply("order_not_driving")
            self._fuel_order.expect(fuel, time.monotonic())
            self._to_finish, self._reach = fuel if fuel.finish else None, reach
        for extra in extras:
            if not self.order_extra(extra.kind, extra.on):
                return engineer.reply("order_not_driving")
            self._extra_order.expect(extra, time.monotonic())
        if wanted == pitorders.NOTHING:  # ein Satz dazu statt vier
            self._order, self._fuel_order, self._extra_order = pitorders.OrderCheck(), pitorders.FuelCheck(), pitorders.ExtraCheck()
            self._clear_order.expect(time.monotonic())
            return engineer.order_sent(tyres=False, extras=True)
        return engineer.order_sent(tyres is not None, fuel is not None, bool(extras))

    def _recheck_fuel(self, s: TelemetrySample, info: dict) -> None:
        """In der Boxeneinfahrt: Hat sich der Bedarf bis zum Ziel seit der Bestellung geändert? Eine Änderung von Hand bleibt stehen."""
        before, self._to_finish = self._to_finish, None
        add = pitorders.ordered_fuel(info)
        if before is None or not self.pit_orders or self.order_fuel is None or add is None or abs(add - before.litres) > 1:
            return
        if (found := pitorders.to_finish(self.fuel.status(s), info.get("tank"), 0.0)) is None:
            return
        fuel, reach = found
        reach = "short" if reach == "later" else reach  # jetzt ist der Stopp
        if fuel == before and reach == "ok" or not self.order_fuel(fuel.litres):
            return
        if abs(fuel.litres - before.litres) > 1 or reach != "ok":  # ein Liter ist keine Ansage wert
            self._fuel_order.expect(fuel, time.monotonic())
            self._reach = reach

    def ask_neighbour(self, which: str) -> str:
        """Auf Knopfdruck: wer in der Wertung vor ("ahead") oder hinter mir ("behind") ist."""
        with self._lock:
            if self.engineer is None:
                return ""
            return self.engineer.ask_neighbour(which, self.gaps.status(), best_lap_ranking(self.rivals.rows()))

    def on_spoken(self, text: str) -> tuple[Heard, str]:
        """Frei formulierte Frage oder Befehl des Fahrers; liefert, was verstanden wurde, und die Antwort."""
        with self._lock:
            engineer = self.engineer
            if engineer is None:
                return Heard("unknown"), ""
            if (wish := practice.parse(words(text), engineer.lang)) is not None and not learned(text, engineer.lang, self.phrases.get(engineer.lang)):
                return Heard("sure", ("practise",), 1.0), engineer.practise_wish(wish)
            order = pitorders.parse_all(text, engineer.lang)
            if isinstance(order, tuple) or order in (pitorders.ASK, pitorders.ASK_FUEL, pitorders.ASK_ALL) or order and understand(text, engineer.lang).intents[:1] not in (("weather",), ("fuel",), ("damage",)):  # "Brauche ich Regenreifen?", "Muss ich tanken?", "Ist die Scheibe kaputt?"
                return Heard("sure", ("pit",), 1.0), self._request_service(order, engineer)
            heard = self.dialog.hear(text, engineer.lang, time.monotonic(), self.phrases.get(engineer.lang),
                                     friends.call_names(self.known_friends))
            if heard.kind == "ask":
                return heard, engineer.ask_back(heard.intents)
            if heard.kind != "sure":
                return heard, engineer.reply("hear_ok" if heard.kind == "no" else "hear_unknown")
            if heard.who:
                return heard, self._answer_friend(heard.intents[0], heard.who, engineer)
            return heard, self._answer(heard.intents[0], engineer)

    def _answer_friend(self, topic: str, who: str, engineer: RaceEngineer) -> str:
        """Platz, Abstand, Rundenzeit oder Box eines Freundes. Im Training zählen für Platz und Abstand die Bestzeiten."""
        mine = [f for f in self.known_friends if friends.short_name(f) == who]
        driver = next((d for d in self.rivals.drivers() if friends.find(mine, d)), None)  # auch, wer gerade dein Auto fährt
        if driver is None:
            return engineer.friend_says("absent", who)
        idx, me, race = driver["idx"], self._own_car, self.gaps.race if self.race is None else self.race
        rows, car = self.rivals.rows(), self._field.get(idx)
        best = {r["idx"]: r["best"] for r in rows if r.get("best")}
        if topic == "friend":
            timed = [r["idx"] for r in rows if r["idx"] in best and (r["me"] or r["same_class"])]
            place = self._race_places.get(idx) if race else timed.index(idx) + 1 if idx in timed else None
            return engineer.answer_friend_place(who, place, bool(driver.get("same_class", True)))
        if topic == "friend_lap":
            return engineer.answer_friend_lap(who, car.last_lap if car else None, best.get(idx) or (car.best_lap if car else None))
        if driver.get("me"):
            return engineer.friend_says("yours", who)
        if topic == "friend_gap" and not race:
            own = next((best.get(r["idx"]) for r in rows if r["me"]), None)
            return engineer.answer_friend_best(who, best.get(idx), own)
        if topic == "friend_pit" or car is None or car.on_pit_road:
            return engineer.friend_says("away" if car is None else "pit" if car.on_pit_road else "track", who)
        gap, laps = gap_to(car, me, self._gap_lap_time())
        return engineer.answer_friend_gap(who, gap, laps)

    def _answer(self, intent: str, engineer: RaceEngineer) -> str:
        s, gaps = self._last, self.gaps.status()
        if intent in ("ahead", "behind"):
            return engineer.ask_neighbour(intent, gaps, best_lap_ranking(self.rivals.rows()))
        if intent == "corner":
            return engineer.ask_next_corner()
        if intent in ("quiet_on", "quiet_off"):  # gesagt ist gesagt: kein Umschalten wie beim Knopf
            return engineer.set_quiet(intent == "quiet_on")
        if intent == "fuel":
            return engineer.answer_fuel(self.fuel.status(s))
        if intent == "position":
            ranking = None if gaps and gaps["race"] else best_lap_ranking(self.rivals.rows())
            return engineer.answer_position((ranking or gaps or {}).get("position"))
        if intent == "last_lap":
            return engineer.answer_last_lap(self.last_lap.lap_time if self.last_lap else None, self.best.lap_time if self.best else None)
        if intent == "time_left":
            seconds, laps = (s.session_time_remain, s.session_laps_remain) if s else self._remain
            return engineer.answer_time_left(seconds, laps)
        if intent == "start":
            cfg = self.watch_cfg["stints"]
            mine = cfg["enabled"] and applies(cfg, (self._timing or {}).get("event_ids") or ())
            return engineer.answer_start(self._timing, planned_clock(cfg) if mine else None)
        if intent == "clock":
            now = time.localtime()
            return engineer.answer_clock(now.tm_hour, now.tm_min)
        if intent == "damage":
            damage, pit = self.damage.report(), self._pit_info or {}
            shown = {kind for kind, _ in damage or ()} | ({"repair", "repair_opt"} if pit.get("in_stall") else set())
            repair, optional = (pit.get(kind) or 0.0 if kind in shown else 0.0 for kind in ("repair", "repair_opt"))
            return engineer.answer_damage(damage, repair, optional)
        if intent in SMALL_TALK:
            return engineer.answer_small_talk(intent)
        if intent == "repeat":
            return engineer.repeat_last()
        if intent == "incidents":
            return engineer.answer_incidents(s.incidents if s else None, engineer.incident_status())
        if intent == "weather":
            return engineer.answer_weather(self.weather)
        if intent in ("ffb", "clipping"):
            return engineer.answer_ffb(intent, self.ffb())
        if intent == "stint":
            return engineer.answer_stint(self.stints.view)
        return engineer.reply("hear_not_yet")

    def _gap_lap_time(self) -> float | None:
        """Rundenzeit zum Umrechnen von Runden in Sekunden; vor der ersten Runde geschätzt."""
        if self.best is not None:
            return self.best.lap_time
        if self.last_lap is not None and self.last_lap.lap_time and not self.last_lap.pit:  # mit Boxenstopp viel zu lang
            return self.last_lap.lap_time
        s = self._last
        elapsed = self.detector.elapsed(s) if s else None
        if s is not None and elapsed and s.lap_dist_pct > 0.2:
            return elapsed / s.lap_dist_pct
        return self.fuel.lap_time

    # --- Einstellungen während der Fahrt ------------------------------------------

    def set_sectors(self, sectors: int) -> None:
        """Anzahl gleich langer Sektoren ändern (ohne Wirkung, wenn die Grenzen der Strecke bekannt sind)."""
        if self.info is not None and self.info.sector_starts:
            return
        with self._lock:
            self.sectors = sector_cuts(sectors)
            self._splits = []
            for idx, trace in self._valid_traces.items():
                self.laps[idx]["sectors"] = trace.sector_times(self.sectors)
            if self.engineer is not None:
                self.engineer.configure(sectors=self.sectors)

    def set_external_reference(self, lap: Lap | None, info: dict | None = None) -> None:
        """Externe Referenzrunde setzen (None = wieder eigene Bestzeit)."""
        now = self.external
        if (now.lap if now is not None else None) is lap and (lap is None or self.external_info == info):
            return  # dieselbe: Kurve des Deltas und Kurvenvergleiche bleiben
        ref = ReferenceLap(lap) if lap is not None else None
        with self._lock:
            self.external = ref
            self.external_info = info if ref is not None else None
            self._delta_trace = []

    @property
    def last_sample(self) -> TelemetrySample | None:
        return self._last

    def team_data(self) -> dict | None:
        """Was die Wartenden im Team von iRacing nicht erfahren; None, solange keine Messpunkte kommen."""
        with self._lock:
            if self._last is None or self.last_seen is None or time.monotonic() - self.last_seen > DRIVING_S:
                return None
            fuel = self.fuel.status(self._last)
            return {"fuel": {k: round(v, 2) if (v := fuel[k]) is not None else None for k in ("level", "per_lap", "laps_left", "laps_to_go", "to_add")}
                    if fuel else None, "damage": self.damage.active(), "stop": self.stop.view}

    def alert_inputs(self) -> tuple[dict | None, dict | None]:
        """Verkehr und Sprit fürs Warnband; in der Boxengasse ist beides überholt."""
        with self._lock:
            if self._last is not None and self._last.on_pit_road:
                return None, None
            fuel = self.fuel.status(self._last)
            return self.gaps.band_traffic(), {**fuel, "box": self.pit.due} if fuel else None

    def watch_alerts(self) -> tuple[dict | None, dict | None]:
        """Flagge und Schaden fürs Warnband."""
        with self._lock:
            in_pits = self._last is not None and self._last.on_pit_road
            return self._flag_alert(), None if in_pits else self.damage.alert(self.watch_cfg["damage"])

    def use_route(self, route: Route) -> None:
        """Linie der Streckenkarte, an der sich die Lage des Autos misst."""
        with self._lock:
            self.position.use(route)

    def fast_snapshot(self) -> dict:
        """Nur die Werte, die sich ständig ändern; klein und schnell genug für viele Abrufe pro Sekunde."""
        with self._lock:
            s = self._last
            if s is None:
                return {}
            return {"lap": s.lap, "pct": s.lap_dist_pct, "elapsed": self.detector.elapsed(s), "delta": self.delta,
                    "delta_best": self.delta_best, "speed_kmh": s.speed_kmh, "gear": s.gear,
                    "flag_metres": (self._flag_alert() or {}).get("metres"),
                    **self.position.view(),
                    "side": self.spotter.side if self.watch_cfg["spotter"]["display"] else None}

    def snapshot(self) -> dict:
        """JSON-fähiger Zustand für das Dashboard (thread-sicher)."""
        with self._lock:
            s = self._last
            info = self.info
            summary = sector_summary(list(self.laps), self.sectors)
            ref = self.reference
            if ref is not None and ref is self.external:
                reference = {"source": "garage61", **(self.external_info or {}), "lap_time": ref.lap_time}
            elif ref is not None:
                reference = {"source": "own", "lap_time": ref.lap_time}
            else:
                reference = None
            if reference is not None and ref is not None and self.fair:
                reference["differs"] = difference(ref.lap.conditions, self._now)
            return {
                "connected": s is not None,
                "track": info.track if info else None,
                "track_config": info.track_config if info else None,
                "car": info.car if info else None,
                "session_id": self.recorder.path.name if self.recorder else None,
                "lap": s.lap if s else None,
                "pct": s.lap_dist_pct if s else None,
                **self.position.view(),
                "elapsed": self.detector.elapsed(s) if s else None,
                "delta": self.delta,
                "delta_best": self.delta_best,
                "speed_kmh": s.speed_kmh if s else None,
                "gear": s.gear if s else None,
                "session_time_remain": s.session_time_remain if s else self._remain[0],
                "session_laps_remain": s.session_laps_remain if s else self._remain[1],
                "splits": self._split_times(),
                "rpm": s.rpm if s else None,
                "best_lap": self.best.lap_time if self.best else None,
                "alltime_best": self.alltime,
                "incidents": s.incidents if s else None,
                "last_lap": self.last_lap.lap_time if self.last_lap else None,
                "reference": reference if ref is not None else None,
                "fuel": self.fuel.status(s),
                "gaps": self.gaps.status(),
                "traffic": self.gaps.traffic(),
                "pit": self.pit.view and {**self.pit.view, "rejoin": self.rejoin.view},
                "stop": self.stop.view,
                "flag_metres": (self._flag_alert() or {}).get("metres"),
                "side": self.spotter.side if self.watch_cfg["spotter"]["display"] else None,
                "start": self.start.view if self.watch_cfg["start"]["display"] else None,
                "stints": self.stints.view,
                "waiting": self.teammate.view,
                "delta_trace": [list(p) for p in self._delta_trace],
                "callouts": list(self.engineer.history)[::-1] if self.engineer else [],
                "coach": self.engineer.coach_view() if self.engineer else None,
                **summary,
            }


def press(session: LiveSession, action: str) -> str:
    """Knopf am Lenkrad: "corner", "corner_name", "practise", "ahead", "behind", "quiet" oder eine Bestellung für die Box (pitorders.BUTTONS und EXTRAS)."""
    if action in pitorders.BUTTONS or action in pitorders.EXTRAS:
        return session.order_by_button(action)
    if action == "quiet":
        return session.toggle_quiet()
    if action == "practise":
        return session.toggle_practice()
    if action == "corner_name":
        return session.toggle_corner_names()
    return session.ask_next_corner() if action == "corner" else session.ask_neighbour(action)
