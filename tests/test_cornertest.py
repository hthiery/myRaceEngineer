import json
import threading
import time

import pytest
from test_devtools import call, runtime, wait_for  # noqa: F401

from myraceengineer import cornertest
from myraceengineer.cornernames import known_tracks
from myraceengineer.cornertest import TITLE, TITLES, CornerTest, title
from myraceengineer.settings import SettingsStore
from myraceengineer.voice.speaker import NullSpeaker


class Voice:
    """Spricht, bis der Test go() ruft."""

    def __init__(self):
        self.said, self.made, self.closed = [], 0, 0
        self.gate = threading.Semaphore(0)

    def __call__(self, voice):
        self.made += 1
        return self

    def say(self, text, priority=1):
        self.said.append(text)

    def wait_idle(self):
        self.gate.acquire(timeout=5)

    def close(self):
        self.closed += 1


@pytest.fixture
def voice(monkeypatch):
    monkeypatch.setattr(cornertest, "PAUSE_S", 0.0)
    return Voice()


@pytest.fixture
def test(voice):
    made = CornerTest(SettingsStore(None), voice)
    yield made
    made.close()
    voice.gate.release(50)


def test_every_track_has_a_title():
    assert set(TITLES) <= {t.split()[0] for t in known_tracks()}
    assert title("spielberg gp") == ("Red Bull Ring", "gp") and title("adelaide") == ("Adelaide", "")


def test_all_names_follow_the_name_of_the_track(test, voice):
    test.play("longbeach")
    voice.gate.release(20)
    wait_for(lambda: not test.status()["playing"])
    assert voice.said == ["Long Beach", *(f"Kurve {i}." for i in range(1, 12))] and voice.made == 1


def test_a_click_replaces_what_is_waiting_and_reuses_the_voice(test, voice):
    test.play("spielberg gp")
    wait_for(lambda: voice.said == ["Red Bull Ring"])
    assert test.status() == {"track": "spielberg gp", "now": TITLE, "playing": True, "error": None}
    test.play("spielberg gp", 1)
    voice.gate.release()
    wait_for(lambda: test.status()["now"] == 1)
    voice.gate.release()
    wait_for(lambda: not test.status()["playing"])
    assert voice.said == ["Red Bull Ring", "Remus"] and voice.made == 1


def test_stop_and_idle_voice(test, voice, monkeypatch):
    monkeypatch.setattr(cornertest, "IDLE_S", 0.05)
    test.play("spielberg gp")
    wait_for(lambda: voice.said)
    test.stop()
    voice.gate.release()
    wait_for(lambda: voice.closed == 1)  # unbenutzt gibt sie den Speicher frei
    assert voice.said == ["Red Bull Ring"]
    test.play("spielberg gp", 0)
    wait_for(lambda: len(voice.said) == 2)
    assert voice.made == 2


def test_wrong_input_and_silent_voice(test):
    for track, corner in (("gibt es nicht", None), (7, None), ("spielberg gp", 99), ("spielberg gp", "x"), ("spielberg gp", True)):
        with pytest.raises(ValueError):
            test.play(track, corner)
    mute = CornerTest(SettingsStore(None), lambda v: NullSpeaker())
    mute.play("spielberg gp", 1)
    wait_for(lambda: mute.status()["error"])
    assert "keine Stimme" in mute.status()["error"] and not mute.status()["playing"]
    mute.close()


def test_over_the_developer_page(runtime):  # noqa: F811
    runtime.store.update({"app": {"developer": True}})
    runtime.open_dashboard("127.0.0.1", 0)
    url = runtime.dev_server.url
    listed = json.loads(call(url + "api/corners")[1])
    assert len(listed["tracks"]) == len(known_tracks()) and listed["chosen"] is None
    found = json.loads(call(url + "api/corners?track=spielberg%20gp")[1])["corners"]
    assert found[1] == {"text": "Remus", "pct": 0.29}
    assert call(url + "api/corners?track=x")[0] == 404 and call(url + "dev-corners.js")[0] == 200
    assert call(url + "api/corners", {"action": "x"})[0] == call(url + "api/corners", {"action": "play", "track": "x"})[0] == 409
    assert call(url + "api/corners", {"action": "play", "track": "spielberg gp", "corner": 1})[0] == 200
    wait_for(lambda: runtime.said == ["Remus"])
    assert call(url + "api/corners", {"action": "stop"})[0] == 200
    time.sleep(0.05)
    assert json.loads(call(url + "api/corners/status")[1])["playing"] is False
    assert json.loads(call(url + "api/corners")[1])["chosen"] == "spielberg gp"
