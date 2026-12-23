"""Incidents gegen die Grenze für Strafe und Disqualifikation."""

from dataclasses import replace

import pytest

from myraceengineer import penalties
from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker

AUTO = DEFAULTS["engineer"]
RULES = {"first": 10, "every": 5, "kind": "drive_through", "dq": 17}


@pytest.mark.parametrize("value, expected", [("17", 17), (20, 20), ("unlimited", None), (0, None), (None, None), ("", None)])
def test_parse_limit(value, expected):
    assert penalties.parse_limit(value) == expected


@pytest.mark.parametrize("count, given, at, kind, left", [
    (0, 0, 10, "drive_through", 10), (9, 0, 10, "drive_through", 1), (10, 1, 15, "drive_through", 5),
    (15, 2, 17, "dq", 2), (17, 2, 17, "dq", 0), (21, 3, 17, "dq", 0)])
def test_status(count, given, at, kind, left):
    assert penalties.status(count, RULES) == {"count": count, "given": given, "at": at, "kind": kind, "left": left}


def test_single_penalty_without_disqualification():
    r = {**RULES, "every": None, "dq": None}
    assert penalties.status(12, r) == {"count": 12, "given": 1, "at": None, "kind": None, "left": None}


def test_own_rule_replaces_the_penalty_only():
    raw = {"first": 10, "every": 5, "dq": 40}
    assert penalties.rules(raw, AUTO) == {"first": 10, "every": 5, "kind": "drive_through", "dq": 40}
    own = {"penalty_at": 20, "penalty_every": 0, "penalty_kind": "stop_go"}
    assert penalties.rules(raw, own) == {"first": 20, "every": None, "kind": "stop_go", "dq": 40}
    assert penalties.rules(None, own)["first"] == 20
    assert penalties.rules({"first": None, "every": None, "dq": None}, AUTO) is None


def drive(steps, rules, lang="de", start=0, team=None):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts={"incidents"})
    s = replace(next(SimulatedSource().samples()), session_time=0.0, incidents=start)
    eng.on_sample(s, None)
    eng.set_incident_rules(rules, team)
    for i, total in enumerate(steps, 1):
        eng.on_sample(replace(s, session_time=i * 60.0, incidents=total), None)
    return [t.split(". ", 2)[2] if t.count(". ") > 1 else "" for t in said]


def test_callouts_count_down_to_the_penalty():
    assert drive([4, 5, 9, 11, 12, 16, 17], RULES) == [
        "", "Noch 5 Incidents bis zur Durchfahrtsstrafe.", "Noch 1 Incident bis zur Durchfahrtsstrafe.",
        "Achtung, Durchfahrtsstrafe.", "Noch 3 Incidents bis zur Durchfahrtsstrafe.",
        "Achtung, Durchfahrtsstrafe.", "Achtung, Grenze erreicht, Disqualifikation."]
    assert drive([18, 20], {"first": 20, "every": None, "kind": "stop_go", "dq": None}, "en") == [
        "2 more incidents until a stop-and-go penalty.", "Attention, stop-and-go penalty."]
    assert drive([4], None) == [""]


def test_joining_late_does_not_repeat_old_penalties():
    assert drive([12], RULES, start=11) == ["Noch 3 Incidents bis zur Durchfahrtsstrafe."]


def test_team_points_count():
    assert drive([2], RULES, start=1, team=7) == ["Noch 2 Incidents bis zur Durchfahrtsstrafe."]


def test_controller_compares_in_races_only():
    store = SettingsStore(None)
    info = SimulatedSource(session_type="Race").session_info()
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    ctl = LiveController(store, LiveSession(info=info, engineer=eng), eng, info, lambda v: CallbackSpeaker(lambda *a: None))
    eng.on_sample(replace(next(SimulatedSource().samples()), incidents=6), None)
    raw = {"session_type": "Race", "time": 1.0, "incidents": {"team": 6, "first": None, "every": None, "dq": 17}}
    ctl.on_briefing_info(raw)
    assert ctl.status()["incident_limit"] == {"count": 6, "given": 0, "at": 17, "kind": "dq", "left": 11}
    store.update({"engineer": {"penalty_at": 8, "penalty_kind": "stop_go"}})
    ctl.on_briefing_info(raw)
    assert ctl.status()["incident_limit"]["kind"] == "stop_go" and ctl.status()["incident_limit"]["left"] == 2
    ctl.on_briefing_info({**raw, "session_type": "Practice"})
    assert ctl.status()["incident_limit"] is None


def test_iracing_reads_the_limits():
    from myraceengineer.telemetry.iracing import IRacingSource

    source = IRacingSource.__new__(IRacingSource)
    options = {"IncidentLimit": "unlimited", "IncidentWarningInitialLimit": 20, "IncidentWarningSubsequentLimit": "10"}
    values = {"WeekendInfo": {"WeekendOptions": options}, "PlayerCarTeamIncidentCount": 3}
    source._ir = type("SDK", (), {"__getitem__": lambda self, key: values.get(key)})()
    assert source._incident_limits() == {"team": 3, "first": 20, "every": 10, "dq": None}
    values["WeekendInfo"] = None
    assert source._incident_limits()["first"] is None


def test_settings_are_checked():
    for bad in ({"penalty_at": -1}, {"penalty_every": 1.5}, {"penalty_kind": "x"}):
        with pytest.raises(SettingsError):
            validate({"engineer": bad})
