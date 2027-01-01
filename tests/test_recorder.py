import json
import shutil
import threading
from dataclasses import replace
from datetime import datetime
from itertools import islice

import pytest

from myraceengineer import runtime as runtime_module
from myraceengineer.analysis import SessionStore
from myraceengineer.cli import LiveSession, main
from myraceengineer.garage61 import Garage61Service
from myraceengineer.laps import Lap
from myraceengineer.recorder import BackgroundRecorder, SessionRecorder, load_lap
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import NullSpeaker


def test_recorder_writes_laps_and_roundtrips(tmp_path):
    src = SimulatedSource(laps=2, realtime=False, seed=3)
    rec = SessionRecorder(tmp_path, src.session_info(), started=datetime(2026, 12, 21, 20, 0, 0))
    session = LiveSession(rec)
    for s in src.samples():
        session.process(s)

    assert rec.path.name == "20261221_200000_simulator_ring"
    meta = json.loads((rec.path / "session.json").read_text(encoding="utf-8"))
    assert meta["track"] == "Simulator Ring"
    assert [l["number"] for l in meta["laps"]] == [1, 2]
    assert meta["best_lap"] == pytest.approx(min(l["lap_time"] for l in meta["laps"]))

    original = session.last_lap
    loaded = load_lap(rec.path / "lap_002.csv")
    assert loaded.valid
    assert loaded.lap_time == pytest.approx(original.lap_time)
    assert len(loaded.samples) == len(original.samples)
    assert loaded.samples[10].speed == pytest.approx(original.samples[10].speed)


def test_cli_sim_run(tmp_path, capsys):
    rc = main(["live", "--sim", "--fast", "--laps", "2", "--seed", "1", "--no-voice", "--data-dir", str(tmp_path / "sessions"),
               "--config", str(tmp_path / "settings.json")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Runde   1:" in out and "gültig" in out
    sessions = list(d for d in (tmp_path / "sessions").iterdir() if d.name != "_alltime")
    assert len(sessions) == 1
    assert (sessions[0] / "lap_001.csv").exists()
    assert (sessions[0] / "lap_002.csv").exists()


class SlowRecorder(SessionRecorder):
    """Ein Laufwerk, das erst antwortet, wenn go gesetzt ist."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.go = threading.Event()

    def save_lap(self, *args, **kwargs):
        assert self.go.wait(10)
        super().save_lap(*args, **kwargs)


def _meta(rec):
    return json.loads((rec.path / "session.json").read_text(encoding="utf-8"))


def test_slow_drive_does_not_hold_up_the_session(tmp_path):
    src = SimulatedSource(laps=3, realtime=False, seed=3)
    slow = SlowRecorder(tmp_path, src.session_info())
    rec = BackgroundRecorder(slow)
    session = LiveSession(rec, info=src.session_info())
    store = SessionStore(tmp_path)
    session.find_alltime = lambda: store.alltime({"car": "Simulator GT3", "track": "Simulator Ring"})
    for s in src.samples():
        session.process(s)
    assert len(session.laps) == 3 and session.snapshot()["best_lap"]  # alles verarbeitet, noch nichts gespeichert
    assert _meta(rec)["laps"] == [] and session.alltime is None
    assert rec.close(0.05) is False
    slow.go.set()
    assert rec.close()
    assert [l["number"] for l in _meta(rec)["laps"]] == [1, 2, 3]
    assert session.alltime == {"lap_time": session.best.lap_time, "started": _meta(rec)["started"], "new": True}
    assert not list(rec.path.glob("*.tmp"))


def test_failed_lap_does_not_stop_the_recording(tmp_path, capsys):
    class Full(SessionRecorder):
        def save_lap(self, lap, *args):
            if lap.number == 1:
                raise OSError("Laufwerk voll")
            super().save_lap(lap, *args)

    rec = BackgroundRecorder(Full(tmp_path, SimulatedSource().session_info()))
    samples = list(islice(SimulatedSource(realtime=False).samples(), 5))
    for number in (1, 2):
        rec.save_lap(Lap(number, samples))
    assert rec.close()
    assert "Laufwerk voll" in capsys.readouterr().out
    assert [l["number"] for l in _meta(rec)["laps"]] == [2]


def test_setups_are_saved_as_they_were(tmp_path):
    slow = SlowRecorder(tmp_path, SimulatedSource().session_info())
    rec = BackgroundRecorder(slow)
    lap = Lap(1, list(islice(SimulatedSource(realtime=False).samples(), 5)))
    rec.save_lap(lap)  # hält alles Weitere auf
    setups, tyres = [{"name": "A"}], [{"wheels": {"LF": {"hot_pressure": None}}}]
    rec.save_setups(setups, tyres)
    setups.append({"name": "B"})
    tyres[0]["wheels"]["LF"]["hot_pressure"] = 180
    slow.go.set()
    assert rec.close()
    assert _meta(rec)["setups"] == [{"name": "A"}] and _meta(rec)["tyres"][0]["wheels"]["LF"]["hot_pressure"] is None


def test_deleted_folder_starts_over(tmp_path):
    rec = SessionRecorder(tmp_path, SimulatedSource().session_info())
    samples = list(islice(SimulatedSource(realtime=False).samples(), 5))
    rec.save_lap(Lap(1, samples))
    shutil.rmtree(rec.path)
    rec.save_lap(Lap(2, samples))
    assert [l["number"] for l in _meta(rec)["laps"]] == [2]


@pytest.mark.parametrize("finish", ["end", "close"])
def test_runtime_saves_everything_at_the_end(tmp_path, monkeypatch, finish):
    monkeypatch.setattr(runtime_module, "SessionRecorder", SlowRecorder)
    rt = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices")
    try:
        rt.begin(src := SimulatedSource(laps=2, realtime=False, seed=1))
        for _ in rt.feed(src):
            pass
        rec = rt.recorder
        assert _meta(rec)["laps"] == []
        threading.Timer(0.2, rec._recorder.go.set).start()
        getattr(rt, finish)()
        assert len(_meta(rec)["laps"]) == 2
    finally:
        rt.close()


def _lap(number, start, end=None):
    samples = [s for s in islice(SimulatedSource(realtime=False, seed=1).samples(), 3)]
    return Lap(number=number, samples=[replace(s, session_time=t, lap=number) for s, t in zip(samples, (start, start + 1, end or start + 90))])


def test_every_session_gets_its_own_folder(tmp_path):
    """Training, Qualifying und Rennen zählen die Runden je von vorn; früher überschrieb die spätere die frühere."""
    rec = BackgroundRecorder(SessionRecorder(tmp_path, replace(SimulatedSource().session_info(), session_type="Practice")))
    first = rec.path
    for number, start, kind in ((0, 10, "Practice"), (1, 100, "Practice"), (2, 200, "Practice"), (1, 50, "Lone Qualify"),
                                (2, 150, "Lone Qualify"), (3, 250, "Race"), (4, 350, "Race"), (1, 20, None)):
        rec.save_lap(_lap(number, start), session_type=kind)
    assert rec.close() and rec.path != first
    metas = [json.loads((d / "session.json").read_text(encoding="utf-8")) for d in sorted(tmp_path.iterdir())]
    assert [(m["session_type"], [x["number"] for x in m["laps"]]) for m in metas] == [
        ("Practice", [0, 1, 2]), ("Lone Qualify", [1, 2]), ("Race", [3, 4]), ("Race", [1])]
    assert sum(len(list(d.glob("lap_*.csv"))) for d in tmp_path.iterdir()) == 8
