"""Lage des Autos quer zur Strecke, aus Tempo und Himmelsrichtung mitgerechnet."""

import math
from types import SimpleNamespace

import pytest

from myraceengineer.tracksurface import pit_lane
from myraceengineer.watchers.position import METRES_PER_DEGREE, PositionWatcher, Route
from test_trackmap import LAT, RADIUS, position

LENGTH = 2 * math.pi * RADIUS
LINE = [(i / 1000, *position(i / 1000)) for i in range(1000)]
LANE = [(i / 750 % 1, *position(i / 750 % 1, -25.0)) for i in (*range(700, 750), *range(30))]  # 25 m weiter innen, über Start und Ziel
PIT = tuple(sorted(LANE))


def drive(start, metres, out, speed=40.0, pit=False, off=False, t=0.0, north=True):
    """Fährt auf dem Kreis; out(pct): Meter weiter außen. Messpunkte wie von iRacing, 60 in der Sekunde."""
    pct, place = start, None
    for i in range(round(metres / speed * 60)):
        here = out(pct)
        angle = 2 * math.pi * pct
        x, y = (RADIUS + here) * math.cos(angle), (RADIUS + here) * math.sin(angle)
        heading = -angle
        vx = vy = 0.0
        if place is not None:
            east, up = (x - place[0]) * 60, (y - place[1]) * 60
            vx, vy = east * math.sin(heading) + up * math.cos(heading), up * math.sin(heading) - east * math.cos(heading)
        place = x, y
        yield SimpleNamespace(session_time=t + i / 60, lap_dist_pct=pct % 1, speed=math.hypot(vx, vy), on_pit_road=pit, off_track=off,
                              velocity_x=vx, velocity_y=vy, yaw_north=heading % (2 * math.pi) if north else None)
        pct += speed / 60 / LENGTH


def follow(watcher, samples):
    for s in samples:
        watcher.feed(s)
    return watcher.view()


@pytest.fixture
def watcher():
    w = PositionWatcher()
    w.use(Route(LINE, PIT))
    return w


def test_car_on_the_line(watcher):
    view = follow(watcher, drive(0.1, 1000, lambda pct: 0.0))
    assert view["beside"] == pytest.approx(0.0, abs=0.3) and view["nose"] == pytest.approx(0.0, abs=0.02)


def test_car_leaves_the_track(watcher):
    view = follow(watcher, drive(0.1, 1500, lambda pct: min(max(pct - 0.3, 0) * 400, 20.0)))
    assert view["beside"] == pytest.approx(-20.0, abs=1.0)  # Linkskurve: außen ist rechts


def test_lap_goes_on_across_the_line(watcher):
    assert follow(watcher, drive(0.8, LENGTH * 0.5, lambda pct: -4.0))["beside"] == pytest.approx(4.0, abs=0.7)


def test_car_in_the_pits_even_when_standing(watcher):
    view = follow(watcher, drive(0.97, 0.5, lambda pct: -25.0, speed=0.5, pit=True))
    assert view["beside"] == pytest.approx(25.0, abs=0.5)
    assert follow(watcher, drive(0.97, 300, lambda pct: -25.0, speed=20.0, pit=True, t=1.0))["beside"] == pytest.approx(25.0, abs=1.0)


def test_pits_never_driven_are_unknown_until_the_car_has_moved():
    w = PositionWatcher()
    w.use(Route(LINE))
    assert follow(w, drive(0.97, 0.5, lambda pct: -25.0, speed=0.5, pit=True))["beside"] is None
    assert follow(w, drive(0.97, 2500, lambda pct: -25.0, t=1.0))["beside"] == pytest.approx(25.0, abs=2.0)


def test_pit_lane_found_while_the_car_is_standing_there():
    w = PositionWatcher()
    w.use(Route(LINE))
    assert follow(w, drive(0.97, 0.5, lambda pct: -25.0, speed=0.5, pit=True))["beside"] is None
    w.use(Route(LINE, PIT))  # die Karte kennt sie erst, wenn die Fahrbahn geschätzt ist
    assert w.view()["beside"] == pytest.approx(25.0, abs=0.5)


def test_towed_car_is_found_again(watcher):
    follow(watcher, drive(0.3, 500, lambda pct: 15.0))
    first = next(iter(drive(0.97, 10, lambda pct: -25.0, pit=True)))
    samples = [SimpleNamespace(**{**vars(first), "session_time": 12.5 + i / 60}) for i in range(12)]  # ohne Pause und im Stand
    assert follow(watcher, samples)["beside"] == pytest.approx(25.0, abs=0.5)


def test_getting_out_and_in_keeps_the_place(watcher):
    *_, last = samples = list(drive(0.3, 1500, lambda pct: 18.0))
    follow(watcher, samples)
    again = SimpleNamespace(**{**vars(last), "session_time": last.session_time + 40, "speed": 0.0, "velocity_x": 0.0, "velocity_y": 0.0})
    before = watcher.view()["beside"]
    assert follow(watcher, [again])["beside"] == before


def test_drive_before_the_map_was_opened_counts():
    w = PositionWatcher()
    assert follow(w, drive(0.1, 1500, lambda pct: 15.0)) == {"beside": None, "nose": None}
    w.use(Route(LINE))
    assert w.view()["beside"] == pytest.approx(-15.0, abs=2.0)


def test_another_reference_keeps_the_place(watcher):
    follow(watcher, drive(0.1, 1500, lambda pct: 15.0))
    watcher.use(Route([(i / 1000, *position(i / 1000, 5.0)) for i in range(1000)]))
    assert watcher.view()["beside"] == pytest.approx(-10.0, abs=1.0)


def test_old_recordings_without_heading(watcher):
    assert follow(watcher, drive(0.3, 100, lambda pct: 0.0, north=False)) == {"beside": None, "nose": None}
    view = follow(watcher, drive(0.97, 100, lambda pct: 0.0, pit=True, north=False))
    assert view["beside"] == pytest.approx(25.0, abs=0.5) and view["nose"] is None


def test_pit_lane_counts_a_long_stop_once():
    standing = [(0.5001, *position(0.5, 8.0))] * 500
    lane = pit_lane([standing, [(0.5001, *position(0.5))], [(0.5001, *position(0.5, 1.0))]], LENGTH)
    assert len(lane) == 1 and abs(lane[0][2] - position(0.5, 1.0)[1]) * METRES_PER_DEGREE * math.cos(math.radians(LAT)) < 0.1
    assert pit_lane([], LENGTH) == ()
