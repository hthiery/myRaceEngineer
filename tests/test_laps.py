from dataclasses import replace

import pytest

from myraceengineer.cli import LiveSession
from myraceengineer.laps import LapDetector, ReferenceLap
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.telemetry.simulated import SimulatedSource


def sample(t: float, pct: float, lap: int = 1, pit: bool = False) -> TelemetrySample:
    return TelemetrySample(
        session_time=t, lap=lap, lap_dist_pct=pct, speed=50.0, throttle=1.0, brake=0.0,
        clutch=1.0, steering=0.0, gear=4, rpm=6000.0, lat_accel=0.0, long_accel=0.0,
        on_pit_road=pit,
    )


def run_laps(n: int, seed: int = 1, start_pct: float = 0.0):
    det = LapDetector()
    laps = []
    for s in SimulatedSource(laps=n, realtime=False, seed=seed, start_pct=start_pct).samples():
        done = det.feed(s)
        if done:
            laps.append(done)
    return laps


def test_simulated_laps_are_detected_and_complete():
    laps = run_laps(3)
    assert [l.number for l in laps] == [1, 2, 3]
    assert all(l.valid for l in laps)
    for l in laps:
        assert 60 < l.lap_time < 120


def test_lap_time_matches_sample_span():
    lap = run_laps(2)[0]
    span = lap.samples[-1].session_time - lap.samples[0].session_time
    assert lap.lap_time == pytest.approx(span, abs=1 / 30)


def test_out_lap_started_mid_track_is_incomplete():
    laps = run_laps(2, start_pct=0.5)
    assert laps[0].complete is False
    assert laps[0].lap_time is None
    assert laps[1].valid


def test_crossing_time_is_interpolated():
    det = LapDetector()
    det.feed(sample(0.0, 0.0))
    det.feed(sample(50.0, 0.98))
    lap = det.feed(sample(51.0, 0.02, lap=2))  # Linie genau in der Mitte
    assert lap.lap_time == pytest.approx(50.5)
    assert det.current.start_time == pytest.approx(50.5)


def test_pit_lap_is_not_valid():
    det = LapDetector()
    det.feed(sample(0.0, 0.0))
    det.feed(sample(30.0, 0.5, pit=True))
    det.feed(sample(59.0, 0.99))
    lap = det.feed(sample(60.0, 0.01, lap=2))
    assert lap.complete and lap.pit and not lap.valid


@pytest.mark.parametrize("pct", [0.001, 0.6])
def test_session_change_near_the_line_is_no_lap(pct):
    """Wechsel zum Rennen kurz vor Schluss einer Runde: Die Zeit springt zurück, das Auto steht hinter der Linie."""
    det = LapDetector()
    for t, p in ((2384.0, 0.99), (2385.0, 0.01), (2430.0, 0.5), (2481.0, 0.97)):
        det.feed(sample(t, p))
    assert det.feed(sample(5.0, pct, lap=0)) is None
    assert det.current.start_time is None and len(det.current.samples) == 1
    assert det.feed(sample(60.0, 0.98)) is None
    assert not det.feed(sample(61.0, 0.02, lap=1)).complete
    det.feed(sample(150.0, 0.98))
    assert det.feed(sample(151.0, 0.02, lap=2)).lap_time == pytest.approx(90.0)


def test_reference_delta_is_zero_against_itself():
    lap = run_laps(2)[0]
    ref = ReferenceLap(lap)
    for s in lap.samples[::50]:
        assert ref.delta(s.lap_dist_pct, s.session_time - lap.start_time) == pytest.approx(0, abs=1e-9)
    assert ref.time_at(1.0) == pytest.approx(lap.lap_time)


def test_reference_rejects_invalid_lap():
    laps = run_laps(2, start_pct=0.5)
    with pytest.raises(ValueError):
        ReferenceLap(laps[0])


def test_live_session_delta_ends_at_lap_time_difference():
    session = LiveSession()
    finished = []
    last_delta_before_line = None
    for s in SimulatedSource(laps=3, realtime=False, seed=7).samples():
        prev_delta = session.delta
        lap = session.process(s)
        if lap:
            finished.append(lap)
            if len(finished) == 2:
                last_delta_before_line = prev_delta
    l1, l2 = finished[:2]
    assert l1.valid and l2.valid
    # Delta kurz vor der Linie ≈ Differenz der Rundenzeiten (Runde 1 ist Referenz)
    assert last_delta_before_line == pytest.approx(l2.lap_time - l1.lap_time, abs=0.05)
    assert session.best.lap_time == min(l1.lap_time, l2.lap_time, *(l.lap_time for l in finished[2:]))


