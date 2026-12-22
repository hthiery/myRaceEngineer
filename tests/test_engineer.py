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
    (0.96, "1 Sekunde", "1 second"),
    (2.02, "2 Sekunden", "2 seconds"),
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
    said, session = run_engineer(laps=6, seed=4)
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
    words = ("verloren", "bremsen", "Scheitel", "aufs Gas")
    assert all(any(w in t for w in words) for t in corner_msgs)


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
        RaceEngineer(CallbackSpeaker(lambda *a: None), callouts={"weather"})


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


# --- Kurven-Tipps ------------------------------------------------------------------------

from myraceengineer.analysis import Corner, CornerComparison  # noqa: E402
from myraceengineer.telemetry.models import TelemetrySample  # noqa: E402


CORNER = Corner(number=3, apex_pct=0.5, start_pct=0.4, end_pct=0.6, min_speed_kmh=80)


def _cmp(brake=None, apex=0.0, throttle=None, loss=0.3):
    corner = Corner(number=3, apex_pct=0.5, start_pct=0.4, end_pct=0.6, min_speed_kmh=80)
    return CornerComparison(corner, loss, apex, brake, throttle, 0.45)


@pytest.mark.parametrize("comparison,de,en", [
    (_cmp(brake=-12), "10 Meter später bremsen", "brake 10 metres later"),
    (_cmp(brake=20), "20 Meter früher bremsen", "brake 20 metres earlier"),
    (_cmp(apex=-8), "8 km/h mehr am Scheitel", "8 km/h more at the apex"),
    (_cmp(apex=6), "am Scheitel 6 km/h weniger", "6 km/h less at the apex"),
    (_cmp(throttle=25), "25 Meter früher aufs Gas", "back on throttle 25 metres earlier"),
])
def test_tip_wording(comparison, de, en):
    assert RaceEngineer(CallbackSpeaker(lambda *a: None))._tip_parts(comparison) == [de]
    assert RaceEngineer(CallbackSpeaker(lambda *a: None), lang="en")._tip_parts(comparison) == [en]


def test_tip_ignores_small_differences():
    assert RaceEngineer(CallbackSpeaker(lambda *a: None))._tip_parts(_cmp(brake=-3, apex=1, throttle=-30)) == []


def _sample(pct, lap=2):
    return TelemetrySample(session_time=0, lap=lap, lap_dist_pct=pct, speed=50, throttle=1, brake=0, clutch=1,
                           steering=0, gear=4, rpm=7000, lat_accel=0, long_accel=0)


def test_tip_spoken_once_per_lap_before_corner():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"corners"})
    eng.pending_tips = [[0.42, "Kurve 3: 10 Meter später bremsen.", 3, False, CORNER],
                        [0.98, "Kurve 1: früher aufs Gas.", 1, False, CORNER]]
    for pct in (0.30, 0.41, 0.43, 0.60, 0.97, 0.99, 0.01, 0.41, 0.43):
        eng.on_sample(_sample(pct), None)
    assert said == ["Kurve 3: 10 Meter später bremsen.", "Kurve 1: früher aufs Gas.",
                    "Kurve 3: 10 Meter später bremsen."]


def run_laps(laps, seed):
    session = LiveSession()
    done = []
    for smp in SimulatedSource(laps=laps, realtime=False, seed=seed).samples():
        lap = session.process(smp)
        if lap is not None and lap.valid:
            done.append(lap)
    return done


def test_corner_tips_limit_and_timing():
    from myraceengineer.laps import ReferenceLap

    fast, slow = sorted(run_laps(3, 4), key=lambda l: l.lap_time)[:2]
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"corners"},
                       track_length_m=4000.0, min_corner_loss=0.01, corner_tips=2)
    ref = ReferenceLap(fast)
    tips = eng.corner_tips_for(slow, ref)
    assert 1 <= len(tips) <= 2
    assert tips == sorted(tips, key=lambda t: -t[0].time_loss)

    eng.on_lap(slow, ref)
    assert said == [] and len(eng.pending_tips) == len(tips)  # "before": erst in der nächsten Runde

    eng.configure(corner_timing="after")
    tips = eng.corner_tips_for(slow, ref)  # "after" nennt auch Kurven ohne konkreten Tipp
    eng.on_lap(slow, ref)
    assert len(said) == len(tips) and all(t.startswith("Kurve") for t in said)


def test_tip_drops_misdetected_brake_point_and_keeps_two_parts():
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    assert eng._tip_parts(_cmp(brake=120, apex=-6)) == ["6 km/h mehr am Scheitel"]
    assert len(eng._tip_parts(_cmp(brake=20, apex=-6, throttle=30))) == 2


def _engineer(callouts, **kw):
    said = []
    return RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(callouts), **kw), said


def test_tip_before_line_counts_for_next_lap(base_lap):
    from myraceengineer.laps import ReferenceLap

    first = Corner(number=1, apex_pct=0.18, start_pct=0.0, end_pct=0.25, min_speed_kmh=95)
    eng, said = _engineer({"laps", "corners"}, track_length_m=4000.0)
    ref = ReferenceLap(base_lap)
    eng.on_lap(_slowed(base_lap, 0.1, 0.2, 0.9), ref)
    eng.pending_tips = [[0.95, "Kurve 1: 10 Meter später bremsen.", 1, False, first]]
    for pct in (0.94, 0.96):
        eng.on_sample(_sample(pct), 0.1)
    eng.on_lap(_slowed(base_lap, 0.1, 0.2, 0.6), ref)
    assert "besser" not in said[-1]  # Kurve 1 dieser Runde lag vor dem Tipp
    eng.on_lap(_slowed(base_lap, 0.1, 0.2, 0.2), ref)
    assert "Kurve 1 war besser, 4 Zehntel gewonnen." in said[-1]


