"""Personentest der Spracheingabe: Ablauf, Protokoll, Aufnahmen nur mit Zustimmung, Auswertung."""

import io
import json
import sys
import threading
import time
import wave
import zipfile
from array import array

import pytest

from myraceengineer import persontest
from myraceengineer.garage61 import Garage61Service
from myraceengineer.listening import MODELS
from myraceengineer.persontest import TASKS, PersonTestError, problems, summary
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.understanding import INTENTS, understand
from myraceengineer.voice.listen_worker import RATE, hint, save, serve
from myraceengineer.voice.speaker import NullSpeaker

# Sagt der Reihe nach diese Sätze und legt eine Aufnahme an, wenn STOP eine Datei nennt
WORKER = """
import json, sys
said = iter(json.loads(sys.argv[1]))
print("READY", flush=True)
for line in sys.stdin:
    command, _, path = line.strip().partition(" ")
    if command == "STOP":
        text = next(said)
        if path: open(path, "wb").write(b"ton")
        print("TEXT", json.dumps({"text": text, "silent": not text}), flush=True)
"""


@pytest.fixture
def make(tmp_path):
    made = []

    def build(*said):
        store = SettingsStore(None)
        store.update({"listen": {"enabled": True, "tones": False}, "app": {"developer": True}})
        rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False)
        made.append(rt)
        rt.listener._installed, rt.listener._command = (lambda: True), lambda *a: [sys.executable, "-c", WORKER, json.dumps(said)]
        (rt.listener._folder / MODELS["de"].name).mkdir(parents=True)
        rt.listener.sync()
        until(lambda: rt.listener.state() == "ready")
        return rt

    yield build
    for rt in made:
        rt.close()


def until(check, timeout=8.0):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end
        time.sleep(0.01)


def speak(test):
    before = len(test.status()["running"]["attempts"])
    test.press()
    test.release()
    until(lambda: len(test.status()["running"]["attempts"]) > before)
    return test.status()["running"]["attempts"][-1]


@pytest.mark.parametrize("lang", ["de", "en"])
def test_what_is_read_aloud_is_understood(lang):
    """Sonst läge ein Fehler im Test nicht an der Person."""
    for task in TASKS[lang]:
        heard = understand(task.text, lang)
        if task.kind == "nothing":
            assert heard.kind == "unknown", task
        elif task.kind != "free":
            assert (heard.kind, heard.intents) == ("sure", (task.intent,)), task
    assert [(t.kind, t.intent) for t in TASKS["de"]] == [(t.kind, t.intent) for t in TASKS["en"]] and len({t.text for t in TASKS[lang]}) == len(TASKS[lang])


def test_run_is_logged_and_nothing_is_carried_out(make, tmp_path):
    rt = make("wie viel sprit", "blumenkohl", "", "auf welchem platz bin ich", "funkstille")
    rt.store.update({"listen": {"phrases": {"de": {"position": ["blumenkohl"]}, "en": {}}}})  # eigene Wörter zählen nicht mit
    until(lambda: "blumenkohl" in (rt.listener._running or ((), (), ()))[2] and rt.listener.state() == "ready")  # startet dafür im Hintergrund neu
    rt.demo.start()
    until(lambda: rt.controller is not None)
    test = rt.persons
    for bad in ("", "a b", "../x", "x" * 13, None, 3):
        with pytest.raises(PersonTestError):
            test.start(bad, False)
    with pytest.raises(PersonTestError):
        test.press()
    test.start("P1", False)
    with pytest.raises(PersonTestError):
        test.start("P2", False)
    assert speak(test)["outcome"] == "ok"
    assert test.status()["running"]["open"] == list(range(1, len(TASKS["de"])))
    test.go(1)
    assert speak(test)["outcome"] == "unknown"
    test.discard()  # verlesen
    assert test.status()["running"]["open"][0] == 1
    assert speak(test)["outcome"] == "silent"  # nur angetippt
    assert speak(test)["outcome"] == "ok"
    test.go(2)
    assert speak(test)["outcome"] == "wrong" and not rt.controller.engineer.quiet
    for bad in (len(TASKS["de"]), -1, "1", True):
        with pytest.raises(PersonTestError):
            test.go(bad)
    test.stop()
    assert rt.listener.trial  # endet nach wenigen Sekunden von selbst
    status = test.status()
    run = status["runs"][0]
    assert (run["person"], run["right"], run["done"], run["of"], run["score"]) == ("P1", 2, 3, len(TASKS["de"]), {"read": [2, 3]})
    assert [(p["intent"], p["failed"]) for p in status["problems"]] == [("last_lap", [{"person": "P1", "heard": "funkstille", "outcome": "wrong"}])]
    assert list((tmp_path / "speechtests").rglob("*.wav")) == []  # ohne Zustimmung kein Ton


