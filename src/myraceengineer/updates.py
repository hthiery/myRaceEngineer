"""Prüft auf GitHub, ob die laufende Version die neueste ist. Installiert wird nichts.

Ein Entwicklungsstand (0.3.1-dev.3+a7e002b) wird mit dem Branch main verglichen, eine feste Version (0.3.0)
mit dem höchsten Tag. An GitHub geht dabei nur der Commit bzw. nichts. Gefragt wird erst, wenn eine Seite
des Dashboards den Stand wissen will, und dann höchstens alle paar Stunden.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable

REPO = "hthiery/myRaceEngineer"
API = f"https://api.github.com/repos/{REPO}"
WEB = f"https://github.com/{REPO}"
MAX_BYTES = 2 * 1024 * 1024
KEEP_S = 6 * 3600.0  # so lange gilt eine Antwort
RETRY_S = 600.0  # nach einem Fehler, etwa ohne Internet
ASK_AGAIN_S = 20.0  # auch auf Knopfdruck nicht öfter: GitHub erlaubt 60 Anfragen pro Stunde

_RELEASE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def fetch(path: str) -> object:
    req = urllib.request.Request(API + path, headers={"User-Agent": "myRaceEngineer", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.loads(res.read(MAX_BYTES))


def _number(text: str) -> tuple[int, ...] | None:
    m = _RELEASE.fullmatch(text)
    return tuple(map(int, m.groups())) if m else None


def check(version: str, ask: Callable[[str], object]) -> dict:
    """state: "current", "outdated" (mit url, bei main auch commits), "unpublished" = eigener Stand, "unknown" = nicht vergleichbar."""
    if (mine := _number(version)) is not None:
        tags = {n: t["name"] for t in ask("/tags?per_page=100") if (n := _number(t["name"]))}
        newest = max(tags, default=mine)
        if newest <= mine:
            return {"state": "current"}
        return {"state": "outdated", "latest": ".".join(map(str, newest)), "url": f"{WEB}/releases/tag/{tags[newest]}"}
    m = re.search(r"\+([0-9a-f]{7,40})(\.dirty)?$", version)
    if m is None:
        return {"state": "unknown"}
    try:
        # Seite 2: ohne die geänderten Dateien, die sonst Hunderte Kilobyte ausmachen
        found = ask(f"/compare/{m[1]}...main?per_page=1&page=2")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:  # den Commit gibt es nur auf diesem Rechner
            return {"state": "unpublished"}
        raise
    if found["ahead_by"]:
        return {"state": "outdated", "commits": int(found["ahead_by"]), "url": f"{WEB}/compare/{m[1]}...main"}
    return {"state": "unpublished" if found["behind_by"] or m[2] else "current"}


class Updates:
    def __init__(self, version: str, enabled: Callable[[], bool], ask: Callable[[str], object] | None = None) -> None:
        self.version, self._enabled, self._ask = version, enabled, ask
        self._lock = threading.Lock()
        self._result: dict | None = None
        self._asked = self._due = float("-inf")
        self._busy = self._by_hand = False

    def status(self, now: bool = False) -> dict:
        """Letzter Stand; ist er zu alt oder now gesetzt, wird im Hintergrund neu gefragt (busy)."""
        with self._lock:
            on = self._enabled()
            if not (on or now or self._by_hand):
                return {"state": "off", "busy": self._busy, "version": self.version}
            clock = time.monotonic()
            self._by_hand = not on and (now or self._by_hand)  # ausgeschaltet zählt nur, was der Knopf erfragt hat
            if not self._busy and (on and clock >= self._due or now and clock - self._asked >= ASK_AGAIN_S):
                self._busy, self._asked = True, clock
                threading.Thread(target=self._run, name="updates", daemon=True).start()
            return {**(self._result or {"state": "unknown"}), "busy": self._busy, "version": self.version}

    def _run(self) -> None:
        try:
            result, wait = check(self.version, self._ask or fetch), KEEP_S
        except Exception as exc:  # kein Internet, zu viele Anfragen, unerwartete Antwort: später noch einmal
            print(f"Versionsprüfung: GitHub nicht erreichbar ({exc})")
            result, wait = {"state": "error"}, RETRY_S
        with self._lock:
            if result["state"] != "error" or (self._result or {}).get("state") != "outdated":
                self._result = result  # dass es etwas Neues gibt, stimmt auch ohne Internet noch
            self._due, self._busy = time.monotonic() + wait, False
