from types import SimpleNamespace

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.voice.piper_worker import spoken
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.aheadoff import AheadOffWatcher
from myraceengineer.watchers.gaps import CarState, Gap

LAP = 100.0


def run(speed, off, gap=10.0, reference=True, seconds=30.0, pit=False, laps=0, watcher=None, begin=0.0):
    """speed(t): Tempo im Verhältnis zum normalen; off(t): neben der Strecke. Liefert die Zeiten der Ansagen."""
    w, told, pct = watcher or AheadOffWatcher(), [], 0.1
    for i in range(int(seconds * 5)):
        t = i / 5
        car = CarState(3, "3", "Max Müller", 5, pct, on_pit_road=pit, off_track=off(t))
        distance = gap(t) if callable(gap) else gap
        if w.update(begin + t, Gap(3, "3", "Max Müller", distance, laps, None, 4), [car], LAP,
                    (lambda p: p * LAP) if reference else None, LAP if reference else None):
            told.append(round(t, 1))
        pct = (pct + speed(t) / 5 / LAP) % 1.0
    return told


def between(a, b):
    return lambda t: a <= t < b


def slow(a, b, factor):
    return lambda t: factor if a <= t < b else 1.0


def test_told_once_as_soon_as_enough_time_is_lost():
    told = run(slow(5, 12, 0.5), between(5, 10))
    assert len(told) == 1 and 7.5 < told[0] < 8.8


def test_stands_still_or_spins_backwards():
    assert len(run(slow(5, 30, 0.0), between(5, 30))) == 1
    assert len(run(slow(5, 8, -0.1), between(5, 9))) == 1


@pytest.mark.parametrize("case", [
    {"speed": slow(0, 0, 1), "off": between(5, 10)},  # nur neben der Strecke, ohne Zeitverlust
    {"speed": slow(5, 12, 0.5), "off": lambda t: False},  # langsam, aber auf der Strecke
    {"speed": slow(5, 12, 0.5), "off": between(5, 10), "gap": 2.5},  # in Sichtweite
    {"speed": slow(5, 12, 0.5), "off": between(5, 10), "gap": lambda t: 10.0 if t < 6 else 2.0},  # inzwischen in Sichtweite
    {"speed": slow(5, 12, 0.5), "off": between(5, 10), "pit": True},
    {"speed": slow(5, 12, 0.5), "off": between(5, 10), "laps": 1},
    {"speed": slow(12, 20, 0.5), "off": between(5, 6)},  # verliert erst viel später Zeit
    {"speed": slow(0, 12, 0.5), "off": between(0, 10)},  # war schon neben der Strecke, als er Vordermann wurde
])
def test_stays_quiet(case):
    assert run(**case) == []


def test_without_a_reference_it_needs_more():
    assert run(slow(5, 9, 0.5), between(5, 9), reference=False) == []
    assert len(run(slow(5, 15, 0.3), between(5, 12), reference=False)) == 1


def test_again_only_after_a_while_and_after_a_new_session():
    twice = run(lambda t: 0.3 if 5 <= t < 9 or 12 <= t < 16 or 40 <= t < 44 else 1.0, lambda t: 5 <= t < 9 or 12 <= t < 16 or 40 <= t < 44, seconds=50)
    assert len(twice) == 2 and twice[1] > 40
    w = AheadOffWatcher()
    assert run(slow(5, 9, 0.3), between(5, 9), watcher=w, begin=1000) and run(slow(5, 9, 0.3), between(5, 9), watcher=w)


@pytest.mark.parametrize(("lang", "friend", "other"), [
    ("de", "Maxi vor dir ist von der Strecke.", "Fahrzeug vor dir von der Strecke."),
    ("en", "Maxi ahead of you is off the track.", "Car ahead of you is off the track.")])
def test_wording(lang, friend, other):
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts={"gaps"})
    engineer.on_ahead_off("Maxi")
    engineer.on_ahead_off("")
    engineer.configure(callouts=set())
    engineer.on_ahead_off("Maxi")
    assert said == [friend, other]


@pytest.mark.parametrize(("listed", "expected"), [
    ([{"nickname": "Maxi", "iracing_name": "Max Müller", "iracing_id": 0, "callouts": True}], "Maxi vor dir ist von der Strecke."),
    ([{"nickname": "Maxi", "iracing_name": "Max Müller", "iracing_id": 0, "callouts": False}], "Maxi vor dir ist von der Strecke."),
    ([], "Fahrzeug vor dir von der Strecke.")])
def test_friend_is_called_by_nickname_and_not_reported_twice(listed, expected):
    from myraceengineer.live import LiveSession

    said = []
    session = LiveSession(engineer=RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"gaps", "friends"}))
    session.known_friends, session.friends = listed, [f for f in listed if f["callouts"]]
    session.external = SimpleNamespace(lap=SimpleNamespace(conditions=None), lap_time=LAP, time_at=lambda p: p * LAP)
    session._gap_lap_time = lambda: LAP
    pct = 0.3
    for i in range(150):
        t = i / 5
        off = 5 <= t < 10
        session._last = SimpleNamespace(session_time=t, lap_dist_pct=0.2, speed=50.0, on_pit_road=False)
        cars = [CarState(0, "7", "Du", 5, 0.2 + t / LAP, 5, 5), CarState(3, "3", "Max Müller", 5, pct, 4, 4, off_track=off)]
        session.gaps._first_lap = 1
        session.update_cars(cars, 0)
        pct += (0.5 if off else 1.0) / 5 / LAP
    assert [x for x in said if "Strecke" in x] == [expected]


def test_the_voice_does_not_swallow_the_small_words():
    assert spoken("Fahrzeug vor dir von der Strecke.", "de") == "Fahrzeug, fohr dir, von der Strecke."
    assert spoken("Maxi vor dir ist von der Strecke.", "de") == "Maxi fohr dir ist von der Strecke."
    assert spoken("Car ahead of you is off the track.", "en") == "Car ahead of you is off the track."
