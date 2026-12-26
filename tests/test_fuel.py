"""Sprit: Verbrauch, Reichweite, Bedarf bis zum Ziel."""

import math
from dataclasses import replace
from datetime import datetime

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder, load_lap
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.fuel import FuelTracker, laps_to_go


def drive(laps=4, **kw):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"fuel"})
    live = LiveSession(engineer=eng)
    last = None
    for s in SimulatedSource(laps=laps, realtime=False, seed=3, **kw).samples():
        live.process(s)
        last = s
    return live, said, last


def test_fuel_usage_per_lap():
    live, _, last = drive(laps=4, fuel=40.0)
    used = [l["fuel"] for l in live.laps if l["fuel"] is not None]
    assert len(used) == 4
    assert all(2.0 < u < 3.5 for u in used), used
    status = live.snapshot()["fuel"]
    assert status["level"] == pytest.approx(last.fuel_level)
    assert status["per_lap"] == pytest.approx(sum(used) / len(used))
    assert status["laps_left"] == pytest.approx(last.fuel_level / status["per_lap"])
    assert status["laps_to_go"] is None  # Training ohne Zeitlimit


def test_fuel_callouts_and_warning():
    _, said, _ = drive(laps=3, fuel=40.0)
    assert said[0].startswith("Sprit für") and "Runden" in said[0]
    _, said, _ = drive(laps=3, fuel=9.0)  # nach 3 Runden < 2,5 Runden übrig
    assert said[-1].startswith("Achtung, Sprit nur noch für")


def test_fuel_to_finish_in_timed_race():
    # 10 Minuten Rennen, wenig Sprit: es muss etwas fehlen
    live, said, last = drive(laps=2, fuel=15.0, race_seconds=600)
    st = live.snapshot()["fuel"]
    assert st["laps_to_go"] is not None and st["to_add"] > 0
    assert any("Bis ins Ziel fehlen" in t for t in said)
    # Genug Sprit: reicht
    live, said, _ = drive(laps=2, fuel=60.0, race_seconds=600)
    assert live.snapshot()["fuel"]["to_add"] == 0
    assert "Reicht bis ins Ziel." in said[-1]


def test_laps_to_go():
    s = SimulatedSource().samples().__next__()
    s = replace(s, lap_dist_pct=0.25, session_time_remain=200.0)
    # Rest der Runde 0,75 * 90 = 67,5 s; danach 132,5 s → 2 weitere Runden beginnen
    assert laps_to_go(s, 90.0) == pytest.approx(0.75 + 2)
    assert laps_to_go(replace(s, session_time_remain=10.0), 90.0) == pytest.approx(0.75)
    assert laps_to_go(replace(s, session_time_remain=None, session_laps_remain=5), None) == pytest.approx(4.75)
    assert laps_to_go(replace(s, session_time_remain=None), 90.0) is None


def test_refuel_and_pit_laps_ignored():
    tracker = FuelTracker()
    live, _, _ = drive(laps=2, fuel=40.0)
    lap = live.last_lap
    refuelled = type(lap)(number=9, samples=[replace(lap.samples[0], fuel_level=5.0),
                                              replace(lap.samples[-1], fuel_level=50.0)],
                          start_time=0.0, lap_time=90.0, complete=True)
    assert tracker.on_lap(refuelled) is None
    no_data = type(lap)(number=9, samples=[replace(x, fuel_level=None) for x in lap.samples[:2]],
                        start_time=0.0, lap_time=90.0, complete=True)
    assert tracker.on_lap(no_data) is None and tracker.per_lap is None


def test_fuel_columns_roundtrip_and_old_csv(tmp_path):
    src = SimulatedSource(laps=1, realtime=False, seed=1, incident_rate=1.0)
    rec = SessionRecorder(tmp_path, src.session_info(), started=datetime(2026, 1, 1))
    live = LiveSession(rec)
    for s in src.samples():
        live.process(s)
    loaded = load_lap(rec.path / "lap_001.csv")
    assert loaded.samples[0].fuel_level == pytest.approx(live.last_lap.samples[0].fuel_level)
    assert loaded.samples[-1].incidents == live.last_lap.samples[-1].incidents
    # Ältere Aufzeichnung ohne die neuen Spalten
    f = rec.path / "lap_001.csv"
    rows = f.read_text(encoding="utf-8").splitlines()
    keep = 13  # bis einschließlich on_pit_road
    f.write_text("\n".join(",".join(r.split(",")[:keep]) for r in rows) + "\n", encoding="utf-8")
    old = load_lap(f)
    assert old.samples[0].fuel_level is None and old.samples[0].incidents is None
    assert math.isclose(old.lap_time, live.last_lap.lap_time)
