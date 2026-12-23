import json
from datetime import datetime

import pytest

from myraceengineer.cli import LiveSession, main
from myraceengineer.recorder import SessionRecorder, load_lap
from myraceengineer.telemetry.simulated import SimulatedSource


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
