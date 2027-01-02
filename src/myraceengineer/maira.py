"""Stärke und Clipping des Force Feedbacks aus MAIRA (Marvin's Awesome iRacing App), nur gelesen.

MAIRA legt seine Werte für andere Programme in einem gemeinsamen Speicher ab. Der wird nur zum Lesen geöffnet und nach
jedem Lesen gleich wieder geschlossen: Solange ihn jemand offen hält, kann MAIRA ihn nach einem Update nicht in einer
anderen Größe anlegen. An MAIRA und an die Wheelbase wird nie etwas gesendet.

Aufbau: Components/Telemetry.cs in github.com/mherbold/MarvinsAIRARefactored. Kommt er mit einer anderen Nummer, zeigt
die App lieber nichts als falsche Werte.
"""

from __future__ import annotations

import math
import struct
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import NamedTuple

from myraceengineer.settings import SettingsStore

MEMORY_NAME = "Local\\MAIRARefactoredTelemetry"
LAYOUT = 9  # Nummer des Aufbaus, zu dem die Werte hier passen
_HEADER = struct.Struct("<ii")  # Nummer des Aufbaus, zuletzt geschriebener Puffer
_BUFFER = struct.Struct("<iff4?10ff")  # Zähler, Auto-Kraft, Ausgabe (1 = volle Kraft), Clipping und drei Schutzfunktionen, Effekte und Pedale, Stärke
_BUFFER_SIZE, _BUFFERS = 16912, 3
SIZE = _HEADER.size + (_BUFFERS - 1) * _BUFFER_SIZE + _BUFFER.size  # mehr wird nicht gebraucht

FULL = 0.99  # ab diesem Anteil der vollen Kraft zeigt auch MAIRA Clipping an
WINDOW_S = 30.0  # über diese Zeit zählt der Anteil
HOLD_S = 1.0  # so lange bleibt ein kurzes Clipping sichtbar
STALE_S = 3.0  # zählt MAIRA so lange nicht weiter, läuft es nicht mehr
READ_S, RETRY_S = 0.05, 2.0


class UnknownLayout(Exception):
    """MAIRA legt die Werte anders ab, als die App es kennt."""


class Frame(NamedTuple):
    tick: tuple[int, int]  # ändert sich mit jedem Schreiben
    strength: float  # 1 = 100 %
    clipping: bool


def parse(data: bytes) -> Frame | None:
    """Der zuletzt geschriebene Puffer; None, solange noch nichts darin steht."""
    layout, index = _HEADER.unpack_from(data)
    if layout == 0:  # angelegt, aber noch nicht beschrieben
        return None
    if layout != LAYOUT or not 0 <= index < _BUFFERS:
        raise UnknownLayout(layout)
    tick, _, output, clipping, *_, strength = _BUFFER.unpack_from(data, _HEADER.size + index * _BUFFER_SIZE)
    if not (math.isfinite(output) and math.isfinite(strength)):
        return None
    return Frame((tick, index), strength, clipping or abs(output) >= FULL)


