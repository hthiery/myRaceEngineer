"""Boxenausfahrt: frei oder wer kommt, im Rennen mit Platzierung."""

from dataclasses import replace

import pytest

from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import RejoinCar, RejoinClear
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.gaps import CarState, GapTracker
from myraceengineer.watchers.rejoin import RejoinWatcher, role

BASE = next(SimulatedSource().samples())
LAP, LENGTH, LIMIT, EXIT = 100.0, 5000.0, 20.0, 0.04  # 1 % der Runde = 50 m = 1 s für die anderen, 2,5 s für dich
INFO = {"limit": LIMIT, "in_stall": False, "approaching": False, "stall_pct": 0.995, "length": LENGTH}


def car(idx, progress, position=0, pit=False, class_id=0, class_time=LAP):
    return CarState(idx=idx, number=str(idx), name=f"Fahrer {'ABCDE'[idx]}", lap=int(progress), pct=progress % 1, position=position,
                    class_position=position, class_id=class_id, on_pit_road=pit, class_lap_time=class_time)


def drive(others, race=True, exit_pct=EXIT, seconds=20.0, info=INFO, watcher=None, lap_time=LAP, time_at=None, t0=100.0):
    """Vom Standplatz hinaus; others: (idx, wo es ist, wenn du losfährst, Tempo in Runden/s, weitere Werte)."""
    w, events, views = watcher or RejoinWatcher(), [], []
    pct0, end = 0.995, EXIT
    w.update(replace(BASE, session_time=t0 - 1, lap=5, lap_dist_pct=pct0, speed=0.0, on_pit_road=True), {**info, "in_stall": True},
             [car(0, 5.995, 3, True)], 0, lap_time, exit_pct, race, time_at)
    for i in range(int(seconds / 0.25)):
        dt = i * 0.25
        p = 5 + pct0 + dt * LIMIT / LENGTH
        inside = p < 6 + end
        s = replace(BASE, session_time=t0 + dt, lap=int(p), lap_dist_pct=p % 1, speed=LIMIT, on_pit_road=inside)
        cars = [car(0, p, 3, inside)] + [car(n, at + dt * v, **kw) for n, at, v, kw in others]
        new = w.update(s, {**info, "approaching": not inside and p < 6.06}, cars, 0, lap_time, exit_pct, race, time_at)
        events += [(round(((6 + end) - p) * LENGTH / LIMIT, 2), e) for e in new]
        views.append(w.view)
    return events, views


# Du brauchst vom Platz bis zur Ausfahrt 0,045 Runden = 11,25 s
def arriving(gap, laps=0):
    """Wo ein Auto beim Losfahren ist, das `gap` s nach dir an der Ausfahrt ist."""
    return 6 + laps + EXIT - (11.25 + gap) / LAP


def test_clear_is_said_once_when_the_speed_limit_ends():
    events, views = drive([(1, 6.5, 0.01, {})])
    assert [e.kind for _, e in events] == ["clear"] and not events[0][1].again
    assert -0.3 <= events[0][0] <= 0  # nicht mehr in der Zone, aber gleich danach
    assert views[0] is None and {"clear": True} in views and views[-1] is None  # Anzeige nur bis auf die Strecke


@pytest.mark.parametrize("gap, comes", [(-3.0, False), (0.2, True), (2.0, True), (4.8, True), (5.5, False), (20.0, False)])
def test_only_cars_that_catch_you_count(gap, comes):
    events, _ = drive([(1, arriving(gap), 0.01, {"position": 4})])
    assert (events[0][1].kind == "car") is comes
    if comes:
        assert events[0][1].gap == pytest.approx(gap, abs=0.15)


@pytest.mark.parametrize("laps, position, kw, expected", [
    (0, 4, {}, "rival"), (1, 1, {}, "lapping"), (-1, 9, {}, "lapped"),
    (0, 1, {"class_id": 1, "class_time": 85.0}, "class"), (0, 1, {"class_id": 1, "class_time": 120.0}, "class_slow")])
