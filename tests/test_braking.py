"""Coaching beim Bremsen: Signal am Bremspunkt der Referenz und Urteil nach der Kurve."""

import io
import time
import wave
from dataclasses import replace

import pytest

from myraceengineer.analysis import LapTrace, brake_point, corner_exit
from myraceengineer.conditions import Conditions
from myraceengineer.controller import LiveController
from myraceengineer.callouts.coaching import _main_gear
from myraceengineer.engineer import RaceEngineer
from myraceengineer.laps import LapDetector, ReferenceLap
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.cue import TONE_LEAD_S, BrakeCue, tone_wav
from myraceengineer.voice.speaker import CallbackSpeaker

LENGTH = SimulatedSource().session_info().track_length_m


@pytest.fixture(scope="module")
def lap():
    det = LapDetector()
    laps = [done for s in SimulatedSource(laps=2, realtime=False, seed=4).samples() if (done := det.feed(s))]
    return next(x for x in laps if x.valid)


class Cue:
    lead = 0.0

    def __init__(self):
        self.count = 0

    def play(self):
        self.count += 1


def drive(lap, change=lambda s: s, mode="coaching"):
    """Eine Runde fahren; liefert Ingenieur, Signale (Position) und Ansagen."""
    said, at = [], []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode=mode)
    eng.brake_cue = cue = Cue()
    ref = ReferenceLap(lap)
    for s in lap.samples:
        before = cue.count
        eng.on_sample(change(s), None, ref)
        if cue.count > before:
            at.append(s.lap_dist_pct)
    return eng, at, said


def test_signal_comes_once_before_every_brake_point(lap):
    eng, at, said = drive(lap)
    points = [p for p, _, _ in eng._brake_points]
    assert len(points) >= 2
    ref = eng._brake_trace
    inside = [p for p in points if ref.time_at(p) > 1.0]
    assert len(at) == len(inside)
    for p, signal in zip(inside, at):
        assert 0.15 <= ref.time_at(p) - ref.time_at(signal) <= 0.35  # Vorlauf 0,3 s
    assert said == []  # alles richtig ist keine Nachricht


def test_praise_only_where_it_was_wrong_before(lap):
    said = []
    eng, ref = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(), track_length_m=LENGTH), ReferenceLap(lap)
    eng.configure(mode="coaching")
    for s in lap.samples[:2]:
        eng.on_sample(s, None, ref)
    eng._braked_wrong = {eng._brake_checks[1][0].number}
    for _ in range(2):
        for s in lap.samples:
            eng.on_sample(s, None, ref)
    assert said == ["Richtig gebremst."]


def test_verdict_waits_for_no_tip(lap):
    """Läuft schon der Tipp zur nächsten Kurve, klänge „Zu viel gebremst“ wie ein Urteil über sie."""
    said = []
    eng, ref = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(), track_length_m=LENGTH), ReferenceLap(lap)
    eng.configure(mode="coaching")
    for s in lap.samples[:2]:
        eng.on_sample(s, None, ref)
    eng._braked_wrong, eng._talking = {c.number for c, _ in eng._brake_checks}, float("inf")
    for s in lap.samples[2:]:
        eng.on_sample(s, None, ref)
    assert said == []


def test_long_results_lose_their_details():
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: None), callouts=set(), track_length_m=LENGTH)
    eng._results = [("a" * 60, "b" * 30, "c" * 10)]
    assert eng._result_text() == "a" * 60
    eng._results *= 2
    assert eng._result_text() == " ".join(["b" * 30] * 2)
    eng._results *= 2
    assert eng._result_text() == " ".join(["c" * 10] * 4)


def test_practising_keeps_signal_and_verdict_to_one_corner(lap):
    eng, at, said = drive(lap)
    corner, cue = eng._brake_checks[1][0], eng.brake_cue
    every = len(at)
    eng.configure(callouts={"corners"})
    eng.practise(corner.apex_pct)  # bekannt schon aus der Referenz
    cue.count, said[:] = 0, []
    for s in lap.samples:  # in jeder Kurve zu langsam
        eng.on_sample(replace(s, speed=s.speed * 0.9, session_time=s.session_time / 0.9), None, eng._brake_ref)
    assert cue.count == 1 < every and len(said) == 1


