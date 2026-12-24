from datetime import datetime

import pytest

from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.telemetry.simulated import SimulatedSource


@pytest.fixture
def recorded_session(tmp_path):
    """Eine aufgezeichnete Simulator-Session mit Out-Lap (Start mitten auf der Strecke) und 3 gültigen Runden."""
    src = SimulatedSource(laps=4, realtime=False, seed=11, start_pct=0.6)
    rec = SessionRecorder(tmp_path, src.session_info(), started=datetime(2026, 12, 21, 21, 0, 0))
    live = LiveSession(rec, info=src.session_info())
    for s in src.samples():
        live.process(s)
    return tmp_path, rec.path.name, live


@pytest.fixture(autouse=True)
def silent_cues(monkeypatch):
    """Tests spielen keine Töne auf dem Rechner ab."""
    from myraceengineer.voice import cue

    monkeypatch.setattr(cue, "_play_file", lambda path: None)


@pytest.fixture
def buttons_live():
    """(Session mit einem Messpunkt, Controller, Einstellungen, Gesagtes)"""
    from myraceengineer.controller import LiveController
    from myraceengineer.engineer import RaceEngineer
    from myraceengineer.settings import SettingsStore
    from myraceengineer.voice.speaker import CallbackSpeaker

    said, store = [], SettingsStore(None)
    source = SimulatedSource(laps=1, realtime=False, seed=1)
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)))
    session = LiveSession(info=source.session_info(), engineer=engineer)
    session.process(next(source.samples()))
    controller = LiveController(store, session, engineer, source.session_info(), lambda v: engineer.speaker)
    engineer.configure(varied=False)
    return session, controller, store, said