def test_role_in_a_race(laps, position, kw, expected):
    events, _ = drive([(1, arriving(2.0, laps), 0.01, {"position": position, **kw})])
    assert events[0][1].kind == "car" and events[0][1].role == expected
    assert drive([(1, arriving(2.0, laps), 0.01, kw)], race=False)[0][0][1].role is None  # im Training gibt es keine


def test_role_does_not_depend_on_the_line():
    for me, other in ((5.99, 6.03), (6.01, 5.99), (5.99, 5.97), (6.03, 6.02)):
        assert role(car(0, me), car(1, other), EXIT) == "rival"
    assert role(car(0, 5.99), car(1, 7.02), EXIT) == "lapping"


def test_a_jumping_lap_counter_is_not_announced():
    w = RejoinWatcher()
    said = []
    w.update(replace(BASE, session_time=99.75, lap=6, lap_dist_pct=0.03, speed=LIMIT, on_pit_road=True), INFO, [car(0, 6.03, 3, True)], 0, LAP, EXIT, True)
    for i, laps in enumerate((0, 1, 0, 0)):  # eine Meldung lang stimmt die Runde nicht
        s = replace(BASE, session_time=100 + i * 0.25, lap=6, lap_dist_pct=0.03, speed=LIMIT, on_pit_road=False)
        said += w.update(s, INFO, [car(0, 6.03, 3, True), car(1, 6.005 + laps + i / 400, 4)], 0, LAP, EXIT, True)
    assert [e.role for e in said] == ["rival"]


def test_clear_again_after_the_car_has_passed():
    # erst eins knapp vor dir, dahinter niemand
    events, _ = drive([(1, arriving(-0.2), 0.01, {"position": 4})])
    assert [e.kind for _, e in events] == ["car", "clear"] and events[1][1].again
    # zwei hintereinander: das zweite steckt schon in der ersten Ansage
    events, _ = drive([(1, arriving(1.0), 0.01, {"position": 4}), (2, arriving(3.0), 0.01, {"position": 5})])
    assert events[0][1].more == 1 and events[0][1].name.endswith("B")


def test_ignored_cars():
    near = arriving(2.0)
    assert drive([(1, near, 0.01, {"pit": True})])[0][0][1].kind == "clear"  # selbst in der Boxengasse
    assert drive([(1, 6.03, 0.0, {})])[0][0][1].kind == "clear"  # steht: das melden die Flaggen
    gone = [replace(car(1, 6.0), pct=-1.0)]
    s = replace(BASE, session_time=5.0, lap=6, lap_dist_pct=0.03, speed=LIMIT, on_pit_road=True)
    w = RejoinWatcher()
    assert [e.kind for i in range(3) for e in w.update(replace(s, session_time=5 + i / 4, on_pit_road=i < 2), INFO, [car(0, 6.03, 3, True)] + gone, 0, LAP, EXIT, True)] == ["clear"]


@pytest.mark.parametrize("lane", [True, False])
def test_nothing_is_said_while_the_speed_limit_applies(lane):
    """Ansage erst nach der Zone mit dem Tempolimit, auch wenn die Ausfahrt gleich auf der Strecke liegt."""
    w, said = RejoinWatcher(), []
    for i in range(40):  # 10 s, die Zone endet nach 5 s
        s = replace(BASE, session_time=i / 4, lap=6, lap_dist_pct=0.02 + i * 0.001, speed=LIMIT, on_pit_road=i < 20)
        cars = [car(0, 6.02 + i * 0.001, 3, i < 20), car(1, 6.0 - 0.02 + i * 0.0025, 4)]
        said += [(i, e.kind) for e in w.update(s, {**INFO, "approaching": lane and i >= 20}, cars, 0, LAP, EXIT, True)]
        assert w.view is not None or i > 20
    assert said[0] == (20, "car")


def test_unknown_exit_is_judged_at_the_end_of_the_lane():
    events, _ = drive([(1, arriving(3.0), 0.01, {"position": 4})], exit_pct=None)
    assert events and events[0][1].kind == "car" and events[0][0] <= 0


