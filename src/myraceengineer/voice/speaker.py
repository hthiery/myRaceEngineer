"""Sprachausgabe.

Unter Windows spricht ein dauerhaft laufender PowerShell-Prozess über System.Speech (SAPI),
ohne zusätzliche Python-Pakete. Ist Piper installiert und eine Stimme dafür da, spricht stattdessen
diese natürlichere Stimme (piper_worker.py). Unter Linux spricht sonst eSpeak NG. Ansagen laufen über eine Warteschlange in einem eigenen
Thread, damit die Telemetrie-Verarbeitung nie blockiert. Veraltete Ansagen werden verworfen.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from myraceengineer.voice.cue import linux_player
from myraceengineer.voice.piper_worker import FILE_MARK, TONES, split_tone, spoken

# Eine Ansage, die länger als so viele Sekunden wartet, ist nicht mehr aktuell.
DEFAULT_MAX_AGE = 8.0
STUCK_AFTER = 60.0  # s: so lange spricht keine Ansage


LONG_TEXT_TTL = 45.0  # s, für die Teile einer langen Ansage
PART_CHARS = 60  # so lang wird ein Teil mindestens, wenn noch Sätze folgen: jeder Teil beginnt mit dem Knacken im Funk


def _split(text: str) -> list[str]:
    """Lange Ansage an Satzenden teilen; kurze Sätze bleiben zusammen."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?]) (?=[A-ZÄÖÜ])", text):
        if parts and len(parts[-1]) + len(sentence) < PART_CHARS:
            parts[-1] += " " + sentence
        else:
            parts.append(sentence)
    return parts


class Speaker(Protocol):
    def say(self, text: str, priority: int = 1, upset: bool = False, ttl: float | None = None, breaks: bool = False,
            mood: str = "") -> None:
        """Ansage einreihen (höhere Priorität zuerst). Darf nicht blockieren. upset: aufgebracht sprechen. ttl: nach so
        vielen Sekunden Warten verwerfen (z. B. "Auto links"). breaks: lange Ansage, zwischen deren Sätzen Wichtigeres drankommt.
        mood: "happy" oder "sad" klingt erfreut oder enttäuscht (TONES)."""

    def close(self) -> None: ...


class NullSpeaker:
    def say(self, text: str, priority: int = 1, upset: bool = False, ttl: float | None = None, breaks: bool = False,
            mood: str = "") -> None:
        pass

    def close(self) -> None:
        pass


class PrintSpeaker:
    """Gibt Ansagen in der Konsole aus (für andere Betriebssysteme und Tests)."""

    def __init__(self, stream=None) -> None:
        self.stream = stream or sys.stdout

    def say(self, text: str, priority: int = 1, upset: bool = False, ttl: float | None = None, breaks: bool = False,
            mood: str = "") -> None:
        print(f"\n🔊 {text}", file=self.stream, flush=True)

    def close(self) -> None:
        pass


class CallbackSpeaker:
    """Leitet Ansagen an eine Funktion weiter (Tests, Dashboard)."""

    def __init__(self, fn: Callable[[str, int], None]) -> None:
        self.fn = fn

    def say(self, text: str, priority: int = 1, upset: bool = False, ttl: float | None = None, breaks: bool = False,
            mood: str = "") -> None:
        self.fn(text, priority)

    def close(self) -> None:
        pass


@dataclass(order=True)
class _Item:
    sort_key: tuple
    text: str = field(compare=False)
    created: float = field(compare=False)
    ttl: float | None = field(default=None, compare=False)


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
  $pitch = ''
  if ($line.StartsWith("`tUPSET`t")) { $line = $line.Substring(7); $s.Rate = [Math]::Min(10, __RATE__ + 2) }
  elseif ($line.StartsWith("`tHAPPY`t")) { $line = $line.Substring(7); $s.Rate = [Math]::Min(10, __RATE__ + 1); $pitch = '+15%' }
  elseif ($line.StartsWith("`tSAD`t")) { $line = $line.Substring(5); $s.Rate = [Math]::Max(-10, __RATE__ - 1); $pitch = '-15%' }
  if ($line.Length -gt 0) {
    [Console]::Out.WriteLine('PLAY'); [Console]::Out.Flush()
    if ($pitch) {
      $xml = "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='" + $s.Voice.Culture.Name + "'><prosody pitch='$pitch'>" + [Security.SecurityElement]::Escape($line) + '</prosody></speak>'
      try { $s.SpeakSsml($xml) } catch { $s.Speak($line) }
    } else { $s.Speak($line) }
  }
  $s.Rate = __RATE__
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


