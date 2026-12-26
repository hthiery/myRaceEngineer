"""Sprit: Verbrauch, Reichweite, Bedarf bis zum Ziel."""

import math
from dataclasses import replace
from datetime import datetime

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.laps import Lap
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


def said_laps(laps, callouts=("fuel",)):
    """In welchen Runden der Sprit angesagt wird; laps = (Runde, Reichweite, fehlende Liter)."""
    said, out = [], []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(callouts))
    for number, left, to_add in laps:
        before = len(said)
        eng.on_lap(Lap(number=number, samples=[], start_time=0.0, lap_time=90.0, complete=True), None,
                   fuel={"laps_left": left, "laps_to_go": None, "to_add": to_add})
        if len(said) > before:
            out.append((number, said[-1]))
    return out


def test_fuel_is_announced_only_when_there_is_news():
    # erster Wert, danach alle 5 Runden
    assert [n for n, _ in said_laps((n, 30.0 - n, 0.0) for n in range(1, 13))] == [1, 6, 11]
    # reicht nicht mehr, reicht wieder
    assert [n for n, _ in said_laps([(1, 12, 0.0), (2, 11, 0.0), (3, 10, 1.5), (4, 9, 1.4), (5, 8, 0.0)])] == [1, 3, 5]
    # nachgetankt, ohne bekanntes Ziel
    assert [n for n, _ in said_laps([(1, 6, None), (2, 5, None), (3, 20, None), (4, 19, None)])] == [1, 3]
    # neue Session
    assert [n for n, _ in said_laps([(8, 12, 0.0), (9, 11, 0.0), (1, 11.5, 0.0)])] == [8, 1]


def test_low_fuel_warns_every_lap_unless_it_lasts():
    low = said_laps([(1, 4.4, 5.0), (2, 3.4, 5.0), (3, 2.4, 5.0), (4, 1.4, 5.0)])
    assert [n for n, _ in low] == [1, 3, 4] and all("Achtung" in text for _, text in low[1:])
    assert [n for n, _ in said_laps([(1, 3.4, 0.0), (2, 2.4, 0.0), (3, 1.4, 0.0)])] == [1]  # letzte Runden, es reicht


def test_nothing_counts_as_said_during_radio_silence():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"fuel"})
    lap = lambda n: Lap(number=n, samples=[], start_time=0.0, lap_time=90.0, complete=True)  # noqa: E731
    eng.quiet = True
    eng.on_lap(lap(1), None, fuel={"laps_left": 9.0, "to_add": 0.0})
    eng.quiet = False
    eng.on_lap(lap(2), None, fuel={"laps_left": 8.0, "to_add": 0.0})
    assert len(said) == 1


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


def test_tile_warns_when_fuel_runs_low():
    tracker = FuelTracker()
    tracker.usage.append(2.0)
    tracker.lap_times.append(90.0)
    base = replace(next(iter(SimulatedSource().samples())), lap=3, session_time_remain=None, session_laps_remain=None, on_pit_road=False)

    def warn(laps_left, pct=0.0, to_go=None, **kw):
        s = replace(base, fuel_level=laps_left * 2.0, lap_dist_pct=pct, session_laps_remain=to_go, **kw)
        return tracker.status(s)["warn"]

    assert [warn(x) for x in (2.6, 2.4, 2.25)] == [None, "low", "low"]
    assert warn(2.1) == "last" and warn(1.5, pct=0.6) == "last"  # nach der Runde bleiben 1,1
    assert warn(1.75, pct=0.5) == "last"  # leicht darüber, dieselbe Runde: bleibt
    assert warn(1.75, pct=0.5, lap=4) == "low"
    assert warn(1.0, on_pit_road=True) == "low"  # beim Tanken nicht blinken
    assert warn(20.0) is None  # nachgetankt
    # Ziel: reicht mit Reserve, reicht knapp, reicht nicht
    assert [warn(x, to_go=2, lap=9) for x in (2.4, 2.1, 1.9)] == [None, "low", "last"]
    assert FuelTracker().status(base)["warn"] is None  # noch nichts gemessen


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
