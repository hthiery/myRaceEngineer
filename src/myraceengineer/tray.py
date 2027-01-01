"""Symbol im Infobereich der Windows-Taskleiste mit Menü, direkt über die Windows-API.

Das Menü wird bei jedem Öffnen neu erfragt und zeigt deshalb immer den aktuellen Stand.
"""

from __future__ import annotations

import math
import struct
import sys
import threading
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from importlib import resources

COLORS = {"waiting": (140, 148, 165), "live": (46, 190, 110), "demo": (245, 166, 35)}  # Punkt unten rechts


@dataclass
class Item:
    text: str = ""  # leer = Trennlinie
    action: Callable[[], object] | None = None
    checked: bool = False
    radio: bool = False  # Punkt statt Haken
    enabled: bool = True
    default: bool = False  # fett, wie ein Klick auf das Symbol
    children: list[Item] = field(default_factory=list)


@cache
def _logo() -> tuple[int, list[bytes]]:
    """Kantenlänge und Zeilen (RGBA) von tray.png, gerendert aus dashboard/static/tray.svg: Windows kann hier kein SVG anzeigen."""
    data = resources.files("myraceengineer").joinpath("tray.png").read_bytes()
    pos, packed, size = 8, b"", 0
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            size, height, *form = struct.unpack(">IIBBBBB", body)
            if size != height or form != [8, 6, 0, 0, 0]:
                raise ValueError("tray.png: quadratisch, RGBA mit 8 Bit und ohne Interlace erwartet")
        elif kind == b"IDAT":
            packed += body
        pos += length + 12
    raw, step, rows, above = zlib.decompress(packed), size * 4 + 1, [], bytes(size * 4)
    for y in range(size):
        method, line = raw[y * step], bytearray(raw[y * step + 1:(y + 1) * step])
        for i in range(len(line)) if method else ():
            left, up, corner = (line[i - 4], above[i], above[i - 4]) if i >= 4 else (0, above[i], 0)
            if method == 1:
                guess = left
            elif method == 2:
                guess = up
            elif method == 3:
                guess = (left + up) // 2
            else:  # Paeth: der Nachbar, der der Schätzung am nächsten kommt
                guess = min((left, up, corner), key=lambda v: abs(left + up - corner - v))
            line[i] = (line[i] + guess) & 255
        above = bytes(line)
        rows.append(above)
    return size, rows


def icon_png(size: int, state: str | None = None) -> bytes:
    """Das Tray-Logo in der verlangten Größe; state setzt einen farbigen Punkt."""
    full, logo = _logo()

    def color(x: float, y: float) -> tuple[int, int, int, int]:
        if state is not None and (d := math.hypot(x - 0.77, y - 0.77)) < 0.23:
            return (*COLORS[state], 255) if d < 0.18 else (12, 16, 28, 255)
        at = int(x * full) * 4
        r, g, b, a = logo[int(y * full)][at:at + 4]
        return r, g, b, a

    n, rows = max(3, math.ceil(full / size)), []  # so fein, dass jedes Pixel des Logos zählt
    for py in range(size):
        row = bytearray(b"\0")
        for px in range(size):
            pts = [color((px + (i + 0.5) / n) / size, (py + (j + 0.5) / n) / size) for i in range(n) for j in range(n)]
            alpha = sum(p[3] for p in pts)
            row += bytes(round(sum(p[c] * p[3] for p in pts) / alpha) if alpha else 0 for c in range(3))
            row.append(round(alpha / len(pts)))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")


def make_tray(status: Callable[[], tuple[str, str]], menu: Callable[[], list[Item]],
              on_click: Callable[[], object]) -> WindowsTray | None:
    """None, wenn es hier kein Tray gibt (kein Windows)."""
    if sys.platform != "win32":
        return None
    try:
        return WindowsTray(status, menu, on_click)
    except (OSError, AttributeError) as exc:
        print(f"Kein Tray-Symbol: {exc}")
        return None


