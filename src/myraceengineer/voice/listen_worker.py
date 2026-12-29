"""Hörprozess: nimmt auf, solange die Sprechtaste gehalten wird, und macht mit Vosk Text daraus.

Läuft getrennt von der App, damit die Erkennung die Telemetrie nicht bremst. Das Mikrofon ist nur zwischen START und STOP
offen; die Aufnahme bleibt im Arbeitsspeicher und wird nach der Erkennung verworfen, außer STOP nennt eine Datei (Personentest).
Aufruf: python -m myraceengineer.voice.listen_worker MODELL SPRACHE [MIKROFON [WÖRTER]], WÖRTER = weitere als JSON-Liste
Eingabe je Zeile: START, STOP [WAV-Datei]. Ausgabe je Zeile: MISSING [Wörter, die das Modell nicht kennt], READY, OPEN (ab jetzt wird aufgenommen), TEXT {"text", "silent" [, "hint": quiet oder cut]}, ERROR Grund.
"""

from __future__ import annotations

import json
import signal
import sys
import threading
import time
import wave
from array import array
from collections.abc import Callable, Iterable

from myraceengineer.understanding import vocabulary
from myraceengineer.voice.microphone import RATE, Microphone, MicrophoneError, open_microphone

TAIL_S = 0.2  # so lange läuft die Aufnahme nach dem Loslassen weiter: Man lässt oft etwas zu früh los
MAX_S = 15.0
MIN_S = 0.3  # kürzer ist kein Satz, die Taste wurde nur angetippt
SILENT = 100  # Spitzenwert von 32767; darunter liefert das Mikrofon praktisch nichts
LOUD = 0.6  # auf diesen Spitzenwert wird leise Sprache angehoben
MAX_GAIN = 20.0
QUIET = 1000  # leiser reicht MAX_GAIN nicht mehr ganz
UNKNOWN = "[unk]"  # so nennt Vosk alles außerhalb des Wortschatzes


class Recording:
    """Eine Aufnahme von open() bis finish()."""

    def __init__(self, mic: Microphone, on_open: Callable[[], None]) -> None:
        self._mic, self._on_open = mic, on_open
        self._data = bytearray()
        self._thread = threading.Thread(target=self._run, name="recording", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while block := self._mic.read():
            if not self._data:
                self._on_open()
            self._data += block
            if len(self._data) >= MAX_S * RATE * 2:
                return

    def finish(self) -> array[int]:
        self._mic.close()
        self._thread.join(2)
        data = bytes(self._data)
        sound = array("h", data[:len(data) // 2 * 2])
        if sys.byteorder == "big":
            sound.byteswap()
        return sound


def louder(sound: array[int]) -> array[int]:
    peak = max(map(abs, sound), default=0)
    gain = min(MAX_GAIN, LOUD * 32767 / peak) if peak else 1.0
    return sound if gain <= 1 else array("h", (int(x * gain) for x in sound))


def make_recognizer(model_path: str, lang: str, extra: Iterable[str] = (), report: Callable[[list[str]], None] = lambda missing: None) -> Callable[[bytes], str]:
    import vosk

    vosk.SetLogLevel(-1)
    model = vosk.Model(model_path)
    wanted = sorted({*vocabulary(lang), *extra})
    known = [word for word in wanted if model.vosk_model_find_word(word) >= 0]
    report([word for word in wanted if word not in known])
    grammar = json.dumps([" ".join(known), UNKNOWN], ensure_ascii=False)

    def recognize(sound: bytes) -> str:
        recognizer = vosk.KaldiRecognizer(model, RATE, grammar)
        recognizer.AcceptWaveform(sound)
        return str(json.loads(recognizer.FinalResult())["text"])

    recognize(bytes(RATE))  # der erste Lauf dauert länger
    return recognize


def result(sound: array[int], recognize: Callable[[bytes], str]) -> dict[str, object]:
    """silent: kein Ton oder nur angetippt. Ohne Text wurde gesprochen, aber nichts Bekanntes."""
    if len(sound) < MIN_S * RATE or max(map(abs, sound)) < SILENT:
        return {"text": "", "silent": True}
    heard = recognize(louder(sound).tobytes()).split()
    return {"text": " ".join(w for w in heard if w != UNKNOWN), "silent": not heard}


def hint(sound: array[int]) -> str:
    """Woran es gelegen haben kann: quiet = zu leise, cut = am Ende wird noch gesprochen, die Taste ging zu früh hoch. Sonst leer."""
    if max(map(abs, sound), default=0) < QUIET:
        return "quiet"
    step = RATE // 50
    loud = [sum(x * x for x in sound[i:i + step]) / step for i in range(0, len(sound) - step + 1, step)]
    ranked = sorted(loud)
    if len(loud) < 10:
        return ""
    floor, speech, end = ranked[len(ranked) // 10], ranked[len(ranked) * 9 // 10], sum(loud[-3:]) / 3
    return "cut" if end > speech / 4 and speech > 30 * floor else ""  # bei Dauerlärm ist das Ende immer laut


def save(sound: array[int], path: str) -> None:
    try:
        with wave.open(path, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(sound.tobytes())
    except OSError:
        pass  # dann fehlt nur die Aufnahme, erkannt wird trotzdem


def serve(commands: Iterable[str], out: Callable[[str], None], recognize: Callable[[bytes], str], open_mic: Callable[[], Microphone]) -> None:
    recording: Recording | None = None
    try:
        for line in commands:
            command, _, path = line.strip().partition(" ")
            if command == "START" and recording is None:
                try:
                    recording = Recording(open_mic(), lambda: out("OPEN"))
                except (MicrophoneError, OSError) as exc:
                    out(f"ERROR {exc}")
            elif command == "STOP" and recording is not None:
                time.sleep(TAIL_S)
                sound, recording = recording.finish(), None
                if path and sound:
                    save(sound, path)
                heard = result(sound, recognize)
                if not heard["silent"] and (why := hint(sound)):
                    heard["hint"] = why
                out("TEXT " + json.dumps(heard))
    finally:
        if recording is not None:  # die App ist weg: Mikrofon schließen
            recording.finish()


def main() -> None:
    for number in (signal.SIGINT, signal.SIGTERM):  # gelten der App; ist sie weg, endet die Eingabe und damit auch dieser Prozess
        signal.signal(number, signal.SIG_IGN)
    model_path, lang, device = sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""
    lock = threading.Lock()

    def out(line: str) -> None:
        with lock:
            sys.stdout.buffer.write((line + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()

    extra = json.loads(sys.argv[4]) if len(sys.argv) > 4 else []
    recognize = make_recognizer(model_path, lang, extra, lambda missing: out("MISSING " + json.dumps(missing)))
    out("READY")
    serve((raw.decode("utf-8", "replace") for raw in iter(sys.stdin.buffer.readline, b"")), out, recognize, lambda: open_microphone(device))


if __name__ == "__main__":
    main()