def test_signal_moves_with_the_step_of_a_tip(lap):
    """Nach „erst mal 5 Meter später bremsen“ kommt es am Ziel des Tipps, nicht erst am Punkt der Referenz."""
    eng, at, _ = drive(lap)
    ref, corner = eng._brake_trace, eng._brake_checks[1][0]
    point = eng._brake_points[1][0]
    cue = eng.brake_cue
    for timing, told, moved in (("before", True, True), ("before", False, False), ("after", False, True)):
        eng.configure(corner_timing=timing)
        eng._targets = {99: (corner.apex_pct, 40 / LENGTH)}  # gezählt wird je nach Runde verschieden, der Scheitel zählt
        eng._given, eng._judged, eng._brake_done = {99: corner} if told else {}, set(), None
        signals = []
        eng.on_sample(replace(lap.samples[-1], lap_dist_pct=0.9999), None, eng._brake_ref)
        for s in lap.samples:
            if s.lap_dist_pct > point:
                break
            before = cue.count
            eng.on_sample(s, None, eng._brake_ref)
            if cue.count > before:
                signals.append(s.lap_dist_pct)
        target = point - 40 / LENGTH * moved
        assert 0.15 <= ref.time_at(target) - ref.time_at(signals[-1]) <= 0.35, (timing, told)


def test_brake_point_is_where_the_foot_goes_down():
    pct = [i / 100 for i in range(100)]
    brake = [0.0] * 100
    brake[30:50] = [6, 40, 90, 90, 60, 30, 12, 4, 3, 4, 8, 11, 12, 8, 3, 0, 0, 0, 0, 0]
    assert brake_point(pct, brake, 0.2, 0.48) == 0.30  # beim Einlenken fast gelöst: immer noch dieselbe Bremsung
    assert brake_point(pct, brake, 0.32, 0.48) == 0.30  # beginnt vor dem Abschnitt der Kurve
    brake[37:40] = [0, 0, 0]
    assert brake_point(pct, brake, 0.2, 0.48) == 0.40  # ganz gelöst: ein neues Bremsen


@pytest.mark.parametrize("pace", [0.85, 1.0, 1.1])
def test_high_tone_comes_with_the_brake_point_at_any_pace(lap, pace):
    """Der Countdown kündigt den hohen Ton an, also bleibt nur ein Rest Vorlauf, auch wenn du langsamer oder schneller bist."""
    t0, at = lap.samples[0].session_time, []
    mine = [replace(s, speed=s.speed * pace, session_time=t0 + (s.session_time - t0) / pace, brake=0.0) for s in lap.samples]
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode="coaching")
    eng.brake_cue = cue = Cue()
    cue.lead = TONE_LEAD_S
    ref = ReferenceLap(lap)
    for s in mine:
        before = cue.count
        eng.on_sample(s, None, ref)
        if cue.count > before:
            at.append(s.session_time - t0 + TONE_LEAD_S)
    due = [t / pace for _, t, _ in eng._brake_points if t / pace > TONE_LEAD_S + 1]
    assert len(due) >= 2 and len(at) >= len(due)
    for t, high in zip(due, at[-len(due):]):
        assert 0.0 <= t - high <= 0.25


def test_result_measures_against_the_signal(lap):
    """Nach „erst mal 5 Meter später“ zählt der Abstand zum Ziel des Tipps, dort kam auch das Signal."""
    eng = drive(lap)[0]
    ref, corner = eng._brake_trace, eng._brake_checks[1][0]
    eng._corner_cache = (None, ref, [corner])
    want = brake_point(ref.pct, ref.channels["brake"], corner.start_pct, corner.apex_pct)

    def told(meters, ahead=0.0):
        eng._targets = {corner.number: (corner.apex_pct, ahead / LENGTH)} if ahead else {}
        eng._now_pct, at = list(ref.pct), want + meters / LENGTH
        eng._now_brake = [50.0 if at <= p <= corner.apex_pct else 0.0 for p in ref.pct]
        return eng._judge_brake(corner, None)

    t = eng._t
    assert told(-4) == told(4) == t["brake_good"]
    assert told(-30) == t["brake_early"].format(m=30) and told(30) == t["brake_late"].format(m=30)
    assert told(-20, ahead=20) == t["brake_closer"]
    assert told(-24, ahead=20) is None  # am Signal, aber nicht weiter als bisher
    assert told(-50, ahead=20) == t["brake_early"].format(m=30)


