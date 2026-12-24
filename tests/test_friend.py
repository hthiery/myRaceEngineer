from types import SimpleNamespace

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.friend import FriendGroup, FriendHistory, FriendWatcher, matches, watched
from myraceengineer.gaps import CarState
from myraceengineer.garage61 import Garage61Service, driver_name, full_name
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.voice.speaker import CallbackSpeaker


def _cars(friend_pct=0.6, position=4, **friend):
    me = CarState(idx=0, number="1", name="Ich", lap=3, pct=0.5, class_position=5)
    other = CarState(idx=1, number="2", name="Max Muster2", lap=3, pct=friend_pct, class_position=position, **friend)
    return [me, other]


def _rows(best=None, last=None):
    return [{"idx": 0, "me": True, "name": "Ich", "best": None, "last": None},
            {"idx": 1, "me": False, "name": "Max Muster2", "car": "GT3", "best": best, "last": last}]


def test_matches_name():
    assert matches("max", "Max Muster2") and matches("Max Muster", "Max Muster")
    assert not matches("Max", "Maximilian Muster") and not matches("", "Max")


def test_events(tmp_path):
    watcher = FriendWatcher()
    watcher.history, watcher.track = FriendHistory(tmp_path / "friend_times.json"), "Ring|"

    def step(t, cars, rows):
        return watcher.update(t, "Max", cars, 0, rows, 100.0, True)

    here = step(0, _cars(), _rows())
    assert here[0]["kind"] == "here" and here[0]["position"] == 4 and round(here[0]["gap"]) == 10
    lap = step(1, _cars(), _rows(best=90.0, last=90.0))
    assert [(e["kind"], e["time"], e["best"]) for e in lap] == [("lap", 90.0, True)]
    assert step(2, _cars(on_pit_road=True), _rows(90.0, 90.0)) == [{"kind": "pit_in"}]
    assert step(3, _cars(), _rows(90.0, 90.0)) == [{"kind": "pit_out"}]
    assert step(4, _cars(off_track=True), _rows(90.0, 90.0)) == [{"kind": "off"}]
    changes = [step(5 + i, _cars(position=3), _rows(90.0, 90.0)) for i in range(3)]
    assert changes == [[], [], [{"kind": "up", "position": 3}]]
    assert step(30, _cars()[:1], _rows(90.0, 90.0)) == [{"kind": "gone"}]
    assert step(31, _cars(position=3), _rows(90.0, 90.0)) == [{"kind": "back"}]
    assert FriendHistory(tmp_path / "friend_times.json").times("max", "Ring|")[0]["lap_time"] == 90.0


def test_new_session_starts_the_clock_again():
    watcher = FriendWatcher()

    def step(t, cars, race):
        return [e["kind"] for e in watcher.update(t, "Max", cars, 0, _rows(), 100.0, race)]

    assert step(3000, _cars(), False) == ["here"]
    assert step(3001, _cars(off_track=True), False) == ["off"]
    assert step(5, _cars(off_track=True), True) == ["off"]  # Rennen: die Sessionzeit beginnt bei 0
    assert step(6, _cars()[:1], True) == [] and step(16, _cars()[:1], True) == ["gone"]


def test_view_is_empty_after_he_left_the_session():
    watcher = FriendWatcher()
    watcher.update(0, "Max", _cars(), 0, _rows(), 100.0, True)
    assert watcher.view["name"] == "Max"
    watcher.update(1, "Max", _cars()[:1], 0, _rows()[:1], 100.0, True)
    assert watcher.view is None


def test_without_name_or_driver():
    watcher = FriendWatcher()
    assert watcher.update(0, "", _cars(), 0, _rows(), 100.0, True) == []
    assert watcher.update(0, "Erika", _cars(), 0, _rows(), 100.0, True) == []


def test_callouts():
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)), lang="de")
    engineer.configure(varied=False)
    engineer.on_friend_history("Max Muster", None, [])
    engineer.on_friend("Max Muster", [{"kind": "lap", "time": 90.0, "best": True, "position": 4, "gap": -3.2, "laps": 0}])
    assert said[0] == "Zu Max habe ich auf dieser Strecke noch keine Zeiten."
    assert said[1] == "Max fährt 1 Minute 30,0, seine Bestzeit. Platz 4. 3,2 Sekunden hinter dir."


def test_setting_and_migration(tmp_path):
    assert validate({"friend": {"name": "  Max   Muster "}})["friend"]["name"] == "Max Muster"
    assert validate({"friend": {"name": "Muster, Max_1 (GER)"}})["friend"]["name"] == "Muster, Max_1 (GER)"  # aus Garage61
    for bad in ("Max\nMuster", "x" * 61):
        with pytest.raises(SettingsError):
            validate({"friend": {"name": bad}})
    path = tmp_path / "settings.json"
    path.write_text('{"mode": {"race_callouts": ["laps"], "callouts_version": 6}}', encoding="utf-8")
    assert SettingsStore(path).get()["mode"]["race_callouts"] == ["laps", "friend"]


def test_garage61_nickname_is_found_by_full_name():
    item = {"driver": {"nickName": "mm", "firstName": "Max", "lastName": "Muster"}}
    assert not matches("Max Muster", driver_name(item)) and matches("Max Muster", full_name(item))


def test_whole_group_and_member_list():
    cfg = validate({"friend": {"members": ["Max Muster", " Eva  Test "]}})["friend"]
    assert watched(cfg) == ["Max Muster", "Eva Test"] and watched({"name": "Max", "members": []}) == ["Max"]
    group = FriendGroup()
    rows = [{"idx": 1, "name": "Max Muster"}, {"idx": 2, "name": "Eva Test"}]
    cars = [CarState(idx=0, number="1", name="Ich", lap=3, pct=0.5),
            CarState(idx=1, number="2", name="Max Muster", lap=3, pct=0.8),
            CarState(idx=2, number="3", name="Eva Test", lap=3, pct=0.52)]
    seen = group.update(1.0, watched(cfg), cars, 0, rows, 90.0, True)
    assert [n for n, _ in seen] == ["Max Muster", "Eva Test"] and group.view["name"] == "Eva"
    service = Garage61Service(lambda: "x")
    service.client = lambda: SimpleNamespace(me=lambda: {"slug": "ich"}, team=lambda slug: {"members": [
        {"slug": "ich", "firstName": "Ich", "lastName": "Selbst"}, {"slug": "m", "firstName": "Max", "lastName": "Muster"}]})
    assert service.team_members("gruppe") == {"members": ["Max Muster"]}


def test_switched_off_under_features_nobody_is_watched():
    from myraceengineer.controller import friend_cfg
    from myraceengineer.settings import validate

    on = validate({"friend": {"name": "Max"}})
    assert watched(friend_cfg(on)) == ["Max"]
    assert watched(friend_cfg(validate({"features": {"friend": False}}, on))) == []
