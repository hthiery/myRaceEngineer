import sys

from dataclasses import replace
from types import SimpleNamespace

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.settings import SettingsStore
from myraceengineer.analysis import LapTrace, compare_corners, detect_corners
from myraceengineer.engineer import RaceEngineer
from myraceengineer.phrases import speak_amount, speak_lap_time
from myraceengineer.laps import LapDetector
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.tracks import official_numbers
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


def test_long_session_keeps_only_position_and_time():
    _, session = run_engineer(laps=2)
    traces = list(session._valid_traces.values())
    assert len(traces) == 2 and all(t.channels == {} for t in traces)  # sonst wächst der Speicher um 2 MB je Runde
    before = [lap["sectors"] for lap in session.laps]
    session.set_sectors(4)
    assert all(len(lap["sectors"]) == 4 and sum(lap["sectors"]) == pytest.approx(sum(old)) for lap, old in zip(session.laps, before))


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
    words = ("verloren", "bremsen", "Scheitel", "aufs Gas", "vorher", "sonst")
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
        RaceEngineer(CallbackSpeaker(lambda *a: None), callouts={"quatsch"})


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
    import ctypes

    from myraceengineer.voice import WindowsSpeaker

    speaker = WindowsSpeaker(lang="de", volume=0)
    try:
        assert speaker.voice_name
        if not ctypes.windll.winmm.waveOutGetNumDevs():  # z. B. auf den Rechnern von GitHub Actions
            pytest.skip("kein Audiogerät")
        speaker.say("Test.")
        assert speaker.wait_idle(20)
        assert speaker.spoken == 1
    finally:
        speaker.close()


# --- Kurven-Tipps ------------------------------------------------------------------------

from myraceengineer.analysis import Corner, CornerComparison  # noqa: E402
from myraceengineer.telemetry.models import TelemetrySample  # noqa: E402


def _lap_with_fast_corner(lat=20.0, seconds=4.0):
    """100-s-Runde: Bremskurve bei 30 %, voll gefahrene Kurve um 60 %."""
    pct = [i / 1000 for i in range(1001)]
    speed = [200 - max(0, 100 - abs(p - 0.3) * 2000) for p in pct]
    lat_accel = [15.0 if abs(p - 0.3) < 0.02 else lat if abs(p - 0.6) <= seconds / 200 else 0.0 for p in pct]
    n = len(pct)
    return LapTrace(pct=pct, time=[p * 100 for p in pct], lap_time=100.0, lat_accel=lat_accel, channels={
        "speed_kmh": speed, "throttle": [100.0] * n, "brake": [0.0] * n})


def test_fast_corner_found_by_lateral_force():
    slow, fast = detect_corners(_lap_with_fast_corner())
    assert (slow.number, slow.span) == (1, None)
    assert fast.number == 2 and fast.apex_pct == pytest.approx(0.6) and fast.span == pytest.approx((0.58, 0.62), abs=0.002)
    assert len(detect_corners(_lap_with_fast_corner(seconds=1.0))) == 1  # nur ein Knick
    assert len(detect_corners(_lap_with_fast_corner(lat=5.0))) == 1


def test_official_numbers():
    ra = [0.103, 0.174, 0.357, 0.401, 0.444, 0.505, 0.564, 0.661, 0.794, 0.843, 0.894]
    assert official_numbers("Road America", 6412.1, ra) == [1, 3, 5, 6, 7, 8, 9, 11, 12, 13, 14]
    assert official_numbers("Road America", 6412.1, ra + [0.97]) is None  # etwas passt nicht: einfach zählen
    assert official_numbers("Road America", 3000, ra) is None  # andere Variante
    assert official_numbers("Spa", 7004, ra) is None and official_numbers(None, None, ra) is None


