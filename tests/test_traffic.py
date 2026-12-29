"""Verkehr im Rennen: Überrundende, Überrundete und andere Klassen."""

import json
import re
from dataclasses import replace

import pytest

from myraceengineer.demo import RACE
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.gaps import CarState, GapTracker, SlowFilter, Traffic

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


@pytest.mark.parametrize("progress, me, laps", [
    (4.52, 5.5, 1), (3.52, 5.5, 2), (1.51, 9.5, 8), (4.01, 5.99, 2), (4.99, 7.98, 3)])  # auch über die Linie hinweg
def test_laps_down(progress, me, laps):
    (_, t), = run(car(1, progress, 9), me=me)[1]
    assert (t.kind, t.laps) == ("lapped", laps)


def test_lapped_car_is_named_with_laps_down():
    def say(lang, **kw):
        said = []
        eng = RaceEngineer(CallbackSpeaker(lambda t, prio: said.append(t)), lang=lang, callouts={"traffic"})
        eng.on_traffic([("ahead", Traffic(1, "1", kw.pop("name", "Kai Sommer2"), 2.0, "lapped", **kw))])
        return said[0]
    assert say("de", laps=1) == "Überrundeter voraus: Sommer, eine Runde zurück."
    assert say("de", laps=3, nickname="Kalle") == "Überrundeter voraus: Kalle, 3 Runden zurück."
    assert say("de", laps=2, name="") == "Überrundeter voraus, 2 Runden zurück."
    assert say("en", laps=1) == "Lapped car ahead: Sommer, one lap down."
    assert say("en", laps=2) == "Lapped car ahead: Sommer, 2 laps down."


def test_lapped_friend_gets_the_nickname():
    said = []
    live = LiveSession(engineer=RaceEngineer(CallbackSpeaker(lambda t, prio: said.append(t)), callouts={"traffic"}))
    live.friends = [{"nickname": "Ani", "iracing_name": "F1", "iracing_id": 0, "garage61": "", "team": False, "callouts": True,
                     "discord": "", "discord_id": "", "teams": []}]
    live._gap_lap_time = lambda: LAP
    for me in (1.5, 5.5, 5.5, 5.5):
        live.update_cars([car(0, me), car(1, 3.52, 9), car(2, 5.0, 8)], 0)
    assert said == ["Überrundeter voraus: Ani, 2 Runden zurück."]


def test_demo_race_shows_both():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda t, prio: said.append(t)), callouts={"traffic"})
    src = SimulatedSource(**RACE, realtime=False, seed=2, hz=10)
    live = LiveSession(info=src.session_info(), engineer=eng)
    for i, s in enumerate(src.samples()):
        live.process(s)
        if i % 3 == 0:
            live.update_cars(*src.cars())
    kinds = [re.split("[,:]", t)[0] for t in said]  # nach dem Boxenstopp begegnet man sich noch einmal
    assert kinds[:2] == ["Schnellere Klasse von hinten", "Überrundeter voraus"] and len(set(kinds)) == 2
    assert set(live.snapshot()["traffic"]) == {"behind", "ahead"}


def test_settings(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"mode": {"race_callouts": ["laps"], "callouts_version": 1}}))
    store = SettingsStore(path)
    assert store.get()["callouts"]["race"] == ["laps", "traffic", "pit", "spotter", "flags", "damage", "progress", "friends", "rejoin", "asetek", "session", "start", "stints", "team"]
    store.update({"callouts": {"race": ["laps"]}, "engineer": {"traffic_gap": 0}})
    assert SettingsStore(path).get()["callouts"]["race"] == ["laps"]  # abgewählt bleibt abgewählt
    with pytest.raises(SettingsError):
        validate({"engineer": {"traffic_gap": 11}})


def passing(times, slow_from, slow_to, until=60.0):
    """Autos, die von 3 s hinter dir bis zum Vorbeifahren nah sind; liefert, wann eines angesagt wird."""
    f, said = SlowFilter(), []
    for i in range(int(until * 4)):
        now = i / 4
        new = [("behind", Traffic(int(at), "1", "F", 2.9, "faster_class", 0)) for at in times if at == now]
        near = any(at <= now < at + 1.5 for at in times)
        said += [now for _ in f.update(now, slow_from <= now < slow_to, new, near)]
    return said


def test_only_the_first_of_a_group_after_a_crash():
    # Unfall vom 28.12.2026: sieben Ansagen in 15 s, während du mit 25 km/h an die Seite rolltest
    crash = [8.0, 12.0, 13.0, 14.0, 15.0, 16.0, 23.0]
    assert passing(crash, 6.0, 40.0) == [8.0, 23.0]
    assert passing(crash, 0.0, 0.0) == crash  # in voller Fahrt kommt jedes
    assert passing([8.0, 12.0, 13.0, 30.0, 32.0], 6.0, 14.0) == [8.0, 30.0, 32.0]  # wieder unterwegs: wie immer


def test_slow_filter_ahead_and_next_session():
    f, car_ahead = SlowFilter(), ("ahead", Traffic(1, "1", "F", 2.0, "lapped", 1))
    assert f.update(1000.0, True, [car_ahead], False) == []  # wer steht, holt niemanden ein
    assert f.update(3.0, False, [car_ahead], False) == [car_ahead]


@pytest.mark.parametrize("speed, expected", [(60.0, 2), (5.0, 1)])
def test_live_session_thins_out_the_callouts(speed, expected):
    said = []
    live = LiveSession(info=SimulatedSource().session_info(), engineer=RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang="de", callouts=["traffic"]))
    live.race, live._gap_lap_time = True, lambda: LAP
    base = replace(next(SimulatedSource().samples()), speed=speed, on_pit_road=False)
    for i in range(12):
        live.process(replace(base, session_time=1000 + i / 4, lap=1 if i < 2 else 5, lap_dist_pct=0.5))
        others = [car(1, 6.48, 1)] + ([car(2, 6.49, 2)] if i > 6 else [])
        live.update_cars([car(0, 1.5 if i < 2 else 5.5)] + (others if i >= 2 else []), 0)
    assert len(said) == expected and all("Blaue Flagge" in t for t in said)
