import json
import shutil

import pytest

from myraceengineer import analysis
from myraceengineer.analysis import LapTrace, SessionStore, compare
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.simulated import SimulatedSource


def test_sector_times_sum_to_lap_time(recorded_session):
    base, sid, _ = recorded_session
    store = SessionStore(base)
    trace = store.trace(sid, 2)
    for n in (1, 3, 7):
        sectors = trace.sector_times(n)
        assert len(sectors) == n
        assert sum(sectors) == pytest.approx(trace.lap_time, abs=1e-9)
        assert all(s > 0 for s in sectors)


def test_time_at_bounds(recorded_session):
    base, sid, _ = recorded_session
    trace = SessionStore(base).trace(sid, 3)
    assert trace.time_at(0.0) == pytest.approx(0.0, abs=0.02)
    assert trace.time_at(1.0) == pytest.approx(trace.lap_time)
    assert trace.time_at(0.25) < trace.time_at(0.5) < trace.time_at(0.75)


def test_resample_shape(recorded_session):
    base, sid, _ = recorded_session
    data = SessionStore(base).trace(sid, 2).resample(100)
    assert len(data["pct"]) == 100
    assert data["pct"][0] == 0 and data["pct"][-1] == 1
    for key in ("time", "speed_kmh", "throttle", "brake", "gear", "steering", "rpm"):
        assert len(data[key]) == 100
    assert max(data["throttle"]) <= 100 and min(data["brake"]) >= 0


def test_compare_delta_ends_at_lap_time_difference(recorded_session):
    base, sid, _ = recorded_session
    store = SessionStore(base)
    a, b = store.trace(sid, 2), store.trace(sid, 3)
    result = compare(a, b, 200)
    assert result["delta"][0] == pytest.approx(0, abs=0.02)
    assert result["delta"][-1] == pytest.approx(b.lap_time - a.lap_time)
    assert compare(a, a, 50)["delta"] == pytest.approx([0] * 50, abs=1e-9)


def test_session_detail_and_theoretical_best(recorded_session):
    base, sid, _ = recorded_session
    detail = SessionStore(base).session_detail(sid, sectors=3)
    assert detail["track"] == "Simulator Ring"
    laps = detail["laps"]
    assert [l["number"] for l in laps] == [1, 2, 3, 4]
    assert laps[0]["valid"] is False and laps[0]["sectors"] is None  # Out-Lap
    valid = [l for l in laps if l["valid"]]
    assert len(valid) == 3
    for i in range(3):
        assert detail["best_sectors"][i] == pytest.approx(min(l["sectors"][i] for l in valid))
    assert detail["theoretical_best"] <= min(l["lap_time"] for l in valid) + 1e-9


def _overwrite(base, sid, **later):
    """Wie in älteren Aufzeichnungen: Nach einem Sessionwechsel hat eine spätere Runde 2 die Datei der ersten überschrieben."""
    file = base / sid / "session.json"
    meta = json.loads(file.read_text(encoding="utf-8"))
    first = next(l for l in meta["laps"] if l["number"] == 2)
    first["lap_time"] = 50.0  # die schnellste, aber ihre Telemetrie gibt es nicht mehr
    meta["laps"].append({**first, "lap_time": 90.0, **later})
    file.write_text(json.dumps(meta), encoding="utf-8")


def test_session_with_overwritten_laps_opens(recorded_session):
    base, sid, _ = recorded_session
    _overwrite(base, sid, valid=False, complete=False, lap_time=None)
    detail = SessionStore(base).session_detail(sid, sectors=3)
    first, last = (l for l in detail["laps"] if l["number"] == 2)
    assert first["overwritten"] and first["sectors"] is None and first["lap_time"] == 50.0
    assert "overwritten" not in last
    assert all(l["sectors"] for l in detail["laps"] if l["number"] in (3, 4))
    assert detail["theoretical_best"] is None  # sonst langsamer als die beste Runde
    assert detail["stats"]["potential"] is None


def test_overwritten_lap_does_not_show_the_sectors_of_the_later_one(recorded_session):
    base, sid, _ = recorded_session
    _overwrite(base, sid)
    first, last = (l for l in SessionStore(base).session_detail(sid, sectors=3)["laps"] if l["number"] == 2)
    assert first["sectors"] is None and sum(last["sectors"]) == pytest.approx(90.0)


def test_store_rejects_unknown_and_traversal(recorded_session):
    base, sid, _ = recorded_session
    store = SessionStore(base)
    with pytest.raises(KeyError):
        store.session_dir("..")
    with pytest.raises(KeyError):
        store.load_lap(sid, 99)
    with pytest.raises(ValueError):
        store.trace(sid, 1)  # Out-Lap ist nicht auswertbar


def test_list_sessions(recorded_session):
    base, sid, _ = recorded_session
    sessions = SessionStore(base).list_sessions()
    assert [s["id"] for s in sessions] == [sid]
    assert sessions[0]["laps"] == 4
    assert SessionStore(base / "fehlt").list_sessions() == []


def test_live_snapshot(recorded_session):
    _, sid, live = recorded_session
    snap = live.snapshot()
    assert snap["connected"] and snap["session_id"] == sid
    assert snap["track"] == "Simulator Ring"
    assert len(snap["laps"]) == 4
    assert snap["best_lap"] == pytest.approx(min(l["lap_time"] for l in snap["laps"] if l["valid"]))
    assert snap["theoretical_best"] is not None
    assert isinstance(snap["delta_trace"], list)


