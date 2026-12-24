"""Seite "Funktionen": Hauptschalter je Funktion."""

import json
from importlib import resources

import pytest

from myraceengineer.settings import CALLOUT_KINDS, DEFAULTS, EXTRA_FEATURES, SettingsError, SettingsStore, callouts_for, validate


def test_switch_mutes_a_callout_in_every_mode_and_keeps_the_choice():
    settings = validate({"features": {"laps": False}})
    for mode in ("training", "coaching", "race"):
        assert "laps" not in callouts_for(mode, settings) and "flags" in callouts_for(mode, settings)
    assert "laps" in settings["mode"]["race_callouts"]
    assert "corners" in callouts_for("coaching", settings)


@pytest.mark.parametrize("bad", [{"laps": "ja"}, {"gibtsnicht": True}])
def test_invalid_switch(bad):
    with pytest.raises(SettingsError):
        validate({"features": bad})


def test_values_of_another_version_do_not_reset_everything(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"voice": {"driver": "Ada", "neu": 1}, "spaeter": {"x": 1}}), encoding="utf-8")
    settings = SettingsStore(path).get()
    assert settings["voice"]["driver"] == "Ada" and "spaeter" not in settings and "neu" not in settings["voice"]


def test_every_switch_has_a_label():
    static = resources.files("myraceengineer.dashboard").joinpath("static")
    page, texts = (static.joinpath(n).read_text(encoding="utf-8") for n in ("index.html", "i18n.js"))
    assert set(DEFAULTS["features"]) == {*CALLOUT_KINDS, *EXTRA_FEATURES} - {"corners"}
    for name in DEFAULTS["features"]:
        if name in EXTRA_FEATURES:
            assert texts.count(f'"feat.{name}":') == 2 and texts.count(f'"feat.{name}Hint":') == 2, name
        else:
            assert f'id="co-{name}"' in page, name