def test_asking_in_fast_section_names_the_fast_corner():
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None), callouts={"corners"})
    ref = _lap_with_fast_corner()
    corners = detect_corners(ref)
    eng._corner_cache = (None, ref, corners)
    eng._compared = {c.number: CornerComparison(c, 0.2, -6.0, None) for c in corners}
    eng._prev_pct = 0.4
    assert eng.ask_next_corner() == "Kurve 2: erst mal 3 km/h schneller durch die Kurve."
    eng._prev_pct = 0.59  # schon drin: jetzt zählt die nächste
    assert eng.ask_next_corner().startswith("Kurve 1:")
    eng._corner_cache = (None, ref, [])  # eine neue Referenz ohne erkennbare Kurve
    assert eng.ask_next_corner().startswith("Noch kein Vergleich")


CORNER = Corner(number=3, apex_pct=0.5, start_pct=0.4, end_pct=0.6, min_speed_kmh=80)


def _cmp(brake=None, apex=0.0, throttle=None, loss=0.3):
    corner = Corner(number=3, apex_pct=0.5, start_pct=0.4, end_pct=0.6, min_speed_kmh=80)
    return CornerComparison(corner, loss, apex, brake, throttle, 0.45)


@pytest.mark.parametrize("comparison,de,en", [
    (_cmp(brake=-12), "5 Meter später bremsen", "brake 5 metres later"),
    (_cmp(brake=-40), "10 Meter später bremsen", "brake 10 metres later"),
    (_cmp(brake=20), "20 Meter früher bremsen", "brake 20 metres earlier"),
    (_cmp(apex=-8), "3 km/h mehr am Scheitel", "3 km/h more at the apex"),
    (_cmp(apex=6), "am Scheitel 6 km/h weniger", "6 km/h less at the apex"),
    (_cmp(throttle=25), "10 Meter früher aufs Gas", "back on throttle 10 metres earlier"),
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
    eng.on_lap(slow, ref)
    assert eng.pending_tips == []  # einmal kann ein Patzer sein
    eng.on_lap(slow, ref)
    tips = eng.corner_tips_for(ref)
    assert 1 <= len(tips) <= 2
    assert tips == sorted(tips, key=lambda t: -t[0].time_loss)
    assert said == [] and len(eng.pending_tips) == len(tips)  # "before": erst in der nächsten Runde

    eng.configure(corner_timing="after")
    tips = eng.corner_tips_for(ref)  # "after" nennt auch Kurven ohne konkreten Tipp
    eng.on_lap(slow, ref)
    assert len(said) == len(tips) and all(t.startswith("Kurve") for t in said)


def test_tip_drops_misdetected_brake_point_and_keeps_two_parts():
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    assert eng._tip_parts(_cmp(brake=120, apex=-6)) == ["3 km/h mehr am Scheitel"]
    assert len(eng._tip_parts(_cmp(brake=20, apex=-6, throttle=30))) == 2


def _engineer(callouts, **kw):
    said = []
    return RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(callouts), **kw), said


def _drive(eng, lap, start=0.0, to=1.0, lose=0.0, where=(0.45, 0.49), incident=None):
    """Runde abspielen; zwischen where gehen `lose` Sekunden verloren (negativ: gewonnen)."""
    from dataclasses import replace

    first = lap.start_time
    for s in lap.samples:
        if s.lap_dist_pct > to:
            break
        part = min(1.0, max(0.0, (s.lap_dist_pct - where[0]) / (where[1] - where[0])))
        eng.on_sample(replace(s, session_time=start + s.session_time - first + lose * part,
                              incidents=int(incident is not None and s.lap_dist_pct > incident)), 0.1)


@pytest.mark.parametrize("lose,expected", [
    (-0.4, "Kurve 3: 4 Zehntel besser als vorher."),
    (0.3, "Kurve 3: 3 Zehntel langsamer als vorher."),
    (0.0, "Kurve 3: so schnell wie vorher."),
])
def test_result_right_after_the_corner(base_lap, lose, expected):
    eng, said = _engineer({"laps", "corners"})
    eng.on_lap(base_lap, None)
    eng.pending_tips = [[0.42, "Tipp.", 3, False, CORNER]]
    said.clear()
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, base_lap, to=0.62, lose=lose)  # noch vor Ende der Runde
    assert said == ["Tipp.", expected]


