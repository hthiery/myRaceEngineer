"""Ordner im Auswahlfenster von Windows aussuchen: Der Browser verrät einer Seite keine Pfade, die Anwendung darf es."""

from __future__ import annotations

import sys
import threading

CANCELLED = 0x800704C7
MAX_TITLE = 100
_open = threading.Lock()


class PickerBusy(Exception):
    """Es ist schon ein Auswahlfenster offen."""


def available() -> bool:
    return sys.platform == "win32"


def pick(title: str = "", start: str = "") -> str | None:
    """Fenster zeigen und warten; None = abgebrochen. start: Ordner, in dem es aufgeht, falls es ihn gibt."""
    if not _open.acquire(blocking=False):
        raise PickerBusy("Das Auswahlfenster ist schon offen")
    try:
        return _show(title[:MAX_TITLE], start)
    finally:
        _open.release()


def _show(title: str, start: str) -> str | None:
    if sys.platform != "win32":
        raise OSError("Das Auswahlfenster gibt es nur unter Windows")
    import ctypes
    import uuid
    from ctypes import wintypes as w

    ptr = ctypes.c_void_p
    ole, shell, user = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32"), ctypes.WinDLL("user32")
    ole.CoInitializeEx.argtypes = [ptr, w.DWORD]
    ole.CoCreateInstance.argtypes = [ptr, ptr, w.DWORD, ptr, ptr]
    ole.CoTaskMemFree.argtypes = [ptr]
    shell.SHCreateItemFromParsingName.argtypes = [w.LPCWSTR, ptr, ptr, ptr]
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, ptr, ptr, ptr, ptr]
    user.CreateWindowExW.restype = ptr
    user.DestroyWindow.argtypes = user.SetForegroundWindow.argtypes = [ptr]
    user.SetThreadDpiAwarenessContext.argtypes, user.SetThreadDpiAwarenessContext.restype = [ptr], ptr

    def guid(text: str) -> ctypes.Array[ctypes.c_char]:
        return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)

    def call(obj: ctypes.c_void_p, index: int, *args: tuple[object, object]) -> int:
        """Methode Nr. index einer COM-Schnittstelle aufrufen; args sind (Typ, Wert)."""
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ptr))).contents
        method = ctypes.WINFUNCTYPE(ctypes.c_long, ptr, *[a[0] for a in args])(table[index])  # type: ignore[arg-type]
        return int(method(obj, *[a[1] for a in args])) & 0xFFFFFFFF

    def check(result: int) -> None:
        if result & 0x80000000:
            raise OSError(f"Auswahlfenster: Fehler {result:#010x}")

    user.SetThreadDpiAwarenessContext(ptr(-4))  # je Bildschirm, sonst ist das Fenster unscharf
    check(ole.CoInitializeEx(None, 2) & 0xFFFFFFFF)  # COINIT_APARTMENTTHREADED
    owner, dialog, item, folder = None, ptr(), ptr(), ptr()
    try:
        # Die Anwendung läuft im Hintergrund: Ohne einen Besitzer, der immer oben liegt, ginge das Fenster hinter dem Browser auf.
        owner = user.CreateWindowExW(0x88, "Static", "myRaceEngineer", 0x80000000, 0, 0, 0, 0, None, None, None, None)
        check(ole.CoCreateInstance(guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7"), None, 1,
                                   guid("D57C7288-D4AD-4768-BE02-9D969532D960"), ctypes.byref(dialog)) & 0xFFFFFFFF)
        options = w.DWORD()
        check(call(dialog, 10, (ptr, ctypes.addressof(options))))
        check(call(dialog, 9, (w.DWORD, options.value | 0x20 | 0x40)))  # nur Ordner, und nur solche mit einem Pfad
        if title:
            check(call(dialog, 17, (w.LPCWSTR, title)))
        if start and shell.SHCreateItemFromParsingName(start, None, guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), ctypes.byref(folder)) == 0:
            call(dialog, 12, (ptr, folder))
        user.SetForegroundWindow(owner)
        result = call(dialog, 3, (ptr, owner))
        if result == CANCELLED:
            return None
        check(result)
        check(call(dialog, 20, (ptr, ctypes.addressof(item))))
        name = ptr()
        check(call(item, 5, (w.DWORD, 0x80058000), (ptr, ctypes.addressof(name))))  # SIGDN_FILESYSPATH
        try:
            return ctypes.wstring_at(name.value or 0)
        finally:
            ole.CoTaskMemFree(name)
    finally:
        for obj in (item, folder, dialog):
            if obj:
                call(obj, 2)  # Release
        if owner:
            user.DestroyWindow(owner)
        ole.CoUninitialize()
