"""Neue Version auf Klick installieren: Setup-Datei von GitHub laden, prüfen und starten.

Nur für die mit dem Windows-Installer eingerichtete App. Das Setup beendet sie selbst (installer/quit.py), ersetzt den
Programmordner und startet sie danach wieder, siehe installer/myRaceEngineer.iss.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import urllib.request
from collections.abc import Callable
from pathlib import Path

from myraceengineer import watchdog

_OWN_ENV = (watchdog.ENV, "PYTHONUNBUFFERED", "PYTHONIOENCODING")  # vom Wächter gesetzt; die neue App bekommt ihren eigenen


class UpdateError(Exception):
    """code: "download", "checksum", "setup", "driving" oder "demo"; den Text dazu hat die Seite."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


def _is(path: Path, setup: dict) -> bool:
    if not path.is_file() or path.stat().st_size != setup["size"]:
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == setup["sha256"]


def fetch(setup: dict, folder: Path, progress: Callable[[float], None], opener: Callable = urllib.request.urlopen,
          stopped: Callable[[], bool] = lambda: False) -> Path:
    """Setup-Datei laden; unter ihrem Namen liegt sie erst, wenn Größe und Prüfsumme stimmen."""
    target = folder / setup["name"]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if _is(target, setup):  # schon beim letzten Versuch geladen
            return target
        part, length = folder / "setup.part", 0
        try:
            with opener(setup["url"], timeout=30) as res, part.open("wb") as out:
                while block := res.read(1 << 18):
                    length += len(block)
                    if length > setup["size"] or stopped():
                        break
                    out.write(block)
                    progress(length / setup["size"])
            if not _is(part, setup):
                raise UpdateError("checksum")
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    except OSError as exc:  # kein Netz, Platte voll
        raise UpdateError("download", str(exc)) from exc
    return target


def launch(setup: Path, port: int) -> subprocess.Popen[bytes]:
    """Setup ohne Rückfragen starten, nur mit Fortschrittsfenster; danach läuft die App wieder auf diesem Port."""
    folder = Path(sys.executable).parent.parent
    return subprocess.Popen(
        [str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", f"/DIR={folder}", f"/LOG={setup.with_name('setup.log')}", f"/UPDATE={port}"],
        cwd=setup.parent,  # nicht der Programmordner, den das Setup ersetzt
        env={k: v for k, v in os.environ.items() if k not in _OWN_ENV},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class SetupInstaller:
    """blocked() nennt den Grund, warum jetzt kein Neustart geht ("driving", "demo"), sonst ""; unsaved() zählt, was er kostet."""

    def __init__(self, folder: Path, blocked: Callable[[], str], unsaved: Callable[[], int], port: Callable[[], int],
                 opener: Callable = urllib.request.urlopen) -> None:
        self._folder, self._blocked, self._unsaved, self._port, self._opener = Path(folder), blocked, unsaved, port, opener
        self._lock = threading.Lock()
        self._step = ""  # "download" oder "install"
        self._progress: float | None = None
        self._error = ""
        self._closed = False

    def status(self, setup: dict) -> dict[str, object]:
        return {"step": self._step, "progress": self._progress, "error": self._error, "blocked": self._blocked(),
                "unsaved": self._unsaved(), "size_mb": round(setup["size"] / 1e6)}

    def start(self, setup: dict) -> None:
        """Im Hintergrund laden und installieren; läuft es schon oder geht es gerade nicht, passiert nichts."""
        with self._lock:
            if self._step or self._closed or self._blocked():
                return
            self._step, self._progress, self._error = "download", None, ""
        threading.Thread(target=self._run, args=(setup,), name="update-install", daemon=True).start()

    def tidy(self) -> None:
        """Nach dem Update braucht niemand mehr die Setup-Datei."""
        if self._step:
            return
        for file in self._folder.glob("*.exe"):
            try:
                file.unlink()
            except OSError:  # das Setup beendet sich gerade noch
                pass

    def close(self) -> None:
        self._closed = True

    def _run(self, setup: dict) -> None:
        try:
            file = fetch(setup, self._folder, self._on_progress, self._opener, lambda: self._closed)
            if why := self._blocked():  # inzwischen ins Auto gestiegen
                raise UpdateError(why)
            if self._closed:
                return
            self._step, self._progress = "install", None
            print(f"\nUpdate: {file.name} startet, die App beendet sich dafür")
            try:
                code = launch(file, self._port()).wait()
            except OSError as exc:  # etwa von Windows oder einem Virenscanner gesperrt
                raise UpdateError("setup", str(exc)) from exc
            raise UpdateError("setup", f"Das Setup endete mit Code {code}, ohne die App zu ersetzen")  # sonst liefe sie nicht mehr
        except UpdateError as exc:
            if not self._closed:
                self._error = exc.code
                print(f"\nUpdate nicht installiert: {exc}")
        finally:
            self._step, self._progress = "", None

    def _on_progress(self, share: float) -> None:
        self._progress = share
