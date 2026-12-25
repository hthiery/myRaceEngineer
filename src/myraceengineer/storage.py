"""Gespeicherte Daten zählen und löschen (Entwickler-Seite). Angefasst wird nur, was die Anwendung selbst angelegt hat."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path

from myraceengineer import devlog
from myraceengineer.imports import PREFIX
from myraceengineer.settings import DEFAULTS

KINDS = ("sessions", "imports", "garage61", "log", "settings")


def _files(runtime, kind: str) -> list[Path]:
    """Dateien oder Session-Ordner einer Datenart; Verknüpfungen und Fremdes bleiben außen vor."""
    config = runtime.store.path
    if kind == "sessions":
        base = runtime.data_dir
        found = [d for d in base.iterdir() if d.is_dir() and (d / "session.json").is_file()] if base.is_dir() else []
    elif kind == "imports":
        imports = runtime.garage61.imports
        found = [p for ext in ("csv", "json") for p in imports.directory.glob(f"{PREFIX}*.{ext}")] if imports else []
    elif kind == "garage61":
        cache = runtime.garage61.cache_dir
        found = list(cache.glob("*.csv")) if cache else []
    elif kind == "log":
        found = [runtime.log, runtime.log.with_name(f"{runtime.log.name}.1")] if runtime.log else []
    else:
        found = [config, *runtime.store.backups()] if config else []
    return [p for p in found if p.exists() and not p.is_symlink()]


def _size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else path.stat().st_size


def overview(runtime) -> list[dict]:
    result = []
    for kind in KINDS:
        files = _files(runtime, kind)
        count = sum(p.suffix == ".json" for p in files) if kind == "imports" else len(files)
        result.append({"kind": kind, "count": count, "bytes": sum(_size(p) for p in files)})
    return result


def delete(runtime, kind: str) -> None:
    """Eine Datenart löschen. OSError, wenn etwas nicht geht, z. B. weil die Datei gerade offen ist."""
    if kind == "settings":
        fresh = copy.deepcopy(DEFAULTS)
        fresh["app"]["developer"] = True  # sonst verschwände die Seite, auf der man gerade ist
        runtime.store.update(fresh)
        for path in runtime.store.backups():  # darin stehen dieselben Zugangsdaten
            path.unlink()
        return
    for path in _files(runtime, kind):
        if path == runtime.log:
            path.write_text("", encoding="utf-8")  # wird weiter beschrieben
        elif path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    if kind == "log":
        devlog.LINES.clear()
    if kind == "imports" and runtime.store.get()["garage61"]["lap_id"].startswith(PREFIX):
        runtime.store.update({"garage61": {"lap_id": ""}})  # die gewählte Referenz gibt es nicht mehr