def test_no_signal_when_not_wanted(lap):
    assert drive(lap, mode="training")[1:] == ([], [])
    assert drive(lap, mode="race")[1:] == ([], [])
    assert drive(lap, lambda s: replace(s, brake=0.5))[1] == []  # bremst schon
    assert drive(lap, lambda s: replace(s, speed=s.speed * 0.5))[1] == []  # viel langsamer
    assert drive(lap, lambda s: replace(s, on_pit_road=s.lap_dist_pct < 0.02))[1] == []  # Runde aus der Box


def slower(lap, factor, brake):
    """Dieselbe Runde, aber mit anderem Tempo, Bremsdruck und 5 % mehr Zeit."""
    t0 = lap.samples[0].session_time
    return lambda s: replace(s, speed=s.speed * factor, brake=min(1.0, s.brake * brake),
                             session_time=t0 + (s.session_time - t0) * 1.05)


def test_verdict_after_the_corner(lap):
    assert any(t.startswith("Zu viel gebremst, ") and t.endswith("km/h zu langsam.") for t in drive(lap, slower(lap, 0.9, 1.3))[2])
    assert any(t.startswith("Zu wenig gebremst, ") and t.endswith("km/h zu schnell.") for t in drive(lap, slower(lap, 1.1, 0.5))[2])
    assert any(t.startswith("Am Scheitel ") for t in drive(lap, slower(lap, 0.9, 0.5))[2])  # langsam trotz wenig Bremse


def test_verdict_can_be_switched_off(lap):
    eng = RaceEngineer(CallbackSpeaker(lambda *a: pytest.fail("soll still sein")), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode="coaching", brake_feedback=False)
    ref = ReferenceLap(lap)
    for s in lap.samples:
        eng.on_sample(s, None, ref)


def wrong_gear(lap, corner, by=1, slow=1.05):
    """In einer Kurve ein anderer Gang als die Referenz, die ganze Runde etwas langsamer."""
    t0 = lap.samples[0].session_time
    return lambda s: replace(s, session_time=t0 + (s.session_time - t0) * slow,
                             gear=s.gear + by if corner.start_pct <= s.lap_dist_pct <= corner.end_pct else s.gear)


@pytest.fixture(scope="module")
def corner(lap):
    return drive(lap)[0]._brake_checks[1][0]


def gear_at(lap, corner):
    return min(lap.samples, key=lambda s: abs(s.lap_dist_pct - corner.apex_pct)).gear


ORDINALS = ["ersten", "zweiten", "dritten", "vierten", "fünften", "sechsten"]


def test_wrong_gear_is_told_after_the_corner(lap, corner):
    told = [t for t in drive(lap, wrong_gear(lap, corner))[2] if "Gang" in t]
    assert told == [f"Kurve {corner.number}: nimm den {ORDINALS[gear_at(lap, corner) - 1]} Gang."]
    assert not any("Gang" in t for t in drive(lap, wrong_gear(lap, corner, by=0))[2])


def test_gear_does_not_matter_when_you_were_faster(lap, corner):
    assert not any("Gang" in t for t in drive(lap, wrong_gear(lap, corner, slow=0.98))[2])


def test_unknown_gears_and_shifting_are_ignored():
    assert _main_gear([0, 0]) is None and _main_gear([]) is None
    assert _main_gear([3] * 9 + [0] * 5 + [2]) == 3  # Leerlauf beim Schalten zählt nicht
    assert _main_gear([3, 3, 2, 2]) is None


def test_reference_without_gears_is_silent(lap, corner):
    ref = ReferenceLap(replace(lap, samples=[replace(s, gear=0) for s in lap.samples]))
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode="coaching")
    for s in lap.samples:
        eng.on_sample(wrong_gear(lap, corner)(s), None, ref)
        eng._braked_wrong = {c.number for c, _ in eng._brake_checks}  # sonst wäre „Richtig gebremst“ keine Nachricht
    assert said and not any("Gang" in t for t in said)


def test_gear_and_braking_verdicts_are_switched_separately(lap, corner):
    def said(**cfg):
        out = []
        eng = RaceEngineer(CallbackSpeaker(lambda text, prio: out.append(text)), callouts=set(), track_length_m=LENGTH)
        eng.configure(mode="coaching", **cfg)
        ref = ReferenceLap(lap)
        for s in lap.samples:
            eng.on_sample(wrong_gear(lap, corner)(s), None, ref)
            eng._braked_wrong = {c.number for c, _ in eng._brake_checks}
        return out
    assert len(said(brake_feedback=False)) == 1 and "Gang" in said(brake_feedback=False)[0]
    assert said(gear_feedback=False) and not any("Gang" in t for t in said(gear_feedback=False))
    assert said(brake_feedback=False, gear_feedback=False) == []


