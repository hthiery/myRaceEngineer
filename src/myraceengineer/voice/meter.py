"""Mikrofontest: zeigt den Pegel, solange er läuft. Es wird nichts erkannt und nichts gespeichert."""

from __future__ import annotations

import math
import sys
import threading
import time
from array import array
from collections.abc import Callable

from myraceengineer.voice.microphone import Microphone, MicrophoneError, open_microphone

MAX_S = 15.0  # danach endet der Test von selbst
LOST_S = 2.0  # so lange ohne Nachfrage: Die Seite ist zu, also Mikrofon schließen
FLOOR_DB = -60.0  # Pegel 0 der Anzeige
SILENT = 100  # Spitzenwert von 32767; darunter liefert das Mikrofon praktisch nichts, wie in listen_worker
GOOD = 1000  # ab hier hebt die Spracherkennung leise Sprache weit genug an
LOUD = 32000  # übersteuert
FALL = 0.85  # so weit fällt die Anzeige je Block von 20 ms


def level(peak: float) -> int:
    """Spitzenwert als 0 bis 100, logarithmisch wie das Gehör."""
    return 0 if peak < 1 else max(0, min(100, round(100 * (1 - 20 * math.log10(peak / 32767) / FLOOR_DB))))


class MicrophoneMeter:
    def __init__(self, opener: Callable[[str], Microphone] = open_microphone) -> None:
        self._opener = opener
        self._lock = threading.Lock()
        self._mic: Microphone | None = None
        self._now = self._top = 0.0
        self._asked = 0.0
        self._error, self._used = "", False

    def start(self, device: str) -> None:
        self.stop()
        with self._lock:
            self._now = self._top = 0.0
            self._error, self._used, self._asked = "", True, time.monotonic()
            try:
                mic = self._mic = self._opener(device)
            except (MicrophoneError, OSError) as exc:
                self._error = str(exc)
                return
        threading.Thread(target=self._run, args=(mic,), name="microphone-test", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            mic, self._mic = self._mic, None
        if mic is not None:
            mic.close()

    def _run(self, mic: Microphone) -> None:
        end, received = time.monotonic() + MAX_S, False
        while block := mic.read():
            received = True
            sound = array("h", block[:len(block) // 2 * 2])
            if sys.byteorder == "big":
                sound.byteswap()
            peak = max(map(abs, sound), default=0)
            now = time.monotonic()
            with self._lock:
                if self._mic is not mic:
                    return
                self._now, self._top = max(peak, self._now * FALL), max(peak, self._top)
                if now > end or now - self._asked > LOST_S:
                    break
        with self._lock:
            if self._mic is not mic:  # beendet oder neu gestartet; geschlossen hat es stop()
                return
            self._mic = None
            if not received:
                self._error = "Das Mikrofon liefert keinen Ton"
        mic.close()

    def status(self) -> dict:
        """result: "" = noch nie getestet, sonst silent, quiet, good oder loud nach dem lautesten Ton."""
        with self._lock:
            self._asked = time.monotonic()
            result = "" if not self._used or self._error else "silent" if self._top < SILENT else "quiet" if self._top < GOOD else "good" if self._top < LOUD else "loud"
            return {"running": self._mic is not None, "level": level(self._now) if self._mic is not None else 0, "result": result, "error": self._error}
