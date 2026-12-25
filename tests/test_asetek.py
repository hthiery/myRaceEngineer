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
    assert "Für die Wheelbase wurde das falsche Setting für das Fahrzeug geladen. Bitte anpassen." in runtime.said
    assert runtime.snapshot()["asetek"]["state"] == "mismatch"
    assert call(server.url + "api/asetek", {"loaded": 5})[0] == 400 == call(server.url + "api/asetek", {"enabled": False})[0]
    status, body = call(server.url + "api/asetek", {"loaded": "GT3"})
    assert status == 200 and b'"state": "ok"' in body
    assert runtime.snapshot()["asetek"]["state"] == "ok" and runtime.store.get()["asetek"]["presets"]["formula"] == "F1"


def test_checked_before_getting_into_the_car(runtime):
    """Die Session steht, Messpunkte gibt es noch nicht."""
    from myraceengineer.telemetry.simulated import SimulatedSource

    runtime.store.update({"asetek": {"enabled": True, "presets": {"gt": "GT3"}, "loaded": "F1"}})
    server = runtime.open_dashboard("127.0.0.1", 0)
    runtime.begin(SimulatedSource(laps=1, realtime=False))
    assert not runtime.snapshot()["connected"]
    assert b'"state": "mismatch"' in call(server.url + "api/asetek")[1]
    runtime.end()
    assert b'"state": "idle"' in call(server.url + "api/asetek")[1]


def test_repeated_when_getting_into_the_car(runtime, monkeypatch):
    from types import SimpleNamespace

    from myraceengineer import controller, feed
    from myraceengineer.telemetry.simulated import SimulatedSource

    clock = [1000.0]
    fake_time = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(controller, "time", fake_time)
    monkeypatch.setattr(feed, "time", fake_time)
    runtime.store.update({"asetek": {"enabled": True, "presets": {"gt": "GT3"}, "loaded": "F1"}})
    source = SimulatedSource(laps=1, realtime=False)
    runtime.begin(source)
    count = lambda: sum("falsche Setting" in x for x in runtime.said)  # noqa: E731
    stream = runtime.feed(source)

    def drive(pause):
        clock[0] += pause
        next(stream)
        for _ in range(5):
            clock[0] += 1 / 60
            next(stream)

    drive(1.0)
    assert count() == 1  # gleich eingestiegen: nicht doppelt
    drive(60.0)
    assert count() == 2  # wieder eingestiegen, passt immer noch nicht
    runtime.store.update({"asetek": {"loaded": "GT3"}})
    drive(60.0)
    assert count() == 2


@pytest.mark.parametrize("changes, words", [({"loaded": "GT3"}, None), ({"loaded": "F1", "kinds": ["laps"]}, None),
                                            ({"enabled": False}, None), ({}, "Preset GT3")])
def test_silent_unless_needed(runtime, changes, words):
    changes = dict(changes)
    if kinds := changes.pop("kinds", None):
        runtime.store.update({"callouts": {m: kinds for m in ("training", "qualifying", "race", "coaching")}})
    runtime.store.update({"asetek": {"enabled": True, "presets": {"gt": "GT3"}, **changes}})
    runtime.demo.start(scenario="battle")
    wait_for(lambda: runtime.snapshot().get("connected"))
    assert any("Preset" in x or "Setting" in x for x in runtime.said) == bool(words) and (not words or any(words in x for x in runtime.said))


def test_waits_for_the_mode_until_the_session_type_is_known(runtime):
    """Automatik: Solange die Sessionart fehlt, gälte Training; angesagt wird erst im richtigen Modus."""
    from dataclasses import replace

    from myraceengineer.telemetry.simulated import SimulatedSource

    wrong = {"asetek": {"enabled": True, "presets": {"gt": "GT3"}, "loaded": "F1"}}
    for chosen, expected in (("race", 1), ("training", 0)):
        runtime.store.update({**wrong, "callouts": {m: ["asetek"] if m == chosen else [] for m in ("training", "race")}})
        source, runtime.said[:] = SimulatedSource(laps=1, realtime=False), []
        info = replace(source.session_info(), session_type=None)
        source.session_info = lambda info=info: info
        _, ctl = runtime.begin(source)
        ctl.announce_preset()
        assert not any("Setting" in x for x in runtime.said)
        ctl.set_session_type("Race")
        assert sum("Setting" in x for x in runtime.said) == expected
        ctl.set_session_type("Practice")
        runtime.end()
