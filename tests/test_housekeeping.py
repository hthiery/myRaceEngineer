"""Aufräumen der Aufzeichnungen: gelöscht wird nur auf Wunsch, nur Altes, und nie die Bestzeit."""

import json
import shutil
from datetime import datetime
from urllib.request import Request, urlopen

import pytest

from myraceengineer import housekeeping
from myraceengineer.analysis import SessionStore
from myraceengineer.garage61 import Garage61Service
from myraceengineer.housekeeping import GOING, Housekeeping
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsError, SettingsStore
from myraceengineer.voice.speaker import NullSpeaker

NOW = datetime(2027, 3, 1)


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(housekeeping, "GB", 1000)  # 1 „GB“ = 1000 Bytes


def session(base, name, lap_time=90.0, amount=1000, car="GT3"):
    folder = base / name
    folder.mkdir(parents=True)
    (folder / "lap_001.csv").write_text("x" * amount)
    lap = {"number": 1, "lap_time": lap_time, "start_time": 0.0, "complete": True, "pit": False, "valid": True, "file": "lap_001.csv"}
    (folder / "session.json").write_text(json.dumps({"track": "Spa", "car": car, "started": name, "laps": [lap]}))
    return folder


def keeper(tmp_path, gb=2, auto=True):
    store = SettingsStore(None)
    store.update({"app": {"storage_gb": gb, "storage_cleanup": auto}})
    return Housekeeping(store, tmp_path, now=lambda: NOW)


def run(h):
    h.start()
    h.wait()
    return h.status()


def names(base):
    return sorted(d.name for d in base.iterdir())


OLD, MID, NEW = "20270101_100000_spa", "20270110_100000_spa", "20270225_100000_spa"


def test_nothing_is_deleted_by_default(tmp_path):
    app = SettingsStore(None).get()["app"]
    assert app["storage_cleanup"] is False and app["storage_gb"] == 5
    for name in (OLD, MID, NEW):
        session(tmp_path, name)
    state = run(keeper(tmp_path, auto=False))
    assert names(tmp_path) == [OLD, MID, NEW] and state["over"] and state["removed"] is None
    assert state["removable"]["count"] == 2 and state["removable"]["until"] == "2027-01-10" and state["sessions"] == 3


def test_oldest_go_first_and_only_as_many_as_needed(tmp_path):
    for name in (OLD, MID, NEW):
        session(tmp_path, name, amount=3000)
    session(tmp_path, "20270201_100000_monza", car="GT4", amount=100)
    state = run(keeper(tmp_path, gb=11))
    assert not state["over"] and state["removable"]["count"] == 0
    h = keeper(tmp_path, gb=9)
    state = run(h)
    assert OLD not in names(tmp_path) and {MID, NEW, "20270201_100000_monza"} <= set(names(tmp_path))
    assert state["removed"]["count"] == 1 and state["removed"]["bytes"] > 3000


def test_recent_sessions_and_foreign_folders_stay(tmp_path):
    session(tmp_path, NEW, amount=9000)
    session(tmp_path, "mein ordner", amount=9000)
    (tmp_path / "20260101_100000_fremd").mkdir()
    state = run(keeper(tmp_path, gb=1))
    assert set(names(tmp_path)) == {NEW, "mein ordner", "20260101_100000_fremd"}
    assert state["over"] and state["removable"]["count"] == 0 and state["removed"] is None


def test_the_best_lap_survives(tmp_path):
    session(tmp_path, OLD, lap_time=80.0)
    session(tmp_path, NEW, lap_time=90.0)
    run(keeper(tmp_path, gb=1))
    assert not (tmp_path / OLD).exists()
    best = SessionStore(tmp_path).personal_best({"track": "Spa", "car": "GT3"})
    assert best["lap_time"] == 80.0 and best["session"].startswith("_alltime/")