def test_gear_joins_the_result_of_a_tip(lap, corner):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"corners"}, track_length_m=LENGTH)
    eng.configure(mode="coaching")
    eng._last_trace, eng._given = LapTrace.from_lap(lap), {corner.number: corner}
    ref = ReferenceLap(lap)
    for s in lap.samples:
        eng.on_sample(wrong_gear(lap, corner)(s), None, ref)
    told = [t for t in said if "Gang" in t]
    assert len(told) == 1 and told[0].startswith(f"Kurve {corner.number}") and "nimm sie im" in told[0]


def test_tones_until_the_word_is_ready():
    with wave.open(io.BytesIO(tone_wav(50))) as f:
        assert f.getnframes() / f.getframerate() == pytest.approx(TONE_LEAD_S + 0.25, abs=0.01)

    class Voice:
        def render_file(self, text, path):
            self.text, self.path = text, path

    played, voice = [], Voice()
    cue = BrakeCue("voice", "de", 80, voice, play=lambda path: played.append(path.name))
    assert voice.text == "Jetzt!" and cue.lead == TONE_LEAD_S
    voice.path.write_bytes(b"x")
    assert cue.lead == 0.0
    cue.play()
    for _ in range(200):
        if played:
            break
        time.sleep(0.01)
    assert played == ["word.wav"]
    cue.close()
    assert BrakeCue("voice", "de", 80, CallbackSpeaker(print), play=played.append).lead == TONE_LEAD_S  # ohne Piper


def test_controller_creates_the_signal_from_settings():
    store = SettingsStore(None)
    store.update({"voice": {"enabled": False}})
    info = SimulatedSource().session_info()
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    controller = LiveController(store, LiveSession(None, info=info, engineer=eng), eng, info,
                                lambda v: CallbackSpeaker(lambda *a: None))
    controller.start()
    assert eng.brake_cue is None  # Sprachansagen aus
    store.update({"voice": {"enabled": True}})
    assert eng.brake_cue is not None
    store.update({"engineer": {"brake_cue": "off", "brake_lead": 0.5}})
    assert eng.brake_cue is None and eng.brake_lead == 0.5
    store.update({"engineer": {"brake_cue": "tone"}})
    assert eng.brake_cue.lead == TONE_LEAD_S
    controller.close()
    assert eng.brake_cue is None


def test_verdict_waits_for_the_end_of_the_corner(lap):
    eng, _, _ = drive(lap)
    trace = eng._brake_trace
    starts = [t for _, t, _ in eng._brake_points]
    for corner, check in eng._brake_checks:
        apex, at = trace.time_at(corner.apex_pct), trace.time_at(check)
        end = trace.time_at(corner_exit(trace, corner))
        until_brake = min((t - at) % trace.lap_time for t in starts)
        # am Kurvenende, oder früher, weil sonst das nächste Signal dazwischenkäme
        assert at >= end - 0.05 or until_brake < 6.0
        assert at >= apex + 0.9 or check >= min(corner.end_pct, 0.995) - 0.001


@pytest.mark.parametrize("file_car, known", [("Ganz anderes Auto", False), ("", True)])
def test_gears_of_another_car_are_dropped(lap, file_car, known):
    class Garage:
        has_imports = True

        def chosen_reference(self, meta, g61, now=None):
            return {"id": "import-1", "driver": "Ana", "lap_time": lap.lap_time, "file_car": file_car}, lap

        def conditions(self, entry, meta):
            return Conditions()

    store = SettingsStore(None)
    store.update({"voice": {"enabled": False}, "garage61": {"reference": "garage61"}})
    info = SimulatedSource().session_info()
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    ctl = LiveController(store, LiveSession(None, info=info, engineer=eng), eng, info, lambda v: CallbackSpeaker(lambda *a: None),
                         garage61=Garage())
    ctl.start()
    ctl._ref_thread.join(5)
    assert ctl.reference_status["state"] == "ok"
    assert any(s.gear for s in ctl._g61_ref[0].samples) is known
    ctl.close()
