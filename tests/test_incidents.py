"""Incidents: Ansage und Runde zählt nicht als Bestzeit."""

import json

import pytest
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
    calls = [t for t in said if "zählt nicht" in t]
    assert len(calls) == len(incident_laps)
    total = live.snapshot()["incidents"]
    assert f"jetzt {total} Incidents" in calls[-1]
    meta = json.loads((rec.path / "session.json").read_text(encoding="utf-8"))
    assert [l["incidents"] for l in meta["laps"]] == [l["incidents"] for l in live.laps]


def test_no_incidents_without_rate(tmp_path):
    live, said, _ = drive(tmp_path, rate=0.0, laps=3)
    assert all(l["incidents"] == 0 and l["valid"] for l in live.laps)
    assert not any("zählt nicht" in t for t in said)


def test_incident_callout_respects_filter():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"laps"})
    s = next(SimulatedSource().samples())
    eng.on_sample(replace(s, incidents=0), None)
    eng.on_sample(replace(s, incidents=2, lap_dist_pct=0.01), None)
    assert said == []
    eng.configure(callouts={"incidents"}, lang="en")
    eng.on_sample(replace(s, incidents=4, lap_dist_pct=0.02, session_time=s.session_time + 60), None)
    assert said == ["Penalty, now 4 incidents. Lap won't count."]


# Folge aus (Zeitpunkt, Punktestand, neben der Strecke)
@pytest.mark.parametrize("steps,expected", [
    ([(1, 1, True)], ["Strecke verlassen, jetzt 1 Incident."]),
    ([(1, 0, True), (2, 1, False)], ["Strecke verlassen, jetzt 1 Incident."]),  # schon wieder zurück
    ([(1, 1, None)], ["Strecke verlassen, jetzt 1 Incident."]),
    ([(1, 1, False)], ["Strafe, jetzt 1 Incident."]),
    ([(1, 2, True)], ["Strafe, jetzt 2 Incidents."]),  # Dreher oder Berührung: offen lassen
    ([(1, 4, False)], ["Kontakt, jetzt 4 Incidents."]),
    # derselbe Vorfall wird schwerer: iRacing zählt nur die Differenz dazu
    ([(1, 1, True), (2, 4, True)], ["Strecke verlassen, jetzt 1 Incident.", "Kontakt, jetzt 4 Incidents."]),
    ([(1, 1, True), (2, 2, True)], ["Strecke verlassen, jetzt 1 Incident.", "Strafe, jetzt 2 Incidents."]),
    ([(1, 1, True), (30, 2, True)], ["Strecke verlassen, jetzt 1 Incident.", "Strecke verlassen, jetzt 2 Incidents."]),
])
def test_likely_cause_comes_before_the_total(steps, expected):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"incidents"})
    s = replace(next(SimulatedSource().samples()), session_time=0.0, incidents=0)
    eng.on_sample(s, None)
    for t, total, off in steps:
        eng.on_sample(replace(s, session_time=float(t), incidents=total, off_track=off), None)
    assert [t.removesuffix(" Runde zählt nicht.") for t in said] == expected


def incidents_said(steps):
    """steps: (Zeitpunkt, Punktestand, Meldung von iRacing) -> Ansagen mit Zeitpunkt"""
    said, now = [], [0.0]
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append((now[0], text.split(".")[0]))),
                       callouts={"incidents"})
    s = replace(next(SimulatedSource().samples()), session_time=0.0, incidents=0, off_track=False, incident_report=0)
    eng.on_sample(s, None)
    for t, total, flags in steps:
        now[0] = t
        eng.on_sample(replace(s, session_time=t, incidents=total, incident_report=flags), None)
    return said


@pytest.mark.parametrize("flags,points,cause", [
    (0x0301, 2, "Kontrolle verloren"), (0x0202, 1, "Strecke verlassen"),
    (0x0305, 2, "Hindernis berührt"), (0x0408, 4, "Kontakt"),
])
def test_reported_cause_is_announced_whenever_it_arrives(flags, points, cause):
    text = f"{cause}, jetzt {points} Incident" + ("s" if points > 1 else "")
    assert incidents_said([(1.0, points, flags), (1.1, points, 0), (3.0, points, 0)]) == [(1.0, text)]
    assert incidents_said([(1.0, 0, flags), (1.1, 0, 0), (1.2, points, 0), (3.0, points, 0)]) == [(1.2, text)]
    assert incidents_said([(1.0, points, 0), (1.2, points, flags), (3.0, points, 0)]) == [(1.2, text)]


def test_missing_report_falls_back_to_the_points():
    assert incidents_said([(1.0, 4, 0), (1.3, 4, 0), (1.6, 4, 0), (3.0, 4, 0)]) == [(1.6, "Kontakt, jetzt 4 Incidents")]
    assert incidents_said([(1.0, 2, 0), (1.6, 2, 0)]) == [(1.6, "Strafe, jetzt 2 Incidents")]


def test_touch_without_points_is_not_a_cause():
    assert incidents_said([(1.0, 0, 0x0107), (1.1, 0, 0), (1.3, 2, 0x0301)]) == [(1.3, "Kontrolle verloren, jetzt 2 Incidents")]
    assert incidents_said([(1.0, 0, 0x0104), (2.0, 0, 0)]) == []


def test_old_report_is_not_reused():
    said = incidents_said([(1.0, 2, 0x0301), (1.1, 2, 0), (20.0, 6, 0), (20.6, 6, 0)])
    assert said[1:] == [(20.6, "Kontakt, jetzt 6 Incidents")]
