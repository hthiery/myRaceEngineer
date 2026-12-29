import json

import pytest

from myraceengineer import friends
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.speaker import CallbackSpeaker
from test_rivals import call, live_setup


def friend(name="", uid=0, team=False, nickname="", garage61="", callouts=True, discord="", discord_id=""):
    return {"nickname": nickname, "iracing_name": name, "iracing_id": uid, "garage61": garage61, "team": team, "teams": [], "callouts": callouts,
            "discord": discord, "discord_id": discord_id}


def driver(name, uid, idx=1):
    return {"idx": idx, "user_id": uid, "name": name}


def test_id_wins_over_name():
    ana, ben = friend("Ana Alt", 11), friend("Ben Beispiel")
    assert friends.find([ana, ben], driver("Ana Neu", 11)) is ana
    assert friends.find([ana, ben], driver("  ben  BEISPIEL", 12)) is ben
    assert friends.find([ana, ben], driver("Ana Alt", 99)) is None  # Namensvetter
    assert friends.find([ana, ben], driver("Ben", 12)) is None  # nur der volle Name
    assert friends.find([friend(uid=7)], driver("", None)) is None


def test_add_only_once():
    known = friends.add([], driver("Ana  Muster", 11))
    assert known == [friend("Ana Muster", 11)]
    assert friends.add(known, driver("Ana Muster", 11)) is known
    assert friends.add([], driver("KI", -1)) == [friend("KI", 0)]


def test_learn_fills_in_what_is_certain():
    known = [friend("Ana", team=True, nickname="Ani", garage61="ana-m"), friend("Max"), friend("", 33)]
    session = [driver("Ana", 11), driver("Max", 21), driver("Max", 22), driver("Cem", 33)]
    assert friends.learn(known, session) == [friend("Ana", 11, True, "Ani", "ana-m"), friend("Max"), friend("Cem", 33)]
    assert friends.learn(known, []) == known
    both = [friend("Ana"), friend("Ana", 11)]  # keine doppelte ID
    validate({"friends": {"list": friends.learn(both, session)}})
    assert friends.learn(both, session) == both


@pytest.mark.parametrize("bad", [
    "Ana", [7], [{"name": "Ana"}], [friend()], [friend("x" * 61)], [friend("A\nB")], [friend("Ana", -1)], [friend("Ana", None)],
    [friend("Ana", True)], [friend("Ana", team=1)], [friend("Ana"), friend("ana ")], [friend("Ana", 5), friend("Ben", 5)],
    [friend(f"F{i}") for i in range(61)], [friend("Ana", nickname="x" * 31)], [friend("Ana", nickname=7)], [friend(nickname="Ani")],
    [friend("Ana", garage61="../me")], [friend("Ana", garage61=None)], [friend("Ana", callouts="ja")], [friend("Ana", discord=7)], [friend("Ana", discord="x" * 61)],
    [friend("Ana", discord="a", discord_id=5)], [friend("Ana", discord="a", discord_id="12x")],
])
def test_settings_reject(bad):
    with pytest.raises(SettingsError):
        validate({"friends": {"list": bad}})


def test_settings_are_stored(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"friends": {"list": [{"iracing_name": " Ana  Muster "}, friend("Max", 1), friend("Max", 2, True, " Mäxchen  2 ")]}})
    expected = [friend("Ana Muster"), friend("Max", 1), friend("Max", 2, True, "Mäxchen 2")]
    assert SettingsStore(tmp_path / "settings.json").get()["friends"]["list"] == expected


def test_controller_learns_ids_once(tmp_path):
    session, ctl = live_setup(tmp_path)
    ctl.store.update({"friends": {"list": [friend("Ana"), friend("Ich")]}})
    changes = []
    ctl.store.subscribe(lambda old, new: changes.append(new))
    ctl.learn_friends()
    ctl.learn_friends()
    assert ctl.store.get()["friends"]["list"] == [friend("Ana", 11), friend("Ich")] and len(changes) == 1


def test_api_marks_and_adds(tmp_path):
    from myraceengineer.dashboard import DashboardServer

    session, ctl = live_setup(tmp_path)
    srv = DashboardServer(tmp_path / "sessions", port=0, settings=ctl.store, live_access=lambda: (session, ctl))
    srv.start()

    def rows():
        body = call(srv, "/api/rivals")[1]
        assert "user_id" not in json.dumps(body)
        return {r["name"]: r for r in body["drivers"]}
    try:
        assert rows()["Ana"]["friend"] is None and "friend" not in rows()["Ich"]
        assert call(srv, "/api/rivals/friend", {"idx": 1})[0] == 200
        assert ctl.store.get()["friends"]["list"] == [friend("Ana", 11)] and rows()["Ana"]["friend"] == "friend"
        ctl.store.update({"friends": {"list": [friend("Ana", 11, True, "Ani")]}})
        assert rows()["Ana"]["friend"] == "team" and rows()["Ana"]["nickname"] == "Ani"
        assert call(srv, "/api/rivals/friend", {"idx": 0})[0] == 404  # du selbst
        assert call(srv, "/api/rivals/friend", {"idx": 9})[0] == 404
        assert call(srv, "/api/rivals/friend", {"idx": None})[0] == 400
    finally:
        srv.stop()


def test_discord_people_are_found_by_id_or_any_of_their_names():
    ana, ben = friend("Ana", discord="AnaRacing", discord_id="5"), friend("Ben", discord="benni")
    assert friends.find_discord([ana, ben], "5", ["Neuer Name"]) is ana
    assert friends.find_discord([ana, ben], "9", ["[TSR] Ben", "Ben B.", "Benni"]) is ben
    assert friends.find_discord([ana, ben], "6", ["AnaRacing"]) is None  # gleicher Name, andere Person
    assert friends.find_discord([friend("Cem")], "", [""]) is None


