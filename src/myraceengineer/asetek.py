"""Asetek-Wheelbase: passt das in RaceHub geladene Force-Feedback-Preset zum Auto?

RaceHub speichert die Presets in der Wheelbase und verrät nach außen nicht, welches aktiv ist. Geprüft wird
deshalb gegen das Preset, das der Fahrer zuletzt als geladen bestätigt hat. Selbst erkannt wird nur, ob RaceHub
läuft und eine Wheelbase angeschlossen ist; an die Wheelbase wird nie etwas gesendet.
"""

from __future__ import annotations

import re
import sys

MAX_NAME = 40
MAX_CARS = 40

# Fahrzeugarten nach dem Autonamen in iRacing; die erste passende gilt
_PATTERNS = (
    ("oval", r"nascar|late model|sprint car|silver crown|modified|street stock|\barca\b|midget|legends|\btruck\b|"
             r"micro sprint|dirt|gen 4|stock car pro"),
    ("prototype", r"\blmp ?\d?|\bgtp\b|hypercar|499p|\b963\b|\b919\b|\br18\b|v-series|arx-0|m hybrid|radical|"
                  r"\bhpd\b|daytona prototype|\bp217\b|js ?p3"),
    ("formula", r"formula|\bf[1-4]\b|\bff ?1600\b|indycar|indy pro|\bir-?(01|18)\b|\busf|pro mazda|mp4-30|\bfw31\b|"
                r"amg w1\d|lotus (49|79)"),
    ("cup", r"\bcup\b|\btcr\b|mx-5|clio|gr86|\bm2\b|supercar|stock car brasil|touring"),
    ("gt", r"\bgt[1-4e]?\b|\brsr\b"),
)
KINDS = ("formula", "gt", "prototype", "cup", "oval")


def kind_of(car: str | None) -> str | None:
    """Fahrzeugart nach dem Namen; None, wenn sie sich daraus nicht ergibt."""
    name = (car or "").lower()
    return next((kind for kind, pattern in _PATTERNS if re.search(pattern, name)), None)


def preset_for(cfg: dict, car: str | None) -> str:
    """Zugeordnetes Preset, das des einzelnen Autos vor dem der Fahrzeugart; leer = keins."""
    if not car:
        return ""
    own = {name.casefold(): preset for name, preset in cfg["cars"].items()}
    return own.get(car.casefold()) or cfg["presets"].get(kind_of(car), "")


def judge(cfg: dict, car: str | None) -> dict | None:
    """Urteil für dieses Auto; None, wenn die Prüfung aus ist.

    state: "idle" (kein Auto), "unset" (kein Preset zugeordnet), "unconfirmed" (noch nie bestätigt), "mismatch", "ok"
    """
    if not cfg["enabled"]:
        return None
    preset, loaded = preset_for(cfg, car), cfg["loaded"]
    if not car:
        state = "idle"
    elif not preset:
        state = "unset"
    elif not loaded:
        state = "unconfirmed"
    else:
        state = "ok" if preset.casefold() == loaded.casefold() else "mismatch"
    return {"state": state, "car": car, "kind": kind_of(car), "preset": preset, "loaded": loaded}


def status(cfg: dict, car: str | None) -> dict:
    """Für Startseite und Einstellungen: Urteil, alle bekannten Presets und was angeschlossen ist."""
    names = dict.fromkeys(n for n in (*cfg["presets"].values(), *cfg["cars"].values(), cfg["loaded"]) if n)
    return {"enabled": cfg["enabled"], "loaded": cfg["loaded"], "names": list(names), "check": judge(cfg, car),
            "racehub": racehub_running(), "wheelbase": wheelbase_connected()}


# --- Was ist da? Nur unter Windows, sonst None -------------------------------------------


def racehub_running() -> bool | None:
    try:
        return any(re.fullmatch(r"racehub\W*\.exe", name.lower()) for name in _processes())
    except (OSError, AttributeError):
        return None


def wheelbase_connected() -> bool | None:
    """Asetek (USB 2433) mit einer Produktnummer F3xx: Invicta, Forte, La Prima und Verwandte."""
    try:
        return any("vid_2433&pid_f3" in name.lower() for name in _devices())
    except (OSError, AttributeError):
        return None


def _processes() -> list[str]:
    if sys.platform != "win32":
        raise OSError("nur unter Windows")
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t),
                    ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG),
                    ("flags", w.DWORD), ("exe", w.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, w.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    names = []
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(Entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            names.append(entry.exe)
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return names


def _devices() -> list[str]:
    """Namen der angeschlossenen Eingabegeräte (Raw Input); sie enthalten Hersteller- und Produktnummer."""
    if sys.platform != "win32":
        raise OSError("nur unter Windows")
    import ctypes
    from ctypes import wintypes as w

    class Device(ctypes.Structure):  # RAWINPUTDEVICELIST
        _fields_ = [("handle", w.HANDLE), ("type", w.DWORD)]

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetRawInputDeviceList.argtypes = [ctypes.POINTER(Device), ctypes.POINTER(w.UINT), w.UINT]
    user.GetRawInputDeviceInfoW.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT)]
    user.GetRawInputDeviceList.restype = user.GetRawInputDeviceInfoW.restype = w.UINT
    failed, count = w.UINT(-1).value, w.UINT(0)
    user.GetRawInputDeviceList(None, ctypes.byref(count), ctypes.sizeof(Device))
    devices = (Device * (count.value + 8))()  # etwas Platz, falls gerade etwas angesteckt wird
    count = w.UINT(len(devices))
    found = user.GetRawInputDeviceList(devices, ctypes.byref(count), ctypes.sizeof(Device))
    if found == failed:
        raise ctypes.WinError(ctypes.get_last_error())
    names = []
    for device in devices[:found]:
        name, size = ctypes.create_unicode_buffer(512), w.UINT(512)
        if user.GetRawInputDeviceInfoW(device.handle, 0x20000007, name, ctypes.byref(size)) not in (0, failed):  # RIDI_DEVICENAME
            names.append(name.value)
    return names
