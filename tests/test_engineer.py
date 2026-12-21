import sys

import pytest

from myraceengineer.analysis import LapTrace, compare_corners, detect_corners
from myraceengineer.engineer import RaceEngineer, speak_amount, speak_lap_time
from myraceengineer.laps import LapDetector
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice import CallbackSpeaker
from myraceengineer.voice.speaker import build_ps_script


def sim_laps(n, seed=4):
    det = LapDetector()
    laps = []
    for s in SimulatedSource(laps=n, realtime=False, seed=seed).samples():
        lap = det.feed(s)
        if lap:
            laps.append(lap)
    return laps


def run_engineer(laps=3, seed=4, lang="de", callouts=("sectors", "laps", "corners")):
    said = []
    engineer = RaceEngineer(
        CallbackSpeaker(lambda text, prio: said.append((prio, text))),
        lang=lang, sectors=3, callouts=set(callouts), track_length_m=4000.0,
    )
    session = LiveSession(engineer=engineer)
    for s in SimulatedSource(laps=laps, realtime=False, seed=seed).samples():
        session.process(s)
    return said, session


# --- Formulierungen ------------------------------------------------------------------

@pytest.mark.parametrize("value,de,en", [
    (0.03, "knapp ein Zehntel", "just under a tenth"),
    (0.1, "1 Zehntel", "1 tenth"),
    (-0.34, "3 Zehntel", "3 tenths"),
    (0.96, "1,0 Sekunden", "1.0 seconds"),
    (1.44, "1,4 Sekunden", "1.4 seconds"),
])
def test_speak_amount(value, de, en):
    assert speak_amount(value, "de") == de
    assert speak_amount(value, "en") == en


@pytest.mark.parametrize("value,de,en", [
    (88.278, "1 Minute 28,3", "1 minute 28.3"),
    (59.96, "1 Minute 0,0", "1 minute 0.0"),
    (125.04, "2 Minuten 5,0", "2 minutes 5.0"),
    (45.54, "45,5 Sekunden", "45.5 seconds"),
])
def test_speak_lap_time(value, de, en):
    assert speak_lap_time(value, "de") == de
    assert speak_lap_time(value, "en") == en


# --- Kurven ---------------------------------------------------------------------------

def test_detect_corners_on_simulator_track():
    trace = LapTrace.from_lap(sim_laps(1)[0])
    corners = detect_corners(trace)
    # Die Simulator-Strecke hat 5 deutliche Geschwindigkeitsminima
    assert [c.number for c in corners] == [1, 2, 3, 4, 5]
    apexes = [c.apex_pct for c in corners]
    assert apexes == sorted(apexes)
    assert corners[0].start_pct == 0 and corners[-1].end_pct == 1
    for a, b in zip(corners, corners[1:]):
        assert a.end_pct == b.start_pct
    hairpin = min(corners, key=lambda c: c.min_speed_kmh)
    assert 0.45 < hairpin.apex_pct < 0.55  # Haarnadel bei 50 % im Profil


def test_corner_losses_add_up_to_lap_delta():
    a, b = (LapTrace.from_lap(l) for l in sim_laps(2))
    corners = detect_corners(a)
    results = compare_corners(a, b, corners, 4000.0)
    assert sum(r.time_loss for r in results) == pytest.approx(b.lap_time - a.lap_time, abs=1e-6)
    assert any(r.brake_diff_m is not None for r in results)


def test_no_corners_on_constant_speed():
    trace = LapTrace.from_lap(sim_laps(1)[0])
    trace.channels["speed_kmh"] = [200.0] * len(trace.pct)
    assert detect_corners(trace) == []


# --- Renningenieur ---------------------------------------------------------------------

def test_engineer_callouts_over_session():
    said, session = run_engineer(laps=3)
    texts = [t for _, t in said]
    lap_msgs = [t for t in texts if t.startswith("Runde")]
    assert len(lap_msgs) == 3
    assert "Erste gezeitete Runde." in lap_msgs[0]
    for t in lap_msgs[1:]:
        assert "Bestzeit" in t
    # Sektoransagen erst ab Runde 2 (es braucht eine Referenz), 2 Grenzen pro Runde
    sector_msgs = [t for t in texts if t.startswith("Sektor")]
    assert len(sector_msgs) == 4
    assert all(p == 3 for p, t in said if t.startswith("Runde"))


def test_engineer_new_best_and_corner_message():
    said, session = run_engineer(laps=4, seed=4)
    texts = [t for _, t in said]
    laps = [l for l in session.laps]
    for i, lap in enumerate(laps[1:], start=1):
        prev_best = min(l["lap_time"] for l in laps[:i])
        msg = next(t for t in texts if t.startswith(f"Runde {lap['number']}:"))
        if lap["lap_time"] < prev_best:
            assert "Neue Bestzeit" in msg
        else:
            assert "über Bestzeit" in msg
    corner_msgs = [t for t in texts if t.startswith("Kurve")]
    assert corner_msgs, texts
    assert all("verloren" in t for t in corner_msgs)


def test_engineer_english_and_filter():
    said, _ = run_engineer(laps=2, lang="en", callouts=("laps",))
    texts = [t for _, t in said]
    assert texts and all(t.startswith("Lap") for t in texts)
    assert "First timed lap." in texts[0]


def test_engineer_history_in_snapshot():
    _, session = run_engineer(laps=2)
    callouts = session.snapshot()["callouts"]
    assert callouts and callouts[0]["kind"] in {"lap", "sector", "corner"}
    assert callouts[0]["time"] >= callouts[-1]["time"]


def test_engineer_rejects_unknown_options():
    with pytest.raises(ValueError):
        RaceEngineer(CallbackSpeaker(lambda *a: None), lang="fr")
    with pytest.raises(ValueError):
        RaceEngineer(CallbackSpeaker(lambda *a: None), callouts={"fuel"})


# --- Sprachausgabe -------------------------------------------------------------------

def test_ps_script_rejects_injection():
    assert "Hedda" in build_ps_script("de", "Hedda")
    with pytest.raises(ValueError):
        build_ps_script("de", "x'; Remove-Item")
    with pytest.raises(ValueError):
        build_ps_script("de;", "")
    assert "$s.Rate = 10" in build_ps_script("de", "", rate=99)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-Sprachausgabe")
def test_windows_speaker_roundtrip():
    from myraceengineer.voice import WindowsSpeaker

    speaker = WindowsSpeaker(lang="de", volume=0)
    try:
        assert speaker.voice_name
        speaker.say("Test.")
        assert speaker.wait_idle(20)
        assert speaker.spoken == 1
    finally:
        speaker.close()