def test_no_result_after_incident_or_without_measurement(base_lap):
    eng, said = _engineer({"corners"})
    eng.on_lap(base_lap, None)
    eng._given = {3: CORNER}
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, base_lap, to=0.7, lose=-0.4, incident=0.5)
    assert said == []
    eng, said = _engineer({"corners"})  # keine vorige Runde
    eng._given = {3: CORNER}
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, base_lap, to=0.7)
    assert said == []


@pytest.mark.parametrize("shift,lose,incident,expected", [
    (0, 0.0, None, ["Kurve 3: so schnell wie vorher, Bremspunkt gut."]),
    (-20, 0.3, None, ["Kurve 3: 3 Zehntel langsamer als vorher, 20 Meter zu früh gebremst."]),
    (20, 0.3, None, ["Kurve 3: 3 Zehntel langsamer als vorher, 20 Meter zu spät gebremst."]),
    (20, -0.4, None, ["Kurve 3: 4 Zehntel besser als vorher, Bremspunkt gut."]),  # schneller als die Referenz
    (20, 0.3, 0.5, ["Kurve 3: 20 Meter zu spät gebremst."]),
    (0, 0.3, 0.5, []),
])
def test_result_judges_the_brake_point(base_lap, shift, lose, incident, expected):
    from dataclasses import replace

    from myraceengineer.laps import Lap, ReferenceLap

    def braking(at):
        samples = [replace(s, brake=float(at <= s.lap_dist_pct < 0.49)) for s in base_lap.samples]
        return Lap(5, samples, base_lap.start_time, base_lap.lap_time, True)

    eng, said = _engineer({"corners"}, track_length_m=4000.0)
    ref = braking(0.44)
    eng.on_lap(ref, None)
    eng._reference_corners(ReferenceLap(ref))
    eng._given = {3: CORNER}
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, braking(0.44 + shift / 4000), to=0.62, lose=lose, incident=incident)
    assert said == expected


def test_result_waits_for_the_next_announced_corner(base_lap):
    from dataclasses import replace

    nxt = Corner(number=4, apex_pct=0.66, start_pct=0.6, end_pct=0.75, min_speed_kmh=80)
    eng, said = _engineer({"corners"})
    eng.on_lap(base_lap, None)
    eng._given = {3: CORNER, 4: nxt}
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, base_lap, to=0.64, lose=-0.4)
    assert said == []  # nicht in die Bremszone von Kurve 4 reden
    for s in (s for s in base_lap.samples if 0.64 < s.lap_dist_pct < 0.8):
        eng.on_sample(replace(s, session_time=s.session_time - base_lap.start_time - 0.4, incidents=0), 0.1)
    assert said == ["Kurve 3: 4 Zehntel besser als vorher. Kurve 4: so schnell wie vorher."]


def test_ask_for_the_next_corner(base_lap):
    from myraceengineer.laps import ReferenceLap

    eng, said = _engineer({"corners"}, track_length_m=4000.0)
    assert eng.ask_next_corner().startswith("Noch kein Vergleich")
    ref = ReferenceLap(base_lap)
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    corners = eng._reference_corners(ref)[1]
    eng.on_sample(_sample(corners[1].apex_pct + 0.01), 0.1)
    said.clear()
    text = eng.ask_next_corner()
    assert text.startswith("Kurve 3:") and said == [text]
    assert 3 in eng._given  # nach der Kurve folgt das Ergebnis
    trigger = eng.pending_tips[0][0]
    eng.on_sample(_sample(trigger - 0.001), 0.1)
    eng.on_sample(_sample(trigger + 0.001), 0.1)
    assert said == [text]  # derselbe Tipp kommt nicht noch einmal von selbst
    eng.on_sample(_sample(corners[2].apex_pct + 0.005), 0.1)
    assert eng.ask_next_corner() == "Kurve 4: passt, weiter so."
    eng.on_sample(_sample(0.999), 0.1)
    assert eng.ask_next_corner().startswith("Kurve 1:") and 1 in eng._given_next  # über die Linie hinweg


