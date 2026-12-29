"""Mikrofontest: Pegel, Urteil und dass das Mikrofon immer wieder zugeht."""

import json
import threading
import time
import urllib.error
import urllib.request
from array import array

import pytest

from myraceengineer.dashboard.server import DashboardServer
from myraceengineer.voice import meter
from myraceengineer.voice.meter import MicrophoneMeter, level
from myraceengineer.voice.microphone import MicrophoneError


class Mic:
    def __init__(self, peak):
        self.block, self.closed = array("h", [peak, -peak] * 160).tobytes() if peak is not None else b"", threading.Event()

    def read(self):
        return b"" if self.closed.wait(0.002) else self.block

    def close(self):
        self.closed.set()


def until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end
        time.sleep(0.005)


@pytest.mark.parametrize(("peak", "result"), [(0, "silent"), (50, "silent"), (400, "quiet"), (8000, "good"), (32500, "loud")])
def test_verdict_follows_the_loudest_sound(peak, result):
    mic = Mic(peak)
    test = MicrophoneMeter(lambda device: mic)
    assert test.status() == {"running": False, "level": 0, "result": "", "error": ""}
    test.start("")
    until(lambda: test.status()["result"] == result)
    until(lambda: test.status()["level"] == level(peak))
    test.stop()
    assert mic.closed.is_set() and test.status() == {"running": False, "level": 0, "result": result, "error": ""}


def test_level_is_logarithmic():
    assert [level(p) for p in (0, 1, 32.767, 1036, 32767, 40000)] == [0, 0, 0, 50, 100, 100]


def test_microphone_closes_by_itself(monkeypatch):
    for name in ("MAX_S", "LOST_S"):  # Zeit um; Seite geschlossen
        monkeypatch.setattr(meter, "MAX_S", 60.0)
        monkeypatch.setattr(meter, "LOST_S", 60.0)
        monkeypatch.setattr(meter, name, 0.05)
        mic = Mic(8000)
        test = MicrophoneMeter(lambda device, mic=mic: mic)
        test.start("")
        assert mic.closed.wait(5)
        until(lambda test=test: not test.status()["running"])
        assert test.status()["result"] == "good"


def test_problems_are_named_and_a_new_test_replaces_the_old():
    def broken(device):
        raise MicrophoneError("belegt")

    test = MicrophoneMeter(broken)
    test.start("")
    assert test.status()["error"] == "belegt" and not test.status()["running"]
    gone = MicrophoneMeter(lambda device: Mic(None))
    gone.start("")
    until(lambda: gone.status()["error"])
    mics = {"a": Mic(8000), "b": Mic(0)}
    test = MicrophoneMeter(mics.__getitem__)
    test.start("a")
    test.start("b")
    assert mics["a"].closed.is_set() and test.status()["running"] and test.status()["result"] == "silent"
    test.stop()


def test_api_and_server_stop(tmp_path):
    server = DashboardServer(tmp_path, port=0)
    mic, used = Mic(8000), []
    server.meter = MicrophoneMeter(lambda device: used.append(device) or mic)
    server.start()

    def call(body=None):
        req = urllib.request.Request(server.url + "api/microphone", None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as exc:
            return exc.code, None

    try:
        for bad in ({"microphone": 3}, {"microphone": "x" * 301}):
            assert call(bad)[0] == 400
        assert call({"microphone": "Headset"})[1]["running"] and used == ["Headset"]
        until(lambda: call()[1]["result"] == "good")
        assert not call({"stop": True})[1]["running"] and mic.closed.is_set()
        mic.closed.clear()
        call({"microphone": ""})
    finally:
        server.stop()
    assert mic.closed.is_set()
