from datetime import datetime
from pathlib import Path
from socketserver import BaseServer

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
def own_folders(tmp_path_factory, monkeypatch):
    """Tests lesen und schreiben nie die echten Einstellungen und Daten, auch wenn sie keinen Ordner angeben."""
    from myraceengineer import folders

    base = tmp_path_factory.mktemp("rechner")
    (base / "home").mkdir()
    (base / "work").mkdir()
    monkeypatch.setattr(Path, "home", lambda: base / "home")
    monkeypatch.setenv("LOCALAPPDATA", str(base / "local"))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.delenv(f"XDG_{name}_HOME", raising=False)
    monkeypatch.setattr(folders, "_source_dir", lambda: None)  # sonst gilt data/ im Projektordner
    monkeypatch.chdir(base / "work")


@pytest.fixture(autouse=True)
def quick_server_stop(monkeypatch):
    """Webserver enden sofort: Sonst wartet jeder Test beim Aufräumen bis zu 0,5 s auf die nächste Abfrage."""
    monkeypatch.setattr(BaseServer.serve_forever, "__defaults__", (0.02,))


@pytest.fixture(autouse=True)
def silent_cues(monkeypatch):
    """Tests spielen keine Töne auf dem Rechner ab."""
    from myraceengineer.voice import cue

    monkeypatch.setattr(cue, "_play_file", lambda path: None)
    monkeypatch.setattr(cue, "_play_data", lambda data: None)


@pytest.fixture(autouse=True)
def no_github(monkeypatch):
    """Tests fragen nicht bei GitHub nach."""
    from myraceengineer import updates

    def offline(path):
        raise OSError("kein Netz in Tests")

    monkeypatch.setattr(updates, "fetch", offline)
