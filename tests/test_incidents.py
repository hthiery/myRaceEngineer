"""Incidents: Ansage und Runde zählt nicht als Bestzeit."""

import json
from dataclasses import replace
from datetime import datetime

from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker


def drive(tmp_path, rate, laps=6, seed=8):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"incidents", "laps"})
    src = SimulatedSource(laps=laps, realtime=False, seed=seed, incident_rate=rate)
    rec = SessionRecorder(tmp_path, src.session_info(), started=datetime(2026, 1, 1))
    live = LiveSession(rec, engineer=eng)
    for s in src.samples():
        live.process(s)
    return live, said, rec


def test_incident_laps_are_invalid_and_announced(tmp_path):
    live, said, rec = drive(tmp_path, rate=0.5)
    incident_laps = [l for l in live.laps if l["incidents"] > 0]
    assert incident_laps, "Simulator sollte bei 50 % Incidents liefern"
    assert all(not l["valid"] for l in incident_laps)
    clean = [l["lap_time"] for l in live.laps if l["valid"]]
    assert live.best is None or abs(live.best.lap_time - min(clean)) < 1e-9
    calls = [t for t in said if t.startswith("Incident")]
    assert len(calls) == len(incident_laps)
    total = live.snapshot()["incidents"]
    assert f"Jetzt {total}x" in calls[-1]
    meta = json.loads((rec.path / "session.json").read_text(encoding="utf-8"))
    assert [l["incidents"] for l in meta["laps"]] == [l["incidents"] for l in live.laps]


def test_no_incidents_without_rate(tmp_path):
    live, said, _ = drive(tmp_path, rate=0.0, laps=3)
    assert all(l["incidents"] == 0 and l["valid"] for l in live.laps)
    assert not any(t.startswith("Incident") for t in said)


def test_incident_callout_respects_filter():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"laps"})
    s = next(SimulatedSource().samples())
    eng.on_sample(replace(s, incidents=0), None)
    eng.on_sample(replace(s, incidents=2, lap_dist_pct=0.01), None)
    assert said == []
    eng.configure(callouts={"incidents"}, lang="en")
    eng.on_sample(replace(s, incidents=4, lap_dist_pct=0.02), None)
    assert said == ["Incident, 2x. Now at 4x. Lap won't count."]