def test_ask_works_without_automatic_tips(base_lap):
    """Außerhalb des Coachings: Tipp auf Knopfdruck, von selbst kommt weder Tipp noch Ergebnis."""
    from dataclasses import replace

    from myraceengineer.laps import ReferenceLap

    eng, said = _engineer(set(), track_length_m=4000.0)
    ref = ReferenceLap(base_lap)
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    corners = eng._reference_corners(ref)[1]
    assert eng.pending_tips == [] and said == []
    eng.on_sample(_sample(corners[1].apex_pct + 0.01), 0.1)
    text = eng.ask_next_corner()
    assert text.startswith("Kurve 3:") and said == [text] and not eng._given
    for s in (s for s in base_lap.samples if s.lap_dist_pct > corners[1].apex_pct + 0.01):
        eng.on_sample(replace(s, session_time=s.session_time - base_lap.start_time), 0.1)
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    assert said == [text]


def test_tip_before_line_is_judged_in_the_next_lap(base_lap):
    first = Corner(number=1, apex_pct=0.18, start_pct=0.0, end_pct=0.25, min_speed_kmh=95)
    eng, said = _engineer({"laps", "corners"})
    eng.pending_tips = [[0.95, "Tipp 1.", 1, False, first]]
    for pct in (0.94, 0.96, 0.999):
        eng.on_sample(_sample(pct), 0.1)
    eng.on_lap(base_lap, None)
    assert said[0] == "Tipp 1." and "vorher" not in said[-1]
    _drive(eng, base_lap, to=0.3, lose=-0.4, where=(0.1, 0.15))
    assert said[-1] == "Kurve 1: 4 Zehntel besser als vorher."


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
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    assert [t[2] for t in eng.pending_tips] == [3]
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 2.0), ref)  # Ausrutscher in einer Kurve
    assert eng.pending_tips == []
    eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
    eng.on_lap(_slowed(base_lap, 0.0, 1.0, 10.0), ref)  # ganze Runde verbummelt
    assert eng.pending_tips == []


def test_incident_only_silences_its_own_corner(base_lap):
    from dataclasses import replace

    from myraceengineer.laps import Lap, ReferenceLap

    slow = _slowed(base_lap, 0.45, 0.55, 0.4)

    def with_incident(pct, time=None):
        samples = [replace(s, incidents=int(s.lap_dist_pct > pct)) for s in slow.samples]
        return Lap(5, samples, slow.start_time, time or slow.lap_time, True)

    ref = ReferenceLap(base_lap)
    eng, said = _engineer({"laps", "corners"}, track_length_m=4000.0)
    eng.on_lap(with_incident(0.9), ref)
    eng.on_lap(with_incident(0.9), ref)
    assert [t[2] for t in eng.pending_tips] == [3] and said == []  # ungültige Runde: Tipp ja, Zeit nein
    eng.on_lap(with_incident(0.5), ref)
    assert eng.pending_tips == []
    eng.on_lap(with_incident(0.9, slow.lap_time * 1.2), None, ref)
    assert eng.pending_tips == []


@pytest.mark.parametrize("comparison, text", [
    (_cmp(brake=-25, apex=-12), "erst mal 5 Meter später bremsen, 5 km/h mehr am Scheitel"),
    (_cmp(brake=-6, apex=-4), "5 Meter später bremsen, 4 km/h mehr am Scheitel"),  # schon fast da: gleich ganz
    (_cmp(apex=-35), "erst mal 5 km/h mehr am Scheitel"),
    (_cmp(throttle=155), "erst mal 20 Meter früher aufs Gas"),
    (_cmp(brake=45, apex=9), "45 Meter früher bremsen, am Scheitel 9 km/h weniger"),  # ohne Risiko, also sofort ganz
    (_cmp(apex=35), "deutlich langsamer durch die Kurve"),
])
def test_risky_changes_come_in_small_steps(comparison, text):
    assert RaceEngineer(CallbackSpeaker(lambda *a: None))._tip_text(comparison) == text


