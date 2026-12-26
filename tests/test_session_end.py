"""Ende von Training, Qualifying und Rennen: Erkennung, Ansage und Wege dorthin."""

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.demo import RACE
from myraceengineer.events import RaceSummary
from myraceengineer.feed import feed, make_engineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.session_end import SessionEndWatcher


def run(*steps):
    """Schritte (Nummer, Art, Zustand, Runde, im Ziel); liefert, bei welchem Schritt welches Ende kam."""
    w = SessionEndWatcher()
    ends = [(i, w.update(*step)) for i, step in enumerate(steps)]
    return [(i, e.kind) for i, e in ends if e]


def test_practice_ends_when_the_time_is_up():
    p = "training"
    assert run((0, p, 4, 5, False), (0, p, 5, 5, False), (0, p, 5, 6, False), (0, p, 6, 6, False)) == [(1, p)]


@pytest.mark.parametrize("laps, at", [([7, 7, 8], 2), ([7, 7, None], 2), ([None, None, None], 0)])
def test_qualifying_lets_you_finish_the_lap(laps, at):
    """An der Linie, in der Box oder, wer gar nicht fährt, sofort."""
    q = "qualifying"
    assert run((1, q, 4, 7, False), *((1, q, 5, lap, False) for lap in laps)) == [(1 + at, q)]


def test_race_ends_at_your_own_finish():
    r = "race"
    assert run((2, r, 4, 9, False), (2, r, 5, 9, False), (2, r, 5, 10, True), (2, r, 6, 10, True)) == [(2, r)]
    assert run((2, r, 4, 3, False), (2, r, 5, None, False), (2, r, 6, None, False)) == [(2, r)]  # ausgeschieden


def test_next_session_ends_the_one_before():
    assert run((0, "training", 4, 5, False), (1, "qualifying", 2, None, False), (1, "qualifying", 4, 1, False),
               (1, "qualifying", 6, 1, False), (2, "race", 1, None, False)) == [(1, "training"), (3, "qualifying")]


def test_silent_when_joining_late_or_without_data():
    assert run((0, "race", 5, None, False), (0, "race", 6, None, False), (1, "training", 4, 1, False)) == []
    assert run((None, "training", 4, 1, False), (0, None, 4, 1, False), (0, "training", None, 1, False), (0, "training", 0, 1, False)) == []
    assert run((2, "race", 4, 1, False), (0, "training", 1, None, False)) == []  # neuer Server, die Zählung beginnt von vorn


def test_missing_values_in_between_do_not_end_a_session():
    p = "training"
    assert run((0, p, 4, 1, False), (0, p, 0, None, False), (0, None, None, None, False), (0, p, 4, 2, False), (0, p, 5, 2, False)) == [(4, p)]


def setup(settings=None, session_type="Practice"):
    store, said = SettingsStore(None), []
    store.update({"voice": {"varied": False}, **(settings or {})})
    source = SimulatedSource(laps=1, realtime=False, seed=1, session_type=session_type, opponents=0)
    info = source.session_info()
    engineer = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda t, _: said.append(t)))
    ctl.start()
    return ctl, engineer, said


def raw(state, num=0, kind="Practice"):
    return {"session_num": num, "session_type": kind, "state": state}


def test_told_in_the_garage_too():
    ctl, _, said = setup()
    for state in (4, 5, 6):
        ctl.on_garage(raw(state))
    assert said == ["Training beendet."]
    for state in (4, 5):
        ctl.on_garage(raw(state, 1, "Lone Qualify"))
    assert said[-1] == "Qualifying beendet." and len(said) == 2
    ctl.close()


def test_can_be_switched_off_per_mode():
    ctl, _, said = setup({"callouts": {"training": ["laps"]}})
    ctl.on_garage(raw(4)), ctl.on_garage(raw(5))
    ctl.close()
    assert said == []


def test_race_is_not_told_twice():
    ctl, engineer, said = setup(session_type="Race")
    engineer.on_progress([RaceSummary(position=3, gained=0)])
    engineer.on_session_end("race")
    assert len(said) == 1 and said[0].startswith("Ziel, Rennen beendet!")
    engineer.on_session_end("race")  # nächstes Rennen, ohne Zusammenfassung
    assert said[-1] == "Rennen beendet."
    ctl.close()


@pytest.mark.parametrize("args, expected", [
    ({"laps": 3, "session_type": "Open Qualify", "race_seconds": 120.0}, "Qualifying beendet."),
    ({"laps": 3, "session_type": "Practice", "race_seconds": 120.0}, "Training beendet."),
    ({**RACE, "laps": 2, "race_seconds": 100.0, "pit_stops": False, "rain": False}, "Rennen beendet!"),
])
def test_simulator_reaches_the_end(args, expected):
    store, said = SettingsStore(None), []
    source = SimulatedSource(**args, realtime=False, seed=1)
    info = source.session_info()
    engineer = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda t, _: said.append((source._state[1], t))))
    ctl.start()
    for _ in feed(source, live, ctl):
        pass
    ctl.close()
    ends = [(lap, t) for lap, t in said if "beendet" in t]
    assert len(ends) == 1 and expected in ends[0][1], ends
    assert ends[0][0] == {"Training beendet.": 2}.get(expected, 3)  # Training sofort, sonst erst hinter der Linie
