"""Wo die Boxengasse beginnt und endet, je Strecke: iRacing meldet es nicht, also merken wir uns, was wir gesehen haben."""

from __future__ import annotations

import json
import os
from pathlib import Path

FILE = "pitlanes.json"  # im Ordner der Aufzeichnungen


class PitLanes:
    def __init__(self, folder: Path) -> None:
        self.path = Path(folder) / FILE

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, track: str) -> dict[str, dict]:
        """{"in"/"out": {"pct": Rundenanteil, "own": selbst gefahren}}; Unlesbares fehlt."""
        found = self._read().get(track)
        return {end: {"pct": float(e["pct"]), "own": bool(e.get("own"))} for end, e in found.items()
                if end in ("in", "out") and isinstance(e, dict) and isinstance(e.get("pct"), (int, float)) and 0 <= e["pct"] <= 1
                } if isinstance(found, dict) else {}

    def put(self, track: str, ends: dict[str, dict]) -> None:
        if not ends or ends == self.get(track):
            return
        data = {**self._read(), track: ends}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".tmp")
        part.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(part, self.path)
