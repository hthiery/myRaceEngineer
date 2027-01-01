"""Die Rundenliste des Autos über einen Neustart der App retten, siehe watchers/carlaps.py."""

from __future__ import annotations

import json
from pathlib import Path

from myraceengineer.files import write_json

FIELDS: dict[str, type | tuple[type, ...]] = {"lap": int, "time": (int, float), "driver": str, "me": bool}


class LapLog:
    """Eine kleine Datei im Ordner der Aufzeichnungen; sie kennt nur die letzte Session."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / "carlaps.json"

    def get(self, event: int) -> dict | None:
        """Stand zu dieser SubSessionID; None, wenn nichts Brauchbares da ist."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            saved = data["state"]
            good = data["event"] == event and isinstance(saved["session"], int) and isinstance(saved["time"], (int, float)) and all(
                set(x) - {"approx"} == set(FIELDS) and x.get("approx", True) is True and all(isinstance(x[k], kind) for k, kind in FIELDS.items()) for x in saved["laps"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return saved if good else None

    def put(self, event: int, state: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, {"event": event, "state": state})
        except OSError as exc:
            print(f"Rundenliste nicht gemerkt: {exc}")