def test_sector_callout_separates_sector_and_total():
    eng, said = _engineer({"sectors"})
    for pct, delta in ((0.01, 0.0), (0.32, 0.2), (0.34, 0.2), (0.66, 0.5), (0.68, 0.5)):
        eng.on_sample(_sample(pct if pct < 0.05 else pct - 0.01), delta)
        for step in range(1, 40):  # in kleinen Schritten weiter, wie echte Telemetrie
            p = pct + step * 0.01
            if p >= {0.01: 0.32, 0.32: 0.34, 0.34: 0.66, 0.66: 0.68, 0.68: 0.9}[pct]:
                break
            eng.on_sample(_sample(p), delta)
    assert said == ["Sektor 1: 2 Zehntel langsamer.", "Sektor 2: 3 Zehntel langsamer, insgesamt 5 Zehntel."]


def test_quiet_when_lap_is_lost_or_pit_lap():
    from dataclasses import replace

    tip = [0.42, "Kurve 3: 10 Meter später bremsen.", 3, False, CORNER]
    eng, said = _engineer({"sectors", "corners"})
    eng.pending_tips = [list(tip)]
    for pct in (0.31, 0.34, 0.41, 0.43):
        eng.on_sample(_sample(pct), 45.9)
    assert said == []
    eng, said = _engineer({"sectors", "corners"})
    eng.pending_tips = [list(tip)]
    eng.on_sample(replace(_sample(0.02), on_pit_road=True), 1.0)
    for pct in (0.31, 0.34, 0.41, 0.43):
        eng.on_sample(_sample(pct), 1.0)
    assert said == []


def _slowed(lap, start, end, seconds):
    """Kopie der Runde, die zwischen start und end zusätzlich Zeit verliert (auch am Scheitel langsamer)."""
    from dataclasses import replace

    from myraceengineer.laps import Lap

    samples = [replace(s, session_time=s.session_time + seconds * min(1, max(0, (s.lap_dist_pct - start) / (end - start))),
                       speed=s.speed * (0.9 if start < s.lap_dist_pct < end else 1)) for s in lap.samples]
    return Lap(lap.number + 1, samples, lap.start_time, lap.lap_time + seconds, True)


@pytest.fixture(scope="module")
def base_lap():
    return run_laps(1, 4)[0]


def test_no_tips_after_mistakes(base_lap):
    from myraceengineer.laps import ReferenceLap

    ref = ReferenceLap(base_lap)
    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    assert [t[2] for t in eng.pending_tips] == [3]
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 2.0), ref)  # Ausrutscher in einer Kurve
    assert eng.pending_tips == []
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    eng.on_lap(_slowed(base_lap, 0.0, 1.0, 10.0), ref)  # ganze Runde verbummelt
    assert eng.pending_tips == []


def test_mistake_is_judged_by_own_best_not_by_faster_driver(base_lap):
    from myraceengineer.laps import Lap, ReferenceLap

    own = _slowed(base_lap, 0.45, 0.55, 1.5)
    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    faster = ReferenceLap(base_lap)
    eng.on_lap(Lap(5, own.samples, own.start_time, own.lap_time, True), ReferenceLap(own), faster)
    assert [t[2] for t in eng.pending_tips] == [3]


def test_tip_is_finished_before_reference_brake_point(base_lap):
    from myraceengineer.engineer import SPEECH_CHARS_PER_S
    from myraceengineer.laps import ReferenceLap

    ref = ReferenceLap(base_lap)
    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    slow = _slowed(base_lap, 0.45, 0.55, 0.4)
    eng.on_lap(slow, ref)
    trigger, text = eng.pending_tips[0][:2]
    trace, corners = eng._reference_corners(ref)
    brake = compare_corners(trace, LapTrace.from_lap(slow), corners, 4000.0)[2].ref_brake_pct
    assert trace.time_at(brake) - trace.time_at(trigger) >= len(text) / SPEECH_CHARS_PER_S + 1.0


def test_slower_voice_starts_tip_earlier(base_lap):
    from myraceengineer.laps import ReferenceLap

    ref = ReferenceLap(base_lap)
    triggers = []
    for rate in (-5, 1, 6):
        eng, _ = _engineer({"corners"}, track_length_m=4000.0)
        eng.configure(speech_rate=rate)
        eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
        triggers.append(eng.pending_tips[0][0])
    assert triggers == sorted(triggers) and len(set(triggers)) == 3


def test_praise_after_improvement_and_pause_after_two_repeats(base_lap):
    from myraceengineer.laps import ReferenceLap

    ref = ReferenceLap(base_lap)
    eng, said = _engineer({"laps", "corners"}, track_length_m=4000.0)
    slow = _slowed(base_lap, 0.45, 0.55, 0.6)
    eng.on_lap(slow, ref)
    for expected in ([3], []):  # zweimal angesagt, dann eine Runde Pause
        eng._given = {3: eng.pending_tips[0][4]}
        eng.on_lap(slow, ref)
        assert [t[2] for t in eng.pending_tips] == expected
    eng.on_lap(slow, ref)  # Pause vorbei
    assert [t[2] for t in eng.pending_tips] == [3]
    assert not any("besser" in t for t in said)
    eng._given = {3: eng.pending_tips[0][4]}
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.2), ref)
    assert said[-1].endswith("Kurve 3 war besser, 4 Zehntel gewonnen.")
