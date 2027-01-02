"""Zusammenfassung nach der Fahrt: besser geworden, hier liegt noch Zeit, Schwankung."""

from dataclasses import replace

import pytest

from myraceengineer.callouts.debrief import MIN_TREND_LAPS, chance, spread
from myraceengineer.debrief import recorded
from myraceengineer.analysis import SessionStore
from myraceengineer.conditions import Conditions
from myraceengineer.laps import ReferenceLap
from myraceengineer.recorder import SessionRecorder
from myraceengineer.telemetry.models import SessionInfo

from test_engineer import _engineer, _slowed, run_laps


def _drive(eng, base, losses, number=1):
    """Runden, die in Kurve 3 so viel Zeit verlieren."""
    for n, loss in enumerate(losses, number):
        eng._remember(replace(_slowed(base, 0.45, 0.55, loss) if loss else base, number=n))


@pytest.fixture(scope="module")
def base_lap():
    return run_laps(1, 4)[0]


@pytest.fixture
def eng():
    engineer, speaker = _engineer({"corners"}, track_length_m=4000.0)
    engineer.configure(mode="coaching")
    engineer.spoken = speaker
    return engineer


def test_chance_and_spread():
    assert chance([5, 6, 7, 8], [1, 2, 3, 4]) < 0.05 < chance([5, 1, 7, 3], [6, 2, 8, 4])
    assert chance([1, 2, 3], [4, 5, 6]) > 0.05 and chance([], [1]) == 1.0  # drei gegen drei beweist nichts
    assert chance([1, 1, 1, 1], [1, 1, 1, 1]) == 1.0
    assert spread([0.1, 0.1, 0.2, 0.2, 9.0]) == pytest.approx(0.1)


def test_too_few_laps_or_no_reference(eng, base_lap):
    _drive(eng, base_lap, [0.4] * 3)
    assert eng.debrief_view(ReferenceLap(base_lap)) is None
    _drive(eng, base_lap, [0.4])
    assert eng.debrief_view(None) is None
    view = eng.debrief_view(ReferenceLap(base_lap))
    assert view["laps"] == 4 and not view["trend"] and view["better"] == []
    assert [w["corner"] for w in view["work"]] == ["Kurve 3"] and view["work"][0]["loss"] == pytest.approx(0.4, abs=0.05) and view["work"][0]["tip"]


def test_better_needs_more_than_chance(eng, base_lap):
    ref = ReferenceLap(base_lap)
    _drive(eng, base_lap, [0.6, 0.62, 0.58, 0.61, 0.3, 0.31, 0.29, 0.3])
    view = eng.debrief_view(ref)
    assert view["trend"] and view["better"] == [{"corner": "Kurve 3", "gain": pytest.approx(0.3, abs=0.05)}]
    assert view["work"][0]["loss"] == pytest.approx(0.3, abs=0.05)  # wie es jetzt ist, nicht wie am Anfang
    assert view["spread"][0]["corner"] == "Kurve 3"
    eng.new_session()
    assert eng.debrief_view(ref) == view  # bleibt, bis in der neuen Session eine Runde gefahren ist
    _drive(eng, base_lap, [0.6, 0.3, 0.6, 0.3, 0.6, 0.3, 0.6, 0.2])
    assert len(eng._drives) == MIN_TREND_LAPS and eng.debrief_view(ref)["better"] == []


def test_wet_and_botched_laps_do_not_count(eng, base_lap):
    ref = ReferenceLap(base_lap)
    for lap in [replace(base_lap, conditions=Conditions(wet=True))] * 3 + [replace(base_lap, conditions=Conditions(wet=False))] * 4:
        eng._remember(lap)
    eng._remember(replace(_slowed(base_lap, 0.1, 0.9, 20.0), conditions=Conditions(wet=False)))
    view = eng.debrief_view(ref)
    assert view["laps"] == 4 and view["work"] == [] and view["spread"] == []


def test_spoken_once_when_getting_out(eng, base_lap):
    ref = ReferenceLap(base_lap)
    _drive(eng, base_lap, [0.6, 0.62, 0.58, 0.61, 0.3, 0.31, 0.29, 0.3])
    text = eng.announce_debrief(ref)
    assert text.startswith("Kurve 3: 3 Zehntel schneller als am Anfang. Kurve 3 kostet noch am meisten: 3 Zehntel.")
    assert eng.announce_debrief(ref) is None  # erst wieder nach neuen Runden
    _drive(eng, base_lap, [0.3] * 4)
    eng.configure(debrief=False)
    assert eng.announce_debrief(ref) is None
    eng.configure(debrief=True, mode="training")
    assert eng.announce_debrief(ref) is None
    eng.configure(mode="coaching", lang="en")
    assert "still costs the most" in eng.announce_debrief(ref)


def test_shown_from_getting_out_until_getting_in(base_lap):
    from test_session_end import raw, setup

    ctl, engineer, said = setup({"mode": {"coaching": True}})
    ctl.on_enter_car()
    ctl.session.best = ReferenceLap(base_lap)
    _drive(engineer, base_lap, [0.4] * 4)
    assert ctl.status()["debrief"] is None  # noch im Auto
    ctl.on_garage(raw(4)), ctl.on_garage(raw(4))
    assert ctl.status()["debrief"]["laps"] == 4 and sum("kostet noch am meisten" in t for t in said) == 1
    ctl.on_enter_car()
    assert ctl.status()["debrief"] is None
    ctl.close()


def _stored(folder, base_lap):
    recorder = SessionRecorder(folder, SessionInfo(track="Testring", car="Testauto", track_length_m=4000.0))
    for n, loss in enumerate([0.0, 0.4, 0.4, 0.4, 0.4], 1):
        lap, later = _slowed(base_lap, 0.45, 0.55, loss) if loss else base_lap, n * 100.0
        recorder.save_lap(replace(lap, number=n, start_time=(lap.start_time or 0.0) + later,
                                  samples=[replace(s, session_time=s.session_time + later) for s in lap.samples]))
    return recorder.path.name


def test_recorded_session(tmp_path, base_lap):
    sid, store = _stored(tmp_path, base_lap), SessionStore(tmp_path)
    view = recorded(store, sid, "de", 0.1, True)
    assert view["laps"] == 5 and view["work"][0]["corner"] == "Kurve 3"
    assert view["reference"]["same"] and view["reference"]["lap_time"] == pytest.approx(base_lap.lap_time, abs=0.001)