def test_a_folder_in_use_stays_complete(tmp_path, monkeypatch):
    session(tmp_path, OLD)
    session(tmp_path, MID)
    rename = type(tmp_path).rename

    def busy(self, target):
        if self.name == OLD:
            raise PermissionError("offen")
        return rename(self, target)

    monkeypatch.setattr(type(tmp_path), "rename", busy)
    state = run(keeper(tmp_path, gb=1))
    assert (tmp_path / OLD / "session.json").is_file() and (tmp_path / OLD / "lap_001.csv").is_file()
    assert state["removed"]["count"] == 1


def test_unreadable_sessions_stay_and_leftovers_go(tmp_path):
    (session(tmp_path, OLD) / "session.json").write_text("kaputt")
    session(tmp_path, GOING + MID)
    run(keeper(tmp_path, gb=1))
    assert names(tmp_path) == [OLD]


def test_no_limit_no_folder(tmp_path):
    session(tmp_path, OLD, amount=9000)
    h = keeper(tmp_path, gb=0)
    assert run(h)["over"] is False
    h.tidy()
    assert names(tmp_path) == [OLD]
    shutil.rmtree(tmp_path / OLD)
    assert run(keeper(tmp_path / "fehlt"))["bytes"] == 0


@pytest.mark.parametrize("value", [-1, 1001, 2.5, True, "5"])
def test_limit_is_checked(value):
    with pytest.raises(SettingsError):
        SettingsStore(None).update({"app": {"storage_gb": value}})


def test_api(tmp_path):
    for name in (OLD, MID):
        session(tmp_path / "sessions", name)
    store = SettingsStore(None)
    store.update({"app": {"storage_gb": 1}})
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False)
    rt.housekeeping._now = lambda: NOW
    try:
        url = rt.open_dashboard("127.0.0.1", 0).url + "api/storage"
        rt.housekeeping.wait()
        state = json.loads(urlopen(url).read())
        assert state["over"] and state["removable"]["count"] == 2 and names(tmp_path / "sessions") == [OLD, MID]
        state = json.loads(urlopen(Request(url, b"{}", {"Content-Type": "application/json"})).read())
        assert state["removed"]["count"] == 2 and names(tmp_path / "sessions") == ["_alltime"]
    finally:
        rt.close()


def test_the_announcement_waits_until_nobody_speaks(tmp_path, monkeypatch):
    monkeypatch.setattr(housekeeping, "VOICE_RETRY_S", 0.01)
    session(tmp_path, OLD, amount=5000)
    session(tmp_path, NEW, lap_time=80.0, amount=100)  # die Bestzeit, sonst bliebe die alte Runde als Kopie
    store, asked = SettingsStore(None), []
    store.update({"app": {"storage_gb": 2}})
    h = Housekeeping(store, tmp_path, now=lambda: NOW, announce=lambda gb: asked.append(gb) or len(asked) == 3)
    run(h)
    assert asked == [2, 2, 2]
    store.update({"app": {"storage_cleanup": True}})  # aufgeräumt gibt es nichts mehr zu sagen
    run(Housekeeping(store, tmp_path, now=lambda: NOW, announce=lambda gb: asked.append("doch") or True))
    assert "doch" not in asked


@pytest.mark.parametrize("change, session_on, restarted, spoken", [
    ({}, False, None, 1), ({"app": {"storage_voice": False}}, False, None, 0), ({"voice": {"enabled": False}}, False, None, 0),
    ({}, True, None, 0), ({}, False, "crash", 0)])
def test_what_is_said_after_the_start(tmp_path, monkeypatch, change, session_on, restarted, spoken):
    store, said = SettingsStore(None), []
    store.update({"voice": {"lang": "de"}})
    store.update(change)
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "s", tmp_path / "v", record=False)
    rt.voice_test, rt.restarted = said.append, restarted
    monkeypatch.setattr(Runtime, "current", property(lambda self: object() if session_on else None))
    try:
        assert rt._announce_storage(5) is True and len(said) == spoken
        assert all("mehr als 5 Gigabyte" in s for s in said)
        rt.voice_test = lambda text: False
        assert rt._announce_storage(5) is not bool(spoken)  # spricht gerade jemand, kommt es später noch einmal
    finally:
        rt.close()
