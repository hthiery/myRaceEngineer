"""Force-Feedback-Stärke aus "Marvin's Awesome iRacing App" (MAIRA) lesen.

MAIRA speichert die aktuell geltenden Werte oben in ``Dokumente/MAIRA/Settings.xml``; gelesen wird nur.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

DEFAULT_FILE = Path.home() / "Documents" / "MAIRA" / "Settings.xml"


def read(path: Path = DEFAULT_FILE) -> dict | None:
    """{"strength": Prozent, "wheel_force": Nm}; None, wenn MAIRA fehlt, FFB dort aus ist oder nichts passt."""
    try:
        root = ET.parse(path).getroot()
        if (root.findtext("RacingWheelEnableForceFeedback") or "").strip().lower() == "false":
            return None
        return {"strength": round(float(root.findtext("RacingWheelStrength")) * 100),
                "wheel_force": round(float(root.findtext("RacingWheelWheelForce")))}
    except (OSError, ET.ParseError, TypeError, ValueError):
        return None
