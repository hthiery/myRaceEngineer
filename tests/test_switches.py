"""Funktionen per Sprache ein- und ausschalten."""

import time
from types import SimpleNamespace

import pytest

from myraceengineer import switches
from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.phrases import TEXT
from myraceengineer.runtime import Runtime
from myraceengineer.settings import CALLOUT_KINDS, SettingsStore
from myraceengineer.switches import Switch, parse
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.understanding import words
from myraceengineer.voice.speaker import NullSpeaker


@pytest.mark.parametrize("lang, text, topic, on", [
    ("de", "Kurvennamen an", "corner_names", True), ("de", "Kurvennamen aus", "corner_names", False), ("de", "Schalte bitte die Kurvennamen ein", "corner_names", True),
    ("de", "Coaching ausschalten", "coaching", False), ("de", "Bremssignal an", "brake_signal", True), ("de", "Mach den Spotter aus", "spotter", False),
    ("de", "Wetter an", "weather", True), ("de", "Abstände ab", "gaps", False), ("de", "Discord aus", "discord", False), ("de", "Flaggen wieder ein", "flags", True),
    ("de", "kurve namen einschalten", "corner_names", True), ("de", "kurven am an", "corner_names", True), ("de", "coach ihn an", "coaching", True), ("de", "coach hinaus", "coaching", False),  # so hört es das Sprachmodell
    ("de", "schalte den spotte aus", "spotter", False), ("de", "disco ort aus", "discord", False), ("de", "bremse knall aus", "brake_signal", False), ("de", "sektor zeiten an", "sectors", True),
    ("en", "Corner names on", "corner_names", True), ("en", "Turn the spotter off", "spotter", False), ("en", "Turn off coaching please", "coaching", False), ("en", "Enable the brake signal", "brake_signal", True)])
def test_commands(lang, text, topic, on):
    assert parse(words(text), lang) == Switch(topic, on)


@pytest.mark.parametrize("lang, text", [
    ("de", "Wie wird das Wetter?"), ("de", "Wie sieht das Wetter aus?"), ("de", "Sieht das Wetter gut aus"), ("de", "Ist der Spotter aus?"), ("de", "Wetter"), ("de", "Abstand zum Vordermann"),
    ("de", "Wetter an aus"), ("de", "Spotter und Wetter aus"), ("de", "Ich steige jetzt gleich an der Box beim Wetter aus"), ("de", "Funkstille aus"), ("de", "Volltanken"),
    ("en", "How is the weather?"), ("en", "Is the spotter on?"), ("en", "Weather")])
def test_everything_else_switches_nothing(lang, text):
    assert parse(words(text), lang) is None


def test_every_topic_has_a_name_and_every_kind_exists():
    assert set(switches.KINDS) <= set(CALLOUT_KINDS) and set(switches.TOPICS["de"]) == set(switches.TOPICS["en"])
    for lang in ("de", "en"):
        assert all(TEXT[lang][f"sw_{topic}"] for topic in switches.TOPICS[lang])


@pytest.fixture
def driving():
    made = []

    def make(session_type="Practice", lang="de"):
        store = SettingsStore(None)
        store.update({"voice": {"lang": lang}})
        info = SimulatedSource(laps=1, realtime=False).session_info()
        engineer = RaceEngineer(NullSpeaker(), lang=lang)
        controller = LiveController(store, LiveSession(info=info, engineer=engineer), engineer, info, lambda v: NullSpeaker())
        controller.start()
        controller.set_session_type(session_type)
        made.append(controller)
        return controller, store
    yield make
    for controller in made:
        controller.close(abort=True)


def test_switches_saves_and_confirms(driving):
    controller, store = driving()
    heard, answer = controller.on_spoken("Spotter aus")
    assert (heard.kind, heard.intents, answer) == ("sure", ("switch",), "Spotter aus.")
    assert "spotter" not in store.get()["callouts"]["training"] and "spotter" in store.get()["callouts"]["race"] and "spotter" not in controller.engineer.callouts
    controller.on_spoken("Spotter aus")  # festgesetzt, nicht umgeschaltet
    assert "spotter" not in store.get()["callouts"]["training"]
    controller.on_spoken("Spotter an")
    controller.on_spoken("Spotter an")
    assert store.get()["callouts"]["training"].count("spotter") == 1 and "spotter" in controller.engineer.callouts


