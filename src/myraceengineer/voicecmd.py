"""Sprachbefehle auf Knopfdruck, offline mit Vosk (optional: ``pip install -e ".[listen]"``).

Gehört wird nur nach dem Knopfdruck, höchstens ``LISTEN_S`` Sekunden. Das Sprachmodell liegt in
``data/vosk/<Modellordner>``, z. B. ``vosk-model-small-de-0.15``.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Callable, Collection
from pathlib import Path

LISTEN_S = 4.0
RATE = 16000

# Aktion -> Wendungen; die längste, die vollständig im Gehörten vorkommt, zählt. Aktionen, die es (noch) nicht gibt
# oder die ausgeschaltet sind, überspringt parse().
PHRASES = {
    "de": {
        "pit_tyres": ("vier reifen", "reifen wechseln", "neue reifen"),
        "pit_no_tyres": ("keine reifen", "keine neue reifen", "keine neuen reifen"),
        "pit_fuel": ("nachtanken", "tanken", "sprit nachfüllen"),
        "pit_no_fuel": ("nicht tanken", "kein sprit"),
        "pit_repair": ("schnelle reparatur", "schnell reparatur", "reparieren"),
        "pit_windscreen": ("scheibe putzen", "scheibe reinigen"),
        "pit_clear": ("alles abwählen", "boxenstopp streichen"),
        "fuel_status": ("wie viel sprit", "wieviel sprit", "sprit stand", "wie weit reicht"),
        "position": ("welche position", "welcher platz", "wo bin ich"),
        "last_lap": ("letzte runde", "rundenzeit"),
        "time_left": ("wie lange noch", "restzeit", "wie viele runden"),
        "friend": ("wo ist mein freund", "was macht mein freund"),
        "ahead": ("wer ist vor mir", "vordermann"),
        "behind": ("wer ist hinter mir", "hintermann"),
        "corner": ("nächste kurve",),
        "ffb": ("force feedback", "lenkrad stärke", "wie stark ist das lenkrad"),
        "quiet": ("funkstille", "sei ruhig", "du darfst wieder reden"),
    },
    "en": {
        "pit_tyres": ("four tyres", "change tyres", "new tyres"),
        "pit_no_tyres": ("no tyres", "no new tyres"),
        "pit_fuel": ("refuel", "add fuel"),
        "pit_no_fuel": ("no fuel",),
        "pit_repair": ("fast repair",),
        "pit_windscreen": ("clean the screen",),
        "pit_clear": ("clear pit stop",),
        "fuel_status": ("how much fuel", "fuel status"),
        "position": ("my position", "where am i"),
        "last_lap": ("last lap", "lap time"),
        "time_left": ("time left", "laps left"),
        "friend": ("where is my friend",),
        "ahead": ("who is ahead",),
        "behind": ("who is behind",),
        "corner": ("next corner",),
        "ffb": ("force feedback", "wheel strength"),
        "quiet": ("be quiet", "radio silence", "you can talk"),
    },
}


def parse(text: str, lang: str, allowed: Collection[str]) -> str | None:
    """Aktion aus `allowed` zum gehörten Text; "nicht tanken" geht vor "tanken"."""
    heard = f" {' '.join(text.lower().split())} "
    found = [(len(p), action) for action, phrases in PHRASES[lang].items() for p in phrases if f" {p} " in heard]
    action = max(found)[1] if found else None
    return action if action in allowed else None


def find_model(directory: Path, lang: str) -> Path | None:
    return next((p for p in sorted(directory.glob(f"vosk-model*-{lang}*")) if p.is_dir()), None)


class Listener:
    """Hört auf Knopfdruck einmal zu und gibt den erkannten Text an ``on_text``."""

    def __init__(self, directory: Path, device: Callable[[], str]) -> None:
        self.directory, self.device = Path(directory), device
        self._models: dict[str, object] = {}
        self._busy = threading.Lock()

    def problem(self, lang: str) -> str | None:
        try:
            import sounddevice  # noqa: F401
            import vosk  # noqa: F401
        except (ImportError, OSError):
            return "Spracherkennung nicht installiert: pip install -e .[listen]"
        if find_model(self.directory, lang) is None:
            return f"Kein Sprachmodell in {self.directory}"
        return None

    def listen(self, lang: str, on_text: Callable[[str], object]) -> str | None:
        """Startet im Hintergrund; liefert sofort eine Fehlermeldung oder None."""
        if problem := self.problem(lang):
            return problem
        if self._busy.acquire(blocking=False):
            threading.Thread(target=self._run, args=(lang, on_text), name="listen", daemon=True).start()
        return None

    def _run(self, lang: str, on_text) -> None:
        try:
            import sounddevice
            import vosk

            vosk.SetLogLevel(-1)
            if lang not in self._models:
                self._models[lang] = vosk.Model(str(find_model(self.directory, lang)))
            words = sorted({p for phrases in PHRASES[lang].values() for p in phrases})
            recognizer = vosk.KaldiRecognizer(self._models[lang], RATE, json.dumps([*words, "[unk]"], ensure_ascii=False))
            chunks: queue.Queue = queue.Queue()
            wanted = self.device().casefold()
            device = next((i for i, d in enumerate(sounddevice.query_devices())
                           if wanted and d["max_input_channels"] > 0 and wanted in d["name"].casefold()), None)
            text, end = "", time.monotonic() + LISTEN_S
            with sounddevice.RawInputStream(samplerate=RATE, blocksize=4000, device=device, dtype="int16",
                                            channels=1, callback=lambda data, *_: chunks.put(bytes(data))):
                while time.monotonic() < end and not text:
                    try:
                        if recognizer.AcceptWaveform(chunks.get(timeout=0.5)):
                            text = json.loads(recognizer.Result()).get("text", "")
                    except queue.Empty:
                        pass
            on_text(text or json.loads(recognizer.FinalResult()).get("text", ""))
        except Exception as exc:  # kein Mikrofon o. Ä. darf die Session nicht stören
            print(f"\nSpracherkennung: {exc}")
        finally:
            self._busy.release()
