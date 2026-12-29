"""Natürliche Stimme auf Klick installieren: Piper von PyPI, die Stimme von piper-voices.

Piper (GPL-3.0) gehört nicht zur App. Es kommt in einen eigenen Ordner neben den Stimmen, damit es eine Aktualisierung der App
übersteht; nur der Sprechprozess (piper_worker.py) lädt es. Versionen und Prüfsummen stehen fest, siehe piper-requirements.txt.
"""

from __future__ import annotations

import hashlib
import importlib.util
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from myraceengineer.voice.cue import linux_player
from myraceengineer.voice.speaker import own_piper, piper_command, piper_in_app, piper_voices

REQUIREMENTS = Path(__file__).with_name("piper-requirements.txt")
PYTHON = (3, 11), (3, 14)  # dafür gibt es alle Pakete fertig gebaut
PACKAGES_MB = {"win32": 65, "linux": 79}
PIP_S, CHECK_S = 900, 90
_REVISION = "b35e8d70c72a6e090b48d2886a80bce91d8a9593"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class Voice:
    """Stimme von https://huggingface.co/rhasspy/piper-voices; sha256 und Größe für Modell und Beschreibung."""

    name: str
    label: str
    folder: str
    model: tuple[int, str]
    config: tuple[int, str]

    def files(self) -> list[tuple[str, int, str]]:
        return [(f"{self.name}.onnx.json", *self.config), (f"{self.name}.onnx", *self.model)]

    def url(self, file: str) -> str:
        return f"https://huggingface.co/rhasspy/piper-voices/resolve/{_REVISION}/{self.folder}/{file}"


# Nur Stimmen, deren Trainingsdaten frei sind (CC0 oder gemeinfrei)
VOICES = {
    "de": Voice("de_DE-thorsten-medium", "Thorsten", "de/de_DE/thorsten/medium",
                (63221984, "fd270eb3d1ebf91d763f8a0f949b1b1bebdfefaea18c3aaf8577dd34536e064f"),
                (6455, "e5bb7410dcbbcc0be6f4544f6bc66612b315ab5cb3099ec44bb46d860bc7cca9")),
    "en": Voice("en_US-norman-medium", "Norman", "en/en_US/norman/medium",
                (63531379, "b9739443232a80a59c7d18810dd856899bf16a7964725f5ab81ea49b1351cb71"),
                (4968, "6c2db7f558a4a8deb9fe822583c1c5105f6c4e834dd0f9de8ad17a888ee9fe1d")),
}


class InstallError(Exception):
    pass


def obstacle() -> str:
    """Warum es auf diesem Rechner nicht geht: "system", "python", "pip", "player" oder leer."""
    machine = platform.machine().lower()
    if not (sys.platform == "win32" and machine == "amd64" or sys.platform == "linux" and machine in ("x86_64", "aarch64")):
        return "system"
    if not PYTHON[0] <= sys.version_info[:2] <= PYTHON[1]:
        return "python"
    if importlib.util.find_spec("pip") is None:
        return "pip"
    return "player" if sys.platform == "linux" and linux_player() is None else ""


def fetch(voice: Voice, folder: Path, progress: Callable[[float], None], opener: Callable = urllib.request.urlopen,
          stopped: Callable[[], bool] = lambda: False) -> Path:
    """Stimme laden und prüfen; im Ordner landet nur Vollständiges, das Modell zuletzt."""
    folder.mkdir(parents=True, exist_ok=True)
    total, done = voice.model[0] + voice.config[0], 0
    with tempfile.TemporaryDirectory(dir=folder, prefix="neu-") as tmp:
        for file, size, checksum in voice.files():
            found, length = hashlib.sha256(), 0
            with opener(voice.url(file), timeout=30) as res, (Path(tmp) / file).open("wb") as out:
                while block := res.read(1 << 18):
                    length += len(block)
                    if length > size or stopped():
                        break
                    found.update(block)
                    out.write(block)
                    progress((done + length) / total)
            if length != size or found.hexdigest() != checksum:
                raise InstallError("Die Stimme kam unvollständig oder verändert an")
            done += size
        for file, _, _ in voice.files():
            (Path(tmp) / file).replace(folder / file)
    return folder / f"{voice.name}.onnx"


def _move(source: Path, target: Path) -> None:
    """Virenscanner halten frische Dateien unter Windows manchmal noch kurz fest."""
    for left in range(9, -1, -1):
        try:
            source.rename(target)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.5)


