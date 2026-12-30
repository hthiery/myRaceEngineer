"""Datenmenge der Aufzeichnungen: beim Start prüfen, Bescheid geben und auf Wunsch die ältesten Sessions löschen.

Gelöscht wird nur, wenn der Benutzer es eingeschaltet hat oder es selbst auslöst. Die letzten KEEP_DAYS Tage und die
Bestzeit je Auto und Strecke bleiben immer. Fremde Ordner und Verknüpfungen werden nicht angefasst.
"""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from myraceengineer.analysis import SessionStore
from myraceengineer.recorder import read_session
from myraceengineer.settings import SettingsStore

GB = 1_000_000_000
KEEP_DAYS = 30
VOICE_RETRY_S, VOICE_TRIES = 5.0, 24  # solange beim Start noch etwas anderes gesprochen wird
GOING = ".loeschen-"  # so heißt ein Ordner, während er gelöscht wird; Reste davon räumt der nächste Start weg


def size(path: Path) -> int:
    """Bytes in einem Ordner; was währenddessen verschwindet, zählt nicht."""
    total = 0
    for folder, _, names in os.walk(path):
        for name in names:
            try:
                total += os.stat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def session_day(name: str) -> datetime | None:
    """Beginn einer Session aus ihrem Ordnernamen; None = nicht von der App."""
    try:
        return datetime.strptime(name[:15], "%Y%m%d_%H%M%S")
    except ValueError:
        return None


class Housekeeping:
    def __init__(self, store: SettingsStore, folder: Path, now: Callable[[], datetime] = datetime.now,
                 announce: Callable[[int], bool] = lambda gb: True) -> None:
        """announce(gb) sagt die überschrittene Grenze an; False = gerade spricht jemand, später noch einmal."""
        self._store, self._folder, self._now = store, Path(folder), now
        self._announce, self._closed = announce, threading.Event()
        self._lock = threading.Lock()  # es räumt immer nur einer auf
        self._thread: threading.Thread | None = None
        self.removed: dict | None = None  # was seit dem Start gelöscht wurde

    def start(self) -> None:
        """Einmal je Start im Hintergrund, damit ein langsames Laufwerk nichts aufhält."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="housekeeping", daemon=True)
            self._thread.start()

    def wait(self, timeout: float = 10.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def close(self) -> None:
        self._closed.set()

    def _run(self) -> None:
        try:
            self._sweep()
            state = self.status()
            if not state["over"]:
                return
            print(f"Aufzeichnungen: {state['bytes'] / GB:.1f} GB, eingestellt sind höchstens {state['limit_gb']} GB")
            if state["auto"]:
                self.tidy()
                state = self.status()
            for _ in range(VOICE_TRIES if state["over"] else 0):
                if self._announce(state["limit_gb"]) or self._closed.wait(VOICE_RETRY_S):
                    break
        except OSError as exc:
            print(f"Datenmenge nicht geprüft: {exc}")

    def status(self) -> dict:
        app = self._store.get()["app"]
        limit, total = app["storage_gb"], size(self._folder) if self._folder.is_dir() else 0
        sessions = self._sessions()
        over = bool(limit) and total > limit * GB
        old = self._removable(sessions, total - limit * GB) if over else []
        return {"bytes": total, "sessions": len(sessions), "limit_gb": limit, "over": over, "auto": app["storage_cleanup"], "notice": app["storage_notice"], "keep_days": KEEP_DAYS,
                "removable": {"count": len(old), "bytes": sum(b for _, _, b in old), "until": old[-1][1].date().isoformat() if old else None},
                "removed": self.removed}

    def tidy(self) -> None:
        """Die ältesten Sessions löschen, bis die Grenze eingehalten ist."""
        with self._lock:
            limit = self._store.get()["app"]["storage_gb"]
            if not limit or not self._folder.is_dir():
                return
            best = SessionStore(self._folder)
            count = freed = 0
            for folder, _, amount in self._removable(self._sessions(), size(self._folder) - limit * GB):
                try:
                    meta = read_session(folder)
                    if any(lap.get("valid") for lap in meta.get("laps") or []):
                        best.alltime(meta)  # sichert die Runde, wenn sie die schnellste ist
                    gone = folder.with_name(GOING + folder.name)
                    folder.rename(gone)  # klappt nicht, solange eine Datei daraus offen ist
                    shutil.rmtree(gone, ignore_errors=True)
                except (OSError, ValueError, KeyError) as exc:
                    print(f"Aufzeichnung {folder.name} bleibt: {type(exc).__name__}: {exc}")
                    continue
                count, freed = count + 1, freed + amount
            if count:
                before = self.removed or {"count": 0, "bytes": 0}
                self.removed = {"count": before["count"] + count, "bytes": before["bytes"] + freed}
                print(f"Aufgeräumt: {count} alte Sessions gelöscht, {freed / GB:.1f} GB frei")

    def _sweep(self) -> None:
        for rest in self._folder.glob(f"{GOING}*") if self._folder.is_dir() else []:
            if not rest.is_symlink():
                shutil.rmtree(rest, ignore_errors=True)

    def _sessions(self) -> list[tuple[Path, datetime]]:
        """Alle Sessions, die älteste zuerst."""
        found = []
        for d in self._folder.iterdir() if self._folder.is_dir() else []:
            day = session_day(d.name)
            if day is not None and not d.is_symlink() and (d / "session.json").is_file():
                found.append((d, day))
        return sorted(found, key=lambda x: x[1])

    def _removable(self, sessions: list[tuple[Path, datetime]], excess: int) -> list[tuple[Path, datetime, int]]:
        """Die ältesten Sessions, bis `excess` Bytes zusammenkommen; nie aus den letzten KEEP_DAYS Tagen."""
        out: list[tuple[Path, datetime, int]] = []
        edge = self._now() - timedelta(days=KEEP_DAYS)
        for folder, day in sessions:
            if excess <= 0 or day >= edge:
                break
            amount = size(folder)
            out.append((folder, day, amount))
            excess -= amount
        return out
