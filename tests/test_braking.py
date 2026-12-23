"""Coaching beim Bremsen: Signal am Bremspunkt der Referenz und Urteil nach der Kurve."""

import io
import time
import wave
from dataclasses import replace

import pytest

from myraceengineer.analysis import corner_exit
from myraceengineer.controller import LiveController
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
    for s in lap.samples:
        before = cue.count
        eng.on_sample(change(s), None, ReferenceLap(lap) if eng._brake_ref is None else eng._brake_ref)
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
    assert said and all("ichtig" in t or "passt" in t or "Gut" in t for t in said)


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