class PiperInstaller:
    def __init__(self, voices_dir: Path, on_done: Callable[[], None] = lambda: None, opener: Callable = urllib.request.urlopen) -> None:
        self._voices_dir, self._on_done, self._opener = Path(voices_dir), on_done, opener
        self._lock = threading.Lock()
        self._step = ""  # "packages", "voice" oder "check"
        self._progress: float | None = None
        self._error = ""
        self._proc: subprocess.Popen[bytes] | None = None
        self._closed = False
        self.folder = own_piper(self._voices_dir)

    def _ready(self) -> bool:
        return piper_in_app() or own_piper(self._voices_dir).is_dir()

    def status(self) -> dict[str, object]:
        voices, ready = piper_voices(self._voices_dir), self._ready()
        packages = 0 if ready else PACKAGES_MB.get(sys.platform, 0)
        return {
            "step": self._step, "progress": self._progress, "error": self._error, "obstacle": "" if ready else obstacle(),
            "voices": {lang: {"label": v.label, "installed": any(x["culture"].startswith(lang) for x in voices),
                              "size_mb": packages + round(v.model[0] / 1e6)} for lang, v in VOICES.items()},
        }

    def start(self, lang: str) -> None:
        """Im Hintergrund installieren; läuft schon etwas, bleibt es dabei."""
        with self._lock:
            if self._step or self._closed:
                return
            self._step, self._progress, self._error = "voice" if self._ready() else "packages", None, ""
        threading.Thread(target=self._run, args=(VOICES[lang], lang), name="piper-install", daemon=True).start()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._proc is not None:
                self._proc.kill()

    # --- Ablauf ----------------------------------------------------------------------

    def _run(self, voice: Voice, lang: str) -> None:
        try:
            if not self._ready():
                if why := obstacle():
                    raise InstallError(f"Auf diesem Rechner nicht möglich ({why})")
                self._packages()
            self._step = "voice"
            model = fetch(voice, self._voices_dir, self._on_progress, self._opener, lambda: self._closed)
            self._step, self._progress = "check", None
            self._check(model, lang)
            print(f"\nNatürliche Stimme installiert: {voice.label}")
            self._on_done()
        except Exception as exc:  # Netz weg, Platte voll, Paketquelle gesperrt: die App läuft weiter
            if not self._closed:
                self._error = str(exc) or type(exc).__name__
                print(f"\nNatürliche Stimme nicht installiert: {self._error}")
        finally:
            self._step, self._progress = "", None

    def _on_progress(self, share: float) -> None:
        self._progress = share

    def _packages(self) -> None:
        target = own_piper(self._voices_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        for old in target.parent.glob("neu-*"):  # von einem abgebrochenen Versuch
            shutil.rmtree(old, ignore_errors=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix="neu-", ignore_cleanup_errors=True) as tmp:
            self._call([sys.executable, "-m", "pip", "--isolated", "install", "--target", str(Path(tmp) / "pakete"), "--no-deps", "--only-binary", ":all:",
                        "--require-hashes", "--no-input", "--no-cache-dir", "--disable-pip-version-check", "--quiet", "-r", str(REQUIREMENTS)], PIP_S)
            _move(Path(tmp) / "pakete", target)

    def _check(self, model: Path, lang: str) -> None:
        """Einmal laden und sprechen lassen, ohne Ton: Fehlt etwas, soll es hier auffallen und nicht im Rennen."""
        packages = "" if piper_in_app() else str(own_piper(self._voices_dir))
        out = self._call(piper_command({"path": str(model), "culture": lang, "packages": packages}), CHECK_S)
        if "READY" not in out:
            raise InstallError("Die Stimme lässt sich nicht starten")

    def _call(self, command: list[str], timeout: float) -> str:
        with self._lock:
            if self._closed:
                raise InstallError("Abgebrochen")
            proc = self._proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise InstallError("Das hat zu lange gedauert") from None
        finally:
            self._proc = None
        if proc.returncode:
            lines = [line for line in err.decode("utf-8", "replace").splitlines() if line.strip()]
            raise InstallError(next((line for line in reversed(lines) if line.startswith("ERROR")), lines[-1] if lines else "Unbekannter Fehler")[:300])
        return out.decode("utf-8", "replace")
