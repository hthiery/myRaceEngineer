"""Verkehr im Rennen: Überrundende, Überrundete und andere Klassen."""

import json

import pytest

from myraceengineer.demo import RACE
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.gaps import CarState, GapTracker

LAP = 100.0


def car(idx, progress, pos=5, cls=0, est=100.0, pit=False):
    return CarState(idx=idx, number=str(idx), name=f"F{idx}", lap=int(progress), pct=progress % 1, position=pos,
                    class_position=pos, class_id=cls, class_lap_time=est, on_pit_road=pit)


def run(other, me=5.5, times=3, tracker=None, pos=5):
    g = tracker or GapTracker()
    if tracker is None:
        g.update([car(0, 1.5, pos)], 0, LAP)  # erste Runde
    events = []
    for _ in range(times):
        events += g.update([car(0, me, pos), other], 0, LAP).traffic
    return g, events


@pytest.mark.parametrize("other, side, kind", [
    (car(1, 6.48, 1), "behind", "leader"),
    (car(1, 6.48, 2), "behind", "lapping"),
    (car(1, 5.48, 1, cls=1, est=90.0), "behind", "faster_class"),
    (car(1, 4.52, 9), "ahead", "lapped"),
    (car(1, 5.52, 1, cls=1, est=110.0), "ahead", "slower_class"),
    (car(1, 4.52, 9, cls=1, est=0.0), "ahead", "lapped"),  # Klassentempo unbekannt
])
def test_kinds(other, side, kind):
    g, events = run(other)
    assert [(s, t.kind) for s, t in events] == [(side, kind)]  # nur einmal
    assert g.traffic()[side]["gap"] == pytest.approx(2.0) and g.traffic()[side]["kind"] == kind


@pytest.mark.parametrize("other", [
    car(1, 5.48, 6), car(1, 5.52, 4),  # Positionskampf
    car(1, 4.48, 9), car(1, 6.52, 1),  # gerade überrundet, gerade vorbei
    car(1, 5.52, 1, cls=1, est=90.0), car(1, 5.48, 1, cls=1, est=110.0),  # Klasse entfernt sich
    car(1, 6.45, 1), car(1, 6.48, 1, pit=True)])  # zu weit weg, Box
def test_no_traffic(other):
    g, events = run(other)
    assert events == [] and g.traffic() == {"behind": None, "ahead": None}


def test_across_the_line():
    assert run(car(1, 6.99, 1), me=6.01)[1][0][1].kind == "leader"
    assert run(car(1, 5.01, 9), me=5.99)[1][0][1].kind == "lapped"
    assert run(car(1, 5.99, 6), me=6.01)[1] == [] and run(car(1, 6.01, 4), me=5.99)[1] == []


def test_short_glitch_first_lap_practice_and_off():
    assert run(car(1, 6.48, 1), times=2)[1] == []
    assert run(car(1, 2.48, 1), me=1.5)[1] == []
    assert run(car(1, 6.48, 0), pos=0)[0].traffic() is None
    g, events = run(car(1, 9.48, 0, cls=1, est=90.0), pos=0)  # Training: nur die schnellere Klasse, nur im Warnband
    assert events == [] and g.traffic() is None and g.band_traffic()["behind"]["kind"] == "faster_class"
    assert run(car(1, 9.48, 0), pos=0)[0].band_traffic() == {"behind": None, "ahead": None}
    g = GapTracker()
    g.traffic_gap = 0
    assert run(car(1, 6.48, 1), tracker=g)[1] == [] and g.traffic() is None


def test_again_after_it_was_gone():
    g, _ = run(car(1, 6.48, 1))
    assert run(car(1, 6.46, 1), tracker=g)[1] == [] and run(car(1, 6.48, 1), tracker=g)[1] == []
    run(car(1, 6.3, 1), tracker=g)
    assert len(run(car(1, 6.48, 1), tracker=g)[1]) == 1


def test_callouts_and_switch():
    for lang, text in (("de", "Blaue Flagge, der Führende kommt, 2 Sekunden."), ("en", "Blue flag, the leader is coming, 2 seconds.")):
        said = []
        eng = RaceEngineer(CallbackSpeaker(lambda t, prio: said.append(t)), lang=lang, callouts={"traffic"})
        events = run(car(1, 6.48, 1))[1]
        eng.on_traffic(events)
        assert said == [text]
        eng.configure(callouts={"gaps"})
        eng.on_traffic(events)
        assert len(said) == 1


def test_demo_race_shows_both():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda t, prio: said.append(t)), callouts={"traffic"})
    src = SimulatedSource(**RACE, realtime=False, seed=2, hz=10)
    live = LiveSession(info=src.session_info(), engineer=eng)
    for i, s in enumerate(src.samples()):
        live.process(s)
        if i % 3 == 0:
            live.update_cars(*src.cars())
    kinds = [t.split(",")[0] for t in said]  # nach dem Boxenstopp begegnet man sich noch einmal
    assert kinds[:2] == ["Schnellere Klasse von hinten", "Überrundeter voraus"] and len(set(kinds)) == 2
    assert set(live.snapshot()["traffic"]) == {"behind", "ahead"}


def test_settings(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"mode": {"race_callouts": ["laps"], "callouts_version": 1}}))
    store = SettingsStore(path)
    assert store.get()["callouts"]["race"] == ["laps", "traffic", "pit", "spotter", "flags", "damage", "progress", "friends", "rejoin", "asetek", "session"]
    store.update({"callouts": {"race": ["laps"]}, "engineer": {"traffic_gap": 0}})
    assert SettingsStore(path).get()["callouts"]["race"] == ["laps"]  # abgewählt bleibt abgewählt
    with pytest.raises(SettingsError):
        validate({"engineer": {"traffic_gap": 11}})
