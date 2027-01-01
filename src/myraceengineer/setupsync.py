"""Hält den Setup-Ordner von iRacing und einen zweiten Ordner gleich, etwa einen aus Google Drive, OneDrive oder von einem NAS.

Das Laufwerk bindet der Benutzer selbst ein, hier geht es nur um zwei Ordner. Abgeglichen werden nur Setups (.sto), in beide
Richtungen. Verloren geht dabei nichts: Gelöschtes wird auf der anderen Seite nicht gelöscht, ein ersetztes Setup kommt vorher
in den Ordner "replaced", und bei Änderungen auf beiden Seiten bleiben beide Fassungen. Fehlt ein Ordner oder ist er
plötzlich leer, etwa weil das Laufwerk nicht verbunden ist, ruht der Abgleich.
"""

from __future__ import annotations

import ctypes
import fnmatch
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from myraceengineer.files import _replace, write_json
from myraceengineer.settings import SettingsStore

SUFFIX = ".sto"
INTERVAL_S = 30.0
SETTLE_S = 2.0  # so lange muss eine Datei unverändert sein; vielleicht wird sie gerade geschrieben
MAX_BYTES = 5_000_000  # ein Setup hat etwa 50 kB
NEWS, FAILED = 5, 3  # so viele nennt status()
EXAMPLES = 3  # und so viele preview()

Stat = tuple[int, int]  # Größe, Änderungszeit in ns


class Stopped(Exception):
    """Der Abgleich soll jetzt aufhören: Die App schließt, der Fahrer fährt los oder die Einstellungen sind andere."""


class Unsettled(OSError):
    """Die Datei hat sich gerade geändert; beim nächsten Mal."""


@dataclass
class Known:
    """Setup, wie es zuletzt auf beiden Seiten war; None = dort gelöscht."""

    digest: str
    own: Stat | None
    shared: Stat | None


@dataclass(frozen=True)
class Found:
    name: str  # Pfad im Ordner, mit /
    stat: Stat


def matches(name: str, patterns: Iterable[str]) -> bool:
    """Passt eines der Muster? * und ? sind Platzhalter, Groß und Klein ist egal.

    Ohne / zählt jeder Ordner und der Dateiname ("bmwm4gt3", "*spa*"), mit / der Pfad ab dem Setup-Ordner ("bmwm4gt3/team"
    samt allem darin). Die Endung .sto kann fehlen.
    """
    path = name.casefold()
    short = path.removesuffix(SUFFIX)
    for pattern in patterns:
        wanted = pattern.casefold().replace("[", "[[]")  # eckige Klammern kommen in Namen vor
        texts = (path, short) if "/" in wanted else (*path.split("/"), short.rsplit("/", 1)[-1])
        if any(fnmatch.fnmatchcase(text, wanted) for text in texts) or "/" in wanted and fnmatch.fnmatchcase(path, wanted + "/*"):
            return True
    return False


def chosen(name: str, only: list[str], skip: list[str]) -> bool:
    """Soll dieses Setup abgeglichen werden? skip geht vor; ohne only sind es alle."""
    return (not only or matches(name, only)) and not matches(name, skip)


def documents() -> Path:
    """Der Dokumente-Ordner; unter Windows liegt er oft woanders, etwa in OneDrive."""
    if sys.platform == "win32":
        guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7").bytes_le)
        found = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(found)) == 0 and found.value:
            path = Path(found.value)
            ctypes.windll.ole32.CoTaskMemFree(found)
            return path
    return Path.home() / "Documents"


def iracing_setups() -> Path | None:
    folder = documents() / "iRacing" / "setups"
    return folder if folder.is_dir() else None


def scan(root: Path) -> dict[str, Found]:
    """Alle Setups im Ordner. Ein Fehler bricht ab: Eine halbe Liste sähe aus wie gelöschte Setups.

    Größe und Zeit kommen aus der Ordnerliste: Jede Datei einzeln zu fragen dauert im Cloud-Ordner mehrere Sekunden.
    Unter Windows können sie kurz veraltet sein, solange jemand schreibt; _read() prüft deshalb an der Datei selbst.
    """
    found: dict[str, Found] = {}
    _scan(str(root), "", found)
    return found


