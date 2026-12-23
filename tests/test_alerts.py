"""Warnband: Vorrang, Dauer und Schalter."""

import pytest

from myraceengineer import penalties
from myraceengineer.alerts import SITUATIONS, IncidentAlert, needs_slot
from myraceengineer.alerts import choose as choose_all
from myraceengineer.demo import RACE
from myraceengineer.feed import feed, make_engineer
from myraceengineer.controller import LiveController
from myraceengineer.live import LiveSession
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker

CFG = DEFAULTS["alerts"]
OFF = {**CFG, **dict.fromkeys(SITUATIONS, False)}
RULES = {"first": 10, "every": 10, "kind": "stop_go", "dq": 25}
RED = {"kind": "penalty", "level": "red"}
NEAR = {"kind": "limit", "level": "yellow"}
BLUE = {"behind": {"number": "9", "name": "X", "gap": 2.1, "kind": "leader"}, "ahead": None}
WET = {"verdict": "wrong_dry", "wetness": 4}
LOW = {"laps_left": 1.8, "laps_to_go": 4.0}


def choose(*args):
    """Die wichtigste Meldung."""
    return next(iter(choose_all(*args)), None)


def test_two_most_important_at_once():
    kinds = lambda *args: [a["kind"] for a in choose_all(CFG, True, *args)]  # noqa: E731
    assert kinds(RED, BLUE, WET, LOW) == ["penalty", "leader"]
    assert kinds(NEAR, None, WET, LOW) == ["wrong_dry", "fuel"]
    assert kinds(NEAR, None, None, LOW) == ["fuel", "limit"]
    assert kinds(None, None, None, LOW) == ["fuel"] and kinds(None, None, None, None) == []


def test_priority():
    args = [RED, BLUE, WET, LOW]
    assert choose(CFG, True, *args)["kind"] == "penalty"
    assert choose(CFG, True, NEAR, *args[1:]) == {**BLUE["behind"], "level": "blue"}
    assert choose(CFG, True, NEAR, None, WET, LOW) == {"kind": "wrong_dry", "level": "yellow", "wetness": 4}
    assert choose(CFG, True, NEAR, None, {"verdict": "ok_wet", "wetness": 4}, LOW)["kind"] == "fuel"
    assert choose(CFG, True, NEAR, None, None, None) == NEAR
    assert choose(CFG, True, None, {"behind": None, "ahead": BLUE["behind"]}, None, None) is None


def test_switch_and_practice():
    assert choose(OFF, True, RED, BLUE, WET, LOW) is None
    assert choose({**OFF, "tyres": True}, True, RED, BLUE, WET, LOW)["kind"] == "wrong_dry"
    assert choose({**OFF, "tyres": True}, True, RED, BLUE, None, LOW) is None
    assert choose(CFG, False, RED, BLUE, WET, LOW)["kind"] == "wrong_dry"
    assert choose(CFG, False, None, None, None, LOW) is None


@pytest.mark.parametrize("fuel", [{"laps_left": 1.8, "laps_to_go": 1.2}, {"laps_left": 3.0, "laps_to_go": 9.0},
                                  {"laps_left": 1.8, "laps_to_go": None}, {"laps_left": None, "laps_to_go": 3.0}])
def test_enough_fuel(fuel):
    assert choose(CFG, True, None, None, None, fuel) is None


def test_incident_alerts_are_short():
    a = IncidentAlert()

    def step(now, count, rules=RULES):
        a.update(now, penalties.status(count, rules), rules, CFG)
        return a.current()

    assert step(0, 8) is None  # Stand beim Dazukommen ist nicht neu
    assert step(1, 9) == {"kind": "limit", "level": "yellow", "penalty": "stop_go", "left": 1}
    assert step(10, 9) and step(11, 9) is None
    assert step(20, 11) == {"kind": "penalty", "level": "red", "penalty": "stop_go", "count": 11}
    assert step(34, 11) and step(35, 11) is None
    assert step(40, 14) is None  # noch 6
    assert step(50, 26)["kind"] == "dq"
    assert step(70, 27) is None
    assert step(71, 27, {**RULES, "dq": None}) is None  # Regel geändert
    assert step(1, 0) is None and step(2, 6)["left"] == 4  # neue Session
    a.update(3, None, None, CFG)
    assert a.current() is None


def test_demo_race_shows_them_in_the_live_state():
    store, src = SettingsStore(None), SimulatedSource(**{**RACE, "incident_rate": 1.0}, realtime=False, seed=2, hz=10)
    info = src.session_info()
    eng = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=eng)
    ctl = LiveController(store, live, eng, info, lambda v: CallbackSpeaker(lambda *a: None))
    ctl.start()
    kinds, most = set(), 0
    for i, _ in enumerate(feed(src, live, ctl)):
        if i % 10 == 0 and (state := ctl.status())["alerts"]:
            kinds.update(a["kind"] for a in state["alerts"])
            most = max(most, len(state["alerts"]))
    assert {"limit", "penalty", "faster_class", "wrong_dry"} <= kinds
    assert most == 2
    assert ctl.status()["alert_slot"] is True
    store.update({"alerts": dict.fromkeys(SITUATIONS, False)})
    assert ctl.status()["alerts"] == [] and ctl.status()["alert_slot"] is False


def test_each_situation_can_be_switched_off_and_tuned():
    args = [RED, BLUE, WET, LOW]
    assert choose({**CFG, "penalty": False}, True, *args)["kind"] == "leader"
    assert choose({**CFG, "penalty": False, "lapped": False}, True, *args)["kind"] == "wrong_dry"
    faster = {"behind": {**BLUE["behind"], "kind": "faster_class"}, "ahead": None}
    assert choose({**CFG, "faster_class": False}, True, None, faster, None, None) is None
    assert choose({**CFG, "fuel_laps": 1.5}, True, None, None, None, LOW) is None
    assert needs_slot(CFG) and not needs_slot({**OFF, "tyres": True})
    a = IncidentAlert()
    for now, count in ((0, 5), (1, 6)):
        a.update(now, penalties.status(count, RULES), RULES, {**CFG, "limit_left": 3})
    assert a.current() is None
    for bad in ({"fuel": 1}, {"penalty_s": 0}, {"fuel_laps": 99}, {"limit_left": 0}):
        with pytest.raises(SettingsError):
            validate({"alerts": bad})