def test_only_what_repeats_becomes_a_tip(base_lap):
    from myraceengineer.laps import ReferenceLap

    ref, good, slow = ReferenceLap(base_lap), _slowed(base_lap, 0.45, 0.55, 0.0), _slowed(base_lap, 0.45, 0.55, 0.4)
    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    tips = []
    for lap in (slow, good, slow, good, good, slow):
        eng.on_lap(lap, ref)
        tips.append([t[2] for t in eng.pending_tips])
    assert tips == [[], [], [3], [], [], []]  # zwei der letzten drei, und die letzte gehört dazu


def test_laps_before_a_new_reference_count_too(base_lap):
    from myraceengineer.laps import ReferenceLap

    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    slow = _slowed(base_lap, 0.45, 0.55, 0.4)
    eng.on_lap(slow, None)  # noch keine Vergleichsrunde
    eng.on_lap(slow, ReferenceLap(base_lap))
    assert [t[2] for t in eng.pending_tips] == [3]


def _exit(throttle=None, apex=0.0, out=-6.0, lifted=True):
    return replace(_cmp(throttle=throttle, apex=apex), exit_speed_diff=out, lifted=lifted)


@pytest.mark.parametrize("lang, wait, exit_goal", [
    ("de", "mit dem Gas warten, bis du nicht mehr lupfen musst", "3 km/h mehr am Ausgang"),
    ("en", "wait with the throttle until you no longer have to lift", "3 km/h more at the exit")])
def test_tips_for_the_corner_exit(lang, wait, exit_goal):
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None), lang=lang)
    assert eng._tip_parts(_exit(throttle=35)) == [wait]  # nicht „früher aufs Gas“, obwohl volles Gas später kommt
    assert eng._tip_parts(_exit(throttle=35, lifted=False)) != [wait]
    assert eng._tip_parts(_exit(out=-1.0)) == [] == eng._tip_parts(_exit(out=4.0))  # kostet am Ausgang nichts
    assert len(eng._tip_parts(_exit(apex=-6))) == 2
    assert eng._tip_parts(_exit(lifted=False)) == [exit_goal]  # nur wenn es sonst nichts zu sagen gibt
    assert exit_goal not in eng._tip_parts(_exit(apex=-6, lifted=False))
    assert eng._tip_parts(_exit(out=-2.0, lifted=False)) == []


