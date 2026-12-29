import json

import pytest

from myraceengineer import teams
from myraceengineer.migrations import migrate
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate

GT3, LMP = {"drivers": ["Ana Beispiel"], "stops": 3}, {"drivers": ["Tim Keller"], "stint_minutes": 45}
ANA, TIM = {"iracing_name": "Ana Beispiel", "team": True}, {"iracing_name": "Tim Keller", "team": True}


def friends(**values):
    return validate({"friends": values})["friends"]


def test_friends_belong_to_teams():
    got = friends(teams=[" GT3  Team ", "LMP2", "lmp2", ""], list=[{**ANA, "teams": ["gt3 team", "LMP2"]}, TIM, {"iracing_name": "Ingo R", "teams": ["LMP2"]}])
    assert got["teams"] == ["GT3 Team", "LMP2"]
    assert [f["teams"] for f in got["list"]] == [["GT3 Team", "LMP2"], [], []]  # ohne Team-Haken gehört niemand dazu


def test_a_team_in_use_always_exists():
    assert friends(list=[{**ANA, "teams": ["LMP2"]}])["teams"] == ["LMP2"]


@pytest.mark.parametrize("bad", [{"teams": "GT3"}, {"teams": [5]}, {"teams": ["x" * 41]}, {"teams": ["a\nb"]}, {"teams": [str(i) for i in range(21)]},
                                 {"list": [{**ANA, "teams": "GT3"}]}, {"list": [{**ANA, "teams": [None]}]}])
def test_unusable_teams_are_refused(bad):
    with pytest.raises(SettingsError):
        friends(**bad)


