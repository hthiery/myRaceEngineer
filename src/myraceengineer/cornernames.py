"""Kurvennamen: iRacing nennt sie nicht, sie kommen aus corner_names.json (Quelle und Lizenz stehen darin)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

FILE = Path(__file__).with_name("corner_names.json")
Label = str | int | None  # Name, Nummer (auch "8a") oder nichts davon bekannt

# die erfundene Strecke des Simulators
SIMULATOR = "simulator ring"
_INVENTED: tuple[tuple[float, Label], ...] = ((0.15, "Boxenkurve"), (0.30, "Waldbogen"), (0.47, "Haarnadel"), (0.69, 4), (0.90, "Zielkurve"))


@dataclass(frozen=True)
class NamedCorner:
    start_pct: float
    name: str = ""
    number: str = ""  # "3" oder "8a", wenn die Kurve nur eine Nummer hat


@cache
def _tracks() -> dict[str, list[tuple[float, Label]]]:
    return json.loads(FILE.read_text(encoding="utf-8"))["tracks"]


def known_tracks() -> list[str]:
    """Kürzel aller Strecken mit Kurvennamen."""
    return list(_tracks())


def corners(track_name: str | None) -> tuple[NamedCorner, ...]:
    """Kurven der Strecke in Fahrtrichtung; leer, wenn sie unbekannt ist. track_name: TrackName von iRacing, z. B. "monza full"."""
    key = (track_name or "").strip().lower()
    rows = _INVENTED if key == SIMULATOR else _tracks().get(key, ())
    return tuple(NamedCorner(at, number=str(label)) if isinstance(label, int) or re.fullmatch(r"\d+[a-d]", label or "")
                 else NamedCorner(at, name=str(label or "")) for at, label in rows)


def next_corner(track: tuple[NamedCorner, ...], pct: float) -> NamedCorner | None:
    """Die Kurve, die als Nächstes anfängt, auch über die Linie; in einer Kurve also schon die danach."""
    return min(track, key=lambda c: (c.start_pct - pct) % 1.0, default=None)


def corner_at(track: tuple[NamedCorner, ...], pct: float) -> NamedCorner | None:
    """Die Kurve, die an dieser Stelle zuletzt angefangen hat; None vor der ersten der Runde."""
    return max((c for c in track if c.start_pct <= pct), key=lambda c: c.start_pct, default=None)
