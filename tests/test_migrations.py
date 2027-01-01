"""Einstellungsdatei: Version, Umstellung alter Dateien, Sicherungskopien und beschädigte Dateien."""

import json

import pytest

from myraceengineer.migrations import STEPS, VERSION, file_version, migrate
from myraceengineer.settings import CALLOUT_KINDS, DEFAULTS, SettingsStore, validate

# So sah eine Datei bis Version 9 aus
V9 = {"voice": {"driver": "Ada", "callouts": ["laps", "gaps"]}, "garage61": {"token": "geheim-1234"},
      "mode": {"active": "race", "qualifying_callouts": ["laps"], "race_callouts": ["fuel", "pit"], "coaching_callouts": [],
               "callouts_version": 9}}


def write(tmp_path, data):
    path = tmp_path / "settings.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def names(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir())


def test_version_9_moves_all_callouts_into_one_section(tmp_path, capsys):
    path = write(tmp_path, V9)
    before = path.read_bytes()
    data = SettingsStore(path).get()
    assert data["callouts"] == {"training": ["laps", "gaps", "asetek", "session", "team", "setup"], "qualifying": ["laps", "asetek", "session", "team"], "race": ["fuel", "pit", "asetek", "session", "start", "stints", "team"],
                                "coaching": ["asetek", "session", "team", "setup"]}
    assert data["mode"] == {"coaching": False} and data["voice"]["driver"] == "Ada" and data["garage61"]["token"] == "geheim-1234"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert list(saved)[0] == "version" and saved.pop("version") == VERSION and saved == data  # gleich umgestellt gespeichert
    assert (tmp_path / "settings.v9.json").read_bytes() == before
    assert "von Version 9 auf" in capsys.readouterr().out
    assert SettingsStore(path).get() == data and names(tmp_path) == ["settings.json", "settings.v9.json"]  # nur einmal
    assert "Einstellungen" not in capsys.readouterr().out


@pytest.mark.parametrize("before, coaching", [("coaching", True), ("auto", False), ("race", False), (None, False), (7, False)])
def test_only_coaching_is_left_of_the_mode(tmp_path, before, coaching):
    path = write(tmp_path, {"version": 18, "mode": {} if before is None else {"active": before}})
    assert SettingsStore(path).get()["mode"] == {"coaching": coaching}


@pytest.mark.parametrize("version", range(VERSION))
def test_every_old_version_becomes_valid(tmp_path, version):
    old = {"voice": {"callouts": ["laps"]}, "mode": {"race_callouts": ["laps"], "coaching_callouts": ["laps"]}}
    if version >= 10:  # seitdem stehen die Ansagen zusammen
        old = {"version": version, "mode": {}, "callouts": {"training": ["laps"], "race": ["laps"], "coaching": ["laps"]}}
    elif version:
        old["mode"]["callouts_version"] = version
    assert file_version(old) == version and migrate(old) == version
    assert validate(old)["callouts"]["race"] and "version" not in old and "callouts_version" not in old["mode"]


@pytest.mark.parametrize("version", range(VERSION + 1))
def test_steps_cope_with_missing_and_wrong_values(version):
    for raw in ({}, {"voice": 1, "mode": [], "engineer": None}, {"voice": {"callouts": 3}, "mode": {"race_callouts": None}}):
        migrate({**raw, "version": version})


