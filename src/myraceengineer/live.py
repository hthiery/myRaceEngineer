"""Live-Verarbeitung: Runden erkennen, speichern, Delta berechnen, Zustand fürs Dashboard bereitstellen."""

from __future__ import annotations

import threading

from myraceengineer.analysis import DEFAULT_SECTORS, LapTrace, sector_summary
from myraceengineer.engineer import RaceEngineer
from myraceengineer.fuel import FuelTracker
from myraceengineer.gaps import CarState, GapTracker, best_lap_ranking
from myraceengineer.laps import Lap, LapDetector, ReferenceLap, sector_cuts
from myraceengineer.pit import PitWatcher
from myraceengineer.recorder import SessionRecorder
from myraceengineer.rivals import RivalTracker
from myraceengineer.setups import SetupLog
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample

RANKING_DELAY_S = 4.0  # s nach der Linie: so lange braucht iRacing, bis die neue Zeit in der Liste steht
_DELTA_STEP = 0.005  # alle 0,5 % der Runde einen Punkt der Delta-Kurve merken


class LiveSession:
    """Verarbeitet den Sample-Strom und hält einen Schnappschuss für die Anzeige bereit.

    Das Live-Delta bezieht sich auf die Referenz: eine externe Runde (z. B. Garage61), wenn
    gesetzt, sonst die eigene Bestzeit dieser Session.
    """

    def __init__(
        self,
        recorder: SessionRecorder | None = None,
        info: SessionInfo | None = None,
        sectors: int = DEFAULT_SECTORS,
        engineer: RaceEngineer | None = None,
    ) -> None:
        self.detector = LapDetector()
        self.recorder = recorder
        self.info = info
        # Grenzen der Strecke; kennt die Quelle keine, zählt die Anzahl gleich langer Abschnitte
        self.sectors = sector_cuts((info.sector_starts if info else None) or sectors)
        self.engineer = engineer
        if engineer is not None:
            engineer.configure(sectors=self.sectors)
        self.best: ReferenceLap | None = None
        self.external: ReferenceLap | None = None
        self.external_info: dict | None = None
        self.last_lap: Lap | None = None
        self.alltime: dict | None = None  # Allzeit-Bestzeit mit diesem Auto auf dieser Strecke
        self.find_alltime = None  # liest (und speichert) sie; ohne bleibt die Anzeige weg
        self.delta: float | None = None
        self.delta_best: float | None = None  # zur eigenen schnellsten Runde dieser Session
        self.laps: list[dict] = []
        self.fuel = FuelTracker()
        self.gaps = GapTracker()
        self.pit = PitWatcher()
        self._ranking_due: float | None = None  # Sitzungszeit, ab der die Wertung angesagt wird
        self.setups = SetupLog()
        self.rivals = RivalTracker()
        self._valid_traces: dict[int, LapTrace] = {}
        self._delta_trace: list[tuple[float, float]] = []
        self._splits: list[float | None] = []  # Zeit an den Sektorgrenzen der laufenden Runde
        self._split_from: tuple[float, float] | None = None  # letzter Punkt (Anteil der Runde, Zeit)
        self._last: TelemetrySample | None = None
        self.sample_count = 0
        self._lock = threading.Lock()

    @property
    def reference(self) -> ReferenceLap | None:
        """Externe Referenz; eine persönliche Bestzeit (alle Sessions) gilt nur, solange sie schneller ist."""
        ext = self.external
        if ext is not None and self._external_source() == "alltime" and self.best is not None:
            return self.best if self.best.lap_time < ext.lap_time else ext
        return ext or self.best

    def _external_source(self) -> str | None:
        if self.external is None:
            return None
        return (self.external_info or {}).get("source", "garage61")

    def process(self, s: TelemetrySample) -> Lap | None:
        self.sample_count += 1
        finished = self.detector.feed(s)
        with self._lock:
            if finished is not None:
                self._finish_lap(finished)
            self.setups.on_sample(s)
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
        extra = self.setups.on_lap()
        if self.recorder is not None and len(lap.samples) > 1:
            self.recorder.save_lap(lap, extra)
            if lap.valid and (self.alltime is None or lap.lap_time < self.alltime["lap_time"]):
                self.update_alltime(new=True)
        used = self.fuel.on_lap(lap)
        sectors = None
        if lap.valid:
            trace = LapTrace.from_lap(lap)
            self._valid_traces[len(self.laps)] = trace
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
        if lap.valid and (self.best is None or lap.lap_time < self.best.lap_time):
            self.best = ReferenceLap(lap)
        if self.engineer is not None:
            alltime = self.external.lap_time if self._external_source() == "alltime" else None
            corner_ref = self.reference if self.external is not None else None
            if corner_ref is self.best and previous_best is not None:
                corner_ref = previous_best  # nicht mit sich selbst vergleichen
            self.engineer.on_lap(lap, previous_best, corner_ref, personal_best=alltime,
                                 fuel=self.fuel.status(lap.samples[-1] if lap.samples else None))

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
            lap_time = self._gap_lap_time()
            events = self.gaps.update(cars, player_idx, lap_time)
            if self._last is not None:
                self.pit.on_cars(self._last.session_time, cars, player_idx, lap_time)
            if self.engineer is not None:
                self.engineer.contacts.on_cars(cars, player_idx)
                self.engineer.on_gaps(self.gaps.status(), line=events["line"], close_behind=events["close_behind"])
                self.engineer.on_traffic(events["traffic"])
                self._announce_ranking(events["line"])

    def update_pit(self, info: dict | None) -> None:
        """Boxengasse und Boxenstrategie, einige Male pro Sekunde."""
        with self._lock:
            if info is None or self._last is None:
                return
            info = {**info, "length": self.info.track_length_m if self.info else None}
            events = self.pit.update(self._last, info, self.fuel.status(self._last), self.gaps.race)
            if self.engineer is not None:
                self.engineer.on_pit(events)

    def _announce_ranking(self, line: bool) -> None:
        """Außerhalb des Rennens kurz nach jeder Runde: Platz und Nachbarn nach Bestzeit."""
        if self._last is None:
            return
        now = self._last.session_time
        if line:
            self._ranking_due = None if self.gaps.race else now + RANKING_DELAY_S
        elif self._ranking_due is not None and now >= self._ranking_due:
            if self.engineer.on_ranking(best_lap_ranking(self.rivals.rows())):
                self._ranking_due = None

    def update_car_state(self, info: dict | None) -> None:
        """Bremsbalance, ABS, TC und Streckentemperatur für die laufende Runde."""
        with self._lock:
            self.setups.on_car_state(info)

    def update_setup(self, info: dict | None, tyres: dict | None = None) -> None:
        """Geladenes Setup und (in der Box) Reifenwerte; gespeichert wird nur bei Änderungen."""
        with self._lock:
            changed = self.setups.on_setup(info)
            changed = self.setups.on_tyres(tyres) or changed
            if changed and self.recorder is not None:
                self.recorder.save_setups(self.setups.setups, self.setups.tyres)

    def ask_next_corner(self) -> str:
        """Ansage für die nächste Kurve auf Knopfdruck."""
        with self._lock:
            return self.engineer.ask_next_corner() if self.engineer is not None else ""

    def ask_neighbour(self, which: str) -> str:
        """Auf Knopfdruck: wer in der Wertung vor ("ahead") oder hinter mir ("behind") ist."""
        with self._lock:
            if self.engineer is None:
                return ""
            return self.engineer.ask_neighbour(which, self.gaps.status(), best_lap_ranking(self.rivals.rows()))

    def _gap_lap_time(self) -> float | None:
        """Rundenzeit zum Umrechnen von Runden in Sekunden; vor der ersten Runde geschätzt."""
        if self.best is not None:
            return self.best.lap_time
        if self.last_lap is not None and self.last_lap.lap_time:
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
        ref = ReferenceLap(lap) if lap is not None else None
        with self._lock:
            self.external = ref
            self.external_info = info if ref is not None else None
            self._delta_trace = []

    @property
    def last_sample(self) -> TelemetrySample | None:
        return self._last

    def alert_inputs(self) -> tuple[dict | None, dict | None]:
        """Verkehr und Sprit fürs Warnband; in der Boxengasse ist beides überholt."""
        with self._lock:
            if self._last is not None and self._last.on_pit_road:
                return None, None
            fuel = self.fuel.status(self._last)
            return self.gaps.traffic(), {**fuel, "box": self.pit.due} if fuel else None

    def fast_snapshot(self) -> dict:
        """Nur die Werte, die sich ständig ändern; klein und schnell genug für viele Abrufe pro Sekunde."""
        with self._lock:
            s = self._last
            if s is None:
                return {}
            return {"lap": s.lap, "pct": s.lap_dist_pct, "elapsed": self.detector.elapsed(s), "delta": self.delta,
                    "delta_best": self.delta_best, "speed_kmh": s.speed_kmh, "gear": s.gear}

    def snapshot(self) -> dict:
        """JSON-fähiger Zustand für das Dashboard (thread-sicher)."""
        with self._lock:
            s = self._last
            info = self.info
            summary = sector_summary(list(self.laps), self.sectors)
            ref = self.reference
            if ref is not None and ref is self.external:
                reference = {"source": "garage61", **(self.external_info or {}), "lap_time": ref.lap_time}
            elif self.best is not None:
                reference = {"source": "own", "lap_time": self.best.lap_time}
            else:
                reference = None
            return {
                "connected": s is not None,
                "track": info.track if info else None,
                "car": info.car if info else None,
                "session_id": self.recorder.path.name if self.recorder else None,
                "lap": s.lap if s else None,
                "pct": s.lap_dist_pct if s else None,
                "elapsed": self.detector.elapsed(s) if s else None,
                "delta": self.delta,
                "delta_best": self.delta_best,
                "speed_kmh": s.speed_kmh if s else None,
                "gear": s.gear if s else None,
                "session_time_remain": s.session_time_remain if s else None,
                "session_laps_remain": s.session_laps_remain if s else None,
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
                "pit": self.pit.view,
                "delta_trace": [list(p) for p in self._delta_trace],
                "callouts": list(self.engineer.history)[::-1] if self.engineer else [],
                **summary,
            }
