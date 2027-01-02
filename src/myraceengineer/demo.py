"""Simulationsdemo auf Knopfdruck: ein kurzes simuliertes Rennen, solange iRacing nicht läuft.

Gefahren wird auf einer erfundenen Strecke oder mit eigenen aufgezeichneten Runden auf einer echten.

Die Demo nutzt die gespeicherten Einstellungen (Stimme, Ansagen, Modus), zeichnet aber nichts
auf und fragt Garage61 nicht ab. Verbindet sich iRacing, wird sie beendet.

Vorspulen rechnet die nächsten Sekunden ohne Wartezeit durch. Rückwärts kann die Simulation nicht laufen: Zum Zurückspulen
beginnt derselbe Ablauf mit demselben Zufall neu und wird bis zur gewünschten Stelle durchgerechnet. Eingriffe von der
Entwickler-Seite sind danach weg.
"""

from __future__ import annotations

import math
import random
import threading
from collections.abc import Callable
from typing import Any, cast

from myraceengineer.analysis import SessionStore
from myraceengineer.controller import LiveController, SpeakerFactory
from myraceengineer.feed import feed, make_engineer
from myraceengineer.friends import nicknames
from myraceengineer.garage61 import Garage61Service
from myraceengineer.laps import Lap
from myraceengineer.live import LiveSession
from myraceengineer.maira import example
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.replay import ReplaySource, recorded_tracks
from myraceengineer.telemetry.simulated import FUEL_PER_LAP, RACE_EVENTS, SCENARIOS, SIM_LAP_TIME, SimulatedSource
from myraceengineer.watchers.position import Route

# Etwa 10 Minuten Rennen; der Sprit reicht absichtlich nicht ganz, damit die Warnungen kommen;
# der Schauer zeigt die Ansagen zu Wetter und Reifen.
RACE: dict[str, Any] = {"laps": 7, "race_seconds": 600.0, "fuel": 16.0, "opponents": 9, "incident_rate": 0.3, "session_type": "Race",
        "rain": True, "traffic": True, "pit_stops": True, "events": RACE_EVENTS}


DEMO_FRIENDS = 2  # so viele Gegner heißen wie deine Freunde
FULL_RACE = "race"  # sonst einer der kurzen Abläufe aus SCENARIOS


class DemoUnavailable(RuntimeError):
    """Demo kann gerade nicht starten, weil eine echte Session läuft."""


class _PracticeHistory:
    """Ersatz für den SessionStore: ein kurzes simuliertes Training liefert Verbrauch und Bestzeit."""

    def __init__(self, source) -> None:
        practice = getattr(source, "practice", None)
        source = practice() if practice is not None else SimulatedSource(laps=2, realtime=False)
        self._session = LiveSession(info=source.session_info())
        self._best: Lap | None = None
        fastest = float("inf")
        for s in source.samples():
            lap = self._session.process(s)
            if lap is not None and lap.valid and lap.lap_time is not None and lap.lap_time < fastest:
                self._best, fastest = lap, lap.lap_time

    def seed(self, live: LiveSession) -> None:
        """Fliegender Start mitten im Rennen: Verbrauch und Rundenzeit sind schon gemessen."""
        live.fuel.usage.extend(self._session.fuel.usage)
        live.fuel.lap_times.extend(self._session.fuel.lap_times)

    def fuel_per_lap(self, meta: dict, exclude: str | None = None) -> float | None:
        return self._session.fuel.per_lap

    def personal_best(self, meta: dict, exclude: str | None = None) -> dict | None:
        best = self._best
        return {"session": "demo", "number": best.number, "lap_time": best.lap_time} if best else None

    def load_lap(self, session_id: str, number: int) -> Lap:
        assert self._best is not None  # nur nach personal_best() gefragt
        return self._best


class _NoGarage61:
    """Die Demo fragt nie bei Garage61 an."""

    def chosen_reference(self, meta: dict, settings: dict) -> None:
        return None


