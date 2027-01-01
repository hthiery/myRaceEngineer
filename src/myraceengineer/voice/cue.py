"""Kurze Klänge, die ohne Warteschlange sofort abgespielt werden: Bremssignal und Signaltöne der Spracheingabe.

"voice" = das Wort "Jetzt" (nur mit Piper-Stimme, sonst Töne), "tone" = zwei tiefe Töne und ein hoher;
der hohe Ton ist der Bremspunkt. SIGNALS: Mikrofon offen, nicht verstanden.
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
SIGNALS = {"open": ((0.0, 750, 0.07),), "failed": ((0.0, 440, 0.1), (0.14, 330, 0.16))}  # Beginn in s, Hz, Dauer in s
WORD = {"de": "Jetzt!", "en": "Now!"}


def tone_wav(volume: int) -> bytes:
    """Countdown als WAV: tiefe Töne bei 0 und 0,5 s, der hohe bei TONE_LEAD_S."""
    return _tones(((0.0, 700, 0.09), (TONE_LEAD_S / 2, 700, 0.09), (TONE_LEAD_S, 1300, 0.22)), volume)


def _tones(tones: tuple[tuple[float, int, float], ...], volume: int) -> bytes:
    """tones: Beginn in s, Frequenz in Hz, Dauer in s."""
    start, _, length = tones[-1]
    out = array.array("h", bytes(2 * int((start + length + 0.03) * RATE)))
    for start, freq, length in tones:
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


def _play_data(data: bytes) -> None:
    if sys.platform != "win32":
        play_wav(data)
        return
    import winsound

    winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)


def play_signal(kind: str, volume: int) -> None:
    """Signalton aus SIGNALS; kehrt sofort zurück."""
    def run() -> None:
        try:
            _play_data(_tones(SIGNALS[kind], volume))
        except (ImportError, RuntimeError, OSError, subprocess.SubprocessError):
            pass  # kein Ausgabegerät

    threading.Thread(target=run, name="signal", daemon=True).start()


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
        if self._spoken and render is not None:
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