class WindowsTray:
    """status() liefert (Zustand aus COLORS, Text); run() blockiert bis stop()."""

    _CALLBACK, _DESTROY, _CLOSE, _TIMER = 0x8001, 0x0002, 0x0010, 0x0113
    _LEFT_UP, _RIGHT_UP = 0x0202, 0x0205

    def __init__(self, status, menu, on_click) -> None:
        import ctypes
        from ctypes import wintypes as w

        self._status, self._menu, self._on_click = status, menu, on_click
        self._shown: tuple[str, str] | None = None
        self._last_click = 0.0
        self._ct = ct = ctypes
        self._user = user = ct.WinDLL("user32", use_last_error=True)
        self._shell = ct.WinDLL("shell32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        lresult = ct.c_ssize_t
        proc_type = ct.WINFUNCTYPE(lresult, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WndClass(ct.Structure):
            _fields_ = [("style", w.UINT), ("proc", proc_type), ("cls_extra", ct.c_int), ("wnd_extra", ct.c_int),
                        ("instance", w.HINSTANCE), ("icon", w.HICON), ("cursor", w.HANDLE), ("brush", w.HBRUSH),
                        ("menu_name", w.LPCWSTR), ("name", w.LPCWSTR)]

        class NotifyIcon(ct.Structure):  # NOTIFYICONDATAW
            _fields_ = [("size", w.DWORD), ("hwnd", w.HWND), ("id", w.UINT), ("flags", w.UINT), ("callback", w.UINT),
                        ("icon", w.HICON), ("tip", w.WCHAR * 128), ("state", w.DWORD), ("state_mask", w.DWORD),
                        ("info", w.WCHAR * 256), ("version", w.UINT), ("info_title", w.WCHAR * 64),
                        ("info_flags", w.DWORD), ("guid", ct.c_byte * 16), ("balloon_icon", w.HICON)]

        def api(fn, result, *args):
            fn.restype, fn.argtypes = result, args

        api(kernel.GetModuleHandleW, w.HMODULE, w.LPCWSTR)
        api(user.RegisterClassW, w.ATOM, ct.POINTER(WndClass))
        api(user.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ct.c_int] * 4,
            w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
        api(user.DefWindowProcW, lresult, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        api(user.DestroyWindow, w.BOOL, w.HWND)
        api(user.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        api(user.SetTimer, ct.c_size_t, w.HWND, ct.c_size_t, w.UINT, w.LPVOID)
        api(user.GetMessageW, ct.c_int, ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
        api(user.CreateIconFromResourceEx, w.HICON, ct.c_char_p, w.DWORD, w.BOOL, w.DWORD, ct.c_int, ct.c_int, w.UINT)
        api(user.CreatePopupMenu, w.HMENU)
        api(user.AppendMenuW, w.BOOL, w.HMENU, w.UINT, ct.c_size_t, w.LPCWSTR)
        api(user.SetMenuDefaultItem, w.BOOL, w.HMENU, w.UINT, w.UINT)
        api(user.CheckMenuRadioItem, w.BOOL, w.HMENU, w.UINT, w.UINT, w.UINT, w.UINT)
        api(user.TrackPopupMenu, ct.c_int, w.HMENU, w.UINT, ct.c_int, ct.c_int, ct.c_int, w.HWND, w.LPVOID)
        api(user.DestroyMenu, w.BOOL, w.HMENU)
        api(user.SetForegroundWindow, w.BOOL, w.HWND)
        api(user.GetCursorPos, w.BOOL, ct.POINTER(w.POINT))
        api(self._shell.Shell_NotifyIconW, w.BOOL, w.DWORD, ct.POINTER(NotifyIcon))
        try:  # scharfe Menüs auf hochauflösenden Bildschirmen
            user.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
        except AttributeError:  # vor Windows 10
            pass

        self._icons = {}
        size = max(16, user.GetSystemMetrics(49))  # SM_CXSMICON
        for state in COLORS:
            png = icon_png(size, state)
            self._icons[state] = user.CreateIconFromResourceEx(png, len(png), True, 0x00030000, size, size, 0)

        self._proc = proc_type(self._handle)  # Referenz halten, Windows ruft sie auf
        instance = kernel.GetModuleHandleW(None)
        name = f"myRaceEngineerTray{id(self)}"
        cls = WndClass(proc=self._proc, instance=instance, name=name)
        if not user.RegisterClassW(ct.byref(cls)):
            raise ct.WinError(ct.get_last_error())
        self._taskbar_created = user.RegisterWindowMessageW("TaskbarCreated")  # Explorer neu gestartet
        self._hwnd = user.CreateWindowExW(0, name, "myRaceEngineer", 0, 0, 0, 0, 0, None, None, instance, None)
        if not self._hwnd:
            raise ct.WinError(ct.get_last_error())
        self._data = NotifyIcon(size=ct.sizeof(NotifyIcon), hwnd=self._hwnd, id=1, flags=0x7, callback=self._CALLBACK)
        self._refresh(add=True)
        user.SetTimer(self._hwnd, 1, 1000, None)

    def run(self) -> None:
        msg = self._ct.wintypes.MSG()
        while self._user.GetMessageW(self._ct.byref(msg), None, 0, 0) > 0:
            self._user.TranslateMessage(self._ct.byref(msg))
            self._user.DispatchMessageW(self._ct.byref(msg))

    def stop(self) -> None:
        """Aus jedem Thread: Symbol entfernen und run() beenden."""
        self._user.PostMessageW(self._hwnd, self._CLOSE, 0, 0)

    def _refresh(self, add: bool = False) -> None:
        state, text = self._status()
        if not add and (state, text) == self._shown:
            return
        self._data.icon, self._data.tip = self._icons[state], text[:127]
        if self._shell.Shell_NotifyIconW(0 if add else 1, self._ct.byref(self._data)):
            self._shown = (state, text)

    def _handle(self, hwnd, msg, wparam, lparam):
        try:
            if msg == self._CALLBACK:
                if lparam & 0xFFFF == self._RIGHT_UP:
                    self._popup()
                elif lparam & 0xFFFF == self._LEFT_UP and time.monotonic() - self._last_click > 1.0:
                    self._last_click = time.monotonic()  # ein Doppelklick öffnet nur einmal
                    _run(self._on_click)
                return 0
            if msg == self._TIMER:
                self._refresh()
                return 0
            if msg == self._CLOSE:
                self._shell.Shell_NotifyIconW(2, self._ct.byref(self._data))
                self._user.DestroyWindow(hwnd)
                return 0
            if msg == self._DESTROY:
                self._user.PostQuitMessage(0)
                return 0
            if msg == self._taskbar_created:
                self._refresh(add=True)
                return 0
        except Exception as exc:  # ein Fehler im Menü darf das Symbol nicht beenden
            print(f"Tray: {exc}")
            return 0
        return self._user.DefWindowProcW(hwnd, msg, wparam, lparam)

    def build_menu(self, items: list[Item], actions: list[Callable[[], object]]):
        """Windows-Menü; der Befehl n gehört zu actions[n - 1]."""
        menu = self._user.CreatePopupMenu()
        for item in items:
            if not item.text:
                self._user.AppendMenuW(menu, 0x800, 0, None)
                continue
            flags = (0x8 if item.checked else 0) | (0 if item.enabled else 0x1)
            text = item.text.replace("&", "&&")
            if item.children:
                self._user.AppendMenuW(menu, flags | 0x10, self.build_menu(item.children, actions), text)
                continue
            actions.append(item.action or (lambda: None))
            command = len(actions)
            self._user.AppendMenuW(menu, flags, command, text)
            if item.radio and item.checked:
                self._user.CheckMenuRadioItem(menu, command, command, command, 0)
            if item.default:
                self._user.SetMenuDefaultItem(menu, command, 0)
        return menu

    def _popup(self) -> None:
        actions: list[Callable[[], object]] = []
        menu = self.build_menu(self._menu(), actions)
        try:
            point = self._ct.wintypes.POINT()
            self._user.GetCursorPos(self._ct.byref(point))
            self._user.SetForegroundWindow(self._hwnd)  # sonst schließt ein Klick daneben das Menü nicht
            chosen = self._user.TrackPopupMenu(menu, 0x0102, point.x, point.y, 0, self._hwnd, None)
            self._user.PostMessageW(self._hwnd, 0, 0, 0)
        finally:
            self._user.DestroyMenu(menu)
        if chosen:
            _run(actions[chosen - 1])


def _run(action: Callable[[], object]) -> None:
    """Im Hintergrund, damit das Symbol bedienbar bleibt (eine neue Stimme lädt z. B. eine Sekunde)."""
    def guarded() -> None:
        try:
            action()
        except Exception as exc:
            print(f"Tray: {exc}")

    threading.Thread(target=guarded, name="tray-action", daemon=True).start()
