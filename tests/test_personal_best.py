"""Persönliche Bestzeit über alle gespeicherten Sessions als Referenz."""

import copy
import shutil
from dataclasses import replace
from datetime import datetime

from myraceengineer.analysis import SessionStore
from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker


def record(base, seed, laps=3, info=None, minute=0):
    src = SimulatedSource(laps=laps, realtime=False, seed=seed)
    info = info or src.session_info()
    rec = SessionRecorder(base, info, started=datetime(2026, 12, 1, 20, minute, 0))
    live = LiveSession(rec, info=info)
    for s in src.samples():
        live.process(s)
    return rec.path.name, live


def test_personal_best_across_sessions(tmp_path):
    a, live_a = record(tmp_path, seed=1, minute=0)
    b, live_b = record(tmp_path, seed=2, minute=1)
    other_info = replace(SimulatedSource().session_info(), car="Anderes Auto")
    record(tmp_path, seed=3, info=other_info, minute=2)

    store = SessionStore(tmp_path)
    meta = {"car": "Simulator GT3", "track": "Simulator Ring"}
    best = store.personal_best(meta)
    expected = min((live_a, a), (live_b, b), key=lambda x: x[0].best.lap_time)
    assert best["session"] == expected[1]
    assert abs(best["lap_time"] - expected[0].best.lap_time) < 1e-9
    # Ohne die schnellere Session kommt die andere
    rest = store.personal_best(meta, exclude=expected[1])
    assert rest["session"] != expected[1]
    assert store.personal_best({"car": "Gibt es nicht", "track": "Simulator Ring"}) is None


def test_personal_best_matches_ids_first(tmp_path):
    info = replace(SimulatedSource().session_info(), car_id=11, track_id=22)
    sid, _ = record(tmp_path, seed=1, info=info)
    store = SessionStore(tmp_path)
    # Name anders (z. B. umbenannt), IDs gleich → gefunden
    assert store.personal_best({"car": "GT3 neu", "car_id": 11, "track": "X", "track_id": 22})["session"] == sid
    assert store.personal_best({"car": "Simulator GT3", "car_id": 99, "track": "Simulator Ring", "track_id": 22}) is None


def test_controller_uses_alltime_reference(tmp_path):
    sid, old = record(tmp_path, seed=1)
    store = SettingsStore(None)
    info = SimulatedSource().session_info()
    engineer = RaceEngineer(NullSpeaker())
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: NullSpeaker(), history=SessionStore(tmp_path))
    ctl.start()
    store.update({"garage61": {"reference": "alltime"}})
    assert ctl.reference_status["state"] == "ok" and ctl.reference_status["session"] == sid
    assert live.external is not None and abs(live.external.lap_time - old.best.lap_time) < 1e-9
    assert live.snapshot()["reference"]["source"] == "alltime"

    store.update({"mode": {"active": "race"}})  # im Rennen nur eigene Session-Bestzeit
    assert live.external is None
    store.update({"mode": {"active": "training"}})
    assert live.external is not None


def test_alltime_reference_without_history(tmp_path):
    store = SettingsStore(None)
    info = SimulatedSource().session_info()
    engineer = RaceEngineer(NullSpeaker())
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: NullSpeaker(), history=SessionStore(tmp_path))
    ctl.start()
    store.update({"garage61": {"reference": "alltime"}})
    assert ctl.reference_status["state"] == "error" and live.external is None


def test_session_best_takes_over_when_faster():
    src_info = SimulatedSource().session_info()
    _, old = record_in_memory(seed=1)
    slow = copy.copy(old.best.lap)
    slow.lap_time = old.best.lap_time + 30  # künstlich langsame "Bestzeit"
    live = LiveSession(info=src_info)
    live.set_external_reference(slow, {"source": "alltime"})
    assert live.reference is live.external
    for s in SimulatedSource(laps=1, realtime=False, seed=5).samples():
        live.process(s)
    assert live.reference is live.best
    assert live.snapshot()["reference"]["source"] == "own"


def record_in_memory(seed):
    live = LiveSession()
    for s in SimulatedSource(laps=2, realtime=False, seed=seed).samples():
        live.process(s)
    return None, live


def test_personal_best_callout():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"laps"})
    _, live = record_in_memory(seed=3)
    lap = live.best.lap
    eng.on_lap(lap, None, personal_best=lap.lap_time + 0.4)
    assert "Persönliche Bestzeit, 4 Zehntel schneller" in said[-1]
    eng.on_lap(lap, None, personal_best=lap.lap_time - 1)
    assert "Persönliche" not in said[-1]


META = {"car": "Simulator GT3", "track": "Simulator Ring"}


def test_alltime_survives_deleted_session(tmp_path):
    sid, old = record(tmp_path, seed=1)
    store = SessionStore(tmp_path)
    assert store.alltime(META)["lap_time"] == old.best.lap_time
    assert [s["id"] for s in store.list_sessions()] == [sid]  # die Kopie ist keine Session
    shutil.rmtree(tmp_path / sid)
    assert store.alltime(META)["lap_time"] == old.best.lap_time
    best = store.personal_best(META)
    lap = store.load_lap(best["session"], best["number"])
    assert lap.lap_time == old.best.lap_time and lap.valid and len(lap.samples) > 100
    assert store.personal_best(META, exclude=sid) is None
    assert store.alltime({"car": "Anderes Auto", "track": "Simulator Ring"}) is None


def test_alltime_keeps_only_the_fastest(tmp_path):
    times = []
    for i in range(3):
        _, live = record(tmp_path, seed=i + 1, minute=i)
        times.append(live.best.lap_time)
        assert SessionStore(tmp_path).alltime(META)["lap_time"] == min(times)
    folders = list((tmp_path / "_alltime").iterdir())
    assert len(folders) == 1 and len(list(folders[0].glob("*.csv"))) == 1
    (folders[0] / "session.json").write_text("kaputt", encoding="utf-8")
    assert SessionStore(tmp_path).alltime(META)["lap_time"] == min(times)  # aus den Sessions neu angelegt


def test_live_session_shows_and_saves_alltime(tmp_path):
    src = SimulatedSource(laps=3, realtime=False, seed=4)
    info = src.session_info()
    engineer = RaceEngineer(NullSpeaker())
    live = LiveSession(SessionRecorder(tmp_path, info), info=info, engineer=engineer)
    ctl = LiveController(SettingsStore(None), live, engineer, info, lambda v: NullSpeaker(), history=SessionStore(tmp_path))
    ctl.start()
    assert live.snapshot()["alltime_best"] is None
    for s in src.samples():
        live.process(s)
    ctl.close()
    shown = live.snapshot()["alltime_best"]
    assert shown["new"] and shown["lap_time"] == live.best.lap_time
    # Nächste Session: gleich beim Start da, nicht mehr als neu
    again = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(SettingsStore(None), again, engineer, info, lambda v: NullSpeaker(), history=SessionStore(tmp_path))
    ctl.start()
    ctl.close()
    assert again.snapshot()["alltime_best"]["lap_time"] == shown["lap_time"] and not again.alltime["new"]
