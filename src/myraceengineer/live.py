"""Live-Verarbeitung: Runden erkennen, speichern, Delta berechnen, Zustand fürs Dashboard bereitstellen."""

from __future__ import annotations

import threading

from myraceengineer import commands, ffb
from myraceengineer.analysis import DEFAULT_SECTORS, LapTrace, sector_summary
from myraceengineer.damage import DamageWatcher
from myraceengineer.engineer import RaceEngineer
from myraceengineer.flags import FlagWatcher
from myraceengineer.stints import StintWatcher
from myraceengineer.friend import FriendGroup, watched
from myraceengineer.fuel import FuelTracker
from myraceengineer.gaps import CarState, GapTracker, best_lap_ranking
from myraceengineer.laps import Lap, LapDetector, ReferenceLap, sector_cuts
from myraceengineer.hazard import HazardWatcher
from myraceengineer.pit import PitWatcher
from myraceengineer.progress import ProgressWatcher
from myraceengineer.recorder import SessionRecorder
from myraceengineer.rivals import RivalTracker
from myraceengineer.setups import SetupLog
from myraceengineer.settings import DEFAULTS
from myraceengineer.spotter import MIN_SPEED as SPOTTER_MIN_SPEED, Spotter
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
        self.friend = FriendGroup()
        self.stints = StintWatcher()
        self.race_length: float | None = None  # Dauer des Rennens laut iRacing, auch schon im Training
        self.race_length: float | None = None  # Dauer des Rennens laut iRacing, auch schon im Training
        self._race_start: float | None = None  # Sitzungszeit beim Rennstart, falls die Restzeit fehlt
        self.friend_rows = None  # setzt feed(), wenn die Quelle statt der Zeitenliste eigene Zeiten liefert
        self.pit_command = None  # setzt feed(): schickt Boxenaufträge an die Quelle
        self.auto_fuel = False  # setzt der LiveController
        self._tank: float | None = None
        self._was_on_pit_road = False
        self._neighbour_pit: dict[str, tuple[int, bool]] = {}
        self.spotter, self.flags, self.hazards = Spotter(), FlagWatcher(), HazardWatcher()
        self.damage, self.progress = DamageWatcher(), ProgressWatcher()
        self.watch_cfg = {k: DEFAULTS[k] for k in ("spotter", "flags", "damage", "progress", "friend", "stints")}  # setzt der LiveController
        self.race: bool | None = None  # laut Sessionart, setzt der LiveController
        self._grid: int | None = None  # Startplatz (in der Klasse)
        self._race_total: tuple[float | None, int | None] = (None, None)  # Dauer in s, Runden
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
            fuel = self.fuel.status(lap.samples[-1] if lap.samples else None)
            to_go = (fuel or {}).get("laps_to_go")
            self.engineer.on_lap(lap, previous_best, corner_ref, personal_best=alltime,
                                 fuel=None if to_go is not None and to_go < 0.05 else fuel)  # im Ziel egal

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

    def _plan_stints(self, session_time: float, remain: float | None, on_pit_road: bool) -> None:
        """Stintplan fortschreiben und fällige Erinnerungen ansagen (nur im Rennen)."""
        race = self.gaps.race if self.race is None else self.race
        if not race:
            return
        total, laps = self._race_total
        lap_time = self._gap_lap_time()
        if not total and laps and lap_time:
            total = laps * lap_time
        if self._race_start is None:
            self._race_start = session_time
        t = total - remain if total and remain is not None and remain <= total else session_time - self._race_start
        lang = self.engineer.lang if self.engineer is not None else "de"
        for text in self.stints.update(self.watch_cfg["stints"], t, total, lap_time, on_pit_road, lang):
            if self.engineer is not None:
                self.engineer.say_plan(text)

    def idle_tick(self, info: dict) -> None:
        """Du sitzt nicht im Auto (Teamkollege fährt): nur der Stintplan läuft weiter."""
        with self._lock:
            self.race_length = info.get("race_time_total") or self.race_length
            if info.get("time_total") or info.get("laps_total"):
                self._race_total = info.get("time_total"), info.get("laps_total")
                self.race_length = info.get("race_time_total") or self.race_length
            self._plan_stints(info["session_time"], info.get("remain"), bool(info.get("on_pit_road")))

    def update_cars(self, cars: list[CarState], player_idx: int) -> None:
        """Positionen aller Autos (einige Male pro Sekunde): Abstände und Ansagen."""
        with self._lock:
            lap_time = self._gap_lap_time()
            events = self.gaps.update(cars, player_idx, lap_time)
            self._watch_neighbour_pits(cars, player_idx)
            if self._last is not None:
                self.pit.on_cars(self._last.session_time, cars, player_idx, lap_time)
                self.hazards.on_cars(self._last.session_time, cars, player_idx, self._length)
            if self.engineer is not None:
                self.engineer.contacts.on_cars(cars, player_idx)
                if not self.progress.finished:  # im Ziel kommt die Zusammenfassung
                    self.engineer.on_gaps(self.gaps.status(), line=events["line"], close_behind=events["close_behind"])
                    self.engineer.on_traffic(events["traffic"])
                self._announce_ranking(events["line"])
            names = watched(self.watch_cfg["friend"])
            if names and self._last is not None:
                race = self.gaps.race if self.race is None else self.race
                for name, seen in self.friend.update(self._last.session_time, names, cars, player_idx,
                                                     (self.friend_rows or self.rivals.rows)(), lap_time, race):
                    if self.engineer is not None:
                        self.engineer.on_friend(name, seen)

    def update_pit(self, info: dict | None) -> None:
        """Boxengasse und Boxenstrategie, einige Male pro Sekunde."""
        with self._lock:
            if info is None or self._last is None:
                return
            self._tank = info.get("tank")
            self._auto_fuel()
            info = {**info, "length": self.info.track_length_m if self.info else None}
            events = self.pit.update(self._last, info, self.fuel.status(self._last), self.gaps.race)
            if self.engineer is not None:
                self.engineer.on_pit(events)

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
            self._plan_stints(s.session_time, s.session_time_remain, s.on_pit_road)
            progress = self.progress.update(
                now, race, s.lap, s.session_time_remain, s.session_laps_remain, self._race_total,
                self.gaps.class_position or self.gaps.position or 0, self._grid, s.on_pit_road, self.flags.checkered, cfg["progress"])
            if self.engineer is None:
                return
            if any(e["kind"] == "repair" for e in damage) or (info.get("engine") or 0) & 0x80 and cfg["damage"]["body"] \
                    and "damage" in self.engineer.callouts:
                flags = [f for f in flags if f != "repair"]  # dasselbe sagt schon die Schadensmeldung
            if any(e["kind"] == "summary" for e in progress) and "progress" in self.engineer.callouts:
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
        return self.hazards.ahead(s.lap_dist_pct) if self.watch_cfg["flags"]["distance"] and not s.on_pit_road else None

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
            if self.engineer.on_ranking(best_lap_ranking(self.rivals.rows())):
                self._ranking_due = None

    def update_car_state(self, info: dict | None) -> None:
        """Bremsbalance, ABS, TC und Streckentemperatur für die laufende Runde."""
        with self._lock:
            self.setups.on_car_state(info)
            if info:
                self._race_total = info.get("time_total"), info.get("laps_total")
                self.race_length = info.get("race_time_total") or self.race_length
                self._grid = info.get("grid_class_position") or info.get("grid_position")

    def update_setup(self, info: dict | None, tyres: dict | None = None) -> None:
        """Geladenes Setup und (in der Box) Reifenwerte; gespeichert wird nur bei Änderungen."""
        with self._lock:
            changed = self.setups.on_setup(info)
            changed = self.setups.on_tyres(tyres) or changed
            if changed and self.recorder is not None:
                self.recorder.save_setups(self.setups.setups, self.setups.tyres)

    def _watch_neighbour_pits(self, cars: list[CarState], player_idx: int) -> None:
        """Ansagen, wenn Vorder- oder Hintermann im Rennen an die Box geht."""
        status = self.gaps.status()
        if not self.gaps.race or not status or self.engineer is None:
            return
        for role in ("ahead", "behind"):
            near = status.get(role)
            car = next((c for c in cars if near and c.number == near["number"] and c.idx != player_idx), None)
            if car is None:
                continue
            before = self._neighbour_pit.get(role)
            self._neighbour_pit[role] = (car.idx, car.on_pit_road)
            if before == (car.idx, False) and car.on_pit_road:
                self.engineer.on_neighbour_pit(role, car.name)

    def _auto_fuel(self) -> None:
        s = self._last
        entered = s.on_pit_road and not self._was_on_pit_road
        self._was_on_pit_road = s.on_pit_road
        if not (entered and self.auto_fuel and self.gaps.race) or self.pit_command is None:
            return
        status = self.fuel.status(s)
        if status and status.get("to_add"):
            litres = commands.fuel_litres(status, self._tank)
            if self.pit_command("fuel", litres) and self.engineer is not None:
                self.engineer.command_reply("cmd_fuel", litres=litres)

    def command(self, action: str) -> str:
        """Boxenauftrag oder Abfrage, per Knopf oder Stimme; liefert die Antwort."""
        with self._lock:
            e, s = self.engineer, self._last
            if e is None:
                return ""
            if action == "quiet":
                e.quiet = not e.quiet
                return e.command_reply("cmd_quiet" if e.quiet else "cmd_loud")
            if action in commands.PIT or action == commands.FUEL_ACTION:
                if self.pit_command is None or s is None:
                    return e.command_reply("cmd_not_in_car")
                if action == commands.FUEL_ACTION:
                    status = self.fuel.status(s)
                    if status and status["to_add"] == 0:  # fuel 0 hieße für iRacing: die zuletzt eingestellte Menge
                        return e.command_reply("cmd_fuel_enough" if self.pit_command("clear_fuel", 0) else "cmd_not_in_car")
                    litres = commands.fuel_litres(status, self._tank)
                    sent = self.pit_command("fuel", litres)
                    return e.command_reply(("cmd_fuel" if litres else "cmd_fuel_keep") if sent else "cmd_not_in_car",
                                           litres=litres)
                sent = all([self.pit_command(name, value) for name, value in commands.PIT[action]])
                return e.command_reply(f"cmd_{action}" if sent else "cmd_not_in_car")
            if action == "fuel_status":
                return e.answer_fuel(self.fuel.status(s))
            if action == "position":
                p = self.gaps.class_position or self.gaps.position
                return e.command_reply("cmd_position" if p else "cmd_unknown", p=p)
            if action == "last_lap":
                return e.answer_lap(self.last_lap.lap_time if self.last_lap else None,
                                    self.best.lap_time if self.best else None)
            if action == "time_left":
                return e.answer_time(s.session_time_remain if s else None, s.session_laps_remain if s else None)
            if action == "friend":
                return e.answer_friend(self.friend.view)
            if action == "ffb":
                return e.answer_ffb(ffb.read())
            return ""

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

    def watch_alerts(self) -> tuple[dict | None, dict | None]:
        """Flagge und Schaden fürs Warnband."""
        with self._lock:
            in_pits = self._last is not None and self._last.on_pit_road
            return self._flag_alert(), None if in_pits else self.damage.alert(self.watch_cfg["damage"])

    def fast_snapshot(self) -> dict:
        """Nur die Werte, die sich ständig ändern; klein und schnell genug für viele Abrufe pro Sekunde."""
        with self._lock:
            s = self._last
            if s is None:
                return {}
            return {"lap": s.lap, "pct": s.lap_dist_pct, "elapsed": self.detector.elapsed(s), "delta": self.delta,
                    "delta_best": self.delta_best, "speed_kmh": s.speed_kmh, "gear": s.gear,
                    "flag_metres": (self._flag_alert() or {}).get("metres"),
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
                "friend": self.friend.view,
                "stints": self.stints.view,
                "race_length": self.race_length,
                "traffic": self.gaps.traffic(),
                "pit": self.pit.view,
                "flag_metres": (self._flag_alert() or {}).get("metres"),
                "side": self.spotter.side if self.watch_cfg["spotter"]["display"] else None,
                "delta_trace": [list(p) for p in self._delta_trace],
                "callouts": list(self.engineer.history)[::-1] if self.engineer else [],
                **summary,
            }
