"""Neue Version auf Klick installieren, ohne Netz und ohne echtes Setup; das prüft installer/check.py auf GitHub."""

import hashlib
import io
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from myraceengineer import update_install, updates
from myraceengineer.dashboard import DashboardServer
from myraceengineer.dashboard.api import ApiError
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.update_install import SetupInstaller, UpdateError, fetch, launch
from myraceengineer.updates import Updates
from myraceengineer.voice.speaker import NullSpeaker

DATA = b"MZ" + b"s" * 600_000
SETUP = {"name": "myRaceEngineer-Setup-9.0.0.exe", "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest(), "url": "https://github.com/x"}


def until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    return check()


def serve(data):
    return lambda url, timeout: io.BytesIO(data)


def offline(url, timeout):
    raise OSError("kein Netz")


class Ended:
    """Setup, das sich beendet, ohne die App zu ersetzen."""

    def wait(self):
        return 5


@pytest.fixture
def make(tmp_path, monkeypatch):
    """Baut den Installer; launched sammelt die Starts des Setups."""
    launched, blocked = [], [""]
    monkeypatch.setattr(update_install, "launch", lambda file, port: launched.append((file.read_bytes(), port)) or Ended())

    def build(opener=None):
        return SetupInstaller(tmp_path / "updates", lambda: blocked[0], lambda: 3, lambda: 8765, opener or serve(DATA))
    return build, launched, blocked, tmp_path / "updates"


def test_loads_checks_and_starts_the_setup(make):
    build, launched, _, folder = make
    installer = build()
    assert installer.status(SETUP) == {"step": "", "progress": None, "error": "", "blocked": "", "unsaved": 3, "size_mb": 1}
    installer.start(SETUP)
    assert until(lambda: launched) == [(DATA, 8765)]
    assert until(lambda: installer.status(SETUP)["error"]) == "setup"  # die App lebt noch: es hat nicht geklappt
    assert [f.name for f in folder.iterdir()] == [SETUP["name"]]
    installer.tidy()
    assert not list(folder.iterdir())


@pytest.mark.parametrize("opener, error", [
    (serve(DATA[:-1]), "checksum"), (serve(DATA + b"x"), "checksum"), (serve(b"XX" + DATA[2:]), "checksum"), (offline, "download")])
def test_runs_nothing_that_is_not_the_published_file(make, opener, error):
    build, launched, _, folder = make
    installer = build(opener)
    installer.start(SETUP)
    assert until(lambda: installer.status(SETUP)["error"]) == error
    assert until(lambda: not installer.status(SETUP)["step"]) and not launched and not list(folder.iterdir())


def test_does_not_interrupt_driving(make):
    build, launched, blocked, _ = make
    asked, go = [], threading.Event()

    def slow(url, timeout):
        asked.append(url)
        go.wait(5)
        return io.BytesIO(DATA)
    installer = build(slow)
    blocked[0] = "driving"
    installer.start(SETUP)
    assert not asked and not installer.status(SETUP)["step"]
    blocked[0] = ""
    installer.start(SETUP)
    installer.start(SETUP)  # der zweite Klick zählt nicht
    assert until(lambda: asked)
    blocked[0] = "driving"  # beim Laden eingestiegen
    go.set()
    assert until(lambda: installer.status(SETUP)["error"]) == "driving" and not launched
    assert until(lambda: not installer.status(SETUP)["step"])
    blocked[0] = ""
    installer.start(SETUP)
    assert until(lambda: launched) and len(asked) == 1  # nicht noch einmal geladen


def test_quitting_the_app_stops_the_download(make):
    build, launched, _, folder = make
    installer = build()
    installer.close()
    installer.start(SETUP)
    assert not installer.status(SETUP)["step"] and not launched
    with pytest.raises(UpdateError):
        fetch(SETUP, folder, lambda share: None, serve(DATA), lambda: True)


def test_setup_gets_its_folder_and_no_trace_of_the_watchdog(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Mein Programm" / "python" / "pythonw.exe"))
    monkeypatch.setenv("MRE_WATCHDOG", "first")
    monkeypatch.setattr(update_install.subprocess, "Popen", lambda command, **kw: seen.update(command=command, **kw))
    launch(tmp_path / "updates" / "s.exe", 8797)
    assert {f"/DIR={tmp_path / 'Mein Programm'}", "/UPDATE=8797", "/SILENT", "/SUPPRESSMSGBOXES"} <= set(seen["command"])
    assert "MRE_WATCHDOG" not in seen["env"] and seen["env"] and seen["cwd"] == tmp_path / "updates"


def test_api(make, tmp_path, monkeypatch):
    build, launched, _, _ = make
    up = Updates("0.3.0", lambda: True, lambda path: [])
    monkeypatch.setattr(updates, "check", lambda version, ask: {"state": "outdated", "latest": "9.0.0", "setup": SETUP})
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), updates=up, update_install=build())
    try:
        up.status()
        assert until(lambda: up.status()["state"] == "outdated")
        by_hand = server.handle_api("GET", "/api/update", {}, None)
        assert not by_hand["installed"] and "install" not in by_hand and "setup" not in by_hand  # aus dem Quellcode
        with pytest.raises(ApiError):
            server.handle_api("POST", "/api/update/install", {}, {})
        monkeypatch.setattr(updates, "installed", lambda: True)
        assert server.handle_api("GET", "/api/update", {}, None)["install"]["unsaved"] == 3
        assert not launched
        server.handle_api("POST", "/api/update/install", {}, {})
        assert until(lambda: launched)
        assert up.status()["setup"] == SETUP  # die Antwort an die Seite verändert den gemerkten Stand nicht
    finally:
        server.httpd.server_close()


def test_app_knows_when_a_restart_would_hurt(tmp_path, monkeypatch):
    rt = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: "", cache_dir=tmp_path / "g"), tmp_path / "s", tmp_path / "v", record=False)
    try:
        assert (rt._no_restart(), rt._unsaved_laps()) == ("", 0)
        rows = [{"recorded": 90.1, "saved_id": None}, {"recorded": 91.0, "saved_id": "x"}, {"recorded": None, "saved_id": None}]
        session = SimpleNamespace(last_seen=None, rivals=SimpleNamespace(rows=lambda: rows))
        rt._live = (session, None)
        assert (rt._no_restart(), rt._unsaved_laps()) == ("", 1)
        session.last_seen = time.monotonic()
        assert rt._no_restart() == "driving"
        rt._live = None
        monkeypatch.setattr(type(rt.demo), "running", property(lambda self: True))
        assert rt._no_restart() == "demo"
    finally:
        monkeypatch.undo()
        rt._live = None
        rt.close()