def test_silent_on_the_way_in_and_without_lap_times():
    w = RejoinWatcher()
    for i in range(20):  # Standplatz liegt noch vor dir, kurz vor der Ausfahrt
        s = replace(BASE, session_time=i / 4, lap=6, lap_dist_pct=0.02 + i * 0.0005, speed=LIMIT, on_pit_road=True)
        assert w.update(s, {**INFO, "stall_pct": 0.035}, [car(0, 6.02, 3, True)], 0, LAP, EXIT, True) == []
    assert drive([(1, arriving(2.0), 0.01, {"class_time": 0.0})], lap_time=None)[0]  # eigene Klasse kennt eine Zeit
    s = replace(BASE, session_time=0.0, lap=6, lap_dist_pct=0.03, speed=LIMIT, on_pit_road=True)
    assert RejoinWatcher().update(s, INFO, [car(0, 6.03, 3, True, class_time=0.0)], 0, None, EXIT, True) == []


def test_next_stop_starts_afresh_and_reference_gives_the_time():
    w = RejoinWatcher()
    first, _ = drive([(1, arriving(2.0), 0.01, {"position": 4})], watcher=w)
    again, _ = drive([(1, arriving(2.0), 0.01, {"position": 4})], watcher=w, t0=500.0)
    assert [e.kind for _, e in first] == [e.kind for _, e in again] and first[0][1].kind == "car"
    # Referenz: um die Linie wird doppelt so schnell gefahren, das Auto ist also früher da
    fast = lambda p: 50 * p if p < 0.1 else 5 + (p - 0.1) * 100 if p < 0.9 else 85 + (p - 0.9) * 50  # noqa: E731
    s = replace(BASE, session_time=0.0, lap=6, lap_dist_pct=EXIT, speed=LIMIT, on_pit_road=True)
    w = RejoinWatcher()
    w.update(s, INFO, [car(0, 6.04, 3, True), car(1, 6.0, 4)], 0, LAP, EXIT, True, fast)
    assert w.view["gap"] == pytest.approx(2.0, abs=0.01)


def test_wording():
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang="de", callouts=ALL_CALLOUTS)
    hit = RejoinCar(2.0, "rival", "Tim Keller", 6, more=0)
    e.on_rejoin([RejoinClear(again=False), hit, replace(hit, role=None, more=2), replace(hit, gap=0.1, role="lapping"),
                 replace(hit, position=None)])
    assert said == ["Ausfahrt frei.", "Achtung, Auto kommt, 2 Sekunden. Keller, hinter dir platziert, P6.",
                    "Achtung, Auto kommt, 2 Sekunden. Dahinter noch 2.",
                    "Achtung, Auto direkt neben der Ausfahrt! Überrundet dich, vorbeilassen.",
                    "Achtung, Auto kommt, 2 Sekunden. Keller, hinter dir platziert."]
    e.configure(callouts=["pit"])
    e.on_rejoin([hit])
    assert len(said) == 5


def test_traffic_does_not_repeat_the_car():
    for told in (set(), {1}):
        g = GapTracker()
        g.told = told
        new = []
        for i in range(40):
            p = 6.0 + i * 0.05  # schon über die erste Runde hinaus
            new += g.update([car(0, p, 3), car(1, p + 1 - 0.02, 1)], 0, LAP).traffic
        assert len(new) == (0 if told else 1)


def test_live_session_announces_and_shows_it():
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang="de", callouts=["rejoin"])
    live = LiveSession(info=SessionInfo(track="X", car="Y", track_length_m=LENGTH), engineer=engineer)
    live.race = True  # setzt sonst der LiveController
    for i in range(4):
        assert not said
        live.process(replace(BASE, session_time=100 + i / 4, lap=6, lap_dist_pct=0.03 + i / 1000, speed=LIMIT, on_pit_road=i < 3))
        live.update_pit({**INFO, "exit_pct": EXIT, "approaching": i == 3})
        live.update_cars([car(0, 6.03 + i / 1000, 3, True), car(1, 6.0 + i / 400, 4)], 0)
    live.update_pit({**INFO, "exit_pct": EXIT, "approaching": True})
    assert len(said) == 1 and said[0].startswith("Achtung, Auto kommt") and "hinter dir platziert, P4" in said[0]
    assert live.snapshot()["pit"]["rejoin"]["role"] == "rival" and live.gaps.told == {1}