def test_lifting_again_is_seen_in_the_laps(base_lap):
    from myraceengineer.analysis import LapTrace, compare_corners, corner_exit, detect_corners
    from myraceengineer.callouts.coaching import _typical

    ref = LapTrace.from_lap(base_lap)
    corner = next(c for c in detect_corners(ref) if c.span is None)
    third = 0.01
    out = corner.apex_pct + 3 * third  # die Kurve läuft aus; im Simulator endet sie gleich am Scheitel

    def driven(gas):
        """gas: je Drittel zwischen Scheitel und Ausgang, auf der Geraden danach voll."""
        def throttle(s):
            part = int((s.lap_dist_pct - corner.apex_pct) // third) if s.lap_dist_pct >= corner.apex_pct else -1
            return s.throttle if part < 0 else gas[part] if part < 3 else 1.0
        return LapTrace.from_lap(replace(base_lap, samples=[
            replace(s, throttle=throttle(s), lat_accel=8.0 if corner.apex_pct <= s.lap_dist_pct < out else 0.0) for s in base_lap.samples]))

    smooth, lift, play = driven((0.3, 0.6, 1.0)), driven((0.9, 0.4, 1.0)), driven((0.6, 0.5, 1.0))
    assert corner_exit(smooth, corner) == pytest.approx(out, abs=0.001)

    def lifted(a, b):
        return compare_corners(a, b, [corner], 4000.0)[0].lifted
    assert lifted(smooth, lift) and not lifted(smooth, play) and not lifted(smooth, smooth)
    assert not lifted(lift, lift)  # die Referenz macht es genauso
    assert compare_corners(smooth, lift, [replace(corner, span=(corner.start_pct, corner.end_pct))], 4000.0)[0].lifted is False
    once, never = _exit(), _exit(lifted=False)
    assert _typical([once, never, once]).lifted and not _typical([once, never, never]).lifted and _typical([once]).lifted


def test_live_view_follows_the_coaching(base_lap):
    from myraceengineer.laps import ReferenceLap

    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    assert eng.coach_view() is None  # nur im Coaching
    eng.configure(mode="coaching")
    assert eng.coach_view() == {"ready": False, "next": None, "result": None, "costly": [], "corners": [], "practice": None}
    ref, slow = ReferenceLap(base_lap), _slowed(base_lap, 0.45, 0.55, 0.4)
    eng.on_lap(slow, ref)
    view = eng.coach_view()
    assert view["ready"] and view["next"] is None and [c["corner"] for c in view["costly"]] == ["Kurve 3"]  # einmal ist noch kein Tipp
    eng.on_lap(slow, ref)
    view = eng.coach_view()
    assert view["next"]["corner"] == "Kurve 3" and view["next"]["tip"] and "Kurve" not in view["next"]["tip"]
    assert view["costly"][0]["loss"] == pytest.approx(0.4, abs=0.05) and view["result"] is None
    for s in base_lap.samples:  # diesmal ohne den Zeitverlust
        eng.on_sample(s, None)
    result = eng.coach_view()["result"]
    assert result["corner"] == "Kurve 3" and result["word"] == "better" and 0.2 < result["gain"] < 0.4  # gemessen 3 s nach dem Scheitel
    eng.configure(callouts={"laps"})
    assert eng.coach_view() is None
    eng.configure(callouts={"corners"})
    assert eng.coach_view()["result"] is None  # nichts Altes


def test_one_corner_can_be_practised(base_lap):
    from myraceengineer.laps import ReferenceLap

    eng, said = _engineer({"corners"}, track_length_m=4000.0)
    eng.configure(mode="coaching")
    with pytest.raises(ValueError):
        eng.practise(0.5)  # die Kurven sind noch nicht bekannt
    ref, slow = ReferenceLap(base_lap), _slowed(_slowed(base_lap, 0.45, 0.55, 0.4), 0.64, 0.74, 0.5)
    eng.on_lap(slow, ref)
    third = next(c for c in eng.coach_view()["corners"] if c["corner"] == "Kurve 3")
    with pytest.raises(ValueError):
        eng.practise(0.02)
    assert eng.practise(third["at"]) == "Wir üben Kurve 3. Tipps gibt es jetzt nur dazu."
    assert [tip[2] for tip in eng.pending_tips] == [3]  # gleich, nicht erst nach der zweiten Runde
    del said[:]

    def lap(samples):
        for s in samples:
            eng.on_sample(s, None)
    for n in range(1, 5):  # öfter als MAX_REPEATS
        lap(slow.samples)
        eng.on_lap(slow, ref)
        assert len(eng.coach_view()["practice"]["gaps"]) == n
    assert all("Kurve 3" in text for text in said) and len(said) == 8  # Tipp und Ergebnis
    assert 0.2 < eng.coach_view()["practice"]["gaps"][-1] < 0.4  # gemessen 3 s nach dem Scheitel

    del said[:]
    lap(base_lap.samples)
    eng.on_lap(base_lap, ref)
    lap([s for s in base_lap.samples if s.lap_dist_pct < 0.62])
    before = len(said)
    lap([s for s in base_lap.samples if 0.4 < s.lap_dist_pct < 0.62])  # auf der Strecke zurückgesetzt
    assert len(said) > before and eng.coach_view()["practice"]["gaps"][-1] == pytest.approx(0.0, abs=0.02)

    assert eng.practise(None) == "Wieder Tipps für alle Kurven." and eng.coach_view()["practice"] is None
    eng.on_lap(slow, ref)
    eng.on_lap(slow, ref)
    assert {tip[2] for tip in eng.pending_tips} == {3, 4}
    eng.practise(third["at"])
    eng.configure(callouts={"laps"}, mode="race")
    eng.configure(callouts={"corners"}, mode="coaching")
    assert eng.coach_view()["practice"] is None


def test_next_tip_is_the_one_ahead():
    eng, _ = _engineer({"corners"})
    eng.configure(mode="coaching")
    eng.pending_tips = [[0.1 * n, "", n, False, replace(CORNER, number=n, apex_pct=0.2 * n), f"Tipp {n}"] for n in (1, 2, 3)]
    seen = []
    for eng._prev_pct in (0.0, 0.3, 0.5, 0.7):
        seen.append(eng.coach_view()["next"]["tip"])
    assert seen == ["Tipp 1", "Tipp 2", "Tipp 3", "Tipp 1"]


def test_typical_values_need_agreement():
    from myraceengineer.callouts.coaching import _typical

    three = _typical([_cmp(brake=-20, apex=-8), _cmp(brake=-10, apex=5, loss=0.1), _cmp(brake=30, apex=-6, loss=0.2)])
    assert (three.brake_diff_m, three.min_speed_diff, three.time_loss) == (-15, -7, 0.2)
    two = _typical([_cmp(brake=-20, apex=-8), _cmp(brake=10, apex=-6)])  # mal zu früh, mal zu spät: kein Tipp zum Bremsen
    assert two.brake_diff_m is None and two.min_speed_diff == -7
    assert _typical([_cmp(brake=-20), _cmp()]).brake_diff_m is None and _typical([_cmp(brake=-20)]).brake_diff_m == -20
    assert _typical([_cmp(brake=90), _cmp(brake=-10), _cmp(brake=-12)]).brake_diff_m == -11  # falsch erkannt zählt nicht


@pytest.mark.parametrize("lose, expected", [(0.0, "so schnell wie sonst"), (-0.4, "4 Zehntel besser als sonst"), (0.6, "6 Zehntel langsamer als sonst")])
def test_result_counts_against_the_usual_time(base_lap, lose, expected):
    eng, said = _engineer({"corners"})
    slip = _slowed(base_lap, 0.41, 0.49, 0.5)
    for lap in (base_lap, base_lap, base_lap, slip):  # die Runde davor war ein Patzer
        eng.on_lap(lap, None)
    eng._given = {3: CORNER}
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, base_lap, to=0.62, lose=lose)
    assert said == [f"Kurve 3: {expected}."]