def test_discord_ids_are_learned_if_unambiguous():
    known = [friend("Ana", discord="ana"), friend("Ben", discord="ben"), friend("Cem"), friend("Dan", discord="dan", discord_id="4")]
    people = {"1": ["Ana", "ana_r"], "2": ["Ben"], "3": ["ben"], "4": ["Anders"], "5": ["dan"]}
    learned = friends.learn_discord(known, people)
    assert [f["discord_id"] for f in learned] == ["1", "", "", "4"]
    assert friends.learn_discord(learned, people) == learned and friends.learn_discord(known, {}) == known
    twice = [friend("Ana", discord="ana"), friend("Ana B", discord="ana_r")]
    assert [f["discord_id"] for f in friends.learn_discord(twice, people)] == ["1", ""]


def test_id_without_a_discord_name_is_dropped():
    [f] = validate({"friends": {"list": [friend("Ana", discord=" ", discord_id="5")]}})["friends"]["list"]
    assert f["discord"] == f["discord_id"] == ""
    [f] = validate({"friends": {"list": [{"iracing_name": "Ana"}]}})["friends"]["list"]  # Datei von früher
    assert f["discord"] == f["discord_id"] == ""


def voice(uid, nick, username):
    return {"user": {"id": uid, "username": username, "global_name": None}, "nick": nick, "voice_state": {}}


def test_discord_joins_are_announced_with_the_nickname(tmp_path):
    from myraceengineer import discord
    from myraceengineer.garage61 import Garage61Service
    from myraceengineer.runtime import Runtime
    from myraceengineer.voice.speaker import NullSpeaker

    store, heard = SettingsStore(tmp_path / "settings.json"), []
    store.update({"friends": {"list": [friend("Ana Muster", nickname="Ani", discord="ana_r"), friend("Ben Beispiel", discord="benni")]}})
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices")
    try:
        client = discord.Client.__new__(discord.Client)  # ohne Verbindung
        client.channel, client.members, client.user_id = {"id": "1", "name": "Box"}, {}, "0"
        engineer = type("E", (), {"on_discord": lambda self, events: heard.extend((e.kind, e.name) for e in events)})()
        rt._live = (None, type("C", (), {"engineer": engineer})())

        def happens(event, data):
            events = client._handle({"evt": event, "data": data})
            rt.discord._set("ok", client=client)
            rt.discord._meet(client)
            rt._on_discord(events)

        happens("VOICE_STATE_CREATE", voice("0", "Ich", "ich"))
        happens("VOICE_STATE_CREATE", voice("1", "[TSR] Ana | 44", "ana_r"))
        assert store.get()["friends"]["list"][0]["discord_id"] == "1"  # ab jetzt zählt die ID
        happens("VOICE_STATE_CREATE", voice("2", "Benni", "bb"))
        happens("VOICE_STATE_CREATE", voice("3", "Fremd", "fremd"))
        happens("VOICE_STATE_UPDATE", voice("1", "Umbenannt", "anders"))
        happens("VOICE_STATE_DELETE", voice("1", "Umbenannt", "anders"))
        assert heard == [("joined", "Ani"), ("joined", "Ben"), ("joined", "Fremd"), ("left", "Ani")]
        assert rt.discord.people() == [{"id": "2", "name": "Benni"}, {"id": "3", "name": "Fremd"}, {"id": "1", "name": "Umbenannt"}]
        assert all(m.keys() == {"name", "avatar", "speaking", "muted", "me"} for m in rt.discord.status()["members"])
    finally:
        rt._live = None
        rt.close()


def test_session_view_and_callout_before_driving(tmp_path):
    """Session verbunden, niemand im Auto: Restzeit, Fahrer und die Ansage zu Freunden gibt es schon."""
    class Garage:
        idle = rivals = None

        def session_info(self):
            return SessionInfo("Ring", "Auto", 4000.0, "Practice")

        def briefing_info(self):
            return {"session_type": "Practice", "time": 1.0, "time_remain": 600.0, "laps_remain": None, "weather": {}}

        def samples(self):
            for late in (False, False, True):
                drivers = [("Ich", 1), ("Ana Muster", 11), *([("Ben Beispiel", 12)] if late else [])]
                self.rivals.set_drivers([{"idx": i, "user_id": uid, "name": name, "me": not i, "best": None} for i, (name, uid) in enumerate(drivers)])
                self.idle()
            return iter(())

    store = SettingsStore(None)
    store.update({"friends": {"list": [friend("Ana Muster", 11, nickname="Ani"), friend("Ben Beispiel")]}})
    rt = Runtime(store, lambda v: CallbackSpeaker(lambda *a: None), Garage61Service(lambda: "", cache_dir=tmp_path / "g"), tmp_path / "s", tmp_path / "v", record=False)
    try:
        source = Garage()
        rt.begin(source)
        assert list(rt.feed(source)) == []
        state = rt.snapshot()
        assert not state["connected"] and state["track"] == "Ring" and state["session_time_remain"] == 600.0
        said = [c["text"] for c in state["callouts"] if c["kind"] == "friends"]
        assert said == ["Ben ist in der Session.", "Ani ist in der Session."]  # neueste zuerst, jeder nur einmal
        assert store.get()["friends"]["list"][1]["iracing_id"] == 12
    finally:
        rt.close()
