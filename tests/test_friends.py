import json

import pytest

from myraceengineer import friends
from myraceengineer.settings import SettingsError, SettingsStore, validate
from test_rivals import call, live_setup


def friend(name="", uid=0, team=False, nickname="", garage61="", callouts=True):
    return {"nickname": nickname, "iracing_name": name, "iracing_id": uid, "garage61": garage61, "team": team, "callouts": callouts}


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
    [friend("Ana", garage61="../me")], [friend("Ana", garage61=None)], [friend("Ana", callouts="ja")],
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