def test_recordings_only_with_consent_and_until_deleted(make, tmp_path):
    rt = make("wie viel sprit", "quatsch", "wie viel sprit")
    test = rt.persons
    test.start("P1", True)
    assert speak(test)["audio"] == "01-1.wav" and speak(test)["audio"] == "01-2.wav"
    test.discard()
    run = test.status()
    assert run["running"]["attempts"][1]["audio"] == ""
    test.press()
    test.stop()  # mitten im Satz beendet: weder Aufnahme noch Ausführung
    assert rt.listener.keep is None and rt.listener.trial
    until(lambda: rt.listener.state() == "ready")
    run_id = test.status()["runs"][0]["id"]
    assert [p.name for p in (tmp_path / "speechtests" / run_id).glob("*.wav")] == ["01-1.wav"]
    assert sorted(zipfile.ZipFile(io.BytesIO(test.export(run_id))).namelist()) == [f"{run_id}/01-1.wav", f"{run_id}/protokoll.json"]
    for bad in ("..", "../sessions", "", None, run_id + "x"):
        with pytest.raises(PersonTestError):
            test.delete(bad, True)
        with pytest.raises(PersonTestError):
            test.export(bad)
    with pytest.raises(PersonTestError):
        test.delete(run_id, False)
    test.delete(run_id, True)
    assert test.status()["runs"] == [] and not (tmp_path / "speechtests" / run_id).exists()


def test_page_steers_the_test(make):
    import urllib.error
    import urllib.request

    rt = make("wie viel sprit")
    rt.open_dashboard("127.0.0.1", 0)
    url = rt.dev_server.url + "api/persons"

    def call(body=None, path=""):
        req = urllib.request.Request(url + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, res.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    assert call({"action": "start", "person": "../x"})[0] == 409 == call({"action": "quatsch"})[0]
    for action in ({"action": "start", "person": "P1"}, {"action": "press"}, {"action": "release"}):
        assert call(action)[0] == 200
    until(lambda: json.loads(call()[1])["running"]["attempts"])
    assert call({"action": "stop"})[0] == 200
    run_id = json.loads(call()[1])["runs"][0]["id"]
    assert call(path=f"/export?id={run_id}")[1].startswith(b"PK") and call(path="/export?id=../x")[0] == 404
    assert call({"action": "delete", "id": run_id})[0] == 409 and call({"action": "delete", "id": run_id, "confirm": True})[0] == 200


def test_old_runs_profit_from_better_understanding(monkeypatch):
    task = {"kind": "free", "intent": "fuel", "text": "Frag", "attempts": [{"text": "blumenkohl", "silent": False, "discarded": False, "audio": "", "outcome": "unknown"}]}
    log = {"person": "P1", "lang": "de", "started": 0, "microphone": "", "audio": False, "tasks": [task]}
    assert summary("x", log)["right"] == 0
    monkeypatch.setattr(persontest, "understand", lambda text, lang: understand("sprit", lang))
    assert summary("x", log)["right"] == 1 and problems([summary("x", log)]) == []


def test_recording_is_a_plain_wav(tmp_path):
    save(array("h", [1, -2, 3]), str(tmp_path / "a b.wav"))
    with wave.open(str(tmp_path / "a b.wav")) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(9)) == (1, 2, 16000, array("h", [1, -2, 3]).tobytes())
    save(array("h", [1]), str(tmp_path / "fehlt" / "a.wav"))  # nicht schreibbar: kein Fehler


def test_worker_keeps_the_recording_only_when_asked(tmp_path):
    blocks = []

    class Mic:
        def __init__(self):
            self.closed = threading.Event()

        def read(self):
            if self.closed.wait(0.001):
                return b""
            blocks.append(1)
            return array("h", [8000, -8000] * 160).tobytes()

        def close(self):
            self.closed.set()

    def commands():
        for stop in ("STOP", f"STOP {tmp_path / 'mein ton.wav'}"):
            blocks.clear()
            yield "START\n"
            until(lambda: len(blocks) > 20)  # 0,4 s Ton; kürzer gilt als angetippt, und ein langsamer Rechner braucht dafür länger
            yield stop + "\n"

    out = []
    serve(commands(), out.append, lambda sound: "sprit", Mic)
    assert [line for line in out if line.startswith("TEXT")] == ['TEXT {"text": "sprit", "silent": false}'] * 2
    with wave.open(str(tmp_path / "mein ton.wav")) as w:
        assert w.getnframes() > 1000
    assert len(list(tmp_path.iterdir())) == 1


def test_every_question_has_a_task():
    """Sonst fällt ein neues Thema im Personentest nicht auf. Die beiden Spaßfragen sind entbehrlich."""
    for lang in ("de", "en"):
        assert set(INTENTS[lang]) - {t.intent for t in TASKS[lang]} == {"food", "everything"}


def test_hint_why_it_was_not_understood():
    def tone(seconds, loud):
        return [loud, -loud] * int(seconds * RATE / 2)

    pause = tone(0.4, 30)
    assert hint(array("h", pause + tone(1, 8000) + pause)) == ""
    assert hint(array("h", pause + tone(1, 8000))) == "cut"
    assert hint(array("h", pause + tone(1, 500) + pause)) == "quiet"
    assert hint(array("h", tone(1.5, 8000))) == "" == hint(array("h", tone(0.05, 8000)))  # Dauerlärm, angetippt
