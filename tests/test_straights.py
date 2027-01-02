"""Tempo auf den Geraden: erkennen, mit der Runde davor vergleichen und nach der Kurve ansagen."""

from dataclasses import replace

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.laps import LapDetector, ReferenceLap
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsError, SettingsStore
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.gaps import CarState
from myraceengineer.watchers.straights import StraightWatcher

LENGTH = 4000.0
HZ = 20
# Zwei lange Geraden (die erste über die Linie) und zwei kurze: (Anfang, Ende)
STRAIGHTS = ((0.85, 1.10), (0.30, 0.55), (0.65, 0.70), (0.20, 0.23))


def drive(tops, start=0.0, change=lambda s, lap: s):
    """Runden fahren; tops = je Runde das Höchsttempo (km/h) auf der zweiten Geraden. Auf der ersten sind es immer 200."""
    pct, lap, t, out = start, 0, 0.0, []
    while lap < len(tops):
        on = next(((a, b) for a, b in STRAIGHTS if a <= pct < b or a <= pct + 1 < b), None)
        kmh = 100.0
        if on is not None:
            share = ((pct if pct >= on[0] else pct + 1) - on[0]) / (on[1] - on[0])
            top = tops[lap] if on[0] == 0.30 else 200.0
            kmh = 120.0 + (top - 120.0) * share
        after = any(0 <= (pct - b) % 1.0 < 0.02 for _, b in STRAIGHTS)  # bremsen
        s = TelemetrySample(session_time=t, lap=lap, lap_dist_pct=pct, speed=kmh / 3.6, throttle=1.0 if on else 0.0 if after else 0.6,
                            brake=0.8 if after else 0.0, clutch=1.0, steering=0.0, gear=4, rpm=6000.0, lat_accel=0.0, long_accel=0.0, incidents=0, off_track=False)
        out.append(change(s, lap))
        t += 1 / HZ
        pct += kmh / 3.6 / HZ / LENGTH
        if pct >= 1.0:
            pct, lap = pct - 1.0, lap + 1
    return out


def compared(samples, gaps=None):
    w, out = StraightWatcher(), []
    for s in samples:
        if gaps:
            w.on_gap(gaps(s))
        if (e := w.feed(s, LENGTH)) is not None:
            out.append((s.lap, e))
    return out


def test_top_speed_is_compared_with_the_lap_before():
    found = compared(drive([200, 205, 199]))
    assert [(lap, e.line, round(e.diff)) for lap, e in found] == [(1, False, 5), (2, True, 0), (2, False, -6)]  # die kurzen zählen nicht
    assert found[0][1].speed == pytest.approx(205, abs=1)


def test_a_shift_does_not_end_the_straight():
    def shift(s, lap):
        return replace(s, throttle=0.0) if 0.4 < s.lap_dist_pct < 0.402 else s
    assert len(compared(drive([200, 205], change=shift))) == 1


@pytest.mark.parametrize("spoil", [{"off_track": True}, {"on_pit_road": True}])
def test_spoiled_straights_do_not_count_in_either_lap(spoil):
    def change(s, lap):
        return replace(s, **spoil) if lap == 1 and 0.4 < s.lap_dist_pct < 0.41 else s
    assert not [e for _, e in compared(drive([200, 205, 199], change=change)) if not e.line]


def test_an_incident_spoils_the_straight():
    def change(s, lap):
        return replace(s, incidents=1) if lap > 1 or (lap == 1 and s.lap_dist_pct > 0.4) else s
    assert not [e for _, e in compared(drive([200, 205, 199], change=change)) if not e.line]


def test_much_slower_lap_and_reset_are_no_comparison():
    assert not [e for _, e in compared(drive([200, 160])) if not e.line]
    samples = drive([200, 205])
    cut = next(i for i, s in enumerate(samples) if s.lap == 1 and s.lap_dist_pct > 0.2)
    moved = [replace(s, lap_dist_pct=0.28) if i == cut else s for i, s in enumerate(samples)]  # zurückgesetzt
    assert compared(moved) == []


def test_without_track_length_nothing_happens():
    w = StraightWatcher()
    assert all(w.feed(s, None) is None for s in drive([200, 205]))


def test_tow_is_noticed():
    found = compared(drive([200, 205, 199]), gaps=lambda s: 0.6 if s.lap == 1 else 3.0 if s.lap == 2 else None)
    assert [(e.tow, e.tow_before) for _, e in found if not e.line] == [(True, False), (False, True)]


# --- Ansage ---------------------------------------------------------------------------