def _scan(folder: str, prefix: str, found: dict[str, Found]) -> None:
    with os.scandir(folder) as listing:
        entries = sorted((e for e in listing if not e.name.startswith(".")), key=lambda e: e.name)  # mit Punkt: Verwaltung und Papierkorb der Cloud-Programme
    folders = []
    for entry in entries:
        if entry.is_symlink():
            continue
        if entry.is_dir():
            folders.append(entry)
        elif entry.name.lower().endswith(SUFFIX):
            try:
                st = entry.stat()
            except FileNotFoundError:
                continue  # eben verschwunden
            name = prefix + entry.name
            found.setdefault(name.casefold(), Found(name, (st.st_size, st.st_mtime_ns)))  # Windows unterscheidet Groß und Klein nicht
    for entry in folders:
        _scan(entry.path, f"{prefix}{entry.name}/", found)


def _stat(path: Path) -> Stat:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def _read(path: Path, stat: Stat) -> bytes:
    if not 0 < stat[0] <= MAX_BYTES:
        raise OSError("leer oder zu groß für ein Setup")
    if 0 <= time.time() - stat[1] / 1e9 < SETTLE_S:
        raise Unsettled("wird gerade geschrieben")
    data = path.read_bytes()
    if len(data) != stat[0] or _stat(path) != stat:
        raise Unsettled("wird gerade geschrieben")
    return data


class Pair:
    """Ein Abgleich zweier Ordner. known ist der Stand des letzten Abgleichs und wird fortgeschrieben."""

    def __init__(self, own: Path, shared: Path, known: dict[str, Known], replaced: Path, check: Callable[[int, int], None] = lambda done, total: None) -> None:
        self.roots = {"own": own, "shared": shared}
        self.known, self.replaced, self.check = known, replaced, check
        self.news: list[dict] = []
        self.failed: list[dict] = []
        self.waiting = 0  # noch nicht fertig geschrieben

    def run(self, own: dict[str, Found], shared: dict[str, Found]) -> None:
        keys = sorted({*own, *shared, *self.known})
        for i, key in enumerate(keys):
            self.check(i, len(keys))
            here, there = own.get(key), shared.get(key)
            try:
                self._one(key, here, there)
            except Unsettled:
                self.waiting += 1
            except OSError as exc:  # diese eine Datei; ob der Ordner noch da ist, prüft der nächste Durchgang
                found = here or there
                self.failed.append({"name": found.name if found else key, "error": exc.strerror or str(exc)})

    def _digest(self, side: str, found: Found, known: Known | None) -> str:
        if known is not None and found.stat == getattr(known, side):
            return known.digest  # unverändert, nicht lesen: Aus der Cloud müsste die Datei vielleicht erst geladen werden
        return hashlib.sha256(_read(self.roots[side] / found.name, found.stat)).hexdigest()

    def _one(self, key: str, own: Found | None, shared: Found | None) -> None:
        known = self.known.get(key)
        a = self._digest("own", own, known) if own else ""
        b = self._digest("shared", shared, known) if shared else ""
        if own and shared:
            if a == b:
                self.known[key] = Known(a, own.stat, shared.stat)
            elif known is not None and a == known.digest:
                self._copy(key, "shared", shared, b, own)
            elif known is not None and b == known.digest:
                self._copy(key, "own", own, a, shared)
            else:
                self._both_changed(key, own, a, shared, b)
        elif own:
            if known is None or a != known.digest:
                self._copy(key, "own", own, a, None)
            else:
                self.known[key] = Known(a, own.stat, None)  # drüben gelöscht: hier bleibt es
        elif shared:
            if known is None or b != known.digest:
                self._copy(key, "shared", shared, b, None)
            else:
                self.known[key] = Known(b, None, shared.stat)
        else:
            self.known.pop(key, None)

    def _both_changed(self, key: str, own: Found, a: str, shared: Found, b: str) -> None:
        """Das neuere behält den Namen, das andere bekommt einen eigenen, auf jedem Rechner denselben."""
        own_wins = (own.stat[1], a) > (shared.stat[1], b)
        side, loser, digest = ("shared", shared, b) if own_wins else ("own", own, a)
        path = Path(loser.name)
        spare = path.with_name(f"{path.stem} (conflict {digest[:6]}){path.suffix}").as_posix()
        source = self.roots[side] / loser.name
        for root in self.roots.values():
            if not (root / spare).exists():
                self._write(root / spare, _read(source, loser.stat), loser.stat)
        self.known[spare.casefold()] = Known(digest, _stat(self.roots["own"] / spare), _stat(self.roots["shared"] / spare))
        if own_wins:
            self._copy(key, "own", own, a, shared, conflict=True)
        else:
            self._copy(key, "shared", shared, b, own, conflict=True)

    def _copy(self, key: str, side: str, source: Found, digest: str, old: Found | None, conflict: bool = False) -> None:
        data = _read(self.roots[side] / source.name, source.stat)
        if hashlib.sha256(data).hexdigest() != digest:
            raise Unsettled("wird gerade geschrieben")
        other = "shared" if side == "own" else "own"
        target = self.roots[other] / (old.name if old else source.name)
        if old is not None:
            if _stat(target) != old.stat:
                raise Unsettled("wird gerade geschrieben")
            self._keep(target, old)
        elif target.exists():
            raise Unsettled("gerade erst angelegt")
        self._write(target, data, source.stat)
        stats = {side: source.stat, other: _stat(target)}
        self.known[key] = Known(digest, stats["own"], stats["shared"])
        path = Path(source.name)
        self.news.append({"name": path.stem, "folder": path.parent.as_posix() if path.parent != Path(".") else "", "to": other,
                          "conflict": conflict, "time": time.time()})

    def _keep(self, path: Path, old: Found) -> None:
        name = Path(old.name)
        folder = self.replaced / name.parent
        folder.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        shutil.copy2(path, folder / f"{name.stem} {digest[:8]}{name.suffix}")

    @staticmethod
    def _write(target: Path, data: bytes, stat: Stat) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{uuid.uuid4().hex[:8]}.mre.tmp")
        try:
            tmp.write_bytes(data)
            os.utime(tmp, ns=(stat[1], stat[1]))  # so bleibt erkennbar, welche Fassung die neuere ist
            _replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)


