"""Prüfung der iRacing-Anbindung in vier Stufen: iRacing läuft, Simulator läuft, Session verbunden, Telemetrie kommt."""

from __future__ import annotations

import importlib.util
import sys
import time
import urllib.request

from myraceengineer.asetek import _processes

STATUS_URL = "http://127.0.0.1:32034/get_sim_status?object=simStatus"  # Hilfsdienst von iRacing, nur auf diesem Rechner
TIMEOUT = 1.0
DRIVING_S = 2.0  # s: ist der letzte Messpunkt älter, sitzt der Fahrer nicht im Auto
STEPS = ("iracing", "sim", "session", "driving")

_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # nie über einen Proxy


def sim_running() -> bool | None:
    """Läuft der Simulator? None, wenn der iRacing-Dienst nicht antwortet."""
    try:
        with _direct.open(STATUS_URL, timeout=TIMEOUT) as answer:
            return b"running:1" in answer.read(4096)
    except (OSError, ValueError):
        return None


def ui_running() -> bool | None:
    """Ist iRacing geöffnet? Der Dienst läuft auch ohne; None, wenn sich die Programme nicht auflisten lassen."""
    try:
        return any(name.lower() == "iracingui.exe" for name in _processes())
    except (OSError, AttributeError):
        return None


def driving(live) -> bool:
    """Sitzt der Fahrer in dieser LiveSession gerade im Auto?"""
    return live.last_seen is not None and time.monotonic() - live.last_seen < DRIVING_S


def check(live=None, available: bool = True) -> dict:
    """Zustand und erreichte Schritte; live ist die LiveSession der echten Session, wenn es eine gibt.

    available: diese Anwendung verbindet sich mit iRacing (`mre dashboard` tut das nicht).
    """
    if live is not None:
        in_car, info = driving(live), live.info
        return {"state": "driving" if in_car else "garage", "steps": _steps(4 if in_car else 3),
                "track": info.track if info else None, "car": info.car if info else None,
                "build": info.build if info else None, "deviations": live.deviations}
    if sys.platform != "win32":
        return {"state": "unsupported", "steps": None}
    if importlib.util.find_spec("irsdk") is None:
        return {"state": "library", "steps": None}
    running = sim_running()
    if running is None:
        return {"state": "service", "steps": _steps(0)}
    if not running:
        if ui_running() is False:
            return {"state": "closed", "steps": _steps(0)}
        return {"state": "off", "steps": _steps(1)}
    return {"state": "loading" if available else "nolive", "steps": _steps(2)}


def _steps(done: int) -> dict[str, bool]:
    return {name: i < done for i, name in enumerate(STEPS)}