def demo_stints(source: SimulatedSource, session: LiveSession, settings: dict, laps: float) -> dict:
    """Plan für die Demo, auch für die Quelle: in so vielen Runden übernimmt ein Teamkollege aus der Freundesliste, sonst ein erfundener."""
    raw, lap = source.briefing_info(), session.best.lap_time if session.best else SIM_LAP_TIME
    change = (raw["time_total"] - raw["time_remain"] + laps * lap) / 60
    mate = next((f["iracing_name"] for f in settings["friends"]["list"] if f["team"] and f["iracing_name"]), "Tim Keller")
    me = settings["voice"]["driver"] or ("Ich" if settings["voice"]["lang"] == "de" else "Me")
    source.teammate = mate
    return {**settings["stints"], "enabled": True, "name": "", "drivers": [me, mate], "me": me, "change_minutes": [change, change + 12], "stops": 0, "window_laps": 1, "event_id": 0, "stint_by": "time", "rows": []}


EXAMPLE_LAPS = 3.4  # so weit ist das Beispielrennen: Bestzeit, Verbrauch, Abstände und Vergleich sind da


def example_session(settings: dict) -> LiveSession:
    """Stehengebliebenes Beispielrennen, in einem Zug durchgerechnet; spricht nicht und ändert sich nicht mehr."""
    source = SimulatedSource(**{**RACE, "rain": False}, seed=1, realtime=False)
    info = source.session_info()
    session = LiveSession(info=info, sectors=settings["engineer"]["sectors"], engineer=make_engineer(settings, info))
    session.stints.override = demo_stints(source, session, settings, EXAMPLE_LAPS + 2)
    session.nicknames = nicknames(settings["friends"]["list"])
    session.race = True
    last = float("-inf")
    try:
        for s in source.samples():
            session.process(s)
            if s.session_time - last >= 0.25:
                last = s.session_time
                if (cars := source.cars()) is not None:
                    session.update_cars(*cars)
                raw = source.briefing_info()
                session.update_car_state(raw)
                session.update_stints(raw, driving=True)
            if s.lap + s.lap_dist_pct >= EXAMPLE_LAPS + 1:
                break
    finally:
        source.close()
    return session


class _Run:
    def __init__(self, track: str | None = None, scenario: str = FULL_RACE) -> None:
        self.scenario = scenario
        self.track = track  # Aufzeichnung, None = erfundene Strecke
        self.stop = threading.Event()
        self.seed = random.randrange(2**31)  # nach dem Zurückspulen soll dasselbe passieren
        self.source: SimulatedSource | None = None
        self.history: _PracticeHistory | None = None
        self.rewind: float | None = None  # s Sitzungszeit: dort neu beginnen
        self._live: tuple[LiveSession, LiveController] | None = None
        self._next: tuple[LiveSession, LiveController] | None = None  # holt nach dem Zurückspulen noch auf
        self.thread: threading.Thread | None = None

    @property
    def live(self) -> tuple[LiveSession, LiveController] | None:
        """Bis der neue Durchlauf an der gewünschten Stelle ist, bleibt der alte sichtbar."""
        ready, source = self._next, self.source  # mehrere Threads fragen gleichzeitig
        if ready is not None and source is not None and not source.behind():
            self._live, self._next = ready, None
        return self._live

    def show(self, session: LiveSession, controller: LiveController) -> None:
        self._next = session, controller


