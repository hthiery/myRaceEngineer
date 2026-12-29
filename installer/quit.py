"""Beendet die installierte App, bevor der Installer ihre Dateien ersetzt oder löscht.

Geschlossen wird nur, was aus diesem Programmordner läuft; eine zweite App aus dem Quellcode bleibt an.
Ergebnis 0: nichts läuft mehr, 1: die App ließ sich nicht beenden.
"""

import ctypes as ct
import os
import sys
import time
from ctypes import wintypes as w
from pathlib import Path

FOLDER = Path(sys.executable).resolve().parent
WM_CLOSE = 0x0010
WAIT_S = 25.0

user, kernel = ct.WinDLL("user32"), ct.WinDLL("kernel32")
psapi = ct.WinDLL("psapi")
ENUM = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ct.c_int]
user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user.EnumWindows.argtypes = [ENUM, w.LPARAM]
kernel.OpenProcess.restype = w.HANDLE
kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)]
kernel.CloseHandle.argtypes = [w.HANDLE]
psapi.EnumProcesses.argtypes = [ct.POINTER(w.DWORD), w.DWORD, ct.POINTER(w.DWORD)]


def program(pid: int) -> Path | None:
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        name, size = ct.create_unicode_buffer(1024), w.DWORD(1024)
        return Path(name.value) if kernel.QueryFullProcessImageNameW(handle, 0, name, ct.byref(size)) else None
    finally:
        kernel.CloseHandle(handle)


def running() -> set[int]:
    pids, used = (w.DWORD * 4096)(), w.DWORD()
    psapi.EnumProcesses(pids, ct.sizeof(pids), ct.byref(used))
    found = {pid for pid in pids[:used.value // ct.sizeof(w.DWORD)] if pid and pid != os.getpid()}
    return {pid for pid in found if (path := program(pid)) is not None and path.parent == FOLDER}


def close(pids: set[int]) -> None:
    def each(hwnd: int, _: int) -> bool:
        pid, name = w.DWORD(), ct.create_unicode_buffer(64)
        user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        user.GetClassNameW(hwnd, name, 64)
        if pid.value in pids and name.value.startswith("myRaceEngineerTray"):
            user.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return True
    user.EnumWindows(ENUM(each), 0)


def main() -> int:
    end = time.monotonic() + WAIT_S
    while pids := running():
        if time.monotonic() > end:
            return 1
        close(pids)
        time.sleep(0.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
