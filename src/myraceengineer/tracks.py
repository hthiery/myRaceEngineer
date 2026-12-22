"""Offizielle Kurvennummern bekannter Strecken.

iRacing liefert keine Kurvennummern. Hier steht je Strecke, wo welche Kurve liegt (Anteil der
Runde am Scheitel). Bei Schikanen und zusammengehörenden Kurven zählt die erste Nummer.
"""

from __future__ import annotations

TOLERANCE = 0.02  # Anteil der Runde

# Namensteil -> (Länge in m, {Kurvennummer: Scheitel})
TRACKS: dict[str, tuple[float, dict[int, float]]] = {
    # 2, 4 und 10 sind kaum eigene Kurven: 2 und 4 fast gerade, 10 ist das Ende des Karussells
    "road america": (6412, {1: 0.102, 3: 0.174, 5: 0.357, 6: 0.401, 7: 0.443, 8: 0.505, 9: 0.566,
                            11: 0.661, 12: 0.792, 13: 0.843, 14: 0.892}),
    "monza": (5751, {1: 0.167, 3: 0.262, 4: 0.371, 6: 0.439, 7: 0.495, 8: 0.682, 11: 0.898}),
}


def official_numbers(track: str | None, length_m: float | None, apexes: list[float]) -> list[int] | None:
    """Nummern für die erkannten Kurven; None, wenn die Strecke unbekannt ist oder etwas nicht passt."""
    for name, (length, corners) in TRACKS.items():
        if name in (track or "").lower() and length_m and abs(length_m - length) <= 100:
            numbers = [min(corners, key=lambda n: abs(corners[n] - a)) for a in apexes]
            fits = all(abs(corners[n] - a) <= TOLERANCE for n, a in zip(numbers, apexes))
            return numbers if fits and len(set(numbers)) == len(numbers) else None
    return None
