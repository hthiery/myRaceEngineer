"""Spracheingabe ohne Mikrofon und ohne Vosk: beides ist hier nachgestellt."""

import hashlib
import io
import json
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from array import array
from pathlib import Path

import pytest

from myraceengineer import listening
from myraceengineer.dashboard import DashboardServer
from myraceengineer.garage61 import Garage61Service
from myraceengineer.listening import MODELS, Listener, ListenError, Model, fetch
from myraceengineer.numberwords import number_words
from myraceengineer.phrases import TEXT
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.understanding import FRIEND, INTENTS, vocabulary, words
from myraceengineer.voice import microphone
from myraceengineer.voice.listen_worker import MAX_S, MIN_S, RATE, louder, result, serve
from myraceengineer.voice.microphone import BLOCK, MicrophoneError, microphones
from myraceengineer.voice.speaker import NullSpeaker

LOUD = array("h", [8000, -8000] * (BLOCK // 4)).tobytes()

# Antwortet auf STOP mit einem festen Satz; bei "kaputt" endet er sofort nach dem Start
WORKER = """
import sys, json
print("READY", flush=True)
if sys.argv[1] == "kaputt": sys.exit(1)
for line in sys.stdin:
    if line.strip() == "START": print(sys.argv[1] if sys.argv[1].startswith("ERROR") else "OPEN", flush=True)
    if line.strip() == "STOP": print("TEXT " + json.dumps({"text": sys.argv[1], "silent": not sys.argv[1]}), flush=True)
"""


def until(check, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class FakeMic:
    def __init__(self, block=LOUD):
        self.block, self.closed = block, threading.Event()
        self.samples, self.enough = 0, threading.Event()  # enough: so viel aufgenommen, dass es nicht als angetippt gilt

    def read(self):
        if self.samples >= MIN_S * RATE:  # alles davor ist schon bei der Aufnahme angekommen
            self.enough.set()
        self.samples += len(self.block) // 2
        return b"" if self.closed.wait(0.0005) else self.block

    def close(self):
        self.closed.set()


@pytest.fixture
def make(tmp_path):
    made = []

    def build(said="wie viel sprit", enabled=True, model=True, installed=True):
        if model:
            (tmp_path / "speech" / MODELS["de"].name).mkdir(parents=True, exist_ok=True)
        store, texts = SettingsStore(None), []
        store.update({"listen": {"enabled": enabled}})
        tones = []
        listener = Listener(store, tmp_path / "speech", lambda text: texts.append(text) or {"kind": "sure", "intents": ["fuel"], "answer": "Antwort"},
                            command=lambda *a: [sys.executable, "-c", WORKER, said], installed=lambda: installed, play=lambda kind, volume: tones.append(kind))
        listener.tones = tones
        made.append(listener)
        return listener, store, texts

    yield build
    for listener in made:
        listener.close()


# --- Hörprozess -----------------------------------------------------------------------


def run_worker(commands, mic, recognize=lambda sound: "wie viel [unk] sprit"):
    out = []

    def lines():
        for c in commands:
            if isinstance(c, float):
                time.sleep(c)
            elif isinstance(c, threading.Event):
                assert c.wait(20)
            else:
                yield c + "\n"

    def open_mic():
        if isinstance(mic, Exception):
            raise mic
        return mic

    serve(lines(), out.append, recognize, open_mic)
    return out


def test_worker_records_only_between_start_and_stop():
    mic = FakeMic()
    out = run_worker(["STOP", "START", "START", mic.enough, "STOP"], mic)
    assert out == ["OPEN", 'TEXT {"text": "wie viel sprit", "silent": false}'] and mic.closed.is_set()


def test_microphone_closes_when_the_app_is_gone():
    mic = FakeMic()
    assert run_worker(["START", 0.05], mic) == ["OPEN"] and mic.closed.is_set()


def test_missing_microphone_is_reported_and_the_worker_goes_on():
    assert run_worker(["START", "STOP", "START"], MicrophoneError("weg")) == ["ERROR weg", "ERROR weg"]


@pytest.mark.skipif(sys.platform == "win32", reason="Signale")
def test_ending_the_app_does_not_look_like_a_crash():
    """Strg+C erreicht auch den Hörprozess; er wartet trotzdem, bis die App seine Eingabe schließt."""
    code = "import sys; from myraceengineer.voice import listen_worker as w; w.make_recognizer = lambda *a: None; sys.argv = ['', 'm', 'de']; w.main()"
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdout.readline().strip() == b"READY"
    for number in (signal.SIGINT, signal.SIGTERM):
        proc.send_signal(number)
    with pytest.raises(subprocess.TimeoutExpired):
        proc.wait(0.3)
    assert proc.communicate(timeout=5)[0] == b"" and proc.returncode == 0


def test_silence_and_unknown_words_are_told_apart():
    second = array("h", [3000, -3000] * (RATE // 2))
    assert result(second, lambda s: "[unk] [unk]") == {"text": "", "silent": False}
    assert result(second, lambda s: "")["silent"] and result(second[:1000], lambda s: "sprit")["silent"]
    assert result(array("h", [3, -3] * RATE), lambda s: "sprit") == {"text": "", "silent": True} == result(array("h"), lambda s: "sprit")


def test_quiet_speech_is_raised_without_clipping():
    assert max(louder(array("h", [2000, -2500]))) == pytest.approx(0.8 * 0.6 * 32767, rel=0.01)
    assert louder(array("h", [30000, -32768])) == array("h", [30000, -32768]) and MAX_S > listening.HOLD_S


def test_microphones_without_loudspeakers(monkeypatch):
    monkeypatch.setattr(microphone.sys, "platform", "linux")
    monkeypatch.setattr(microphone.shutil, "which", lambda name: name)
    sources = [{"name": "usb.mono", "description": "Headset"}, {"name": "hdmi.monitor", "description": "Monitor"}, {"name": "x", "description": None}]
    monkeypatch.setattr(microphone.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": json.dumps(sources).encode()}))
    assert microphones() == [{"id": "usb.mono", "label": "Headset"}, {"id": "x", "label": "x"}]
    monkeypatch.setattr(microphone.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": b"kaputt"}))
    assert microphones() == []


@pytest.mark.skipif(sys.platform != "win32", reason="winmm")
def test_windows_structures():
    assert microphone.ctypes.sizeof(microphone._Format) == 18 and microphone.ctypes.sizeof(microphone._Caps) == 80
    assert isinstance(microphones(), list)
    with pytest.raises(MicrophoneError):
        microphone.open_microphone("gibt es nicht")


# --- Listener -------------------------------------------------------------------------


def test_hold_ask_release(make):
    listener, _, texts = make()
    assert until(lambda: listener.state() == "ready")
    listener.release()  # ohne Drücken geschieht nichts
    listener.press()
    listener.press()
    assert listener.state() == "listening" and listener.brief()["heard"] is None
    listener.release()
    assert until(lambda: listener.status()["heard"]) and texts == ["wie viel sprit"]
    assert listener.status()["heard"] == {"id": 1, "text": "wie viel sprit", "kind": "sure", "intents": ["fuel"], "answer": "Antwort"}
    assert listener.state() == "ready"


def test_discord_hears_when_the_button_is_held(make):
    listener, store, _ = make()
    talks = []
    listener._on_talk = talks.append
    assert until(lambda: listener.state() == "ready")
    listener.press()
    assert talks == [True]
    listener.release()
    assert talks == [True, False]
    listener.press()
    store.update({"listen": {"enabled": False}})  # mitten im Satz ausgeschaltet
    assert until(lambda: talks[-1] is False and talks.count(True) == 2)


def test_own_words_reach_the_recognition(make):
    listener, store, _ = make()
    calls, real = [], listener._command
    listener._command = lambda *a: calls.append(a) or real(*a)
    assert until(lambda: listener.state() == "ready")
    store.update({"listen": {"phrases": {"de": {"damage": ["Karre", "meine karre"]}, "en": {"fuel": ["juice"]}}}})
    assert until(lambda: calls and listener.state() == "ready")
    assert calls[0][1] == "de" and calls[0][3] == ("karre",)  # "meine" kennt die Erkennung schon
    listener._on_line(listener._worker, 'MISSING ["karre"]')
    assert listener.missing == {"karre"}


def test_a_stuck_button_ends_by_itself(make, monkeypatch):
    monkeypatch.setattr(listening, "HOLD_S", 0.05)
    listener, _, texts = make()
    assert until(lambda: listener.state() == "ready")
    listener.press()
    assert until(lambda: texts == ["wie viel sprit"])


def test_silence_asks_nobody(make):
    listener, _, texts = make(said="")
    assert until(lambda: listener.state() == "ready")
    listener.press()
    listener.release()
    assert until(lambda: listener.status()["heard"]) and listener.status()["heard"]["kind"] == "silent" and not texts


def test_microphone_error_is_shown(make):
    listener, _, _ = make(said="ERROR Mikrofon weg")
    assert until(lambda: listener.state() == "ready")
    listener.press()
    assert until(lambda: listener.status()["error"] == "Mikrofon weg") and listener.state() == "ready"


def test_crashed_worker_restarts_with_the_next_press(make, monkeypatch, capsys):
    listener, _, _ = make(said="kaputt")
    assert until(lambda: listener.state() == "error") and "beendet" in listener.status()["error"]
    listener.press()
    assert listener.state() == "error"  # nicht sofort wieder
    monkeypatch.setattr(listening, "RETRY_S", 0.0)
    listener._command = lambda *a: [sys.executable, "-c", WORKER, "x"]
    listener.press()
    assert until(lambda: listener.state() == "ready")


@pytest.mark.parametrize(("said", "kind", "answer", "tones"), [
    ("wie viel sprit", "sure", "Antwort", ["open"]), ("wie viel sprit", "sure", "", ["open"]),
    ("", "", "", ["open", "failed"]), ("quatsch", "unknown", "", ["open", "failed"]),
    ("quatsch", "unknown", "Das habe ich nicht verstanden.", ["open"]),  # der Renningenieur sagt es selbst
    ("ERROR Mikrofon weg", "", "", ["failed"])])
def test_tones_replace_the_look_at_the_dashboard(make, said, kind, answer, tones):
    listener, _, _ = make(said=said)
    listener._on_text = lambda text: {"kind": kind, "intents": [], "answer": answer}
    assert until(lambda: listener.state() == "ready") and listener.tones == []
    listener.press()
    listener.release()
    assert until(lambda: listener.status()["heard"] or listener.status()["error"]) and until(lambda: listener.tones == tones)


def test_tones_when_nobody_listens_and_switched_off(make):
    listener, store, _ = make(model=False)
    listener.press()
    assert listener.tones == ["failed"]
    store.update({"listen": {"tones": False}})
    listener.press()
    store.update({"listen": {"enabled": False, "tones": True}})
    listener.press()
    assert listener.tones == ["failed"]


def test_an_error_while_answering_keeps_listening(make, capsys):
    listener, _, _ = make()
    listener._on_text = lambda text: 1 / 0
    assert until(lambda: listener.state() == "ready")
    listener.press()
    listener.release()
    assert until(lambda: "division" in capsys.readouterr().out) and listener.state() == "ready"


def test_follows_the_settings(make):
    listener, store, _ = make(enabled=False)
    assert listener.state() == "off" and listener.brief() is None and listener._worker is None
    listener.press()
    listener.release()
    store.update({"listen": {"enabled": True}})
    assert until(lambda: listener.state() == "ready")
    first = listener._worker
    store.update({"listen": {"microphone": "usb"}})
    assert until(lambda: listener._worker not in (None, first) and listener.state() == "ready")
    store.update({"voice": {"lang": "en"}})  # dafür fehlt das Modell
    assert until(lambda: listener._worker is None) and listener.state() == "no_model"
    store.update({"listen": {"enabled": False}})
    assert listener.state() == "off"


def test_missing_parts_are_named(make):
    assert make(installed=False)[0].state() == "no_package"


def test_missing_model(make):
    listener, _, _ = make(model=False)
    assert listener.state() == "no_model" and listener.status()["size_mb"] == 46


# --- Sprachmodell ---------------------------------------------------------------------


def archive(name="modell"):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(f"{name}/am/final.mdl", "x" * 1000)
    return data.getvalue()


def test_model_is_checked_before_it_is_used(tmp_path):
    data = archive()
    good, parts = Model("modell", len(data), hashlib.md5(data).hexdigest()), []

    def opener(url, timeout):
        assert url == "https://alphacephei.com/vosk/models/modell.zip"
        return io.BytesIO(data)

    for bad in (Model("modell", len(data), "0" * 32), Model("modell", len(data) + 1, good.md5), Model("modell", len(data) - 1, good.md5)):
        with pytest.raises(ListenError):
            fetch(bad, tmp_path / "speech", parts.append, opener)
        assert list((tmp_path / "speech").iterdir()) == []  # nichts Halbes bleibt liegen
    parts.clear()
    target = fetch(good, tmp_path / "speech", parts.append, opener)
    assert (target / "am/final.mdl").read_text() == "x" * 1000 and parts[-1] == 1 and [p.name for p in target.parent.iterdir()] == ["modell"]
    assert fetch(good, tmp_path / "speech", parts.append, None) == target  # schon da


def test_download_starts_listening_or_reports_why_not(make, monkeypatch, capsys):
    listener, _, _ = make(model=False)
    monkeypatch.setattr(listening, "fetch", lambda *a: (_ for _ in ()).throw(OSError("kein Netz")))
    listener.download()
    assert until(lambda: listener.status()["download_error"] == "kein Netz") and listener.status()["progress"] is None
    monkeypatch.setattr(listening, "fetch", lambda model, folder, progress: (folder / model.name).mkdir(parents=True))
    listener.download()
    assert until(lambda: listener.state() == "ready") and listener.status()["download_error"] == ""


# --- Zusammenspiel --------------------------------------------------------------------


def test_settings():
    assert validate({})["listen"] == {"enabled": False, "microphone": "", "tones": True, "phrases": {"de": {}, "en": {}}, "mute_discord": False}  # ab Werk aus
    for bad in ({"enabled": 1}, {"tones": 1}, {"phrases": {"de": {}}}, {"phrases": {"de": {"nix": []}, "en": {}}}, {"phrases": {"de": {"fuel": ["mal"]}, "en": {}}}, {"phrases": {"de": {"fuel": ["x"] * 21}, "en": {}}}, {"mute_discord": 1}, {"microphone": 3}, {"microphone": "a\nb"}, {"x": 1}):
        with pytest.raises(SettingsError):
            validate({"listen": bad})


@pytest.mark.parametrize("lang", ["de", "en"])
def test_vocabulary_covers_every_phrase(lang):
    known = set(vocabulary(lang))
    assert known >= {w for hints in INTENTS[lang].values() for _, phrases in hints for p in phrases for w in words(p)} and all(w == w.lower() for w in known)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_vocabulary_knows_every_number(lang):
    """Fehlt eine, hört die Erkennung eine ähnliche, und es wird die falsche Menge bestellt."""
    assert set(vocabulary(lang)) >= set(number_words(lang)) and set(number_words(lang).values()) >= {*range(1, 21), *range(20, 101, 10)}
    assert len(number_words("de")) == 101  # auch "einundzwanzig", das ist im Deutschen ein Wort


def test_every_state_and_topic_has_a_text():
    texts = (Path(listening.__file__).parent / "dashboard/static/i18n.js").read_text(encoding="utf-8")
    keys = [f"state_{s}" for s in ("off", "no_package", "no_model", "starting", "ready", "listening", "thinking", "error")] + [f"i_{i}" for i in (*INTENTS["de"], *FRIEND["de"], "switch", "practise")]
    assert all(len(re.findall(rf'"talk\.{k}":', texts)) == 2 for k in keys)


def test_talk_button_and_api(tmp_path, make):
    rt = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False)
    server = None
    try:
        assert rt.snapshot()["listen"] is None and rt.press_button("talk") is None
        rt.listener.close()
        rt.listener, _, _ = make()
        rt.listener._on_text = rt._on_spoken
        server = DashboardServer(tmp_path, port=0, settings=rt.store, listener=rt.listener)
        server.start()

        def call(body=None, path="listen"):
            req = urllib.request.Request(server.url + "api/" + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req) as res:
                    return res.status, json.loads(res.read())
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read())

        assert until(lambda: call()[1]["state"] == "ready") and "microphones" not in call()[1]
        assert isinstance(call(path="listen?microphones=1")[1]["microphones"], list)
        assert call({"action": "press"})[1]["state"] == "listening" and rt.snapshot()["listen"]["state"] == "listening"
        assert call({"action": "release"})[0] == 200
        assert until(lambda: call()[1]["heard"]) and call()[1]["heard"] == {"id": 1, "text": "wie viel sprit", "kind": "sure", "intents": ["fuel"], "answer": TEXT["de"]["ans_no_session"]}
        assert call({"action": "quatsch"})[0] == 400 == call({"action": ["press"]})[0]
        rt.press_button("talk")
        assert rt.listener.state() == "listening"
        rt.release_button("talk")
        assert rt.listener.state() != "listening"
        rt.press_button("talk")
        assert until(lambda: rt.listener.state() == "listening")
        assert call({"action": "trial"})[0] == 200 and rt.listener.trial and call({"action": "trial_end"})[0] == 200 and not rt.listener.trial

        page = call(path="phrases")[1]
        assert page["own"] == {} and len(page["sentences"]) == 10 and "fuel" in page["intents"]
        assert call({"intent": "weather", "text": "Wie viel Sprit"}, "phrases")[1]["own"] == {"weather": ["wie viel sprit"]}
        assert rt._on_spoken("wie viel sprit")["intents"] == ["weather"]
        assert call({"intent": "fuel", "text": "wie viel sprit"}, "phrases")[1]["own"] == {"fuel": ["wie viel sprit"]}  # umgelernt
        assert call({"intent": "fuel", "text": "wie viel sprit"}, "phrases")[0] == 409
        assert call({"intent": "fuel", "text": "wie viel sprit", "remove": True}, "phrases")[1]["own"] == {}
        assert call({"intent": "fuel", "text": "wie viel sprit", "remove": True}, "phrases")[0] == 409
        server.listener = None
        assert call()[0] == 404
    finally:
        if server is not None:
            server.stop()
        rt.close()


def test_pressing_again_while_the_last_sentence_is_recognised(make):
    listener, _, texts = make()
    muted, sent = [], []
    assert until(lambda: listener.state() == "ready")
    worker, listener._on_talk = listener._worker, muted.append
    worker.send = sent.append  # der Hörprozess antwortet erst, wenn der Test es sagt
    answer = 'TEXT {"text": "wie viel sprit", "silent": false}'
    listener.press()
    listener.release()
    listener.press()
    listener._on_line(worker, answer)  # Antwort auf den ersten Satz
    assert listener.state() == "listening" and texts == ["wie viel sprit"]
    listener.release()
    assert sent == ["START", "STOP", "START", "STOP"] and muted[-1] is False  # Mikrofon zu, Discord wieder an
    listener._on_line(worker, answer)
    assert listener.state() == "ready" and len(texts) == 2


def test_voice_test_understands_but_does_nothing(tmp_path):
    rt = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False)
    try:
        rt.demo.start()
        assert until(lambda: rt.controller is not None)
        rt.listener.set_trial(True)
        assert rt._on_spoken("Funkstille bitte") == {"kind": "sure", "intents": ["quiet_on"], "answer": ""} and not rt.controller.engineer.quiet
        assert rt._on_spoken("Wie spät ist es")["answer"] == ""
        rt.listener.set_trial(False)
        assert rt._on_spoken("Funkstille bitte")["answer"] and rt.controller.engineer.quiet
    finally:
        rt.close()


def test_time_of_day_is_answered_without_a_session(tmp_path):
    rt, said = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False), []
    try:
        rt.voice_test = said.append
        heard = rt._on_spoken("wieviel uhr ist es")
        assert heard["intents"] == ["clock"] and re.fullmatch(r"Es ist (ein|\d+) Uhr( \d+)?\.", heard["answer"]) and said == [heard["answer"]]
        assert rt._on_spoken("wann startet das rennen")["answer"].endswith("in einer Session bin.")
        rt.store.update({"stints": {"enabled": True, "start_time": "20:15"}})
        assert rt._on_spoken("wann startet das rennen")["answer"] == "Laut Stintplan ist der Start für 20 Uhr 15 geplant."
        assert rt._on_spoken("wie heisst du")["answer"] == "Ich bin Thorsten."
        rt.store.update({"voice": {"engineer_name": " Anna  Lena "}})
        assert rt._on_spoken("wie heisst du")["answer"] == "Ich bin Anna Lena."
        assert rt._on_spoken("was hast du gegessen")["answer"].startswith("Currywurst") and rt._on_spoken("was ist die antwort auf alles")["answer"] == said.pop() == "42"
        del said[1:]
        rt.store.update({"voice": {"enabled": False}})
        assert rt._on_spoken("uhrzeit")["answer"] and len(said) == 1  # Ansagen aus: nur im Dashboard
    finally:
        rt.close()


@pytest.mark.parametrize("lang", ["de", "en"])
def test_questions_about_the_race_wait_for_a_session(tmp_path, lang):
    rt, said = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False), []
    try:
        rt.store.update({"voice": {"lang": lang}})
        rt.voice_test = said.append
        later = TEXT[lang]["ans_no_session"]
        for text in {"de": ("wie viel sprit", "auf welchem platz bin ich", "was ist kaputt", "wie ist der abstand", "wann startet das rennen"), "en": ("how much fuel", "is the car damaged")}[lang]:
            assert rt._on_spoken(text)["answer"] == later == said.pop(), text
        assert rt._on_spoken("blumenkohl")["answer"] == "" and not said
        rt.listener.set_trial(True)
        assert rt._on_spoken("sprit" if lang == "de" else "fuel")["answer"] == "" and not said  # Sprachtest: nur verstehen
    finally:
        rt.close()


def test_names_of_friends_are_listened_for(make):
    listener, store, _ = make()
    assert until(lambda: listener.state() == "ready")
    store.update({"friends": {"list": [{"nickname": n, "iracing_name": full, "iracing_id": i} for i, (n, full) in enumerate((("Xyzzy", "Max Beispiel"), ("Qwertz", "Abcde Muster")), 1)]}})
    assert until(lambda: listener._running is not None and {"xyzzy", "max", "qwertz", "abcde"} <= set(listener._running[2]))
    listener.missing = frozenset(("xyzzy", "qwertz", "abcde"))
    assert listener.status()["unknown_names"] == ["Qwertz"]  # nach dem anderen fragt man mit dem Vornamen
