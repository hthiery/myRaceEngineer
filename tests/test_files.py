"""Sicheres Schreiben: gesperrte Dateien, Abbruch und alle Stellen, die es benutzen."""

import json
import stat
import sys
import threading
from pathlib import Path

import pytest

from myraceengineer import discord, files
from myraceengineer.files import read_text, write_json, write_text
from myraceengineer.pitlanes import PitLanes
from myraceengineer.recorder import read_session
from myraceengineer.settings import SettingsStore


@pytest.fixture
def busy(monkeypatch):
    """Die Zieldatei ist bei den ersten `times` Versuchen gesperrt."""
    monkeypatch.setattr(files, "RETRY_S", 0)
    state, replace_file = {"times": 2, "tries": 0}, Path.replace

    def replace(self, target):
        state["tries"] += 1
        if state["tries"] <= state["times"]:
            raise PermissionError("wird gelesen")
        return replace_file(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    return state


@pytest.mark.parametrize("write", [
    lambda p: write_json(p / "x.json", {"a": 1}),
    lambda p: SettingsStore(p / "settings.json").update({"voice": {"rate": 3}}),
    lambda p: PitLanes(p).put("monza", {"in": {"pct": 0.9, "own": True}}),
    lambda p: discord.save_token(p / "discord.json", "123", {"access_token": "t"}),
], ids=["json", "settings", "pitlanes", "discord"])
def test_waits_while_the_file_is_in_use(tmp_path, busy, write):
    write(tmp_path)
    assert busy["tries"] == 3
    file, = tmp_path.iterdir()  # keine Nebendatei bleibt liegen
    assert json.loads(file.read_text(encoding="utf-8"))


def test_gives_up_and_keeps_the_old_file(tmp_path, busy):
    path = tmp_path / "x.json"
    path.write_text("alt")
    busy["times"] = files.REPLACE_TRIES
    with pytest.raises(PermissionError):
        write_text(path, "neu")
    assert path.read_text() == "alt" and list(tmp_path.iterdir()) == [path]
    write_text(path, "neu")
    assert path.read_text() == "neu"


def test_reading_waits_while_the_file_is_replaced(tmp_path, monkeypatch):
    write_json(tmp_path / "session.json", {"laps": []})
    monkeypatch.setattr(files, "RETRY_S", 0)
    state, read = {"locked": 2}, Path.read_text

    def locked(self, *args, **kwargs):
        if state["locked"]:
            state["locked"] -= 1
            raise PermissionError("wird ersetzt")
        return read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    assert read_session(tmp_path)["laps"] == [] and state["locked"] == 0
    state["locked"] = files.REPLACE_TRIES
    with pytest.raises(PermissionError):  # wirklich gesperrt
        read_text(tmp_path / "session.json")
    assert state["locked"] == 0


@pytest.mark.skipif(sys.platform == "win32", reason="Dateirechte")
def test_private_files_are_only_readable_by_the_owner(tmp_path):
    (tmp_path / "x.tmp").write_text("Rest eines Abbruchs")
    write_text(tmp_path / "x.json", "geheim", private=True)
    assert stat.S_IMODE((tmp_path / "x.json").stat().st_mode) == 0o600


def test_settings_can_be_read_while_saving_waits(tmp_path, monkeypatch):
    store, saving, release = SettingsStore(tmp_path / "settings.json"), threading.Event(), threading.Event()

    def slow(*args):
        saving.set()
        assert release.wait(5)

    monkeypatch.setattr(files, "_replace", slow)
    writer = threading.Thread(target=store.update, args=({"voice": {"rate": 3}},))
    writer.start()
    got = []
    try:
        assert saving.wait(5)
        reader = threading.Thread(target=lambda: got.append(store.get()["voice"]["rate"]), daemon=True)
        reader.start()
        reader.join(2)
    finally:
        release.set()
        writer.join(5)
    assert got == [3]