class _QueueSpeaker:
    """Warteschlange mit eigenem Thread; _speak() spricht eine Ansage und kehrt danach zurück."""

    def __init__(self, max_age: float = DEFAULT_MAX_AGE) -> None:
        self.max_age = max_age
        self._queue: queue.PriorityQueue[_Item] = queue.PriorityQueue()
        self._counter = 0
        self._cut = (0, 0)  # drop_below(): bis zu dieser Nummer verwerfen, was weniger wichtig ist
        self._closed = False
        self.spoken = 0
        self.dropped = 0
        self._speaking: float | None = None  # seit wann die laufende Ansage gesprochen wird
        self.on_air = False  # gerade ist etwas zu hören (die Rechenzeit davor zählt nicht)
        self._thread = threading.Thread(target=self._run, name="speaker", daemon=True)
        self._thread.start()

    def say(self, text: str, priority: int = 1, upset: bool = False, ttl: float | None = None, breaks: bool = False,
            mood: str = "") -> None:
        if self._closed or not text.strip():
            return
        clean = " ".join(text.split())
        parts = _split(clean) if breaks else [clean]
        tone = TONES.get("upset" if upset else mood)
        for part in parts:
            self._counter += 1
            wait = LONG_TEXT_TTL if ttl is None and len(parts) > 1 else ttl  # die hinteren Teile warten auf die vorderen
            self._queue.put(_Item((-priority, self._counter), (tone.mark if tone else "") + part, time.monotonic(), wait))

    def drop_below(self, priority: int) -> None:
        """Was schon wartet und weniger wichtig ist, nicht mehr sprechen; die laufende Ansage redet aus."""
        self._cut = (self._counter, priority)

    @property
    def broken(self) -> bool:
        """Sprechprozess beendet oder hängen geblieben."""
        since = self._speaking
        return not self._closed and (not self._thread.is_alive()
                                     or (since is not None and time.monotonic() - since > STUCK_AFTER))

    @property
    def busy(self) -> bool:
        """Eine Ansage läuft oder wartet."""
        return not self.broken and self._queue.unfinished_tasks > 0

    def _speak(self, text: str) -> None:
        raise NotImplementedError

    def _run(self) -> None:
        while not self._closed:
            item = self._queue.get()
            if self._closed:
                self._queue.task_done()
                break
            number, least = self._cut
            cut = item.sort_key[1] <= number and -item.sort_key[0] < least
            if cut or time.monotonic() - item.created > (self.max_age if item.ttl is None else item.ttl):
                self.dropped += 1  # veraltet oder seit der Funkstille unerwünscht
                self._queue.task_done()
                continue
            self._speaking = time.monotonic()
            try:
                self._speak(item.text)
                self.spoken += 1
            except (OSError, ValueError):
                break
            finally:
                self._speaking = None
                self.on_air = False
                self._queue.task_done()

    def wait_idle(self, timeout: float = 120.0) -> bool:
        """Warten, bis alle eingereihten Ansagen gesprochen oder verworfen sind."""
        end = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.05)
        return self._queue.unfinished_tasks == 0