def told(samples, mode="coaching", lang="de", cars=None, **cfg):
    said, now = [], [samples[0]]
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append((now[0].lap, round(now[0].lap_dist_pct, 3), text))), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode=mode, lang=lang, brake_feedback=False, gear_feedback=False, **cfg)
    session = LiveSession(info=SessionInfo("Test", "Auto", LENGTH), engineer=eng)
    for i, s in enumerate(samples):
        now[0] = s
        if cars and i % 5 == 0:
            session.update_cars(cars(s), 0)
        session.process(s)
    return [x for x in said if "km/h" in x[2]]


def test_callout_comes_on_the_throttle_after_the_corner():
    (lap, pct, text), *rest = told(drive([200, 205, 205]))
    assert (lap, text, rest) == (1, "Auf der Geraden 5 km/h schneller als in der letzten Runde.", [])
    assert 0.65 <= pct < 0.66  # dort gibt es wieder Vollgas, gebremst wurde ab 0,55
    assert told(drive([205, 200]), lang="en")[0][2] == "On the straight 5 km/h slower than last lap."


def test_new_session_forgets_how_long_the_engineer_talks():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode="coaching", brake_feedback=False, gear_feedback=False)
    session, samples = LiveSession(info=SessionInfo("Test", "Auto", LENGTH), engineer=eng), drive([200, 205, 205])
    session.process(replace(samples[0], session_time=5000.0))
    eng._talking = 5003.0
    for s in samples:
        session.process(s)
    assert said == ["Auf der Geraden 5 km/h schneller als in der letzten Runde."]


def test_start_finish_straight_is_named():
    def change(s, lap):
        return replace(s, speed=s.speed * 1.03) if lap == 2 and s.lap_dist_pct < 0.1 else s
    assert [t for _, _, t in told(drive([200, 200, 200], change=change))] == ["Auf der Start-Ziel-Geraden 6 km/h schneller als in der letzten Runde."]


def test_only_in_coaching_and_from_the_chosen_difference():
    samples = drive([200, 205])
    assert told(samples, mode="training") == [] and told(samples, mode="race") == []
    assert told(samples, straight_feedback=False) == []
    assert told(samples, straight_min_diff=6) == [] and len(told(samples, straight_min_diff=2)) == 1


def test_tow_is_mentioned_when_only_one_lap_had_it():
    def cars(s):
        def car(idx, pct):
            return CarState(idx, str(idx), f"Fahrer {idx}", s.lap, pct % 1.0)
        return [car(0, s.lap_dist_pct), *([car(1, s.lap_dist_pct + 20 / LENGTH)] if s.lap == 1 else [])]
    texts = [t for _, _, t in told(drive([200, 205, 199, 204]), cars=cars)]
    assert texts == ["Auf der Geraden 5 km/h schneller, mit Windschatten.", "Auf der Geraden 6 km/h langsamer, diesmal ohne Windschatten.",
                     "Auf der Geraden 5 km/h schneller als in der letzten Runde."]


def talker(free):
    """Ingenieur mit einer fälligen Ansage, der in free Sekunden etwas Wichtigeres zu sagen hat."""
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode="coaching")
    eng._free_time = lambda pct: free
    watcher = StraightWatcher()
    for s in drive([200, 205]):
        if (e := watcher.feed(s, LENGTH)) is not None:
            eng.on_straight(e, s.session_time)
        eng.on_sample(s, None)
    return said


def test_short_sentence_or_silence_when_time_is_short():
    assert talker(20.0) == ["Auf der Geraden 5 km/h schneller als in der letzten Runde."]
    assert talker(4.0) == ["Gerade: 5 km/h schneller."]
    assert talker(1.0) == []


def test_next_brake_point_of_the_reference_limits_the_time():
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: None), callouts=set(), track_length_m=LENGTH)
    eng.configure(mode="coaching")
    assert eng._free_time(0.5) == float("inf")  # ohne Referenz
    det = LapDetector()
    laps = [lap for s in SimulatedSource(laps=2, realtime=False, seed=4).samples() if (lap := det.feed(s)) is not None]
    ref = ReferenceLap(next(x for x in laps if x.valid))
    for s in ref.lap.samples:
        eng.on_sample(s, None, ref)
    at = eng._brake_points[0][1]
    assert eng._free_time(eng._brake_trace.pct_at(at - 3.0)) <= 3.0
    eng.pending_tips = [[eng._brake_trace.pct_at(at - 2.0), "Tipp", 1, False, None]]
    assert eng._free_time(eng._brake_trace.pct_at(at - 3.0)) == pytest.approx(1.0, abs=0.1)


def test_settings(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    assert store.get()["engineer"]["straight_feedback"] is True and store.get()["engineer"]["straight_min_diff"] == 3
    store.update({"engineer": {"straight_feedback": False, "straight_min_diff": 5}})
    assert store.get()["engineer"]["straight_min_diff"] == 5
    for bad in ({"straight_min_diff": 0}, {"straight_min_diff": 21}, {"straight_feedback": 1}):
        with pytest.raises(SettingsError):
            store.update({"engineer": bad})
