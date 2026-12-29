"""Gefahrene Stints des laufenden Rennens: Nach einem Neustart der App stehen sie wieder so da, wie sie waren."""

from __future__ import annotations

import json
from pathlib import Path

from myraceengineer.files import write_json


class StintLog:
    """Eine kleine Datei im Ordner der Aufzeichnungen; sie kennt nur das letzte Rennen. Inhalt: siehe StintWatcher.memory."""

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / "stints.json"
        self._last: tuple[int, dict] | None = None  # schon geschrieben

    def get(self, event: int) -> dict | None:
        """Stand dieses Rennens (SubSessionID); None, wenn nichts Brauchbares da ist."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            saved = data["state"]
            stints = all(isinstance(s["driver"], str) and s["start"] <= s["end"] and set(s) == {"driver", "start", "end", "tank"} for s in saved["past"])
            rows = saved["rows"] is None or all(isinstance(r["driver"], str) and r["minutes"] >= 0 for r in saved["rows"])
            good = stints and rows and isinstance(saved["plan"], list) and isinstance(saved["cycle"], bool) and isinstance(saved["driver"], str)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return saved if good and data.get("event") == event else None

    def put(self, event: int, state: dict) -> None:
        """Schreibt nur, wenn sich etwas geändert hat."""
        if self._last == (event, state):
            return
        self._last = event, state  # auch nach einem Fehler nicht jede Sekunde wieder versuchen
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, {"event": event, "state": state})
        except OSError as exc:
            print(f"Gefahrene Stints nicht gemerkt: {exc}")