class _ProcessSpeaker(_QueueSpeaker):
    """Spricht über einen Hintergrundprozess: eine Zeile je Ansage, Antwort PLAY (ab jetzt hörbar) und DONE, am Anfang READY."""

    def __init__(
        self,
        command: list[str],
        max_age: float = DEFAULT_MAX_AGE,
    ) -> None:
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=True,  # eigene Prozessgruppe für _kill(); unter Windows ohne Wirkung
        )
        self.voice_name = self._read_until("READY").removeprefix("READY ").strip()
        super().__init__(max_age)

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
            self._kill()

    def abort(self) -> None:
        """Sofort verstummen, auch mitten in einer Ansage."""
        self._closed = True
        self._queue.put(_Item((-999, 0), "", 0.0))
        self._kill()

    def _kill(self) -> None:
        """Unter Linux samt Abspielprogramm, sonst spräche die Ansage zu Ende."""
        if sys.platform == "win32":
            self._proc.kill()
        elif self._proc.poll() is None:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _speak(self, text: str) -> None:
        self._write(text)
        self._read_until("DONE")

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
            if line == "PLAY":
                self.on_air = True


class WindowsSpeaker(_ProcessSpeaker):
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
        # Skript als -EncodedCommand (UTF-16LE, Base64): stdin bleibt frei für die Ansagen.
        encoded = base64.b64encode(build_ps_script(lang, voice, rate, volume).encode("utf-16-le")).decode("ascii")
        super().__init__([exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], max_age)


def piper_in_app() -> bool:
    """Piper ist mit der App installiert (Extra "voice")."""
    return importlib.util.find_spec("piper_tts") is not None


def own_piper(voices_dir: Path) -> Path:
    """Hierhin installiert die App Piper auf Klick (piper_install.py); je Python-Version ein Ordner, denn andere Pakete passen nicht."""
    return Path(voices_dir).with_name("piper") / f"cp{sys.version_info[0]}{sys.version_info[1]}"


def piper_command(voice: dict, rate: int = 1, volume: int = 100, radio: bool = False) -> list[str]:
    return [sys.executable, "-m", "myraceengineer.voice.piper_worker", voice["path"], voice["culture"][:2], str(int(rate)), str(int(volume)),
            "1" if radio else "0", voice.get("packages", "")]


class PiperSpeaker(_ProcessSpeaker):
    """Natürlichere Stimme, offline berechnet (Paket piper-tts und eine Stimme als .onnx-Datei)."""

    def __init__(self, voice: dict, rate: int = 1, volume: int = 100, radio: bool = False,
                 max_age: float = DEFAULT_MAX_AGE) -> None:
        super().__init__(piper_command(voice, rate, volume, radio), max_age)
        self.voice_name = voice["label"]

    def render_file(self, text: str, path: Path) -> None:
        """Text im Hintergrund als WAV ablegen statt sprechen."""
        self._counter += 1
        self._queue.put(_Item((-100, self._counter), f"{FILE_MARK}{path}\t{text}", time.monotonic()))


_ESPEAK_VOICES = [
    {"name": "espeak-de", "culture": "de-DE", "gender": "", "label": "eSpeak NG (Deutsch)"},
    {"name": "espeak-en", "culture": "en-US", "gender": "", "label": "eSpeak NG (English)"},
]


def _espeak() -> str | None:
    return None if sys.platform == "win32" else shutil.which("espeak-ng")


