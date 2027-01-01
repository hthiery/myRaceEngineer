"""Prüft auf GitHub, ob die laufende Version die neueste ist. Das Installieren macht update_install.py.

Ein Entwicklungsstand (0.3.1-dev.3+a7e002b) wird mit dem Branch main verglichen, eine feste Version (0.3.0)
mit dem neuesten veröffentlichten Release; ein Entwurf zählt nicht. Von der App erfährt GitHub dabei höchstens den Commit. Gefragt wird beim Start der App und
später, wenn eine Seite des Dashboards den Stand wissen will, aber höchstens alle paar Stunden.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = "hthiery/myRaceEngineer"
API = f"https://api.github.com/repos/{REPO}"
WEB = f"https://github.com/{REPO}"
MAX_BYTES = 2 * 1024 * 1024
KEEP_S = 6 * 3600.0  # so lange gilt eine Antwort
RETRY_S = 600.0  # nach einem Fehler, etwa ohne Internet
ASK_AGAIN_S = 60.0  # auch auf Knopfdruck nicht öfter: GitHub erlaubt 60 Anfragen pro Stunde, eine Prüfung braucht bis zu 5

_SMALL = "?per_page=1&page=2"  # Seite 2: ohne die geänderten Dateien, die sonst Hunderte Kilobyte ausmachen
_SETUP = re.compile(r"myRaceEngineer-Setup-[\w.+-]+\.exe")
_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
_RELEASE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def installed() -> bool:
    """Mit dem Windows-Installer eingerichtet (installer/)? Dann liegt sein Deinstallationsprogramm neben dem Ordner python."""
    return (Path(sys.executable).parent.parent / "unins000.exe").is_file()


def fetch(path: str) -> Any:
    req = urllib.request.Request(API + path, headers={"User-Agent": "myRaceEngineer", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.loads(res.read(MAX_BYTES))


def _number(text: str) -> tuple[int, ...] | None:
    m = _RELEASE.fullmatch(text)
    return tuple(map(int, m.groups())) if m else None


def _commit(found: dict) -> dict:
    commit = found["commit"]
    return {"date": commit["committer"]["date"], "title": commit["message"].split("\n")[0][:200]}


def _main(ask: Callable[[str], Any], tag: str | None, head: dict) -> dict:
    """Der Stand von main (head) mit der Version, die er in der App hätte."""
    name = head["sha"][:7]
    number = _number(tag) if tag is not None else None
    if number is not None and (count := ask(f"/compare/{tag}...{head['sha']}{_SMALL}")["ahead_by"]):
        major, minor, patch = number
        name = f"{major}.{minor}.{patch + 1}-dev.{count}+{name}"
    elif tag is not None:
        name = tag.removeprefix("v")
    return {"version": name, **_commit(head)}


def _setup(release: dict) -> dict | None:
    """Setup-Datei eines Release mit Größe und Prüfsumme; ohne Prüfsumme wird sie nicht angeboten."""
    for asset in release.get("assets", []):
        digest = _DIGEST.fullmatch(asset.get("digest") or "")
        if _SETUP.fullmatch(asset["name"]) and digest and asset["size"] > 0:
            return {"name": asset["name"], "size": asset["size"], "sha256": digest[1],
                    "url": f"{WEB}/releases/download/{release['tag_name']}/{asset['name']}"}
    return None


def check(version: str, ask: Callable[[str], Any]) -> dict:
    """Läuft das Neueste? Dazu die letzte feste Version (release) und der Stand von main.

    state: "current", "outdated" (mit url, bei main auch commits, bei einem Release setup), "unpublished" = eigener Stand, "unknown" = nicht vergleichbar.
    """
    tags = {n: t["name"] for t in ask("/tags?per_page=100") if (n := _number(t["name"]))}
    tag = tags[max(tags)] if tags else None
    releases = {n: r for r in ask("/releases?per_page=30") if not r["draft"] and not r["prerelease"] and (n := _number(r["tag_name"]))}
    newest = max(releases, default=None)
    mine, m = _number(version), re.search(r"\+([0-9a-f]{7,40})(\.dirty)?$", version)
    found = None
    if mine is None and m is not None:
        try:
            found = ask(f"/compare/{m[1]}...main{_SMALL}")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:  # 404: den Commit gibt es nur auf diesem Rechner
                raise
    # GitHub antwortet auf verschiedene Fragen unterschiedlich aktuell: wo es geht, kommt main aus demselben Vergleich
    if found is None or m is None:
        [head] = ask("/commits?sha=main&per_page=1")
    elif found["ahead_by"]:
        head = ask(f"/compare/{m[1]}...main?per_page=1&page={found['ahead_by']}")["commits"][-1]
    else:
        head = found["merge_base_commit"]
    info = {"release": releases[newest]["tag_name"].removeprefix("v") if newest else None, "main": _main(ask, tag, head), "date": None}
    if mine is not None:
        if newest is None or newest <= mine:
            return {**info, "state": "current"}
        return {**info, "state": "outdated", "latest": info["release"], "setup": _setup(releases[newest]),
                "url": f"{WEB}/releases/tag/{releases[newest]['tag_name']}"}
    if found is None or m is None:
        return {**info, "state": "unknown" if m is None else "unpublished"}
    info["date"] = _commit(found["base_commit"])["date"]
    if found["ahead_by"]:
        return {**info, "state": "outdated", "commits": int(found["ahead_by"]), "url": f"{WEB}/compare/{m[1]}...main"}
    return {**info, "state": "unpublished" if found["behind_by"] or m[2] else "current"}


def _failure(exc: Exception) -> dict:
    """Warum die Prüfung nicht ging: "limit" = zu viele Anfragen in dieser Stunde (until: Unixzeit, ab der es wieder geht), sonst "offline"."""
    if isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 429) and exc.headers.get("X-RateLimit-Remaining") == "0":
        reset = exc.headers.get("X-RateLimit-Reset") or ""
        return {"reason": "limit", "until": int(reset) if reset.isdecimal() else None}
    return {"reason": "offline", "until": None}


class Updates:
    def __init__(self, version: str, enabled: Callable[[], bool], ask: Callable[[str], Any] | None = None,
                 on_new: Callable[[], None] = lambda: None) -> None:
        self.version, self._enabled, self._ask = version, enabled, ask
        self._on_new = on_new  # von selbst gefunden, nicht auf Knopfdruck
        self._lock = threading.Lock()
        self._result: dict | None = None
        self._failed: dict | None = None  # die letzte Prüfung ging nicht, siehe _failure()
        self.checked: float | None = None  # letzte Antwort, Unixzeit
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
                threading.Thread(target=self._run, args=(now,), name="updates", daemon=True).start()
            return {**(self._result or {"state": "unknown"}), "busy": self._busy, "version": self.version, "checked": self.checked, "failed": self._failed}

    def _run(self, by_button: bool) -> None:
        failed = None
        try:
            result, wait = check(self.version, self._ask or fetch), KEEP_S
        except Exception as exc:  # kein Internet, zu viele Anfragen, unerwartete Antwort: später noch einmal
            failed = _failure(exc)
            print(f"Versionsprüfung: {'zu viele Anfragen bei GitHub in dieser Stunde' if failed['reason'] == 'limit' else 'GitHub nicht erreichbar'} ({exc})")
            result, wait = {"state": "error"}, RETRY_S
        if result["state"] == "outdated":
            print(f"Neue Version auf GitHub: {result.get('latest') or result['main']['version']} (hier läuft {self.version})")
        with self._lock:
            self._failed = failed
            if result["state"] != "error" or (self._result or {}).get("state") != "outdated":
                self._result = result  # dass es etwas Neues gibt, stimmt auch ohne Internet noch
                if result["state"] != "error":
                    self.checked = time.time()
            self._due, self._busy = time.monotonic() + wait, False
        if result["state"] == "outdated" and not by_button:
            self._on_new()
