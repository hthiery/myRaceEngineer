"""Sprachausgabe.

Unter Windows spricht ein dauerhaft laufender PowerShell-Prozess über System.Speech (SAPI),
ohne zusätzliche Python-Pakete. Ansagen laufen über eine Warteschlange in einem eigenen
Thread, damit die Telemetrie-Verarbeitung nie blockiert. Veraltete Ansagen werden verworfen.
"""

from __future__ import annotations

import base64
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

# Eine Ansage, die länger als so viele Sekunden wartet, ist nicht mehr aktuell.
DEFAULT_MAX_AGE = 8.0


class Speaker(Protocol):
    def say(self, text: str, priority: int = 1) -> None:
        """Ansage einreihen (höhere Priorität zuerst). Darf nicht blockieren."""

    def close(self) -> None: ...


class NullSpeaker:
    def say(self, text: str, priority: int = 1) -> None:
        pass

    def close(self) -> None:
        pass


class PrintSpeaker:
    """Gibt Ansagen in der Konsole aus (für andere Betriebssysteme und Tests)."""

    def __init__(self, stream=None) -> None:
        self.stream = stream or sys.stdout

    def say(self, text: str, priority: int = 1) -> None:
        print(f"\n🔊 {text}", file=self.stream, flush=True)

    def close(self) -> None:
        pass


class CallbackSpeaker:
    """Leitet Ansagen an eine Funktion weiter (Tests, Dashboard)."""

    def __init__(self, fn: Callable[[str, int], None]) -> None:
        self.fn = fn

    def say(self, text: str, priority: int = 1) -> None:
        self.fn(text, priority)

    def close(self) -> None:
        pass


@dataclass(order=True)
class _Item:
    sort_key: tuple
    text: str = field(compare=False)
    created: float = field(compare=False)


_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SetOutputToDefaultAudioDevice()
$want = '__VOICE__'
$lang = '__LANG__'
$voices = $s.GetInstalledVoices() | Where-Object { $_.Enabled }
$v = $null
if ($want) { $v = $voices | Where-Object { $_.VoiceInfo.Name -like "*$want*" } | Select-Object -First 1 }
if (-not $v) { $v = $voices | Where-Object { $_.VoiceInfo.Culture.Name -like "$lang*" } | Select-Object -First 1 }
if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }
$s.Rate = __RATE__
$s.Volume = __VOLUME__
[Console]::Out.WriteLine('READY ' + $s.Voice.Name)
[Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  if ($line.Length -gt 0) { $s.Speak($line) }
  [Console]::Out.WriteLine('DONE')
  [Console]::Out.Flush()
}
"""


def build_ps_script(lang: str = "de", voice: str = "", rate: int = 1, volume: int = 100) -> str:
    """PowerShell-Skript für den Sprechprozess (Werte werden geprüft, nicht frei eingesetzt)."""
    if not lang.isalpha():
        raise ValueError("Ungültige Sprache")
    if any(c in voice for c in "'\"`$;\r\n"):
        raise ValueError("Ungültiger Stimmenname")
    rate = max(-10, min(10, int(rate)))
    volume = max(0, min(100, int(volume)))
    return (
        _PS_SCRIPT.replace("__VOICE__", voice)
        .replace("__LANG__", lang)
        .replace("__RATE__", str(rate))
        .replace("__VOLUME__", str(volume))
    )


class WindowsSpeaker:
    """Windows-Sprachausgabe über System.Speech in einem PowerShell-Hintergrundprozess."""

    def __init__(
        self,
        lang: str = "de",
        voice: str = "",
        rate: int = 1,
        volume: int = 100,
        max_age: float = DEFAULT_MAX_AGE,
    ) -> None:
        exe = shutil.which("powershell") or shutil.which("pwsh")
        if exe is None:
            raise RuntimeError("PowerShell nicht gefunden – Sprachausgabe nur unter Windows")
        self.max_age = max_age
        self._queue: queue.PriorityQueue[_Item] = queue.PriorityQueue()
        self._counter = 0
        self._closed = False
        self.spoken = 0
        self.dropped = 0
        # Skript als -EncodedCommand (UTF-16LE, Base64): stdin bleibt frei für die Ansagen.
        encoded = base64.b64encode(build_ps_script(lang, voice, rate, volume).encode("utf-16-le")).decode("ascii")
        self._proc = subprocess.Popen(
            [exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.voice_name = self._read_until("READY").removeprefix("READY ").strip()
        self._thread = threading.Thread(target=self._run, name="speaker", daemon=True)
        self._thread.start()

    def say(self, text: str, priority: int = 1) -> None:
        if self._closed or not text.strip():
            return
        self._counter += 1
        clean = " ".join(text.split())
        self._queue.put(_Item((-priority, self._counter), clean, time.monotonic()))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put(_Item((-999, 0), "", 0.0))  # Thread aufwecken
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            self._proc.wait(timeout=5)
        except Exception:
            self._proc.kill()

    def abort(self) -> None:
        """Sofort verstummen, auch mitten in einer Ansage."""
        self._closed = True
        self._queue.put(_Item((-999, 0), "", 0.0))
        self._proc.kill()

    def _run(self) -> None:
        while not self._closed:
            item = self._queue.get()
            if self._closed:
                self._queue.task_done()
                break
            if time.monotonic() - item.created > self.max_age:
                self.dropped += 1  # veraltet
                self._queue.task_done()
                continue
            try:
                self._write(item.text)
                self._read_until("DONE")
                self.spoken += 1
            except (OSError, ValueError):
                break
            finally:
                self._queue.task_done()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Warten, bis alle eingereihten Ansagen gesprochen oder verworfen sind."""
        end = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.05)
        return self._queue.unfinished_tasks == 0

    def _write(self, line: str) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write((line + "\n").encode("utf-8"))
        self._proc.stdin.flush()

    def _read_until(self, prefix: str) -> str:
        assert self._proc.stdout is not None
        while True:
            raw = self._proc.stdout.readline()
            if not raw:
                raise OSError("Sprachprozess beendet")
            line = raw.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
            if line.startswith(prefix):
                return line


def list_voices() -> list[dict]:
    """Installierte Windows-Stimmen (Name, Sprache, Geschlecht)."""
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if exe is None:
        return []
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { "
        "$_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.Name + '|' + $_.VoiceInfo.Gender }"
    )
    out = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    voices = []
    for line in out.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split("|")
        if len(parts) == 3:
            voices.append({"name": parts[0], "culture": parts[1], "gender": parts[2]})
    return voices


def make_speaker(kind: str, lang: str = "de", voice: str = "", rate: int = 1, volume: int = 100) -> Speaker:
    """kind: 'windows', 'print' oder 'auto' (Windows, sonst Konsole)."""
    if kind == "print":
        return PrintSpeaker()
    if kind == "none":
        return NullSpeaker()
    if kind in ("auto", "windows"):
        try:
            return WindowsSpeaker(lang=lang, voice=voice, rate=rate, volume=volume)
        except (RuntimeError, OSError):
            if kind == "windows":
                raise
            return PrintSpeaker()
    raise ValueError(f"Unbekannte Sprachausgabe: {kind}")
