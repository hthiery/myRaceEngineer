import pytest

from myraceengineer.demo import RACE, DemoRunner
from myraceengineer.engineer import RaceEngineer
from myraceengineer.events import FriendEvent, FriendLap
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers import friendwatch as fw
from myraceengineer.watchers.gaps import CarState
from test_demo import wait_for
from test_friends import friend

ANA = friend("Ana Muster", 11, nickname="Ani")


def car(idx=1, progress=3.5, uid=11, name="Ana Muster", **kw):
    return CarState(idx=idx, number=str(idx), name=name, lap=int(progress), pct=progress % 1, user_id=uid, **kw)


class Track:
    def __init__(self, known=(ANA,), race=True):
        self.w, self.known, self.race, self.t = fw.FriendWatcher(), list(known), race, 0.0

    def __call__(self, *cars, dt=0.25, seconds=0.0):
        """Einen Schritt weiter (oder so lange dasselbe Bild)."""
        events, end = [], self.t + max(dt, seconds)
        while self.t < end:
            self.t += dt
            events += self.w.update(self.t, self.known, [car(0, 3.4, 1, "Ich"), *cars], 0, 90.0, self.race)
        return events


def kinds(events):
    return [e.kind for e in events]


def test_only_marked_friends_are_followed():
    track = Track([ANA, friend("Ben"), friend("Me", 1)])
    events = track.w.update(1.0, track.known, [car(0, 3, 1, "Me"), car(1), car(2, uid=0, name="ben"), car(3, uid=5, name="Cem")], 0, 90.0, True)
    assert [(e.kind, e.name, e.idx) for e in events] == [("here", "Ani", 1), ("here", "Ben", 2)]  # du selbst nicht
    track.known = []
    assert track(car()) == []


def test_lap_with_position_and_gap():
    track = Track()
    track(car(position=9, class_position=4, last_lap=91.0, best_lap=90.0))
    now = car(progress=3.45, position=9, class_position=4, last_lap=89.5, best_lap=89.5)
    assert track(now) == []  # Bestzeit und Platz kommen etwas später
    lap, = track(now, seconds=3)
    assert lap == FriendLap(1, "Ani", 89.5, True, 4, pytest.approx(4.5), 0)
    lap, = track(car(progress=1.2, class_position=4, last_lap=89.7, best_lap=89.5), seconds=3)
    assert not lap.best and lap.laps == 2 and lap.gap < 0
    first = Track(race=False)  # die erste Zeit ist noch keine neue Bestzeit
    first(car())
    lap, = first(car(last_lap=92.0, best_lap=92.0), seconds=3)
    assert not lap.best and lap.gap is None


def test_pit_off_track_and_garage():
    track = Track()
    track(car())
    assert kinds(track(car(off_track=True), seconds=2)) == ["off"]
    track(car())
    assert track(car(off_track=True)) == []  # nicht ständig
    assert kinds(track(car(on_pit_road=True), seconds=2)) == ["pit_in"]
    assert track(seconds=15) == []  # von der Box in die Garage
    assert track(car(on_pit_road=True)) == []
    assert kinds(track(car())) == ["pit_out"]
    assert track(seconds=5) == [] and kinds(track(seconds=6)) == ["gone"]
    assert track(seconds=20) == [] and kinds(track(car())) == ["back"]


def test_positions_must_hold():
    track = Track()
    track(car(class_position=5))
    assert track(car(class_position=4), seconds=3) == [] and track(car(class_position=5), seconds=8) == []
    assert track(car(class_position=4), seconds=8) == [FriendEvent("up", 1, "Ani", 4)]
    assert track(car(class_position=7), seconds=8) == [FriendEvent("down", 1, "Ani", 7)]
    assert track(car(class_position=9, on_pit_road=True), seconds=8) == [FriendEvent("pit_in", 1, "Ani")]
    assert kinds(track(car(class_position=9), seconds=8)) == ["pit_out"]
    assert track(car(class_position=3, progress=1.2), seconds=8) == []  # erste Runde
    training = Track(race=False)
    training(car(class_position=5))
    assert training(car(class_position=4), seconds=8) == []


def test_new_session_starts_quietly():
    track = Track(race=False)
    track(car(last_lap=90.0, best_lap=90.0), seconds=100)
    track.t, track.race = 0.0, True
    assert track(car(last_lap=90.0), seconds=3) == [] and track(car(class_position=3), seconds=20) == []
    assert not track(car(class_position=3, last_lap=89.0), seconds=3)[0].best  # die alte Bestzeit zählt nicht mehr
    track.t = 0.0
    assert track(seconds=30) == [] and track(car(on_pit_road=False)) == []


def test_wording():
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang="de")
    e.on_friends([FriendEvent("here", 1, "Ani"), FriendEvent("here", 2, "Ben")])
    e.on_friends([FriendLap(1, "Ani", 88.7, True, 4, -3.2, 0),
                  FriendEvent("pit_in", 2, "🏁")])
    e.on_friends([FriendLap(1, "Ani", 88.7, False, 0, 95.0, 1)])
    assert said[0] == "Ani und Ben sind in der Session."
    assert said[1].startswith("Ani fährt ") and said[1].endswith("neue Bestzeit. Platz 4. 3,2 Sekunden hinter dir.")
    assert said[2] == "Jemand ist an der Box." and said[3].endswith("Mindestens eine Runde vor dir.")
    e.configure(callouts=["laps"])
    e.on_friends([FriendEvent("off", 1, "Ani")])
    assert len(said) == 4


def test_simulator_reports_lap_times():
    src = SimulatedSource(**{**RACE, "laps": 3}, realtime=False, seed=1)
    laps = {}
    for s in src.samples():
        if int(s.session_time * 60) % 60 == 0:
            for c in src.cars()[0][1:]:
                if c.last_lap:
                    laps.setdefault(c.idx, set()).add(c.last_lap)
                    assert c.best_lap == min(laps[c.idx]) and 60 < c.last_lap < 130
    assert len(laps[5]) >= 2


def test_demo_talks_about_your_friends():
    said, store = [], SettingsStore(None)
    store.update({"voice": {"enabled": True}, "friends": {"list": [ANA, friend("Ben Beispiel", callouts=False), friend("Cem Test")]}})
    demo = DemoRunner(store, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)),
                      lambda: SimulatedSource(**{**RACE, "laps": 5}, realtime=False, seed=3))
    demo.start()
    assert wait_for(lambda: not demo.running, 60)
    assert any(t.startswith("Ani und Cem sind") or t.startswith("Cem und Ani sind") for t in said)
    assert sum(t.startswith("Ani fährt") for t in said) >= 3
    assert any("ist an der Box" in t for t in said) and any("wieder aus der Box" in t for t in said)
    assert not any("Ben" in t for t in said)


def test_friends_are_reported_from_the_driver_list_before_anyone_drives():
    track, drivers = Track(), [{"idx": 0, "user_id": 1, "name": "Ich", "me": True}, {"idx": 1, "user_id": 11, "name": "Ana Muster", "me": False},
                               {"idx": 2, "user_id": 5, "name": "Cem", "me": False}]
    assert track.w.present(track.known, drivers) == [FriendEvent("here", 1, "Ani")]
    assert track.w.present(track.known, drivers) == []
    seen = car(last_lap=91.0, best_lap=90.0, off_track=True)  # fuhr schon, bevor du eingestiegen bist
    assert track(seen, seconds=5) == []
    assert kinds(track(car(last_lap=89.0, best_lap=89.0), seconds=3)) == ["lap"]
    assert track.w.present([], drivers) == []
