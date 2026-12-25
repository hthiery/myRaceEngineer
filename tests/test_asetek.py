import sys

import pytest

from myraceengineer import asetek
from myraceengineer.asetek import judge, kind_of, preset_for
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.voice.speaker import CallbackSpeaker
from test_devtools import call, wait_for


def config(**changes):
    return validate({"asetek": {"enabled": True, "presets": {"gt": "GT3", "formula": "F1"}, **changes}})["asetek"]


@pytest.mark.parametrize("car, kind", [
    ("Lamborghini Temerario GT3", "gt"), ("Ferrari 488 GTE", "gt"), ("Porsche 911 RSR", "gt"), ("BMW M4 F82 GT4", "gt"),
    ("Mercedes-AMG W13 E Performance", "formula"), ("FIA F4", "formula"), ("INDYCAR Dallara IR18", "formula"),
    ("BMW M Hybrid V8", "prototype"), ("Cadillac V-Series.R GTP", "prototype"),
    ("Porsche 911 GT3 Cup (992)", "cup"), ("Mazda MX-5 Cup", "cup"),
    ("NASCAR Cup Series Next Gen Chevrolet Camaro ZL1", "oval"), ("Kia Optima", None), ("", None), (None, None)])
def test_kind_from_the_name(car, kind):
    assert kind_of(car) == kind


def test_judgement():
    car = "Lamborghini Temerario GT3"
    assert judge(DEFAULTS["asetek"], car) is None
    assert judge(config(), None)["state"] == "idle"
    assert judge(config(), "Kia Optima")["state"] == "unset"
    assert judge(config(), car)["state"] == "unconfirmed"
    wrong = judge(config(loaded="F1"), car)
    assert (wrong["state"], wrong["preset"], wrong["loaded"]) == ("mismatch", "GT3", "F1")
    assert judge(config(loaded="gt3"), car)["state"] == "ok"
    assert preset_for(config(cars={"lamborghini temerario gt3": "Lambo"}), car) == "Lambo"


@pytest.mark.parametrize("bad", [
    {"enabled": 1}, {"presets": {"rakete": "x"}}, {"presets": {"gt": 3}}, {"loaded": "x" * 41}, {"loaded": "a\nb"},
    {"cars": ["x"]}, {"cars": {str(i): "x" for i in range(41)}}])
def test_settings_are_checked(bad):
    with pytest.raises(SettingsError):
        validate({"asetek": bad})


def test_incomplete_entries_are_dropped():
    cfg = config(cars={" Kia Optima ": " Cup ", "": "x", "Ford GT": ""}, presets={"gt": " GT3 "})
    assert cfg["cars"] == {"Kia Optima": "Cup"} and cfg["presets"]["gt"] == "GT3" and cfg["presets"]["oval"] == ""


def test_detection(monkeypatch):
    monkeypatch.setattr(asetek, "_processes", lambda: ["RaceHub_Service.exe", "RaceHubWindowsService.exe"])
    assert asetek.racehub_running() is False  # nur der Dienst
    monkeypatch.setattr(asetek, "_processes", lambda: ["RaceHub\u2122.exe"])
    assert asetek.racehub_running() is True
    monkeypatch.setattr(asetek, "_devices", lambda: [r"\\?\HID#VID_2433&PID_F100&Col01#7"])
    assert asetek.wheelbase_connected() is False  # nur Pedale
    monkeypatch.setattr(asetek, "_devices", lambda: [r"\\?\HID#VID_2433&PID_F301#8"])
    assert asetek.wheelbase_connected() is True


def test_detection_on_the_real_system():
    names = asetek._processes() if sys.platform == "win32" else ["python"]
    assert any("python" in n.lower() for n in names)
    assert isinstance(asetek.wheelbase_connected(), bool if sys.platform == "win32" else type(None))


@pytest.fixture
def runtime(tmp_path):
    store, said = SettingsStore(None), []
    rt = Runtime(store, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)), Garage61Service(store, tmp_path / "g61"),
                 tmp_path / "sessions", tmp_path / "voices")
    rt.said = said
    yield rt
    rt.close()


def test_warning_until_confirmed(runtime):
    """Die Demo fährt einen GT3, bestätigt ist noch das Formel-Preset."""
    runtime.store.update({"asetek": {"enabled": True, "presets": {"gt": "GT3", "formula": "F1"}, "loaded": "F1"}})
    server = runtime.open_dashboard("127.0.0.1", 0)
    assert b'"state": "idle"' in call(server.url + "api/asetek")[1]
    runtime.demo.start(scenario="battle")
    wait_for(lambda: runtime.snapshot().get("connected"))
    assert "Achtung, Lenkrad steht noch auf F1. Für dieses Auto brauchst du GT3." in runtime.said
    assert runtime.snapshot()["asetek"]["state"] == "mismatch"
    assert call(server.url + "api/asetek", {"loaded": 5})[0] == 400 == call(server.url + "api/asetek", {"enabled": False})[0]
    status, body = call(server.url + "api/asetek", {"loaded": "GT3"})
    assert status == 200 and b'"state": "ok"' in body
    assert runtime.snapshot()["asetek"]["state"] == "ok" and runtime.store.get()["asetek"]["presets"]["formula"] == "F1"


@pytest.mark.parametrize("changes, words", [({"loaded": "GT3"}, None), ({"announce": False, "loaded": "F1"}, None),
                                            ({"enabled": False}, None), ({}, "Preset GT3")])
def test_silent_unless_needed(runtime, changes, words):
    runtime.store.update({"asetek": {"enabled": True, "presets": {"gt": "GT3"}, **changes}})
    runtime.demo.start(scenario="battle")
    wait_for(lambda: runtime.snapshot().get("connected"))
    assert any("GT3" in x for x in runtime.said) == bool(words) and (not words or any(words in x for x in runtime.said))