def test_teams_survive_a_restart_and_older_files(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.update({"friends": {"teams": ["GT3", "Leer"], "list": [{**ANA, "teams": ["GT3"]}]}, "stints": {"for_team": "GT3"}})
    again = SettingsStore(path).get()
    assert again["friends"]["teams"] == ["GT3", "Leer"] and again["friends"]["list"][0]["teams"] == ["GT3"] and again["stints"]["for_team"] == "GT3"
    assert friends(list=[TIM])["list"][0]["teams"] == []  # aus der Zeit davor


def two_teams(path=None):
    store = SettingsStore(path)
    store.update(teams.edit({"friends": {"teams": ["GT3 Team", "LMP2"], "list": [{**ANA, "teams": ["GT3 Team"]}, {**TIM, "teams": ["LMP2"]}]},
                             "teams": {"active": "GT3 Team", "plans": {"GT3 Team": GT3, "LMP2": LMP}}}, store.get()))
    return store


def edit(store, **asked):
    names = asked.pop("names", None)
    body = {"teams": asked, **({"friends": {"teams": names, "list": []}} if names is not None else {})}
    return store.update(teams.edit(body, store.get()))


def test_every_team_has_its_own_plan(tmp_path):
    path = tmp_path / "settings.json"
    s = two_teams(path).get()
    assert s["stints"]["drivers"] == ["Ana Beispiel"] and s["stints"]["for_team"] == "GT3 Team" and s["team"]["name"] == "gt3-team"
    assert s["teams"]["plans"]["LMP2"]["drivers"] == ["Tim Keller"] and s["teams"]["plans"]["LMP2"]["for_team"] == "LMP2"
    assert s["stints"]["changed"] and s["teams"]["plans"]["LMP2"]["changed"]
    assert SettingsStore(path).get() == s


def test_switching_the_active_team_swaps_plan_and_topic():
    store = two_teams()
    before = store.get()
    s = edit(store, active="LMP2")
    assert s["stints"] == before["teams"]["plans"]["LMP2"] and s["teams"] == {"active": "LMP2", "plans": {"GT3 Team": before["stints"]}} and s["team"]["name"] == "lmp2"
    assert edit(store, active="GT3 Team") == before


def test_only_the_changed_plan_gets_a_new_stamp():
    store = two_teams()
    before = store.get()
    s = edit(store, plans={"LMP2": {"stops": 2}, "GT3 Team": {"enabled": True, "window_laps": 4}})
    assert s["stints"] == {**before["stints"], "enabled": True, "window_laps": 4}  # stellt jeder selbst ein
    assert s["teams"]["plans"]["LMP2"]["stops"] == 2 and s["teams"]["plans"]["LMP2"]["changed"] > before["teams"]["plans"]["LMP2"]["changed"]


def test_renamed_teams_keep_their_plans_and_new_ones_start_empty():
    store = two_teams()
    s = edit(store, names=["LMP2", "GT3 Team", "Neu"], active="LMP2", was={"LMP2": "GT3 Team", "GT3 Team": "LMP2", "Neu": None})  # Namen getauscht
    assert s["teams"]["active"] == "LMP2" and s["stints"]["drivers"] == ["Ana Beispiel"] and s["stints"]["for_team"] == "LMP2"
    assert s["teams"]["plans"]["GT3 Team"]["drivers"] == ["Tim Keller"]
    assert s["teams"]["plans"]["Neu"] == {**DEFAULTS["stints"], "for_team": "Neu"}
    s = edit(store, names=["LMP2"], active="LMP2", was={"LMP2": None})  # gelöscht und unter demselben Namen neu angelegt
    assert s["stints"]["drivers"] == [] and s["teams"]["plans"] == {}


def test_without_the_active_team_another_takes_over():
    store = two_teams()
    s = edit(store, names=["LMP2"])
    assert s["teams"]["active"] == "LMP2" and s["stints"]["drivers"] == ["Tim Keller"] and s["team"]["name"] == "lmp2"
    s = edit(store, names=[])
    assert s["teams"] == {"active": "", "plans": {}} and s["stints"] == DEFAULTS["stints"] and s["team"]["name"] == ""


@pytest.mark.parametrize("was", [{}, {"was": {"GT3 Team": ""}}])
def test_the_first_team_takes_the_plan_from_before(was):
    store = SettingsStore(None)
    store.update({"stints": GT3})
    assert edit(store, names=["GT3 Team"], active="GT3 Team", **was)["stints"]["drivers"] == ["Ana Beispiel"]


def test_an_older_page_changes_the_active_team():
    store = two_teams()
    s = store.update(teams.edit({"stints": {"stops": 9}}, store.get()))
    assert s["stints"]["stops"] == 9 and s["teams"]["plans"]["LMP2"]["stops"] == 0


@pytest.mark.parametrize("asked", [{"plans": {"Fremd": {}}}, {"plans": {"LMP2": 3}}, {"plans": {"LMP2": {"quatsch": 1}}}, {"plans": []}, {"was": 5}])
def test_unusable_changes_are_refused(asked):
    store = two_teams()
    with pytest.raises(SettingsError):
        edit(store, **asked)


def test_a_damaged_plan_does_not_cost_the_teams(tmp_path):
    path = tmp_path / "settings.json"
    two_teams(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["teams"]["plans"] |= {"LMP2": {**raw["teams"]["plans"]["LMP2"], "quatsch": 1}, "Weg": {}, "Kaputt": 3}
    path.write_text(json.dumps(raw), encoding="utf-8")
    s = SettingsStore(path).get()
    assert s["teams"]["active"] == "GT3 Team" and list(s["teams"]["plans"]) == ["LMP2"] and s["teams"]["plans"]["LMP2"]["drivers"] == ["Tim Keller"]


@pytest.mark.parametrize("old, names, active, member", [
    ({"friends": {"teams": ["GT3 Team", "LMP2"], "list": [{**TIM, "teams": ["LMP2"]}]}, "stints": {**GT3, "for_team": "LMP2"}}, ["GT3 Team", "LMP2"], "LMP2", ["LMP2"]),
    ({"friends": {"teams": ["GT3 Team", "LMP2"], "list": [TIM]}, "team": {"enabled": True, "name": "gt3-team"}, "stints": {"for_team": "LMP2"}}, ["GT3 Team", "LMP2"], "GT3 Team", ["GT3 Team"]),
    ({"friends": {"list": [TIM]}, "team": {"enabled": True, "name": "wir_drei"}, "stints": GT3}, ["wir_drei"], "wir_drei", ["wir_drei"]),
    ({"friends": {"list": [TIM]}}, ["Team"], "Team", ["Team"]),
    ({"friends": {"list": [{"iracing_name": "Ina"}]}, "stints": GT3}, ["Team"], "Team", []),
    ({"friends": {"list": [{"iracing_name": "Ina"}]}}, [], "", []),
])
def test_older_files_get_a_team_for_plan_and_members(tmp_path, old, names, active, member):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"version": 16, **old}), encoding="utf-8")
    s = SettingsStore(path).get()
    assert s["friends"]["teams"] == names and s["teams"]["active"] == active
    assert s["friends"]["list"][0]["teams"] == member and s["stints"]["drivers"] == old.get("stints", {}).get("drivers", [])
    assert s["team"]["name"] == old.get("team", {}).get("name", {"LMP2": "lmp2", "Team": "team"}.get(active, ""))


@pytest.mark.parametrize("junk", [{"friends": {"teams": 3, "list": [5, {"team": True, "teams": "x"}]}}, {"friends": {"teams": [None, "A"]}, "team": {"name": 7}, "stints": {"for_team": []}}])
def test_the_step_copes_with_junk(junk):
    migrate({"version": 16, **junk})
