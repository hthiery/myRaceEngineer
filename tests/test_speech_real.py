"""Spracheingabe mit echtem Vosk: künstlich gesprochene Sätze durch den ganzen Hörprozess, nur das Mikrofon ist nachgestellt.

Läuft nur, wenn MRE_SPEECH auf einen Ordner zeigt; darin landen Sprachmodell und Stimme (siehe .github/workflows/speech.yml):
MRE_SPEECH=/pfad python -m pytest -n 0 tests/test_speech_real.py
"""

import json
import os
import sys
import time
import wave
from pathlib import Path

import pytest

from myraceengineer.listening import MODELS, Listener, fetch
from myraceengineer.settings import SettingsStore
from myraceengineer.understanding import understand
from myraceengineer.voice.listen_worker import RATE

pytestmark = pytest.mark.skipif(not os.environ.get("MRE_SPEECH"), reason="MRE_SPEECH nicht gesetzt")
VOICE = "de_DE-thorsten-medium"
SAID = {"Wie viel Sprit habe ich noch?": "fuel", "Auf welchem Platz bin ich?": "position", "Wer ist hinter mir?": "behind",
        "Wie lange noch?": "time_left", "Wie spät ist es?": "clock", "Funkstille": "quiet_on",
        "Wie stark ist das Force Feedback?": "ffb", "Habe ich Clipping?": "clipping"}

# Der echte Hörprozess; statt des Mikrofons spielt er die Datei ab, deren Name im letzten Argument steht
WORKER = """
import sys, time, wave
from pathlib import Path
from myraceengineer.voice import listen_worker
class Mic:
    def __init__(self, device):
        with wave.open(Path(source).read_text(encoding="utf-8")) as f:
            self.data = f.readframes(f.getnframes())
        self.open = True
    def read(self):
        time.sleep(0.002)
        block, self.data = self.data[:640], self.data[640:]
        return (block or bytes(640)) if self.open else b""
    def close(self):
        self.open = False
source = sys.argv.pop()
listen_worker.open_microphone = Mic
listen_worker.main()
"""


def until(check, timeout=60.0):
    end = time.monotonic() + timeout
    while not check() and time.monotonic() < end:
        time.sleep(0.05)
    return check()


@pytest.fixture(scope="module")
def folder():
    path = Path(os.environ["MRE_SPEECH"])
    fetch(MODELS["de"], path, lambda part: None)
    return path


@pytest.fixture(scope="module")
def spoken(folder, tmp_path_factory):
    """Satz -> WAV-Datei, wie sie ein Mikrofon liefert: mono, 16 kHz, davor und danach etwas Stille."""
    import numpy as np
    from piper import PiperVoice

    voice, target, files = PiperVoice.load(folder / f"{VOICE}.onnx"), tmp_path_factory.mktemp("wav"), {}
    for i, text in enumerate(SAID):
        sound = np.concatenate([c.audio_int16_array for c in voice.synthesize(text)]).astype(float)
        count = int(len(sound) * RATE / voice.config.sample_rate)
        sound = np.interp(np.linspace(0, len(sound) - 1, count), np.arange(len(sound)), sound)
        files[text] = target / f"{i}.wav"
        with wave.open(str(files[text]), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(RATE)
            f.writeframes(np.concatenate([np.zeros(RATE // 5), sound, np.zeros(RATE // 5)]).astype("<i2").tobytes())
    return files


def test_spoken_questions_are_understood(folder, spoken, tmp_path):
    source, store = tmp_path / "satz.txt", SettingsStore(None)
    store.update({"listen": {"enabled": True}})

    def on_text(text):
        heard = understand(text, "de")
        return {"kind": heard.kind, "intents": list(heard.intents), "answer": ""}

    listener, wrong = Listener(store, folder, on_text, command=lambda model, lang, device, extra: [sys.executable, "-c", WORKER, str(model), lang, device, json.dumps(extra), str(source)]), []
    try:
        assert until(lambda: listener.state() in ("ready", "error")) and listener.state() == "ready", listener.status()
        for i, (text, intent) in enumerate(SAID.items(), start=1):
            source.write_text(str(spoken[text]), encoding="utf-8")
            with wave.open(str(spoken[text])) as f:
                seconds = f.getnframes() / RATE
            listener.press()
            time.sleep(seconds + 0.5)  # die nachgestellte Aufnahme läuft etwas schneller als in echt
            listener.release()
            assert until(lambda: (listener.status()["heard"] or {}).get("id") == i), listener.status()
            heard = listener.status()["heard"]
            print(f"{text} -> {heard['text']!r} {heard['kind']} {heard['intents']}")
            if (heard["kind"], heard["intents"]) != ("sure", [intent]):
                wrong.append((text, heard))
    finally:
        listener.close()
    assert not wrong