class DemoRunner:
    def __init__(self, store: SettingsStore, speaker_factory: SpeakerFactory,
                 source_factory: Callable[[], SimulatedSource] | None = None,
                 sessions: SessionStore | None = None) -> None:
        self.store = store
        self.speaker_factory = speaker_factory
        self._source_factory = source_factory
        self._sessions = sessions
        self._lock = threading.Lock()
        self._run: _Run | None = None
        self._blocked = False

    @property
    def running(self) -> bool:
        return self._run is not None

    @property
    def controller(self) -> LiveController | None:
        run = self._run
        return run.live[1] if run is not None and run.live is not None else None

    @property
    def live(self) -> tuple[LiveSession, LiveController] | None:
        run = self._run
        return run.live if run is not None else None

    @property
    def source(self) -> SimulatedSource | None:
        """Laufende Quelle, für Eingriffe von der Entwickler-Seite."""
        run = self._run
        return run.source if run is not None and run.live is not None else None

    def status(self) -> dict:
        run = self._run
        return {"available": not self._blocked, "running": run is not None,
                "recorded": run is not None and run.track is not None,
                "scenario": run.scenario if run is not None else None}

    def tracks(self) -> list[dict]:
        """Echte Strecken aus den eigenen Aufzeichnungen, zuletzt gefahrene zuerst."""
        if self._sessions is None:
            return []
        return [{k: t[k] for k in ("id", "track", "config", "car", "count", "best")}
                for t in recorded_tracks(self._sessions)]

    def snapshot(self) -> dict:
        run = self._run
        if run is None or run.live is None:
            return {"connected": False}
        session, controller = run.live
        return {**session.snapshot(), **controller.status()}

    def mate_car(self) -> dict | None:
        """Renndaten des Teamkollegen, wie sie sonst über teamlink.py kämen."""
        run = self._run
        if run is None or run.live is None or run.source is None:
            return None
        session, raw = run.live[0], run.source.briefing_info()
        level, per_lap = raw.get("fuel_level"), session.fuel.per_lap
        fuel = {"level": level, "per_lap": per_lap, "laps_left": level / per_lap if per_lap and level is not None else None, "laps_to_go": None, "to_add": None}
        return {"fuel": fuel if level is not None else None, "damage": [], "incidents": None, "stop": session.stop.view, "age": 0}

    def maira(self) -> dict | None:
        """Kraft am Lenkrad, wie sie sonst aus MAIRA käme."""
        run = self._run
        return example(run.source.position) if run is not None and run.live is not None and run.source is not None else None

    def _ffb(self, run: _Run) -> dict:
        """Wie MairaLink.status(), mit erfundenen Werten."""
        source = run.source
        if source is None or not self.store.get()["maira"]["enabled"]:
            return {"state": "off"}
        return {"state": "ok", **example(source.position)}

    def use_route(self, route: Route) -> None:
        run = self._run
        if run is not None and run.live is not None:
            run.live[0].use_route(route)

    def fast_snapshot(self) -> dict:
        run = self._run
        return run.live[0].fast_snapshot() if run is not None and run.live is not None else {}

    def start(self, track: str | None = None, scenario: str = FULL_RACE) -> None:
        """Demo starten, track = ID aus tracks() oder None, scenario = FULL_RACE oder aus SCENARIOS; läuft sie schon, passiert nichts."""
        if track is not None and track not in {t["id"] for t in self.tracks()}:
            raise KeyError(track)
        if scenario != FULL_RACE and scenario not in SCENARIOS:
            raise KeyError(scenario)
        with self._lock:
            if self._blocked:
                raise DemoUnavailable("Demo nicht möglich, solange eine Live-Session läuft")
            if self._run is not None:
                return
            run = self._run = _Run(track, scenario)
            run.thread = threading.Thread(target=self._drive, args=(run,), name="demo", daemon=True)
            run.thread.start()

    def stop(self) -> None:
        with self._lock:
            run, self._run = self._run, None
        if run is not None:
            run.stop.set()
            if run.source is not None:
                run.source.stopping = True  # fährt der Teamkollege, kommen keine Messpunkte
            if run.thread is not None:
                run.thread.join(timeout=10)

    def skip(self, seconds: float) -> None:
        """Vor- oder (negativ) zurückspulen; mehrmals schnell nacheinander zählt zusammen."""
        with self._lock:
            run = self._run
            if run is None or run.source is None or run.live is None:
                return
            source = run.source
            if run.rewind is None and seconds >= 0 and not source.stopping:
                for said in list(run.live[1].engineer.history):  # das ist dann schon länger her
                    said["time"] -= seconds
                source.skip_to = source.position + seconds
                drop = getattr(run.live[1].speaker, "drop_below", None)
                if drop is not None:
                    drop(math.inf)  # was noch wartet, passt nicht mehr zur neuen Stelle
                return
            here = run.rewind if run.rewind is not None else source.position
            run.rewind = max(0.0, here + seconds)
            source.stopping = True

    def block(self) -> None:
        """Echte Telemetrie ist da: laufende Demo beenden und keine neue mehr zulassen."""
        with self._lock:
            self._blocked = True
        self.stop()

    def unblock(self) -> None:
        """Echte Session vorbei: Demo wieder zulassen."""
        with self._lock:
            self._blocked = False

    def _drive(self, run: _Run) -> None:
        try:
            while self._play(run):
                pass
        except Exception as exc:  # die Demo darf das Warten auf iRacing nie stören
            print(f"\nSimulationsdemo abgebrochen: {exc}")
        finally:
            with self._lock:
                if self._run is run:
                    self._run = None
            print("\nSimulationsdemo beendet")

    def _make_source(self, run: _Run) -> SimulatedSource:
        scenario = SCENARIOS.get(run.scenario)
        if run.track is not None and self._sessions is not None:
            return ReplaySource.from_store(self._sessions, run.track, scenario=scenario, seed=run.seed)
        if scenario is not None:
            return SimulatedSource(**scenario.source_args(SIM_LAP_TIME, FUEL_PER_LAP), seed=run.seed)
        return self._source_factory() if self._source_factory is not None else SimulatedSource(**RACE, seed=run.seed)

    def _play(self, run: _Run) -> bool:
        """Ein Durchlauf, nach dem Zurückspulen ab run.rewind; True: noch einmal, es wurde zurückgespult."""
        source = controller = None
        try:
            scenario, settings = SCENARIOS.get(run.scenario), self.store.get()
            source = self._make_source(run)
            source.rename_nearby([f["iracing_name"] for f in settings["friends"]["list"] if f["callouts"] and f["iracing_name"]][:DEMO_FRIENDS])
            with self._lock:
                source.skip_to, run.rewind = run.rewind or 0.0, None
                run.source = source
            info = source.session_info()
            engineer = make_engineer(settings, info)
            engineer.behind = source.behind
            session = LiveSession(info=info, sectors=settings["engineer"]["sectors"], engineer=engineer)
            session.ffb = lambda: self._ffb(run)
            history = run.history = run.history or _PracticeHistory(source)
            if scenario is not None and scenario.start_pct:
                history.seed(session)
            if scenario is not None and scenario.stint_change:
                session.stints.override = demo_stints(source, session, settings, scenario.stint_change)
            controller = LiveController(self.store, session, engineer, info, self.speaker_factory,
                                        cast(Garage61Service, _NoGarage61()), history=history)
            controller.start()
            controller.announce_preset()
            run.show(session, controller)
            if not source.skip_to:
                print("\nSimulationsdemo gestartet")
            for _ in feed(source, session, controller):
                if run.stop.is_set() or run.rewind is not None:
                    break
            # Rennen zu Ende: letzte Ansagen noch ausreden lassen
            while (not run.stop.is_set() and run.rewind is None
                   and not getattr(controller.speaker, "wait_idle", lambda timeout: True)(0.2)):
                pass
            with self._lock:  # ab jetzt zählt kein Knopfdruck mehr für diesen Durchlauf
                again = run.rewind is not None and not run.stop.is_set()
                if not again:
                    run.source = None
            return again
        finally:
            if controller is not None:
                controller.close(abort=run.stop.is_set() or run.rewind is not None)
            if source is not None:
                source.close()
