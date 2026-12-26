"""Warnband: Vorrang, Dauer und Schalter."""

import re
from pathlib import Path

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
MODES = ("training", "qualifying", "race", "coaching")
OFF = {**CFG, **{m: [] for m in MODES}}
RULES = {"first": 10, "every": 10, "kind": "stop_go", "dq": 25}
RED = {"kind": "penalty", "level": "red"}
NEAR = {"kind": "limit", "level": "yellow"}
BLUE = {"behind": {"number": "9", "name": "X", "gap": 2.1, "kind": "leader"}, "ahead": None}
WET = {"verdict": "wrong_dry", "wetness": 4}
LOW = {"laps_left": 1.8, "laps_to_go": 4.0}


def only(*kinds, **more):
    return {**CFG, "race": list(kinds), **more}


def without(*kinds):
    return only(*(k for k in SITUATIONS if k not in kinds))


def choose(*args):
    """Die wichtigste Meldung."""
    return next(iter(choose_all(*args)), None)


def test_two_most_important_at_once():
    kinds = lambda *args: [a["kind"] for a in choose_all(CFG, "race", *args)]  # noqa: E731
    assert kinds(RED, BLUE, WET, LOW) == ["penalty", "leader"]
    assert kinds(NEAR, None, WET, LOW) == ["wrong_dry", "fuel"]
    assert kinds(NEAR, None, None, LOW) == ["fuel", "limit"]
    assert kinds(None, None, None, LOW) == ["fuel"] and kinds(None, None, None, None) == []


def test_priority():
    args = [RED, BLUE, WET, LOW]
    assert choose(CFG, "race", *args)["kind"] == "penalty"
    assert choose(CFG, "race", NEAR, *args[1:]) == {**BLUE["behind"], "level": "blue"}
    assert choose(CFG, "race", NEAR, None, WET, LOW) == {"kind": "wrong_dry", "level": "yellow", "wetness": 4}
    assert choose(CFG, "race", NEAR, None, {"verdict": "ok_wet", "wetness": 4}, LOW)["kind"] == "fuel"
    assert choose(CFG, "race", NEAR, None, None, None) == NEAR
    assert choose(CFG, "race", None, {"behind": None, "ahead": BLUE["behind"]}, None, None) is None


def test_switch_and_practice():
    assert choose(OFF, "race", RED, BLUE, WET, LOW) is None
    assert choose(only("tyres"), "race", RED, BLUE, WET, LOW)["kind"] == "wrong_dry"
    assert choose(only("tyres"), "race", RED, BLUE, None, LOW) is None
    assert choose(CFG, "training", RED, BLUE, WET, LOW)["kind"] == "wrong_dry"
    assert choose(CFG, "training", None, None, None, LOW)["kind"] == "fuel"
    endless = {"laps_left": 1.8, "laps_to_go": None}  # Testfahrt ohne Zeitlimit
    assert choose(CFG, "training", None, None, None, endless)["laps_to_go"] is None
    assert choose({**CFG, "training": ["flags"]}, "training", None, None, WET, LOW) is None
    assert choose({**CFG, "training": []}, "coaching", None, None, None, LOW)["kind"] == "fuel"


@pytest.mark.parametrize("fuel", [{"laps_left": 1.8, "laps_to_go": 1.2}, {"laps_left": 3.0, "laps_to_go": 9.0},
                                  {"laps_left": 1.8, "laps_to_go": None}, {"laps_left": None, "laps_to_go": 3.0}])
def test_enough_fuel(fuel):
    assert choose(CFG, "race", None, None, None, fuel) is None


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
    store.update({"alerts": {"race": []}})
    assert ctl.status()["alerts"] == [] and ctl.status()["alert_slot"] is False


def test_each_situation_can_be_switched_off_and_tuned():
    args = [RED, BLUE, WET, LOW]
    assert choose(without("penalty"), "race", *args)["kind"] == "leader"
    assert choose(without("penalty", "lapped"), "race", *args)["kind"] == "wrong_dry"
    faster = {"behind": {**BLUE["behind"], "kind": "faster_class"}, "ahead": None}
    assert choose(without("faster_class"), "race", None, faster, None, None) is None
    assert choose({**CFG, "fuel_laps": 1.5}, "race", None, None, None, LOW) is None
    assert all(needs_slot(CFG, m) for m in MODES) and not any(needs_slot(OFF, m) for m in MODES)
    assert needs_slot(only("tyres"), "race") and not needs_slot({**OFF, "race": ["fuel"]}, "training")
    a = IncidentAlert()
    for now, count in ((0, 5), (1, 6)):
        a.update(now, penalties.status(count, RULES), RULES, {**CFG, "limit_left": 3})
    assert a.current() is None
    for bad in ({"fuel": True}, {"race": ["neu"]}, {"training": "fuel"}, {"penalty_s": 0}, {"fuel_laps": 99}, {"limit_left": 0}):
        with pytest.raises(SettingsError):
            validate({"alerts": bad})


def test_race_situations_are_not_offered_in_practice():
    chosen = validate({"alerts": {m: ["limit", "fuel", "penalty", "lapped"] for m in MODES}})["alerts"]
    assert chosen["training"] == chosen["qualifying"] == ["fuel"]
    assert chosen["race"] == chosen["coaching"] == ["penalty", "lapped", "fuel", "limit"]


def test_every_checkbox_is_on_the_page():
    page = (Path(__file__).parents[1] / "src/myraceengineer/dashboard/static/index.html").read_text(encoding="utf-8")
    for mode in MODES:
        assert re.findall(f'name="alerts.{mode}" value="(\\w+)"', page) == DEFAULTS["alerts"][mode]


def test_slot_and_messages_follow_the_mode():
    src = SimulatedSource(realtime=False)
    store, info = SettingsStore(None), src.session_info()
    store.update({"mode": {"active": "training"}, "alerts": {"training": [], "coaching": ["flags"]}})
    eng = make_engineer(store.get(), info)
    ctl = LiveController(store, LiveSession(info=info, engineer=eng), eng, info, lambda v: CallbackSpeaker(lambda *a: None))
    ctl.start()
    assert ctl.status()["alert_slot"] is False
    store.update({"mode": {"active": "coaching"}})
    assert ctl.status()["alert_slot"] is True