def test_rolling_back_over_the_line_is_no_lap():
    """Dreher kurz hinter der Linie: Früher zählte das als gültige Runde von wenigen Sekunden und damit als Bestzeit."""
    det = LapDetector()
    laps = [det.feed(sample(t, p)) for t, p in ((9.5, 0.99), (10.5, 0.01), (11.0, 0.02), (12.0, 0.001), (12.5, 0.999), (13.5, 0.99), (15.0, 0.005))]
    assert [l is not None for l in laps] == [False, True, False, False, False, False, False]
    det.feed(sample(60.0, 0.5))
    det.feed(sample(99.5, 0.99))
    lap = det.feed(sample(100.5, 0.01, lap=2))
    assert lap.valid and lap.lap_time == pytest.approx(90.0)  # ab der ersten Überfahrt
    assert [s.lap_dist_pct for s in lap.samples] == [0.01, 0.02, 0.001, 0.005, 0.5, 0.99]


def test_a_lap_ends_when_a_team_mate_takes_over():
    """Zahlen vom 28.12.2026: in Runde 80 ausgestiegen, in Runde 90 wieder eingestiegen."""
    det = LapDetector()
    det.feed(sample(10525.0, 0.97, lap=79))
    det.feed(sample(10651.0, 0.01, lap=80))
    det.feed(sample(10790.1, 0.9803, lap=80, pit=True))
    left = det.feed(sample(12303.5, 0.9805, lap=90, pit=True))
    assert (left.number, left.complete, left.lap_time) == (80, False, None)
    inlap = det.feed(sample(12608.3, 0.0001, lap=91, pit=True))
    assert (inlap.number, inlap.complete, inlap.lap_time) == (90, False, None)
    assert det.current.number == 91 and det.current.start_time is not None


def test_getting_out_without_a_driver_change_keeps_the_lap():
    det = LapDetector()
    det.feed(sample(0.0, 0.0))
    det.feed(sample(100.0, 0.98, pit=True))
    assert det.feed(sample(1000.0, 0.98, pit=True)) is None
    assert det.feed(sample(1010.0, 0.02, lap=2, pit=True)).lap_time > 1000
    det.feed(sample(1100.0, 0.98, lap=2))
    assert det.feed(sample(1104.0, 0.02, lap=3)).complete  # nur ein Aussetzer an der Linie


def stop(det: LapDetector, start: float, seconds: float, pct: float = 0.5, **changes) -> list[TelemetrySample]:
    """Steht `seconds` lang an einer Stelle, mit 60 Messpunkten pro Sekunde."""
    fed = [replace(sample(start + i / 60, pct), speed=0.0, **changes) for i in range(round(seconds * 60))]
    for s in fed:
        det.feed(s)
    return fed


def test_standing_still_keeps_about_one_sample_per_second():
    det = LapDetector()
    for i in range(61):
        det.feed(sample(i / 60, 0.499))
    fed = stop(det, 1.1, 600)
    kept = det.current.samples[61:]
    assert 600 <= len(kept) <= 620
    assert kept[0] is fed[0] and kept[-1] is fed[-1]  # Beginn und Ende des Stillstands bleiben genau
    assert max(b.session_time - a.session_time for a, b in zip(kept, kept[1:])) < 1.05
    det.feed(sample(601.2, 0.5001))
    assert det.current.samples[-2] is fed[-1] and len(det.current.samples) == 61 + len(kept) + 1


def test_every_sample_is_kept_while_moving_slowly():
    det = LapDetector()
    for i in range(600):
        det.feed(replace(sample(i / 60, 0.3 + i * 1e-5), speed=2.0))
    assert len(det.current.samples) == 600


def test_what_happens_while_standing_is_kept():
    """Incident, Meldung und Boxengasse gehen nicht verloren, auch wenn sie nur einen Messpunkt lang anliegen."""
    det = LapDetector()
    det.feed(sample(0.0, 0.001))
    stop(det, 10.0, 0.5, incidents=0, incident_report=0)
    stop(det, 10.5, 1 / 60, incidents=4, incident_report=3)
    stop(det, 10.6, 0.3, incidents=4, incident_report=0)
    stop(det, 11.0, 0.3, incidents=4, incident_report=0, on_pit_road=True)
    kept = det.current.samples
    assert [s.incident_report for s in kept].count(3) == 1
    assert det.current.incidents == 4 and det.current.pit
    assert next(s for s in kept if s.on_pit_road).session_time == 11.0


def test_a_stop_does_not_change_lap_time_or_delta():
    """Nach einem Dreher ohne Incident zählt die Runde: Zeit und Vergleich müssen stimmen wie mit allen Messpunkten."""
    def drive(det):
        t = 0.0
        for i in range(1000):
            det.feed(replace(sample(t, i / 1000), fuel_level=50 - i / 500))
            t += 0.05
            if i == 400:
                for _ in range(1200):
                    det.feed(replace(sample(t, i / 1000), speed=0.0, fuel_level=50 - i / 500))
                    t += 1 / 60
        return det.feed(sample(t, 0.0, lap=2))

    thin = drive(LapDetector())
    full = LapDetector()
    full._keep = lambda s: full.current.samples.append(s)
    full = drive(full)
    assert len(full.samples) == 2200 and len(thin.samples) < 1030
    assert thin.lap_time == full.lap_time and thin.valid
    a, b = ReferenceLap(thin), ReferenceLap(full)
    assert all(a.time_at(p / 997) == pytest.approx(b.time_at(p / 997), abs=1e-9) for p in range(998))
