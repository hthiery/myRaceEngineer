"""Dateien sicher schreiben: erst daneben, dann ersetzen. Ein Abbruch lässt die alte Datei heil.

Unter Windows ist eine Datei in dem Moment gesperrt, in dem sie ersetzt wird; read_text() wartet das ab.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

REPLACE_TRIES = 20
RETRY_S = 0.05


def read_text(path: Path) -> str:
    """Für Dateien, die die App gerade ersetzen könnte, etwa session.json während der Fahrt."""
    for left in reversed(range(REPLACE_TRIES)):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if not left:
                raise
            time.sleep(RETRY_S)
    raise AssertionError("unerreichbar")


def write_text(path: Path, text: str, private: bool = False) -> None:
    """Der Ordner muss da sein. private: nur für den eigenen Benutzer lesbar (unter Windows gelten die Rechte des Ordners)."""
    tmp = path.with_suffix(".tmp")
    try:
        if private:
            tmp.unlink(missing_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                f.write(text)
        else:
            tmp.write_text(text, encoding="utf-8")
        _replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass  # der erste Fehler ist der wichtige
        raise


def write_json(path: Path, data: object, private: bool = False) -> None:
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False), private)


def _replace(tmp: Path, path: Path) -> None:
    for left in reversed(range(REPLACE_TRIES)):
        try:
            tmp.replace(path)
            return
        except PermissionError:  # Windows: jemand hat die Datei gerade offen, etwa das Dashboard oder ein Virenscanner
            if not left:
                raise
            time.sleep(RETRY_S)
