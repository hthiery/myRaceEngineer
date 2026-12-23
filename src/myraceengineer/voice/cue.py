"""Bremssignal: ein vorab erzeugter kurzer Klang, der ohne Warteschlange sofort abgespielt wird.

"voice" = das Wort "Jetzt" (nur mit Piper-Stimme, sonst Töne), "tone" = zwei tiefe Töne und ein hoher;
der hohe Ton ist der Bremspunkt.
"""

from __future__ import annotations

import array
import io
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path

RATE = 22050
TONE_LEAD_S = 1.0  # so lange vor dem Bremspunkt beginnt der Countdown
WORD = {"de": "Jetzt!", "en": "Now!"}


def tone_wav(volume: int) -> bytes:
    """Countdown als WAV: tiefe Töne bei 0 und 0,5 s, der hohe bei TONE_LEAD_S."""
    out = array.array("h", bytes(2 * int((TONE_LEAD_S + 0.25) * RATE)))
    for start, freq, length in ((0.0, 700, 0.09), (TONE_LEAD_S / 2, 700, 0.09), (TONE_LEAD_S, 1300, 0.22)):
        n = int(length * RATE)
        for i in range(n):
            fade = min(1.0, i / 100, (n - i) / 400)  # ohne Knacken
            out[int(start * RATE) + i] = int(32767 * 0.5 * volume / 100 * fade * math.sin(2 * math.pi * freq * i / RATE))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(out.tobytes())
    return buf.getvalue()


def linux_player() -> str | None:
    """Programm, das unter Linux WAV-Dateien abspielt."""
    return next(filter(None, map(shutil.which, ("paplay", "pw-play", "aplay"))), None)


def play_wav(data: bytes) -> None:
    """WAV unter Linux abspielen; kehrt nach dem Ende zurück."""
    player = linux_player()
    if player is None:
        return
    with tempfile.TemporaryFile() as f:  # ohne Namen: bleibt auch bei einem Abbruch nicht liegen
        f.write(data)
        f.seek(0)
        subprocess.run([player, "/dev/stdin"], stdin=f, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=60)


def _play_file(path: Path) -> None:
    if sys.platform != "win32":
        play_wav(path.read_bytes())
        return
    import winsound

    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)


class BrakeCue:
    """Hält den Klang bereit; play() kehrt sofort zurück."""

    def __init__(self, kind: str, lang: str, volume: int, speaker=None, play=None) -> None:
        self._dir = Path(tempfile.mkdtemp(prefix="mre-cue-"))
        self._tone, self._word = self._dir / "tone.wav", self._dir / "word.wav"
        self._tone.write_bytes(tone_wav(volume))
        self._play = play or _play_file
        self._wake = threading.Event()
        self._closed = False
        self._next = self._tone
        render = getattr(speaker, "render_file", None)
        self._spoken = kind == "voice" and render is not None
        if self._spoken:
            render(WORD[lang], self._word)  # im Hintergrund; bis dahin Töne
        threading.Thread(target=self._run, name="brake-cue", daemon=True).start()

    @property
    def lead(self) -> float:
        """So viele Sekunden vor dem eigentlichen Signal muss play() kommen."""
        return 0.0 if self._spoken and self._word.is_file() else TONE_LEAD_S

    def play(self) -> None:
        self._next = self._word if self.lead == 0.0 else self._tone
        self._wake.set()

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            if self._closed:
                break
            try:
                self._play(self._next)
            except (ImportError, RuntimeError, OSError, subprocess.SubprocessError):
                pass  # kein Ausgabegerät
        shutil.rmtree(self._dir, ignore_errors=True)
