"""Mikrofone auflisten und aufnehmen, ohne weitere Pakete: unter Windows winmm, unter Linux parecord oder arecord.

Aufgenommen wird immer mono mit 16 kHz und 16 Bit, das erwartet die Spracherkennung.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from typing import Protocol

RATE = 16000
BLOCK = RATE // 50 * 2  # Bytes, 20 ms


class MicrophoneError(Exception):
    pass


class Microphone(Protocol):
    def read(self) -> bytes:
        """Der nächste Block; leer nach close() oder wenn das Mikrofon weg ist."""

    def close(self) -> None: ...


def microphones() -> list[dict[str, str]]:
    """Wählbare Mikrofone als {"id", "label"}; ohne Auswahl gilt das Standardmikrofon des Systems."""
    if sys.platform == "win32":
        return [{"id": name, "label": name} for name in dict.fromkeys(_windows_names())]
    if shutil.which("pactl") is None:
        return []
    try:
        out = subprocess.run(["pactl", "-f", "json", "list", "sources"], capture_output=True, timeout=5, check=True).stdout
        return [{"id": s["name"], "label": s.get("description") or s["name"]} for s in json.loads(out)
                if not s["name"].endswith(".monitor")]  # das sind die Lautsprecher
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return []


def open_microphone(device: str = "") -> Microphone:
    if sys.platform == "win32":
        return WindowsMicrophone(device)
    return LinuxMicrophone(device)


class LinuxMicrophone:
    def __init__(self, device: str = "") -> None:
        if shutil.which("parecord"):
            command = ["parecord", "--raw", f"--rate={RATE}", "--channels=1", "--format=s16le", "--latency-msec=30",
                       "--client-name=myRaceEngineer", *([f"--device={device}"] if device else [])]
        elif shutil.which("arecord"):
            command = ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1"]
        else:
            raise MicrophoneError("parecord oder arecord fehlt (Paket pulseaudio-utils oder alsa-utils)")
        self._proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def read(self) -> bytes:
        assert self._proc.stdout is not None
        return self._proc.stdout.read(BLOCK)

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as w

    _WINMM = ctypes.WinDLL("winmm")
    _MAPPER = 0xFFFFFFFF  # Standardmikrofon
    _DONE = 1  # WHDR_DONE
    _BUFFERS = 8

    class _Caps(ctypes.Structure):  # WAVEINCAPSW
        _pack_ = 1
        _fields_ = [("mid", w.WORD), ("pid", w.WORD), ("version", w.DWORD), ("name", w.WCHAR * 32), ("formats", w.DWORD),
                    ("channels", w.WORD), ("reserved", w.WORD)]

    class _Format(ctypes.Structure):  # WAVEFORMATEX
        _pack_ = 1
        _fields_ = [("tag", w.WORD), ("channels", w.WORD), ("rate", w.DWORD), ("bytes_per_s", w.DWORD), ("align", w.WORD),
                    ("bits", w.WORD), ("extra", w.WORD)]

    class _Header(ctypes.Structure):  # WAVEHDR
        _fields_ = [("data", ctypes.c_void_p), ("length", w.DWORD), ("recorded", w.DWORD), ("user", ctypes.c_size_t),
                    ("flags", w.DWORD), ("loops", w.DWORD), ("next", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]

    _WINMM.waveInOpen.argtypes = [ctypes.POINTER(w.HANDLE), w.UINT, ctypes.POINTER(_Format), ctypes.c_size_t, ctypes.c_size_t, w.DWORD]
    _WINMM.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(_Caps), w.UINT]
    for _name in ("waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer"):
        getattr(_WINMM, _name).argtypes = [w.HANDLE, ctypes.POINTER(_Header), w.UINT]
    for _name in ("waveInStart", "waveInReset", "waveInClose"):
        getattr(_WINMM, _name).argtypes = [w.HANDLE]

    def _windows_names() -> list[str]:
        """Namen in der Reihenfolge der Gerätenummern; Windows kürzt sie auf 31 Zeichen."""
        names = []
        for i in range(_WINMM.waveInGetNumDevs()):
            caps = _Caps()
            ok = _WINMM.waveInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0
            names.append(caps.name if ok else "")
        return names

    class WindowsMicrophone:
        def __init__(self, device: str = "") -> None:
            names = _windows_names()
            if device and device not in names:
                raise MicrophoneError(f"Mikrofon nicht gefunden: {device}")
            form = _Format(1, 1, RATE, RATE * 2, 2, 16, 0)
            self._handle = w.HANDLE()
            code = _WINMM.waveInOpen(ctypes.byref(self._handle), names.index(device) if device else _MAPPER, ctypes.byref(form), 0, 0, 0)
            if code:
                raise MicrophoneError(f"Windows gibt das Mikrofon nicht frei (Fehler {code}); steht der Zugriff in den Datenschutz-Einstellungen auf Ein?")
            self._lock = threading.Lock()
            self._open = True
            self._next = 0
            self._memory = [ctypes.create_string_buffer(BLOCK) for _ in range(_BUFFERS)]
            self._headers = [_Header(data=ctypes.addressof(m), length=BLOCK) for m in self._memory]
            for header in self._headers:
                _WINMM.waveInPrepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
                _WINMM.waveInAddBuffer(self._handle, ctypes.byref(header), ctypes.sizeof(header))
            if _WINMM.waveInStart(self._handle):
                self.close()
                raise MicrophoneError("Das Mikrofon startet nicht")

        def read(self) -> bytes:
            while True:
                with self._lock:
                    if not self._open:
                        return b""
                    header = self._headers[self._next]
                    if header.flags & _DONE:
                        data = self._memory[self._next].raw[:header.recorded]
                        self._next = (self._next + 1) % _BUFFERS
                        if _WINMM.waveInAddBuffer(self._handle, ctypes.byref(header), ctypes.sizeof(header)):
                            return b""  # abgesteckt
                        if data:
                            return data
                time.sleep(0.005)

        def close(self) -> None:
            with self._lock:
                if not self._open:
                    return
                self._open = False
                _WINMM.waveInReset(self._handle)  # gibt alle Puffer zurück
                for header in self._headers:
                    _WINMM.waveInUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
                _WINMM.waveInClose(self._handle)