class SetupSync:
    """Gleicht im Hintergrund ab, solange es eingeschaltet ist. folder: eigener Ordner für den Stand und ersetzte Setups."""

    def __init__(self, store: SettingsStore, folder: Path, driving: Callable[[], bool] = lambda: False,
                 find: Callable[[], Path | None] = iracing_setups, interval: float = INTERVAL_S) -> None:
        self.store, self.folder, self.driving, self.find, self.interval = store, Path(folder), driving, find, interval
        self._lock = threading.Lock()  # für den Zustand; abgeglichen wird nur im eigenen Thread
        self._wake, self._closed = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._refill = False
        self._state: dict = {"state": "off", "error": ""}
        self._progress: tuple[int, int] | None = None
        self._last: float | None = None
        self._count = self._total = 0
        self._news: deque[dict] = deque(maxlen=NEWS)
        self._failed: list[dict] = []
        store.subscribe(self._on_settings)
        self._start()

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["setups"] != new["setups"]:
            self._start()
            self._wake.set()

    def _start(self) -> None:
        with self._lock:
            if self.store.get()["setups"]["enabled"] and self._thread is None and not self._closed.is_set():
                self._thread = threading.Thread(target=self._run, name="setup-sync", daemon=True)
                self._thread.start()

    def sync_now(self, refill: bool = False) -> None:
        """Gleich abgleichen. refill: einen leeren Ordner wieder aus dem anderen füllen."""
        self._refill = refill
        self._wake.set()

    def status(self) -> dict:
        cfg = self.store.get()["setups"]
        found = self.find()
        with self._lock:
            state = {"state": "wait", "error": ""} if cfg["enabled"] and self._state["state"] == "off" else dict(self._state)
            if not cfg["enabled"]:
                state = {"state": "off", "error": ""}
            return {**state, "found": str(found) if found else "", "progress": list(self._progress) if self._progress else None,
                    "last": self._last, "count": self._count, "total": self._total, "news": list(self._news), "failed": self._failed[:FAILED], "failed_count": len(self._failed),
                    "replaced": str(self.folder / "replaced")}

    def preview(self, only: list[str], skip: list[str]) -> dict:
        """Welche Setups im Ordner von iRacing diese Muster treffen; kopiert wird nichts."""
        own = self.own_folder()
        try:
            names = [f.name for f in scan(own).values()] if own is not None and own.is_dir() else []
        except OSError:
            names = []
        fit = sorted(n for n in names if chosen(n, only, skip))
        return {"count": len(fit), "total": len(names), "examples": [n.rsplit(".", 1)[0] for n in fit[:EXAMPLES]]}

    def own_folder(self) -> Path | None:
        """Der Setup-Ordner von iRacing: der eingestellte oder der übliche."""
        return self._own(self.store.get()["setups"])

    def _own(self, cfg: dict) -> Path | None:
        return Path(cfg["iracing"]) if cfg["iracing"] else self.find()

    def close(self) -> None:
        self.store.unsubscribe(self._on_settings)
        self._closed.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    # --- im eigenen Thread --------------------------------------------------------------

    def _run(self) -> None:
        while not self._closed.is_set():
            self._wake.clear()
            try:
                self.round()
            except Exception as exc:  # ein unerwarteter Fehler darf den Abgleich nicht für immer beenden
                print(f"Setup-Abgleich: {type(exc).__name__}: {exc}")
                self._set("error", str(exc))
            self._wake.wait(self.interval)

    def _set(self, state: str, error: str = "") -> None:
        with self._lock:
            self._state = {"state": state, "error": error}
            self._progress = None

    def round(self) -> None:
        """Ein Durchgang."""
        cfg = self.store.get()["setups"]
        refill, self._refill = self._refill, False
        if not cfg["enabled"]:
            return self._set("off")
        own, shared = self._own(cfg), Path(cfg["folder"]) if cfg["folder"] else None
        if own is None or not own.is_dir():
            return self._set("no_iracing")
        if shared is None:
            return self._set("unset")
        if not shared.is_dir():
            return self._set("missing")
        a, b = own.resolve(), shared.resolve()
        if a.is_relative_to(b) or b.is_relative_to(a):
            return self._set("nested")
        if self.driving():
            return self._set("driving")
        try:
            ours, theirs = scan(own), scan(shared)
        except OSError as exc:
            return self._set("missing" if not shared.is_dir() else "error", exc.strerror or str(exc))
        known = self._load(a, b)
        if any(k.own and k.shared for k in known.values()) and (not ours or not theirs):  # eine Seite war gefüllt und ist jetzt leer
            if not refill:
                return self._set("empty")
            known = {}

        def check(done: int, total: int) -> None:
            if self._closed.is_set() or self.store.get()["setups"] != cfg or self.driving():
                raise Stopped
            with self._lock:
                self._progress = (done, total)

        total = len({*ours, *theirs})
        ours, theirs = ({key: f for key, f in side.items() if chosen(key, cfg["only"], cfg["skip"])} for side in (ours, theirs))
        left_out = {key: k for key, k in known.items() if not chosen(key, cfg["only"], cfg["skip"])}  # ihr Stand gilt wieder, wenn sich der Filter ändert
        known = {key: k for key, k in known.items() if key not in left_out}
        before = dict(known)
        pair = Pair(own, shared, known, self.folder / "replaced", check)
        with self._lock:
            self._progress = (0, 0)
        try:
            pair.run(ours, theirs)
            state = "ok"
        except Stopped:
            state = "driving" if self.driving() else "wait"
        finally:
            if known != before:
                self._save(a, b, {**left_out, **known})
        for n in pair.news if len(pair.news) <= NEWS else ():
            print(f"Setup-Abgleich: {n['folder']}/{n['name']} nach {own if n['to'] == 'own' else shared}")
        if len(pair.news) > NEWS:  # beim ersten Mal können es Tausende sein
            print(f"Setup-Abgleich: {len(pair.news)} Setups kopiert")
        with self._lock:
            self._news.extendleft(pair.news)
            self._failed = pair.failed
            self._count, self._total = len({*ours, *theirs}), total
            if state == "ok":
                self._last = time.time()
        self._set(state)

    def _load(self, own: Path, shared: Path) -> dict[str, Known]:
        """Stand des letzten Abgleichs; für andere Ordner gilt er nicht."""
        try:
            data = json.loads((self.folder / "state.json").read_text(encoding="utf-8"))
            if data["folders"] != [str(own), str(shared)]:
                return {}
            return {key: Known(digest, tuple(a) if a else None, tuple(b) if b else None) for key, (digest, a, b) in data["setups"].items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"Setup-Abgleich: Stand nicht lesbar ({exc}), alle Setups werden neu verglichen")
            return {}

    def _save(self, own: Path, shared: Path, known: dict[str, Known]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        write_json(self.folder / "state.json", {"folders": [str(own), str(shared)], "setups": {key: [k.digest, k.own, k.shared] for key, k in sorted(known.items())}})
