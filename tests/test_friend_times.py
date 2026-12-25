"""Bestzeiten der Freunde aus Garage61 beim Start, aber nie im Rennen."""

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.garage61 import Garage61Service
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.speaker import CallbackSpeaker
from test_friends import friend
from test_garage61 import TOKEN, FakeGarage61, _sim_lap

FRIENDS = [friend("Lena Slow", garage61="lena"), friend("Ana Fast", nickname="Ani", garage61="ana-fast"), friend("Ohne Konto")]


@pytest.fixture(scope="module")
def fake():
    f = FakeGarage61(_sim_lap())
    yield f
    f.close()


class Start:
    def __init__(self, fake, session_type, known=FRIENDS, car="Simulator GT3", **settings):
        self.said, self.fake, self.before = [], fake, len(fake.requests)
        self.store = SettingsStore(None)
        self.store.update({"garage61": {"token": TOKEN}, "friends": {"list": known}, **settings})
        info = SessionInfo(track="Simulator Ring", car=car, track_length_m=4000, session_type=session_type)
        speaker = CallbackSpeaker(lambda text, prio: self.said.append(text))
        engineer = RaceEngineer(speaker, lang="de")
        self.ctl = LiveController(self.store, LiveSession(info=info, engineer=engineer), engineer, info, lambda v: speaker,
                                  Garage61Service(lambda: self.store.get()["garage61"]["token"], base_url=fake.base_url))
        self.ctl.start()

    def times(self):
        if self.ctl._friends_thread:
            self.ctl._friends_thread.join(10)
        return [t for t in self.said if "Bestzeit" in t]

    def asked(self):
        self.times()
        return len(self.fake.requests) > self.before


def test_best_times_at_the_start(fake):
    for session_type in ("Practice", "Open Qualify", "Offline Testing"):
        start = Start(fake, session_type)
        text, = start.times()
        assert text.startswith("Bestzeiten deiner Freunde mit diesem Auto: Ani 1 Minute") and " Lena 1 Minute" in text
    start.store.update({"voice": {"varied": False}})
    start.ctl.set_session_type("Practice")
    assert len(start.times()) == 1  # nur einmal
    text, = Start(fake, "Practice", [friend("Ana Fast", garage61="ana-fast"), friend("Lena Slow", garage61="lena", callouts=False)]).times()
    assert text.startswith("Bestzeit mit diesem Auto von Ana: ")


def test_never_in_a_race(fake):
    race = Start(fake, "Race")
    assert not race.asked() and race.ctl.status()["friend_times"] is None
    assert not Start(fake, "Practice", mode={"active": "race"}).asked()  # Rennmodus von Hand
    coaching = Start(fake, "Race", mode={"active": "coaching"})
    assert not coaching.asked()
    unknown = Start(fake, None)
    assert not unknown.asked()
    unknown.ctl.set_session_type("Practice")
    assert len(unknown.times()) == 1


def test_race_starts_while_loading(fake):
    start = Start(fake, None)
    load = start.ctl.garage61.best_times

    def slow(*args):
        start.ctl.set_session_type("Race")
        return load(*args)

    start.ctl.garage61.best_times = slow
    start.ctl.set_session_type("Practice")
    assert start.asked() and start.times() == []


def test_quiet_without_need_or_result(fake):
    assert not Start(fake, "Practice", [friend("Ohne Konto")]).asked()
    assert not Start(fake, "Practice", garage61={"token": ""}).asked()
    quiet = Start(fake, "Practice", callouts={"training": ["laps"]})  # nur zeigen
    assert quiet.times() == [] and [f["name"] for f in quiet.ctl.status()["friend_times"]] == ["Ani", "Lena"]
    quiet.store.update({"callouts": {"training": ["laps", "friends"]}})
    assert len(quiet.times()) == 1  # später eingeschaltet: ohne neue Anfrage ansagen
    assert Start(fake, "Practice", [friend("Neu", garage61="unbekannt")]).times() == []
    assert Start(fake, "Practice", car="Unbekannt").times() == []  # ein Fehler stört nicht


def test_garage_shows_weather_without_callouts(fake):
    start = Start(fake, None)
    before = list(start.said)
    raw = {"session_type": None, "time": 5.0, "track_temp": 31.0, "air_temp": 19.0,
           "weather": {"wetness": 5, "rain": 0.4, "tyre": "dry", "wets": True, "on_pit_road": True}}
    for _ in range(3):
        start.ctl.on_garage(raw)
    start.ctl.on_garage(None)
    state = start.ctl.status()
    assert state["weather"]["wetness"] == 5 and state["weather"]["rain"] and state["weather"]["track_temp"] == 31.0
    assert start.said == before and state["friend_times"] is None
    start.ctl.on_garage({**raw, "session_type": "Practice"})  # jetzt ist die Sessionart bekannt
    assert len(start.times()) == 1


def with_own(start, lap_time=94.7, new=False):
    """Start mit gespeicherter eigener Bestzeit; begrüßt wird wie in Runtime.begin()."""
    start.ctl.session.alltime = {"lap_time": lap_time, "started": None, "new": new}
    start.ctl.announce_bests()
    return start


def test_own_best_time_follows_the_friends(fake):
    start = Start(fake, None)
    with_own(start)
    assert start.times() == []  # Sessionart noch unbekannt
    start.ctl.set_session_type("Practice")
    text, = start.times()
    assert text.startswith("Bestzeiten deiner Freunde") and text.endswith("Deine Bestzeit: 1 Minute 34,7.")
    start.ctl.announce_bests()
    assert len(start.times()) == 1


def test_own_best_time_alone(fake):
    alone = "Deine Bestzeit mit diesem Auto: 1 Minute 34,7."
    assert with_own(Start(fake, "Practice", [])).times() == [alone]
    failed = with_own(Start(fake, "Practice", car="Unbekannt"))
    assert failed.times() == [alone]  # Freunde nicht ladbar
    assert with_own(Start(fake, "Practice", [], callouts={"training": ["gaps"]})).times() == []
    assert with_own(Start(fake, "Practice", []), new=True).times() == []
    assert with_own(Start(fake, "Race", [])).times() == []
    late = Start(fake, "Race", [])
    with_own(late).ctl.set_session_type("Practice")
    assert late.times() == [alone]