class EspeakSpeaker(_QueueSpeaker):
    """Sprachausgabe unter Linux: je Ansage ein Aufruf von espeak-ng."""

    def __init__(self, lang: str = "de", rate: int = 1, volume: int = 100, max_age: float = DEFAULT_MAX_AGE) -> None:
        exe = _espeak()
        if exe is None:
            raise RuntimeError("espeak-ng nicht gefunden")
        words = round(175 * 3 ** (max(-10, min(10, int(rate))) / 10))  # pro Minute; Tempo wie bei Windows
        loud = max(0, min(100, int(volume)))
        base = [exe, "-v", {"en": "en-us"}.get(lang, lang)]
        self._command = [*base, "-s", str(words), "-a", str(loud), "--stdin"]
        self._tones = {"upset": [*base, "-s", str(round(words * 1.2)), "-a", str(round(loud * 1.5)), "-p", "70", "--stdin"],
                       "happy": [*base, "-s", str(round(words * 1.08)), "-a", str(loud), "-p", "65", "--stdin"],
                       "sad": [*base, "-s", str(round(words * 0.88)), "-a", str(loud), "-p", "35", "--stdin"]}
        self._lang = lang
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.voice_name = "eSpeak NG"
        super().__init__(max_age)

    def _speak(self, text: str) -> None:
        tone, text = split_tone(text)
        with self._lock:
            if self._closed:
                return
            self._proc = subprocess.Popen(self._tones.get(tone, self._command), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL)
        self.on_air = True
        self._proc.communicate(spoken(text, self._lang).encode("utf-8"))

    def close(self) -> None:
        """Die laufende Ansage darf noch ausreden."""
        if self._closed:
            return
        self._closed = True
        self._queue.put(_Item((-999, 0), "", 0.0))  # Thread aufwecken
        self._thread.join(5)
        self.abort()

    def abort(self) -> None:
        """Sofort verstummen, auch mitten in einer Ansage."""
        with self._lock:
            self._closed = True
            if self._proc is not None and self._proc.poll() is None:
                self._proc.kill()
        self._queue.put(_Item((-999, 0), "", 0.0))


def piper_voices(directory: Path | None) -> list[dict]:
    """Piper-Stimmen im Ordner; leer, wenn Piper (oder unter Linux ein Abspielprogramm) fehlt."""
    if directory is None:
        return []
    packages = "" if piper_in_app() else str(own_piper(directory))
    if packages and not Path(packages).is_dir():
        return []
    if sys.platform != "win32" and linux_player() is None:
        return []
    voices = []
    for path in sorted(Path(directory).glob("*.onnx")):
        try:
            config = json.loads(path.with_name(path.name + ".json").read_text(encoding="utf-8"))
            culture = config["language"]["code"].replace("_", "-")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # ohne passende Beschreibung kann Piper die Stimme nicht laden
        label = str(config.get("dataset") or path.stem).replace("_", " ").title()
        voices.append({"name": path.stem, "culture": culture, "gender": "", "label": f"{label} (Piper)",
                       "path": str(path), "packages": packages})
    return voices


def list_voices(piper_dir: Path | None = None) -> list[dict]:
    """Verfügbare Stimmen (Name, Sprache, Geschlecht): Piper zuerst, dann die des Systems."""
    own = [{k: v for k, v in voice.items() if k not in ("path", "packages")} for voice in piper_voices(piper_dir)]
    if _espeak() is not None:
        return own + [dict(v) for v in _ESPEAK_VOICES]
    return own + _windows_voices()


def _windows_voices() -> list[dict]:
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
        stdin=subprocess.DEVNULL,  # die geerbte ist je nach Start der App unbrauchbar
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


def make_speaker(kind: str, lang: str = "de", voice: str = "", rate: int = 1, volume: int = 100,
                 radio: bool = False, piper_dir: Path | None = None) -> Speaker:
    """kind: 'windows', 'print' oder 'auto' (Piper, sonst Windows bzw. eSpeak NG, sonst Konsole).

    voice: Name aus list_voices(); leer = beste Stimme zur Sprache. radio wirkt nur bei Piper.
    """
    if kind == "print":
        return PrintSpeaker()
    if kind == "none":
        return NullSpeaker()
    if kind == "auto":
        found = next((v for v in piper_voices(piper_dir)
                      if v["culture"].startswith(lang) and voice in ("", v["name"])), None)
        if found is not None:
            try:
                return PiperSpeaker(found, rate, volume, radio)
            except OSError as exc:
                print(f"\nPiper-Stimme startet nicht ({exc}) – nutze die Systemstimme")
        if _espeak() is not None:
            return EspeakSpeaker(lang=lang, rate=rate, volume=volume)
    if kind in ("auto", "windows"):
        try:
            return WindowsSpeaker(lang=lang, voice=voice, rate=rate, volume=volume)
        except (RuntimeError, OSError):
            if kind == "windows":
                raise
            return PrintSpeaker()
    raise ValueError(f"Unbekannte Sprachausgabe: {kind}")
