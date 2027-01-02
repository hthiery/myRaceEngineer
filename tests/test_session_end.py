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
from myraceengineer.watchers.session_end import SessionEndWatcher, TimeLeftWatcher


def run(*steps):
    """Schritte (Nummer, Art, Zustand, Runde); liefert, bei welchem Schritt welches Ende kam."""
    w = SessionEndWatcher()
    ends = [(i, w.update(*step)) for i, step in enumerate(steps)]
    return [(i, e.kind) for i, e in ends if e]


def test_practice_ends_when_the_time_is_up():
    p = "training"
    assert run((0, p, 4, 5), (0, p, 5, 5), (0, p, 5, 6), (0, p, 6, 6)) == [(1, p)]


@pytest.mark.parametrize("laps, at", [([7, 7, 8], 2), ([7, 7, None], 2), ([None, None, None], 0)])
def test_qualifying_lets_you_finish_the_lap(laps, at):
    """An der Linie, in der Box oder, wer gar nicht fährt, sofort."""
    q = "qualifying"
    assert run((1, q, 4, 7), *((1, q, 5, lap) for lap in laps)) == [(1 + at, q)]


def test_race_goes_on_after_your_own_finish():
    """In Long Beach lief es nach dem Zieleinlauf noch 104 s; dann meldete iRacing 6, und die Restzeit sprang hoch."""
    r = "race"
    assert run((2, r, 4, 9), (2, r, 5, 9), (2, r, 5, 10), (2, r, 6, 10)) == [(3, r)]
    assert run((2, r, 4, 3), (2, r, 5, None), (2, r, 6, None)) == [(2, r)]  # ausgeschieden


def test_next_session_ends_the_one_before():
    assert run((0, "training", 4, 5), (1, "qualifying", 2, None), (1, "qualifying", 4, 1),
               (1, "qualifying", 6, 1), (2, "race", 1, None)) == [(1, "training"), (3, "qualifying")]


def test_silent_when_joining_late_or_without_data():
    assert run((0, "race", 5, None), (0, "race", 6, None), (1, "training", 4, 1)) == []
    assert run((None, "training", 4, 1), (0, None, 4, 1), (0, "training", None, 1), (0, "training", 0, 1)) == []
    assert run((2, "race", 4, 1), (0, "training", 1, None)) == []  # neuer Server, die Zählung beginnt von vorn


def test_missing_values_in_between_do_not_end_a_session():
    p = "training"
    assert run((0, p, 4, 1), (0, p, 0, None), (0, None, None, None), (0, p, 4, 2), (0, p, 5, 2)) == [(4, p)]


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


def raw(state, num=0, kind="Practice", left=None):
    return {"session_num": num, "session_type": kind, "state": state, "time_remain": left}


def left(*steps):
    """Schritte (Nummer, Art, Zustand, Restzeit); liefert die Ansagen als (Schritt, Minuten)."""
    w = TimeLeftWatcher()
    return [(i, e.minutes) for i, step in enumerate(steps) if (e := w.update(*step))]


@pytest.mark.parametrize("kind, minutes", [("training", 10), ("qualifying", 5)])
def test_time_left_is_said_once(kind, minutes):
    mark = minutes * 60.0
    assert left(*((0, kind, 4, mark + x) for x in (900, 1, 0, -1, -30))) == [(2, minutes)]


def test_time_left_only_when_it_is_true():
    t, q = "training", "qualifying"
    assert left((0, t, 4, 599.0), (0, t, 4, 598.0)) == []  # später dazugekommen
    assert left((0, t, 4, 900.0), (0, t, 4, 500.0)) == []  # Aussetzer: 10 Minuten stimmen nicht mehr
    assert left((0, t, 4, None), (0, t, 4, 590.0)) == []  # bisher unbegrenzt
    assert left((1, q, 1, 301.0), (1, q, 1, 299.0), (1, q, 4, 299.0)) == []  # Countdown vor dem Start; Quali dauert nur 5 Minuten
    assert left((0, "race", 4, 601.0), (0, "race", 4, 599.0), (0, "race", 4, 299.0)) == []  # siehe progress
    assert left((0, t, 4, 601.0), (1, q, 4, 299.0), (1, q, 4, 298.0)) == []  # nächste Session


def test_time_left_in_the_garage_and_in_the_car():
    ctl, _, said = setup()
    ctl.on_garage(raw(4, left=601.0)), ctl.on_garage(raw(4, left=600.0))
    ctl.on_briefing_info(raw(4, 1, "Open Qualify", 301.0)), ctl.on_briefing_info(raw(4, 1, "Open Qualify", 299.0))
    ctl.close()
    assert [t for t in said if "Minuten" in t] == ["Noch 10 Minuten Training.", "Noch 5 Minuten Qualifying."]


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


def test_summary_at_the_line_and_the_end_for_everyone():
    ctl, engineer, said = setup(session_type="Race")
    engineer.on_progress([RaceSummary(position=3, gained=0)])
    for state in (4, 5, 5):
        ctl.on_briefing_info(raw(state, 2, "Race"))
    assert len(said) == 1 and said[0].startswith("Du bist im Ziel! Platz 3.")
    for state in (6, 6):
        ctl.on_briefing_info(raw(state, 2, "Race"))
    assert said[1:] == ["Rennen beendet."]
    ctl.close()


@pytest.mark.parametrize("args, expected", [
    ({"laps": 3, "session_type": "Open Qualify", "race_seconds": 120.0}, "Qualifying beendet."),
    ({"laps": 3, "session_type": "Practice", "race_seconds": 120.0}, "Training beendet."),
    ({**RACE, "laps": 2, "race_seconds": 100.0, "pit_stops": False, "rain": False}, "Rennen beendet."),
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