def test_new_file_carries_the_version_and_is_easy_to_read(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert "version" not in store.get() and not path.exists()
    store.update({"engineer": {"contact_texts": ['Hey "{name}", [das] war {nummer}!']}, "friends": {"list": [{"iracing_name": "Ödön Å"}]}})
    text = path.read_text(encoding="utf-8")
    assert json.loads(text) == {"version": VERSION, **store.get()}
    assert text.startswith(f'{{\n  "version": {VERSION},\n') and '"minutes": [30, 15, 10, 5, 2],\n' in text and "Ödön Å" in text
    assert SettingsStore(path).get() == store.get()


def test_one_bad_value_does_not_cost_the_rest(tmp_path, capsys):
    path = write(tmp_path, {"version": VERSION, "voice": {"driver": "Ada", "volume": 900}, "garage61": {"token": "geheim-1234"},
                            "engineer": {"ask_button": 7, "sectors": 5, "corner_tips": "x"}, "spotter": "an", "quatsch": {}})
    before = path.read_bytes()
    data = SettingsStore(path).get()
    assert data["voice"] == {**DEFAULTS["voice"], "driver": "Ada"} and data["garage61"]["token"] == "geheim-1234"
    assert data["engineer"] == {**DEFAULTS["engineer"], "sectors": 5} and data["spotter"] == DEFAULTS["spotter"]
    out = capsys.readouterr().out
    assert all(x in out for x in ("voice.volume", "engineer.ask_button", "engineer.corner_tips", "spotter", "quatsch"))
    assert "geheim" not in out
    copy, = [p for p in tmp_path.iterdir() if ".defekt-" in p.name]
    assert copy.read_bytes() == before


def test_unknown_callout_kind_does_not_cost_the_selection(tmp_path, capsys):
    path = write(tmp_path, {"version": VERSION, "callouts": {"training": ["laps"], "race": ["fuel", "neu", 7, "laps"], "anders": ["laps"]}})
    data = SettingsStore(path).get()["callouts"]
    assert data == {**DEFAULTS["callouts"], "training": ["laps"], "race": ["laps", "fuel"]}
    out = capsys.readouterr().out
    assert "callouts.race: neu, callouts.race: 7, callouts.anders ungültig" in out
    assert len(SettingsStore(path).backups()) == 1  # beim nächsten Start ist nichts mehr zu melden
    assert SettingsStore(path).get()["callouts"] == data and not capsys.readouterr().out


def test_unknown_muted_kind_does_not_cost_the_others(tmp_path):
    path = write(tmp_path, {"version": VERSION, "engineer": {"muted": ["fuel", "neu"], "sectors": 5}})
    data = SettingsStore(path).get()["engineer"]
    assert data["muted"] == ["fuel"] and data["sectors"] == 5


def test_unknown_field_of_a_friend_does_not_cost_the_list(tmp_path, capsys):
    friends = [{"iracing_name": "Ada Beispiel", "nickname": "Ada", "neu": "x"}, {"iracing_name": "Bo Muster", "neu": "y"}]
    path = write(tmp_path, {"version": VERSION, "friends": {"list": friends}})
    data = SettingsStore(path).get()["friends"]["list"]
    assert [(f["iracing_name"], f["nickname"]) for f in data] == [("Ada Beispiel", "Ada"), ("Bo Muster", "")]
    out = capsys.readouterr().out
    assert "friends.list: neu ungültig" in out and "Beispiel" not in out


def test_values_that_only_work_together_survive_a_bad_neighbour(tmp_path):
    path = write(tmp_path, {"version": VERSION, "garage61": {"drivers": "team", "team": "mein-team", "lap_id": "abc", "lap_time": 88.5,
                                                              "reference": "quatsch"}})
    data = SettingsStore(path).get()["garage61"]
    assert (data["drivers"], data["team"], data["lap_id"], data["lap_time"], data["reference"]) == ("team", "mein-team", "abc", 88.5, "own")


@pytest.mark.parametrize("text", ["{kaputt", "[1, 2]", ""])
def test_unreadable_file_is_kept_as_a_copy(tmp_path, text):
    path = write(tmp_path, text)
    store = SettingsStore(path)
    assert store.get() == DEFAULTS
    store.update({"voice": {"rate": 3}})
    copy, = store.backups()
    assert copy.read_text(encoding="utf-8") == text


def test_file_from_a_newer_app_keeps_what_is_known(tmp_path, capsys):
    path = write(tmp_path, {"version": VERSION + 3, "voice": {"driver": "Ada", "echo": True}, "neu": {"a": 1}})
    assert SettingsStore(path).get()["voice"]["driver"] == "Ada"
    assert "neueren Version" in capsys.readouterr().out and len(SettingsStore(path).backups()) == 1


def test_only_own_copies_count_as_backups(tmp_path):
    path = write(tmp_path, V9)
    for name in ("settings.alt.json", "settings.v9.json.txt", "settings.tmp"):
        (tmp_path / name).write_text("x")
    assert [p.name for p in SettingsStore(path).backups()] == ["settings.v9.json"]


def test_steps_and_kinds():
    assert VERSION == len(STEPS) >= 10
    assert set(DEFAULTS["callouts"]) == {"training", "qualifying", "race", "coaching"}
    assert all(set(kinds) <= set(CALLOUT_KINDS) for kinds in DEFAULTS["callouts"].values())


def test_preset_callout_becomes_a_choice_per_mode():
    old = {"version": 10, "asetek": {"enabled": True}, "callouts": {"training": ["laps"], "race": []}}
    migrate(old)
    new = validate(old)["callouts"]
    assert new["training"] == ["laps", "asetek", "session", "team", "setup"] and new["race"] == ["asetek", "session", "start", "stints", "team"] and "asetek" in new["coaching"]
    off = {"version": 10, "asetek": {"announce": False}, "callouts": {"training": ["laps"]}}
    migrate(off)
    assert "announce" not in off["asetek"]
    new = validate(off)["callouts"]
    assert new["training"] == ["laps", "session", "team", "setup"] and not any("asetek" in kinds for kinds in new.values()) and "pit" in new["race"]


def test_band_switches_become_a_choice_per_mode():
    old = {"version": 11, "alerts": {"penalty": True, "flags": False, "fuel": True, "limit": False, "penalty_s": 20}}
    migrate(old)
    new = validate(old)["alerts"]
    assert new["race"] == new["coaching"] == ["penalty", "lapped", "faster_class", "damage", "tyres", "fuel"]
    assert new["training"] == new["qualifying"] == ["faster_class", "damage", "tyres", "fuel"] and new["penalty_s"] == 20
    same = {"version": 11, "alerts": {"penalty": True, "fuel_laps": 2.0}}
    migrate(same)
    assert validate(same)["alerts"] == {**DEFAULTS["alerts"], "fuel_laps": 2.0}


def test_session_end_is_on_for_everyone():
    old = {"version": 12, "callouts": {"training": ["laps"], "race": []}}
    migrate(old)
    new = validate(old)["callouts"]
    assert new["training"] == ["laps", "session", "team", "setup"] and new["race"] == ["session", "start", "stints", "team"] and "session" in new["qualifying"]


def test_race_start_is_on_in_races_only():
    old = {"version": 13, "callouts": {"training": ["laps"], "race": ["laps"]}}
    migrate(old)
    new = validate(old)["callouts"]
    assert new["race"] == ["laps", "start", "stints", "team"] and not any("start" in new[m] for m in ("training", "qualifying", "coaching"))


def test_stint_plan_is_on_in_races_only():
    old = {"version": 14, "callouts": {"training": ["laps"], "race": ["laps", "start"]}}
    migrate(old)
    new = validate(old)["callouts"]
    assert new["race"] == ["laps", "start", "stints", "team"] and not any("stints" in new[m] for m in ("training", "qualifying", "coaching"))


def test_team_messages_are_on_for_everyone():
    old = {"version": 15, "callouts": {"training": [], "race": ["laps"]}}
    migrate(old)
    new = validate(old)["callouts"]
    assert new["training"] == ["team", "setup"] and new["race"] == ["laps", "team"] and all("team" in kinds for kinds in new.values())


def test_setup_assistant_speaks_in_practice_and_coaching():
    old = {"version": 17, "callouts": {"training": ["laps"], "qualifying": ["laps"], "race": ["laps"], "coaching": []}}
    migrate(old)
    assert {mode for mode, kinds in validate(old)["callouts"].items() if "setup" in kinds} == {"training", "coaching"}
