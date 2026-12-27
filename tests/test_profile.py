import pytest

from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.profile import in_plan, learn, own_name
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.telemetry.iracing import _user
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.speaker import NullSpeaker

EMPTY = {"name": "", "iracing_id": 0}
ME = {"id": 7, "name": "Heiko Testmann"}
FULL = {"name": "Heiko Testmann", "iracing_id": 7}


def settings(name="", called=""):
    return validate({"profile": {"name": name}, "voice": {"driver": called}})


def test_learn_fills_empty_fields_only():
    assert learn(EMPTY, ME) == FULL and learn(EMPTY, None) == EMPTY and learn(EMPTY, {"id": 0, "name": "X"}) == EMPTY
    assert learn({"name": "heiko testmann2", "iracing_id": 0}, ME) == {"name": "heiko testmann2", "iracing_id": 7}
    assert learn(EMPTY, {"id": 7, "name": ""}) == {"name": "", "iracing_id": 7}  # Teamkollege fährt: der Name kommt später
    assert learn({"name": "", "iracing_id": 7}, ME) == FULL
    for own in ({"name": "Ingo R", "iracing_id": 0}, {"name": "", "iracing_id": 9}, {"name": "Ingo R", "iracing_id": 7}):
        assert learn(own, ME) == own  # Eingetragenes bleibt


def test_own_name_in_a_list():
    team = ["Tim Beispiel3", "Heiko Testmann", "Heiko Testmann"]
    assert own_name(team, settings("heiko  testmann")) == "Heiko Testmann" and own_name(team, settings("Tim Beispiel")) == "Tim Beispiel3"
    assert own_name(team, settings(called="Heiko")) == "Heiko Testmann"
    assert own_name([*team, "Heiko Muster"], settings(called="Heiko")) == "" and own_name(team, settings()) == ""
    assert own_name(["Heiko Muster"], settings("Heiko Testmann", "Heiko")) == ""  # der volle Name zählt, nicht die Anrede
    assert own_name(["Max M1", "Max M2"], settings("Max M")) == "" and own_name(["Max M1", "Max M2"], settings("Max M2")) == "Max M2"
    assert in_plan({"drivers": [], "rows": [{"driver": "Heiko Testmann", "minutes": 5}]}, settings("Heiko Testmann")) == "Heiko Testmann"


def test_account_from_iracing():
    drivers = [{"CarIdx": 3, "UserID": 8, "UserName": "Ingo"}, {"CarIdx": 4, "UserID": 7, "UserName": "Heiko Testmann"}]
    assert _user({"DriverUserID": 7, "DriverCarIdx": 3, "Drivers": drivers}) == ME
    assert _user({"DriverUserID": 7, "Drivers": drivers[:1]}) == {"id": 7, "name": ""}  # nicht der Teamkollege im eigenen Auto
    assert _user({}) is None and _user({"DriverUserID": -1}) is None


def test_controller_learns_and_the_plan_knows_you():
    store = SettingsStore(None)
    store.update({"stints": {"enabled": True, "drivers": ["Ingo R", "Heiko Testmann"]}})
    info = SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Practice")
    session, changes = LiveSession(info=info, engineer=RaceEngineer(NullSpeaker())), []
    ctl = LiveController(store, session, session.engineer, info, lambda voice: NullSpeaker())
    ctl.start()
    store.subscribe(lambda old, new: changes.append(new))
    try:
        assert session.watch_cfg["stints"]["me"] == ""
        for _ in range(3):
            ctl.on_garage({"session_type": "Practice", "time": 1.0, "user": ME})
        assert store.get()["profile"] == FULL and len(changes) == 1 and ctl.status()["user"] == ME
        assert session.watch_cfg["stints"]["me"] == "Heiko Testmann"
    finally:
        ctl.close()


def test_settings():
    assert validate({"profile": {"name": "  Heiko   Testmann "}})["profile"] == {"name": "Heiko Testmann", "iracing_id": 0} and "me" not in DEFAULTS["stints"]
    for bad in ({"name": 5}, {"name": "x" * 61}, {"iracing_id": -1}, {"iracing_id": "abc"}, {"id": 1}):
        with pytest.raises(SettingsError):
            validate({"profile": bad})
