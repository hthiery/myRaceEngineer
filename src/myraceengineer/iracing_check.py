"""Prüfung der iRacing-Anbindung: wie weit sind Dienst, Simulator, Session und Telemetrie?"""

from __future__ import annotations

import importlib.util
import sys
import time
import urllib.request

STATUS_URL = "http://127.0.0.1:32034/get_sim_status?object=simStatus"  # Hilfsdienst von iRacing, nur auf diesem Rechner
TIMEOUT = 1.0
DRIVING_S = 2.0  # s: ist der letzte Messpunkt älter, sitzt der Fahrer nicht im Auto
STEPS = ("service", "sim", "session", "driving")

_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # nie über einen Proxy


def sim_running() -> bool | None:
    """Läuft der Simulator? None, wenn der iRacing-Dienst nicht antwortet."""
    try:
        with _direct.open(STATUS_URL, timeout=TIMEOUT) as answer:
            return b"running:1" in answer.read(4096)
    except (OSError, ValueError):
        return None


def check(live=None, available: bool = True) -> dict:
    """Zustand und erreichte Schritte; live ist die LiveSession der echten Session, wenn es eine gibt.

    available: diese Anwendung verbindet sich mit iRacing (`mre dashboard` tut das nicht).
    """
    if live is not None:
        driving = live.last_seen is not None and time.monotonic() - live.last_seen < DRIVING_S
        info = live.info
        return {"state": "driving" if driving else "garage", "steps": _steps(4 if driving else 3),
                "track": info.track if info else None, "car": info.car if info else None}
    if sys.platform != "win32":
        return {"state": "unsupported", "steps": None}
    if importlib.util.find_spec("irsdk") is None:
        return {"state": "library", "steps": None}
    running = sim_running()
    if running is None:
        return {"state": "service", "steps": _steps(0)}
    if not running:
        return {"state": "off", "steps": _steps(1)}
    return {"state": "loading" if available else "nolive", "steps": _steps(2)}


def _steps(done: int) -> dict[str, bool]:
    return {name: i < done for i, name in enumerate(STEPS)}