def _braking(lap, at):
    from dataclasses import replace

    from myraceengineer.laps import Lap

    return Lap(5, [replace(s, brake=float(at <= s.lap_dist_pct < 0.49)) for s in lap.samples], lap.start_time, lap.lap_time, True)


@pytest.mark.parametrize("early, text", [(30, ", 10 Meter zu früh gebremst"), (26, ""),
                                         (21, ", Bremspunkt schon besser"), (3, ", Bremspunkt gut")])
def test_verdict_accepts_the_step_of_the_tip(base_lap, early, text):
    """Gemessen wird am Ziel des Tipps, dort kam auch das Signal; knapp davor (26 m) gibt es weder Lob noch Tadel."""
    from myraceengineer.laps import ReferenceLap

    eng, said = _engineer({"corners"}, track_length_m=4000.0)
    ref = _braking(base_lap, 0.44)
    eng.on_lap(ref, None)
    eng._reference_corners(ReferenceLap(ref))
    eng._given, eng._targets = {3: CORNER}, {3: (CORNER.apex_pct, 20 / 4000)}  # zuletzt 30 m zu früh, erst mal 10 später
    eng.on_sample(_sample(0.999), 0.1)
    _drive(eng, _braking(base_lap, 0.44 - early / 4000), to=0.62, lose=0.3)
    assert said == [f"Kurve 3: 3 Zehntel langsamer als vorher{text}."]


