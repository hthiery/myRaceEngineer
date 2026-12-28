import pytest

from myraceengineer.settings import SettingsError, SettingsStore, validate

ANA, TIM = {"iracing_name": "Ana Beispiel", "team": True}, {"iracing_name": "Tim Keller", "team": True}


def friends(**values):
    return validate({"friends": values})["friends"]


def test_friends_belong_to_teams():
    got = friends(teams=[" GT3  Team ", "LMP2", "lmp2", ""], list=[{**ANA, "teams": ["gt3 team", "LMP2"]}, TIM, {"iracing_name": "Ingo R", "teams": ["LMP2"]}])
    assert got["teams"] == ["GT3 Team", "LMP2"]
    assert [f["teams"] for f in got["list"]] == [["GT3 Team", "LMP2"], [], []]  # ohne Team-Haken gehört niemand dazu


def test_a_team_in_use_always_exists():
    assert friends(list=[{**ANA, "teams": ["LMP2"]}])["teams"] == ["LMP2"]


@pytest.mark.parametrize("bad", [{"teams": "GT3"}, {"teams": [5]}, {"teams": ["x" * 31]}, {"teams": ["a\nb"]}, {"teams": [str(i) for i in range(13)]},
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