def test_lap_trace_requires_valid_lap():
    from myraceengineer.laps import Lap

    with pytest.raises(ValueError):
        LapTrace.from_lap(Lap(number=1))


# --- Session-Statistik -------------------------------------------------------------------

from myraceengineer.analysis import lap_stats  # noqa: E402


def test_lap_stats_basic():
    laps = [
        {"lap_time": 90.0, "valid": True, "fuel": 2.5, "incidents": 0},
        {"lap_time": 91.0, "valid": True, "fuel": 2.7, "incidents": 0},
        {"lap_time": 89.0, "valid": True, "fuel": None, "incidents": 0},
        {"lap_time": 99.0, "valid": True, "incidents": 0},  # Ausreißer (Verkehr), > 5 % über Bestzeit
        {"lap_time": 85.0, "valid": False, "incidents": 4},  # abgekürzt
    ]
    st = lap_stats(laps, theoretical_best=88.4)
    assert st["valid_laps"] == 4
    assert st["average"] == 90.0 and st["median"] == 90.0
    assert abs(st["consistency"] - 1.0) < 1e-9
    assert abs(st["potential"] - 0.6) < 1e-9
    assert abs(st["fuel_per_lap"] - 2.6) < 1e-9
    assert st["incidents"] == 4


def test_lap_stats_empty_and_single():
    assert lap_stats([])["average"] is None
    st = lap_stats([{"lap_time": 90.0, "valid": True}])
    assert st["average"] == 90.0 and st["consistency"] is None and st["potential"] is None


def test_session_detail_has_stats(recorded_session):
    from myraceengineer.analysis import SessionStore

    base, sid, live = recorded_session
    detail = SessionStore(base).session_detail(sid)
    assert detail["stats"]["valid_laps"] == 3
    assert detail["stats"]["fuel_per_lap"] is not None
    assert detail["stats"]["potential"] >= 0


def test_delta_to_own_best_next_to_external_reference():
    laps, live = [], LiveSession()
    for s in SimulatedSource(laps=3, realtime=False, seed=11).samples():
        lap = live.process(s)
        if lap is None:
            continue
        laps.append(lap)
        if len(laps) == 1:
            live.set_external_reference(lap, {"source": "garage61"})
    assert live.best.lap_time < live.external.lap_time
    pct, elapsed = 0.5, 45.0
    s = live._last
    live.process(type(s)(**{**{n: getattr(s, n) for n in s.field_names()},
                            "session_time": s.session_time + elapsed, "lap_dist_pct": pct}))
    elapsed = live.detector.elapsed(live._last)
    snap = live.snapshot()
    assert snap["delta"] == pytest.approx(live.external.delta(pct, elapsed))
    assert snap["delta_best"] == pytest.approx(live.best.delta(pct, elapsed))
    assert snap["delta_best"] != snap["delta"] and live.fast_snapshot()["delta_best"] == snap["delta_best"]


@pytest.fixture
def reads(monkeypatch):
    """Namen der wirklich von der Festplatte gelesenen Runden."""
    names, load = [], analysis.load_lap
    monkeypatch.setattr(analysis, "load_lap", lambda file: names.append(file.name) or load(file))
    return names


def test_laps_are_read_only_once(recorded_session, reads):
    base, sid, _ = recorded_session
    store = SessionStore(base)
    first = store.session_detail(sid)
    assert len(reads) == 3
    first["laps"][1]["sectors"].clear()  # wer das Ergebnis verändert, trifft nicht den Zwischenspeicher
    assert store.session_detail(sid) == SessionStore(base).session_detail(sid)
    assert len(reads) == 6  # nur der neue Store hat gelesen
    assert store.trace(sid, 2) is store.trace(sid, 2)
    store.session_detail(sid, sectors=5)
    assert len(reads) == 6


def test_changed_lap_is_read_again(recorded_session, reads):
    base, sid, _ = recorded_session
    store = SessionStore(base)
    before = store.trace(sid, 2)
    shutil.copyfile(base / sid / "lap_003.csv", base / sid / "lap_002.csv")
    changed = store.trace(sid, 2)
    assert changed.time != before.time and len(reads) == 2
    meta_file = base / sid / "session.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    next(l for l in meta["laps"] if l["file"] == "lap_002.csv")["lap_time"] = 99.0
    meta_file.write_text(json.dumps(meta), encoding="utf-8")
    assert store.trace(sid, 2).lap_time == 99.0
    (base / sid / "lap_002.csv").unlink()
    with pytest.raises(KeyError):
        store.trace(sid, 2)


def test_only_the_last_laps_stay_in_memory(recorded_session, reads, monkeypatch):
    monkeypatch.setattr(analysis, "KEEP_TRACES", 2)
    base, sid, _ = recorded_session
    store = SessionStore(base)
    for number in (2, 3, 2, 4, 2, 3):  # 4 verdrängt 3, denn 2 wurde zuletzt benutzt
        store.trace(sid, number)
    assert reads == ["lap_002.csv", "lap_003.csv", "lap_004.csv", "lap_003.csv"]