def test_mistake_is_judged_by_own_best_not_by_faster_driver(base_lap):
    from myraceengineer.laps import Lap, ReferenceLap

    own = _slowed(base_lap, 0.45, 0.55, 1.5)
    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    faster = ReferenceLap(base_lap)
    eng.on_lap(own, ReferenceLap(own), faster)
    eng.on_lap(Lap(5, own.samples, own.start_time, own.lap_time, True), ReferenceLap(own), faster)
    assert [t[2] for t in eng.pending_tips] == [3]


def test_tip_is_finished_before_reference_brake_point(base_lap):
    from myraceengineer.callouts.coaching import SPEECH_CHARS_PER_S
    from myraceengineer.laps import ReferenceLap

    ref = ReferenceLap(base_lap)
    eng, _ = _engineer({"corners"}, track_length_m=4000.0)
    slow = _slowed(base_lap, 0.45, 0.55, 0.4)
    eng.on_lap(slow, ref)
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
        eng.on_lap(_slowed(base_lap, 0.45, 0.55, 0.4), ref)
        triggers.append(eng.pending_tips[0][0])
    assert triggers == sorted(triggers) and len(set(triggers)) == 3


def test_pause_after_two_repeats(base_lap):
    from myraceengineer.laps import ReferenceLap

    ref = ReferenceLap(base_lap)
    eng, said = _engineer({"laps", "corners"}, track_length_m=4000.0)
    slow = _slowed(base_lap, 0.45, 0.55, 0.6)
    eng.on_lap(slow, ref)
    eng.on_lap(slow, ref)
    for expected in ([3], []):  # zweimal angesagt, dann eine Runde Pause
        eng._given = {3: eng.pending_tips[0][4]}
        eng.on_lap(slow, ref)
        assert [t[2] for t in eng.pending_tips] == expected
    eng.on_lap(slow, ref)  # Pause vorbei
    assert [t[2] for t in eng.pending_tips] == [3]


def test_driver_is_addressed_by_name():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text.replace("\u00a0", " "))), callouts={"laps", "fuel", "briefing"})
    eng.greet()
    assert said[-1] == "Funk steht. Viel Erfolg."  # ohne Namen wie bisher
    eng.configure(driver="Max")
    eng.greet()
    assert said[-1] == "Max, Funk steht. Viel Erfolg."
    eng.announce_briefing({"grid_position": 3, "field_size": 20})
    assert said[-1] == "Startplatz 3 von 20. Viel Erfolg, Max!"
    eng._fuel_callout({"laps_left": 1.2})
    assert said[-1].startswith("Max, Achtung, Sprit")
    eng._fuel_callout({"laps_left": 12.0})
    assert "Max" not in said[-1]
    eng._lap_callout(SimpleNamespace(number=4, lap_time=89.0), SimpleNamespace(lap_time=89.5))
    assert said[-1].endswith("Neue Bestzeit, 5 Zehntel schneller, Max.")
    eng._lap_callout(SimpleNamespace(number=2, lap_time=130.0), SimpleNamespace(lap_time=227.0))  # die erste war gebummelt
    assert said[-1].endswith("Neue Bestzeit, Max.")
    eng._lap_callout(SimpleNamespace(number=5, lap_time=90.0), SimpleNamespace(lap_time=89.0))
    assert "Max" not in said[-1]


def test_name_from_settings_reaches_the_engineer():
    from myraceengineer.settings import validate

    assert validate({"voice": {"driver": "  Jean-Luc  P. "}})["voice"]["driver"] == "Jean-Luc P."
    store = SettingsStore(None)
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    info = SimulatedSource().session_info()
    controller = LiveController(store, LiveSession(None, info=info, engineer=eng), eng, info,
                                lambda v: CallbackSpeaker(lambda *a: None))
    controller.start()
    store.update({"voice": {"driver": "Zoë"}})
    assert eng.driver == "Zoë"  # wirkt während der Fahrt
    controller.close()