def read_memory() -> bytes | None:
    """Inhalt des gemeinsamen Speichers; None, wenn MAIRA nicht läuft. Legt ihn nie selbst an."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenFileMappingW.restype = w.HANDLE
    kernel.OpenFileMappingW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    kernel.MapViewOfFile.restype = ctypes.c_void_p
    kernel.MapViewOfFile.argtypes = [w.HANDLE, w.DWORD, w.DWORD, w.DWORD, ctypes.c_size_t]
    kernel.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenFileMappingW(4, False, MEMORY_NAME)  # FILE_MAP_READ
    if not handle:
        return None
    try:
        for size in (SIZE, _HEADER.size):  # ein anderer Aufbau kann kleiner sein, seine Nummer steht trotzdem vorn
            view = kernel.MapViewOfFile(handle, 4, 0, 0, size)
            if view:
                try:
                    return ctypes.string_at(view, size)
                finally:
                    kernel.UnmapViewOfFile(view)
        return None
    finally:
        kernel.CloseHandle(handle)


class Meter:
    """Macht aus einzelnen Messungen, was angezeigt wird."""

    def __init__(self) -> None:
        self._seen: deque[tuple[float, bool]] = deque()
        self._last: Frame | None = None

    def add(self, now: float, frame: Frame) -> None:
        if self._last is None or frame.tick != self._last.tick:
            self._seen.append((now, frame.clipping))
            self._last = frame

    def view(self, now: float) -> dict | None:
        """None, wenn MAIRA nichts (mehr) schreibt."""
        while self._seen and now - self._seen[0][0] > WINDOW_S:
            self._seen.popleft()
        if self._last is None or not self._seen or now - self._seen[-1][0] > STALE_S:
            return None
        clipped = [at for at, clipping in self._seen if clipping]
        share = 100 * len(clipped) / len(self._seen)
        return {"strength": round(100 * self._last.strength), "clipping": bool(clipped) and now - clipped[-1] <= HOLD_S,
                "clipping_pct": math.ceil(share)}  # 0 heißt wirklich nie


def example(position: float) -> dict:
    """Für die Demo: alle 20 Sekunden kurz zu viel Kraft."""
    return {"strength": 55, "clipping": position % 20 < 1.5, "clipping_pct": 4}


class MairaLink:
    """Liest im Hintergrund mit, solange die Anzeige eingeschaltet ist."""

    def __init__(self, store: SettingsStore, read: Callable[[], bytes | None] = read_memory, supported: bool = sys.platform == "win32") -> None:
        self.store, self._read, self._supported = store, read, supported
        self._lock = threading.Lock()
        self._meter = Meter()
        self._unknown = False
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None
        store.subscribe(self._on_settings)
        self._sync(store.get()["maira"]["enabled"])

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["maira"] != new["maira"]:
            self._sync(new["maira"]["enabled"])

    def _sync(self, wanted: bool) -> None:
        with self._lock:
            if wanted and self._stop is None and self._supported:
                self._meter, self._unknown, self._stop = Meter(), False, threading.Event()
                self._thread = threading.Thread(target=self._run, args=(self._stop,), name="maira", daemon=True)
                self._thread.start()
            elif not wanted and self._stop is not None:
                self._stop.set()
                self._stop = None

    def _run(self, stop: threading.Event) -> None:
        pause = 0.0
        while not stop.wait(pause):
            frame, unknown = None, False
            try:
                data = self._read()
                frame = parse(data) if data is not None else None
            except UnknownLayout:
                unknown = True
            with self._lock:
                if stop is not self._stop:
                    return
                if unknown and not self._unknown:
                    print("MAIRA legt seine Werte anders ab, als diese Version es kennt; sie werden nicht angezeigt")
                self._unknown = unknown
                if frame is not None:
                    self._meter.add(time.monotonic(), frame)
            pause = READ_S if frame is not None else RETRY_S

    def status(self) -> dict:
        """state: "off", "unsupported" (nicht Windows), "waiting" (MAIRA läuft nicht), "version" (anderer Aufbau), "ok" mit den Werten."""
        if not self.store.get()["maira"]["enabled"]:
            return {"state": "off"}
        if not self._supported:
            return {"state": "unsupported"}
        with self._lock:
            if self._unknown:
                return {"state": "version"}
            view = self._meter.view(time.monotonic())
        return {"state": "ok", **view} if view is not None else {"state": "waiting"}

    def view(self) -> dict | None:
        """Für die Live-Ansicht: nur, wenn es Werte gibt."""
        status = self.status()
        return {k: v for k, v in status.items() if k != "state"} if status["state"] == "ok" else None

    def close(self) -> None:
        self.store.unsubscribe(self._on_settings)
        thread = self._thread
        self._sync(False)
        if thread is not None:
            thread.join(timeout=2)
