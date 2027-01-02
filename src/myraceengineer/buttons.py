"""Knöpfe am Lenkrad oder Tasten, um Ansagen abzufragen: nächste Kurve, Kurvennamen an/aus, Kurve üben, Vordermann, Hintermann, Boxenstopp bestellen.

Gelesen wird über Windows (winmm für Gamecontroller, GetAsyncKeyState für Tasten). Das geht auch,
während iRacing im Vordergrund ist, und nimmt iRacing nichts weg. Windows liefert auf diesem Weg
höchstens 32 Knöpfe pro Gerät. Bei der Tastatur sind nur Funktions-, Ziffernblock- und
Navigationstasten möglich: Normale Eingaben werden bewusst nie gelesen.

Unter Linux kommen die Knöpfe aus /dev/input/js*. Tasten liest dort nur das Dashboard im Browser,
solange es im Vordergrund ist; sonst müsste man die ganze Tastatur mitlesen dürfen. Kennung und Knopfnummer sind gleich aufgebaut wie unter Windows.

Bindungen: "joy:<Hersteller>:<Produkt>:<Knopf ab 1>" (hex) oder "key:<virtueller Tastencode>".
"""

from __future__ import annotations

import os
import re
import struct
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

POLL_S = 0.02
REPEAT_S = 0.5  # Prellen und Doppeldrücken ignorieren
RESCAN_S = 5.0  # so oft wird ein fehlendes Gerät neu gesucht
LEARN_S = 10.0

# Ansage oder Befehl -> Einstellung unter "engineer"
ACTIONS = {"corner": "ask_button", "ahead": "ahead_button", "behind": "behind_button", "quiet": "quiet_button",
           "corner_name": "corner_name_button", "coaching": "coaching_button", "practise": "practise_button",
           "tyres": "tyres_button", "no_tyres": "no_tyres_button", "refuel": "refuel_button", "no_fuel": "no_fuel_button",
           "tearoff": "tearoff_button", "fast_repair": "fast_repair_button", "no_service": "no_service_button",
           "talk": "talk_button"}
HOLD = {"talk"}  # wirkt, solange der Knopf gehalten wird

KEYS = {
    **{0x70 + i: f"F{i + 1}" for i in range(24)},
    **{0x60 + i: f"Num {i}" for i in range(10)},
    0x6A: "Num *", 0x6B: "Num +", 0x6D: "Num -", 0x6E: "Num ,", 0x6F: "Num /",
    0x21: "Bild auf", 0x22: "Bild ab", 0x23: "Ende", 0x24: "Pos1", 0x2D: "Einfg", 0x13: "Pause", 0x91: "Rollen",
}


def valid_binding(value: object) -> bool:
    if not isinstance(value, str):
        return False
    if value == "":
        return True
    m = re.fullmatch(r"key:(\d{1,3})", value)
    if m:
        return int(m[1]) in KEYS
    m = re.fullmatch(r"joy:[0-9A-F]{4}:[0-9A-F]{4}:(\d{1,2})", value)
    return m is not None and 1 <= int(m[1]) <= 32


