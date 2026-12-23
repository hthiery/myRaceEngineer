"""Simulationsdemo auf Knopfdruck: ein kurzes simuliertes Rennen, solange iRacing nicht läuft.

Gefahren wird auf einer erfundenen Strecke oder mit eigenen aufgezeichneten Runden auf einer echten.

Die Demo nutzt die gespeicherten Einstellungen (Stimme, Ansagen, Modus), zeichnet aber nichts
auf und fragt Garage61 nicht ab. Verbindet sich iRacing, wird sie beendet.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from myraceengineer.analysis import SessionStore
from myraceengineer.controller import LiveController, SpeakerFactory
from myraceengineer.feed import feed, make_engineer
from myraceengineer.laps import Lap
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.replay import ReplaySource, recorded_tracks
from myraceengineer.telemetry.simulated import SimulatedSource

# Etwa 10 Minuten Rennen; der Sprit reicht absichtlich nicht ganz, damit die Warnungen kommen;
# der Schauer zeigt die Ansagen zu Wetter und Reifen.
RACE = {"laps": 7, "race_seconds": 600.0, "fuel": 16.0, "opponents": 9, "incident_rate": 0.3, "session_type": "Race",
        "rain": True, "traffic": True, "pit_stops": True}


class DemoUnavailable(RuntimeError):
    """Demo kann gerade nicht starten, weil eine echte Session läuft."""


class _PracticeHistory:
    """Ersatz für den SessionStore: ein kurzes simuliertes Training liefert Verbrauch und Bestzeit."""

    def __init__(self, source) -> None:
        practice = getattr(source, "practice", None)
        source = practice() if practice is not None else SimulatedSource(laps=2, realtime=False)
        self._session = LiveSession(info=source.session_info())
        self._best: Lap | None = None
        for s in source.samples():
            lap = self._session.process(s)
            if lap is not None and lap.valid and (self._best is None or lap.lap_time < self._best.lap_time):
                self._best = lap

    def fuel_per_lap(self, meta: dict, exclude: str | None = None) -> float | None:
        return self._session.fuel.per_lap

    def personal_best(self, meta: dict, exclude: str | None = None) -> dict | None:
        best = self._best
        return {"session": "demo", "number": best.number, "lap_time": best.lap_time} if best else None

    def load_lap(self, session_id: str, number: int) -> Lap:
        return self._best


class _NoGarage61:
    """Die Demo fragt nie bei Garage61 an."""

    def chosen_reference(self, meta: dict, settings: dict) -> None:
        return None


class _Run:
    def __init__(self, track: str | None = None) -> None:
        self.track = track  # Aufzeichnung, None = erfundene Strecke
        self.stop = threading.Event()
        self.live: tuple[LiveSession, LiveController] | None = None
        self.source: SimulatedSource | None = None
        self.thread: threading.Thread | None = None


class DemoRunner:
    def __init__(self, store: SettingsStore, speaker_factory: SpeakerFactory,
                 source_factory: Callable[[], SimulatedSource] | None = None,
                 sessions: SessionStore | None = None) -> None:
        self.store = store
        self.speaker_factory = speaker_factory
        self._source_factory = source_factory or (lambda: SimulatedSource(**RACE))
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
                "recorded": run is not None and run.track is not None}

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

    def fast_snapshot(self) -> dict:
        run = self._run
        return run.live[0].fast_snapshot() if run is not None and run.live is not None else {}

    def start(self, track: str | None = None) -> None:
        """Demo starten, track = ID aus tracks() oder None; läuft sie schon, passiert nichts."""
        if track is not None and track not in {t["id"] for t in self.tracks()}:
            raise KeyError(track)
        with self._lock:
            if self._blocked:
                raise DemoUnavailable("Demo nicht möglich, solange eine Live-Session läuft")
            if self._run is not None:
                return
            run = self._run = _Run(track)
            run.thread = threading.Thread(target=self._drive, args=(run,), name="demo", daemon=True)
            run.thread.start()

    def stop(self) -> None:
        with self._lock:
            run, self._run = self._run, None
        if run is not None:
            run.stop.set()
            run.thread.join(timeout=10)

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
        source = controller = None
        try:
            source = (ReplaySource.from_store(self._sessions, run.track) if run.track is not None
                      else self._source_factory())
            run.source = source
            info = source.session_info()
            settings = self.store.get()
            engineer = make_engineer(settings, info)
            session = LiveSession(info=info, sectors=settings["engineer"]["sectors"], engineer=engineer)
            controller = LiveController(self.store, session, engineer, info, self.speaker_factory,
                                        _NoGarage61(), history=_PracticeHistory(source))
            controller.start()
            run.live = (session, controller)
            print("\nSimulationsdemo gestartet")
            for _ in feed(source, session, controller):
                if run.stop.is_set():
                    break
            else:  # Rennen zu Ende: letzte Ansagen noch ausreden lassen
                while not run.stop.is_set() and not getattr(controller.speaker, "wait_idle", lambda timeout: True)(0.2):
                    pass
        except Exception as exc:  # die Demo darf das Warten auf iRacing nie stören
            print(f"\nSimulationsdemo abgebrochen: {exc}")
        finally:
            if controller is not None:
                controller.close(abort=run.stop.is_set())
            if source is not None:
                source.close()
            with self._lock:
                if self._run is run:
                    self._run = None
            print("\nSimulationsdemo beendet")