def test_coaching_and_brake_signal(driving):
    controller, store = driving()
    store.update({"engineer": {"brake_cue": "tone"}})
    assert controller.on_spoken("Coaching an")[1] == "Coaching an." and controller.mode == "coaching"
    controller.on_spoken("Bremssignal aus")
    assert store.get()["engineer"]["brake_cue"] == "off"
    assert controller.on_spoken("Bremssignal an")[1] == "Bremssignal an." and store.get()["engineer"]["brake_cue"] == "tone"  # wie vorher, nicht wie ab Werk
    controller.on_spoken("Coaching aus")
    assert controller.mode == "training" and controller.on_spoken("Bremssignal an")[1] == "Bremssignal an, wirkt aber nur im Coaching."
    race, store = driving("Race")
    assert race.on_spoken("Coaching an")[1] == "Coaching an, wirkt aber nur im Training." and race.mode == "race"
    race.on_spoken("Wetter aus")
    assert "weather" not in store.get()["callouts"]["race"] and "weather" in store.get()["callouts"]["coaching"]


def test_coaching_button_toggles_and_confirms_once(driving):
    controller, store = driving()
    said = controller.engineer.history
    for text, on, mode in (("Coaching an.", True, "coaching"), ("Coaching aus.", False, "training")):
        said.clear()
        assert controller.on_button("coaching") == text and store.get()["mode"]["coaching"] is on and controller.mode == mode
        assert [x["text"] for x in said] == [text]  # nicht noch die Ansage zum neuen Modus
    controller.session.toggle_quiet()
    said.clear()
    controller.on_button("coaching")
    assert [x["text"] for x in said] == ["Coaching an."]  # eine Antwort kommt auch bei Funkstille
    controller.session.toggle_quiet()
    said.clear()
    store.update({"mode": {"coaching": False}})  # im Dashboard umgeschaltet: wie bisher
    assert len(said) == 1 and controller.mode == "training"
    race, store = driving("Race")
    assert race.on_button("coaching") == "Coaching an, wirkt aber nur im Training." and race.mode == "race" and store.get()["mode"]["coaching"]


def test_corner_names_need_a_known_track(driving):
    controller, store = driving()
    controller.engineer.named_corners = ()
    assert controller.on_spoken("Kurvennamen an")[1] == TEXT["de"]["names_unknown"] and not store.get()["engineer"]["corner_names"]
    controller.engineer.named_corners = (SimpleNamespace(),)
    assert controller.on_spoken("Kurvennamen an")[1] == "Kurvennamen an." and store.get()["engineer"]["corner_names"] and controller.engineer.naming
    controller.on_spoken("Kurvennamen aus")
    assert not controller.engineer.naming


def test_asks_when_not_sure(driving, monkeypatch):
    clock = [time.monotonic()]
    monkeypatch.setattr("myraceengineer.controller.time.monotonic", lambda: clock[0])
    controller, store = driving()

    def spotter():
        return "spotter" in store.get()["callouts"]["training"]

    heard, answer = controller.on_spoken("Spotter Banane aus")
    assert (heard.kind, answer) == ("ask", "Spotter ausschalten?") and spotter()
    assert controller.on_spoken("nein")[0].kind == "no" and spotter()
    controller.on_spoken("Spotter Banane aus")
    clock[0] += switches.CONFIRM_S + 1
    controller.on_spoken("ja")
    assert spotter()
    controller.on_spoken("Spotter Banane aus")
    controller.on_spoken("Wie spät ist es?")
    controller.on_spoken("ja")
    assert spotter()
    controller.on_spoken("Spotter Banane aus")
    assert controller.on_spoken("ja")[1] == "Spotter aus." and not spotter()


def test_questions_and_own_words_come_first(driving):
    controller, store = driving()
    assert controller.on_spoken("Abstand an Vordermann")[0].intents == ("ahead",)
    store.update({"listen": {"phrases": {"de": {"weather": ["Wetter an"]}, "en": {}}}})
    assert controller.on_spoken("Wetter an")[0].intents == ("weather",)


def test_without_a_session(tmp_path, monkeypatch):
    from myraceengineer.garage61 import Garage61Service
    from myraceengineer.listening import Listener

    store = SettingsStore(None)
    store.update({"voice": {"lang": "de"}})
    runtime = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "s", tmp_path / "v", record=False)
    try:
        assert runtime._on_spoken("Coaching an")["answer"] == "Coaching an." and store.get()["mode"]["coaching"]
        assert runtime._on_spoken("Spotter aus")["answer"] == TEXT["de"]["ans_no_session"] and "spotter" in store.get()["callouts"]["training"]
        assert runtime.press_button("coaching") == "Coaching aus." and not store.get()["mode"]["coaching"]
        assert runtime.press_button("coaching") == "Coaching an." and runtime.press_button("quiet") is None
        monkeypatch.setattr(Listener, "trial", True)
        assert runtime._on_spoken("Coaching aus") == {"kind": "sure", "intents": ["switch"], "answer": ""} and store.get()["mode"]["coaching"]  # Probe: nur verstehen
    finally:
        runtime.close()