class WindowsInput:
    """Gedrückte Knöpfe aller Geräte als Menge von Bindungen."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        class Caps(ctypes.Structure):  # JOYCAPSW
            _fields_ = [("mid", w.WORD), ("pid", w.WORD), ("name", w.WCHAR * 32), ("_n", w.UINT * 19),
                        ("_reg", w.WCHAR * 32), ("_oem", w.WCHAR * 260)]

        class Info(ctypes.Structure):  # JOYINFOEX
            _fields_ = [(n, w.DWORD) for n in ("size", "flags", "x", "y", "z", "r", "u", "v", "buttons", "number",
                                               "pov", "res1", "res2")]

        self._ct, self._Caps, self._Info = ctypes, Caps, Info
        self._joy = ctypes.WinDLL("winmm")
        self._key = ctypes.WinDLL("user32").GetAsyncKeyState
        self._key.argtypes, self._key.restype = [ctypes.c_int], ctypes.c_short
        self._devices: dict[str, int] = {}
        self._scanned = 0.0
        self.scan()

    def scan(self) -> None:
        self._joy.joyConfigChanged(0)  # sonst kennt Windows nur Geräte vom Programmstart
        self._scanned = time.monotonic()
        self._devices = {}
        for i in range(self._joy.joyGetNumDevs()):
            caps = self._Caps()
            if self._joy.joyGetDevCapsW(i, self._ct.byref(caps), self._ct.sizeof(caps)) == 0 \
                    and self._buttons(i) is not None:
                self._devices.setdefault(f"{caps.mid:04X}:{caps.pid:04X}", i)

    def _buttons(self, index: int) -> int | None:
        info = self._Info(size=self._ct.sizeof(self._Info), flags=0x80)  # JOY_RETURNBUTTONS
        return info.buttons if self._joy.joyGetPosEx(index, self._ct.byref(info)) == 0 else None

    def is_pressed(self, binding: str) -> bool:
        kind, _, rest = binding.partition(":")
        if kind == "key":
            return bool(self._key(int(rest)) & 0x8000)
        device, _, number = rest.rpartition(":")
        index = self._devices.get(device)
        buttons = self._buttons(index) if index is not None else None
        if buttons is None:
            if time.monotonic() - self._scanned > RESCAN_S:
                self.scan()  # Lenkrad ab- und wieder angesteckt
            return False
        return bool(buttons >> (int(number) - 1) & 1)

    def pressed(self) -> set[str]:
        found = {f"key:{code}" for code in KEYS if self._key(code) & 0x8000}
        for device, index in self._devices.items():
            buttons = self._buttons(index) or 0
            found |= {f"joy:{device}:{n + 1}" for n in range(32) if buttons >> n & 1}
        return found


class LinuxInput:
    """Gedrückte Knöpfe der Gamecontroller über die Joystick-Schnittstelle des Kernels."""

    EVENT = struct.Struct("=IhBB")  # js_event: Zeit, Wert, Art, Nummer
    BUTTON, INIT = 0x01, 0x80  # INIT: Anfangszustand direkt nach dem Öffnen

    def __init__(self, dev: Path = Path("/dev/input"), sys_dir: Path = Path("/sys/class/input")) -> None:
        self._dev, self._sys = dev, sys_dir
        self._open: dict[str, tuple[int, str, set[int]]] = {}  # js0 -> (Datei, Gerätekennung, gedrückte Knöpfe)
        self._denied = False
        self._scanned = 0.0
        self.scan()

    def scan(self) -> None:
        self._scanned = time.monotonic()
        self._denied = False
        self._read()  # abgesteckte Geräte schließen
        for path in sorted(self._dev.glob("js*")):
            device = _linux_id(self._sys / path.name)
            if path.name in self._open or device is None:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # type: ignore[attr-defined]  # fehlt unter Windows
            except OSError as exc:
                self._denied |= isinstance(exc, PermissionError)
                continue
            self._open[path.name] = (fd, device, set())

    def problem(self) -> str | None:
        if self._open:
            return None
        if self._denied:
            return "Keine Leserechte für das Lenkrad (/dev/input/js*)"
        return "Kein Lenkrad oder Gamecontroller gefunden"

    def _read(self) -> None:
        """Neue Ereignisse aller Geräte übernehmen."""
        for name, (fd, _, down) in list(self._open.items()):
            try:
                while data := os.read(fd, self.EVENT.size * 64):
                    for _, value, kind, number in self.EVENT.iter_unpack(data[:len(data) // self.EVENT.size * self.EVENT.size]):
                        if kind & ~self.INIT == self.BUTTON:
                            (down.add if value else down.discard)(number + 1)
            except BlockingIOError:
                continue  # nichts Neues
            except OSError:  # abgesteckt
                os.close(fd)
                del self._open[name]

    def pressed(self) -> set[str]:
        self._read()
        return {f"joy:{device}:{n}" for _, device, down in self._open.values() for n in down if n <= 32}

    def is_pressed(self, binding: str) -> bool:
        kind, _, rest = binding.partition(":")
        if kind != "joy":
            return False
        if binding in self.pressed():
            return True
        device = rest.rpartition(":")[0]
        if all(d != device for _, d, _ in self._open.values()) and time.monotonic() - self._scanned > RESCAN_S:
            self.scan()  # Lenkrad ab- und wieder angesteckt
        return False

    def close(self) -> None:
        for fd, _, _ in self._open.values():
            os.close(fd)
        self._open = {}


def _linux_id(entry: Path) -> str | None:
    """Kennung wie unter Windows: Hersteller und Produkt, z. B. "2433:F402"."""
    try:
        vendor, product = ((entry / "device" / "id" / n).read_text().strip().upper() for n in ("vendor", "product"))
    except OSError:
        return None
    return f"{vendor}:{product}" if re.fullmatch(r"[0-9A-F]{4}:[0-9A-F]{4}", f"{vendor}:{product}") else None


def _linux_name(device: str, sys_dir: Path = Path("/sys/class/input")) -> str:
    for entry in sorted(sys_dir.glob("js*")):
        if _linux_id(entry) == device:
            try:
                return (entry / "device" / "name").read_text(errors="replace").strip() or device
            except OSError:
                break
    return device


def device_name(device: str) -> str:
    """Name des Geräts aus der Windows-Registrierung bzw. vom Linux-Kernel, z. B. "Forte Formula Pro wheel"."""
    if sys.platform.startswith("linux"):
        return _linux_name(device)
    if sys.platform != "win32":
        return device
    import winreg

    vid, pid = device.split(":")
    path = rf"System\CurrentControlSet\Control\MediaProperties\PrivateProperties\Joystick\OEM\VID_{vid}&PID_{pid}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, path) as key:
                return str(winreg.QueryValueEx(key, "OEMName")[0]).strip()
        except OSError:
            continue
    return device


def describe(binding: str) -> str:
    """Bindung für die Anzeige: "F9" oder "Forte Formula Pro wheel · 5"."""
    if not binding or not valid_binding(binding):
        return ""
    kind, _, rest = binding.partition(":")
    if kind == "key":
        return KEYS[int(rest)]
    device, _, number = rest.rpartition(":")
    return f"{device_name(device)} · {number}"


class ButtonWatcher:
    """Beobachtet im Hintergrund die festgelegten Knöpfe (Ansage -> Bindung, leer = keiner)."""

    def __init__(self, bindings: Callable[[], dict[str, str]], on_press: Callable[[str], object], source=None,
                 on_release: Callable[[str], object] = lambda action: None) -> None:
        self._bindings = bindings
        self._on_press, self._on_release = on_press, on_release
        self._source = source if source is not None else make_input()
        self._io = threading.Lock()  # Beobachten und Festlegen nicht gleichzeitig
        self._learning = threading.Lock()
        self._stop = threading.Event()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="buttons", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)
        with self._io:
            getattr(self._source, "close", lambda: None)()

    def _run(self) -> None:
        held: dict[tuple[str, str], bool] = {}  # (Ansage, Bindung) -> zuletzt gedrückt
        last_press: dict[str, float] = {}
        holding: dict[str, str] = {}  # gehaltene Sprechtaste -> Bindung
        while not self._stop.wait(POLL_S):
            current = {(action, binding) for action, binding in self._bindings().items() if binding}
            for action, binding in list(holding.items()):
                if (action, binding) not in current:  # während des Haltens anders belegt
                    del holding[action]
                    self._call(self._on_release, action)
            held = {key: down for key, down in held.items() if key in current}
            for key in current:
                action, binding = key
                with self._io:
                    down = self._source.is_pressed(binding)
                was_down = held.get(key, True)  # gerade festgelegt: der Knopf ist oft noch gedrückt
                held[key] = down
                if not down and action in holding:
                    del holding[action]
                    self._call(self._on_release, action)
                if not down or was_down or self._learning.locked() \
                        or action not in HOLD and time.monotonic() - last_press.get(action, 0.0) <= REPEAT_S:
                    continue
                last_press[action] = time.monotonic()
                if action in HOLD:
                    holding[action] = binding
                self._call(self._on_press, action)

    def _call(self, fn: Callable[[str], object], action: str) -> None:
        try:
            fn(action)
        except Exception as exc:  # ein Knopfdruck darf die Beobachtung nie beenden
            print(f"\nKnopf: {exc}")

    def press(self, action: str) -> object:
        """Auslösen wie mit dem Knopf, z. B. für eine Taste im Dashboard."""
        return self._on_press(action)

    def cancel_learn(self) -> None:
        """Laufendes Festlegen abbrechen: Im Dashboard wurde eine Taste gewählt."""
        self._cancel.set()

    def learn(self, timeout: float = LEARN_S) -> str | None:
        """Wartet auf den nächsten neu gedrückten Knopf. Dauerhaft aktive (Drehschalter) zählen nicht."""
        if not self._learning.acquire(blocking=False):
            raise ValueError("Es wird schon auf einen Knopf gewartet")
        try:
            self._cancel.clear()
            with self._io:
                if hasattr(self._source, "scan"):
                    self._source.scan()
                if problem := getattr(self._source, "problem", lambda: None)():
                    raise ValueError(problem)
                held = self._source.pressed()
            end = time.monotonic() + timeout
            while time.monotonic() < end and not self._stop.is_set() and not self._cancel.is_set():
                time.sleep(POLL_S)
                with self._io:
                    now = self._source.pressed()
                new = now - held
                if new:
                    return sorted(new)[0]
                held &= now  # losgelassene dürfen danach gewählt werden
            return None
        finally:
            self._learning.release()


def make_input() -> WindowsInput | LinuxInput:
    return WindowsInput() if sys.platform == "win32" else LinuxInput()


def make_watcher(bindings: Callable[[], dict[str, str]], on_press: Callable[[str], object],
                 on_release: Callable[[str], object] = lambda action: None) -> ButtonWatcher | None:
    """None, wenn Knöpfe hier nicht lesbar sind (weder Windows noch Linux)."""
    if sys.platform != "win32" and not sys.platform.startswith("linux"):
        return None
    try:
        return ButtonWatcher(bindings, on_press, on_release=on_release)
    except (OSError, AttributeError) as exc:
        print(f"Knöpfe nicht lesbar: {exc}")
        return None
