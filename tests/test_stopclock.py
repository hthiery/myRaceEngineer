"""Standzeit beim Boxenstopp; die Abläufe sind echten Stopps in iRacing nachgebaut."""

import pytest

from myraceengineer.watchers.pit import PitWatcher
from myraceengineer.watchers.stopclock import StopClock
from test_pit import LANE, sample

DT = 0.25


def stop(clock, end, level=5.0, litres=0.0, rate=2.6, fuel_from=0.8, tyres=(), tyres_ordered=None, tank=100.0, repair=0.0):
    """tyres: (s, wie viele Reifen dann begonnen werden). Liefert {s seit Beginn: Schätzung}."""
    out, t = {}, 0.0
    fuel_end = fuel_from + litres / rate if litres else 0.0
    while t < end:
        begun = sum(n for at, n in tyres if t >= at)
        left = (sum(n for _, n in tyres) if tyres_ordered is None else tyres_ordered) - begun
        work = (1 << left) - 1 | (0x10 if litres and t < fuel_end + 0.4 else 0) | 0x20
        now = level + min(litres, max(0.0, t - fuel_from) * rate) if litres else level
        out[t] = clock.update(1000 + t, {"work": work, "fuel_add": litres, "tank": tank, "repair": max(0.0, repair - t)}, now)
        t += DT
    clock.stop()
    return out


@pytest.mark.parametrize("end, args, off", [
    (22.5, dict(litres=55.0), 0.6),  # nur tanken, GT3
    (20.8, dict(tyres=((1.0, 1), (6.0, 1), (11.1, 1), (15.9, 1))), 1.2),  # nur Reifen
    (24.6, dict(litres=60.7, tyres=((1.1, 1), (6.0, 1), (11.0, 1), (16.2, 1))), 1.0),  # beides zugleich, Tanken dauert länger
    (20.2, dict(litres=7.0, tyres=((1.0, 1), (5.9, 1), (10.8, 1), (15.7, 1))), 1.5),  # beides zugleich, Reifen dauern länger
    (40.0, dict(repair=40.0), 0.5),
])
def test_estimate_right_after_the_crew_starts(end, args, off):
    est = stop(StopClock(), end, **args)
    assert est[3.0] == pytest.approx(end - 3.0, abs=off)
    soon = next(t for t, left in est.items() if t > 2.5 and left is not None and left <= 4.0)
    assert 1.5 <= end - soon <= 5.0


def test_tyres_after_fuel_and_remembered_for_the_next_stop():
    clock, args = StopClock(), dict(litres=104.1, rate=2.5, level=0.0, tank=110.0, tyres=((44.0, 1), (49.0, 1), (54.2, 1), (59.2, 1)))
    first = stop(clock, 63.7, **args)
    assert first[3.0] is None and first[7.5] == pytest.approx(63.7 - 7.5, abs=2.5)  # erst abwarten, ob zugleich gewechselt wird
    assert stop(clock, 63.7, **args)[3.0] == pytest.approx(60.7, abs=2.5)


def test_slow_pump_is_measured_and_the_tank_is_the_limit():
    est = stop(StopClock(), 50.0, litres=99.0, level=70.0, rate=0.64, tank=100.0)
    assert est[0.5] is None and est[3.0] == pytest.approx(30 / 0.64 + 0.8 + 0.5 - 3.0, abs=1.0)


def test_tyres_come_after_the_required_repair():
    """Stopp vom 28.12.2026: Pflichtreparatur, danach zwei Reifen fast zugleich; frei war die Mannschaft gut 12 s nach der Reparatur."""
    clock = StopClock()
    est = stop(clock, 154.8, repair=142.6, tyres=((144.7, 1), (146.3, 1)))
    assert all(est[t] == pytest.approx(154.8 - t, abs=2.0) for t in (0.5, 3.0, 60.0, 142.0, 145.0, 147.0, 152.0))
    # derselbe Tag, ohne Pflichtreparatur: 11 s, und der erste Stopp hat keine falsche Zeit pro Reifen hinterlassen
    est = stop(clock, 11.0, tyres=((0.7, 1), (2.3, 1)))
    assert all(est[t] == pytest.approx(11.0 - t, abs=1.5) for t in (0.5, 2.5, 6.0))


def test_repair_with_fuel_and_tyres():
    clock, four = StopClock(), ((31.0, 1), (36.0, 1), (41.0, 1), (46.0, 1))
    est = stop(clock, 51.5, repair=30.0, litres=50.0, tyres=four)  # getankt wird schon während der Reparatur
    assert est[3.0] == pytest.approx(48.5, abs=1.0) and est[20.0] == pytest.approx(31.5, abs=1.0)
    est = stop(clock, 51.0, repair=30.0, litres=50.0, fuel_from=31.0)  # hier erst danach
    assert est[10.0] == pytest.approx(41.0, abs=1.5)


def test_no_estimate_without_known_work():
    clock = StopClock()
    assert clock.update(1, {"work": 0, "fuel_add": 0.0, "repair": 0.0}, 5.0) is None  # etwa nur freiwillige Reparatur
    assert clock.update(2, {}, 5.0) is None  # die Quelle kennt die Arbeiten nicht
    assert clock.update(3, {"repair": 12.0}, 5.0) == 12.0


def watch(end, order, repair=0.0, optional=0.0):
    """Tankstopp mit 2,5 l/s; order(t) = bestellte Liter. Liefert [(s, Ansage)]."""
    p, said, t = PitWatcher(), [], 0.0
    p.update(sample(99, on_pit_road=True), LANE, None, False)
    while t <= end:
        level = min(5.0 + order(t), 5.0 + 2.5 * max(0.0, t - 0.75))
        info = {**LANE, "in_stall": True, "service": t < end, "work": 0x10 if level < 5 + order(t) or t < 0.75 else 0, "fuel_add": order(t),
                "tank": 100.0, "repair": max(0.0, repair - t), "repair_opt": max(0.0, optional - t)}
        said += [(t, e) for e in p.update(sample(100 + t, speed=0.0, on_pit_road=True, fuel_level=level), info, None, False)]
        assert (p.view["remaining"] is None) or t < end
        t += DT
    return said


def test_stop_time_then_almost_done_then_go():
    said = watch(21.25, lambda t: 50.0)
    assert [e.kind for _, e in said] == ["service", "soon", "go"]
    assert said[0][1].seconds == pytest.approx(21.25 - said[0][0], abs=1) and 3 <= 21.25 - said[1][0] <= 4.5


def test_more_fuel_during_the_stop_is_told_again():
    said = watch(29.25, lambda t: 25.0 if t < 7 else 70.0)
    assert [e.kind for _, e in said] == ["service", "service", "soon", "go"]
    assert said[1][1].seconds == pytest.approx(29.25 - said[1][0], abs=1)


def test_short_stops_and_known_repairs_need_no_second_number():
    assert [e.kind for _, e in watch(5.25, lambda t: 10.0)] == ["go"]
    assert [e.kind for _, e in watch(30.0, lambda t: 20.0, repair=30.0)] == ["repair", "soon", "go"]
    assert [e.kind for _, e in watch(60.0, lambda t: 50.0, optional=60.0)] == ["repair_opt", "service", "soon_optional", "go"]
