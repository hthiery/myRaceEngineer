"""Fahrbahn einer Strecke, geschätzt aus den eigenen Fahrten.

iRacing verrät nicht, wo der Streckenrand liegt, schreibt aber zu jedem Messpunkt, ob das Auto auf der Strecke war. Alle Spuren
zusammen zeigen, wie weit sie mindestens reicht. Wo du nie am Rand warst, gilt die Breite, die sich an den gut befahrenen Stellen
ergibt. Das Ergebnis passt auf ein, zwei Meter und ist zum Ansehen gedacht, nicht zum Messen.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Fix = tuple[float, float, float]  # Rundenanteil, Breite und Länge in Grad
Track = tuple[int, float, float, float]  # laufende Nummer der Runde, dann wie Fix

METRES_PER_DEGREE = 111195.0
STEP_M = 5.0  # Abschnitte entlang der Strecke
HALF_CAR = 1.0  # m, die Position ist die Mitte des Autos
NARROWEST, WIDEST = 10.0, 18.0  # m, so breit ist eine Rennstrecke üblicherweise
EXTRA = 4.0  # m, um die eine Stelle breiter sein darf, etwa an einer Einmündung
CORNER_RADIUS = 200.0  # m, engere Stellen sind Kurven: Dort reicht die Spur am Scheitel bis an den inneren Rand
MIN_LAPS = 5


@dataclass(frozen=True)
class Surface:
    left: list[Fix]  # Ränder in Fahrtrichtung
    right: list[Fix]
    width: float  # m, übliche Breite
    laps: int  # aus so vielen Runden


def _middle(values: list[float]) -> float:
    return sorted(values)[len(values) // 2]


def _smooth(values: Sequence[float], weights: Sequence[float], sigma: float) -> list[float]:
    """Gleitendes Mittel über die geschlossene Runde; sigma in Abschnitten."""
    n, reach = len(values), math.ceil(3 * sigma)
    kernel = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-reach, reach + 1)]
    out = []
    for i in range(n):
        total = share = 0.0
        for k, factor in enumerate(kernel, -reach):
            j = (i + k) % n
            total += factor * weights[j] * values[j]
            share += factor * weights[j]
        out.append(total / share if share else 0.0)
    return out


def estimate(tracks: Iterable[Track], length_m: float) -> Surface | None:
    """tracks: Messpunkte auf der Strecke, ohne Boxengasse. None, wenn sie für eine Schätzung nicht reichen."""
    n = round(length_m / STEP_M)
    bins: list[list[tuple[int, float, float]]] = [[] for _ in range(n)]
    origin: tuple[float, float] | None = None
    laps = set()
    for lap, pct, lat, lon in tracks:
        if origin is None:
            origin = lat, lon
            east = METRES_PER_DEGREE * math.cos(math.radians(lat))
        laps.add(lap)
        bins[min(int(pct * n), n - 1)].append((lap, (lon - origin[1]) * east, (lat - origin[0]) * METRES_PER_DEGREE))
    if origin is None or len(laps) < MIN_LAPS or sum(len({t[0] for t in b}) >= 2 for b in bins) < 0.95 * n:
        return None

    # Grundlinie: wo du meistens fährst
    ones = [1.0] * n
    known = [float(bool(b)) for b in bins]
    xs = _smooth([_middle([t[1] for t in b]) if b else 0.0 for b in bins], known, 1.0)
    ys = _smooth([_middle([t[2] for t in b]) if b else 0.0 for b in bins], known, 1.0)
    heading = [math.atan2(ys[(i + 1) % n] - ys[i - 1], xs[(i + 1) % n] - xs[i - 1]) for i in range(n)]

    # Je Runde und Abschnitt der Abstand links der Grundlinie; ganz außen zählt erst, was mehrere Runden erreicht haben
    lefts, rights, reached = [0.0] * n, [0.0] * n, [0.0] * n
    for i, b in enumerate(bins):
        dx, dy = math.cos(heading[i]), math.sin(heading[i])
        most: dict[int, float] = {}
        least: dict[int, float] = {}
        for lap, x, y in b:
            d = (y - ys[i]) * dx - (x - xs[i]) * dy
            most[lap], least[lap] = max(d, most.get(lap, d)), min(d, least.get(lap, d))
        if b:
            reached[i] = max(most.values()) - min(least.values()) + 2 * HALF_CAR
            skip = min(max(1, round(0.03 * len(most))), len(most) - 1)
            lefts[i], rights[i] = sorted(most.values())[-1 - skip] + HALF_CAR, sorted(least.values())[skip] - HALF_CAR
    spread = [a - b for a, b in zip(lefts, rights)]
    width = min(max(sorted(reached)[int(0.9 * n)], NARROWEST), WIDEST)

    # Mitte der Fahrbahn: in Kurven am inneren Rand ausgerichtet, sonst zwischen den Spuren, je breiter sie sind, desto sicherer
    centre, sure = [], []
    for i in range(n):
        turn = (heading[(i + 3) % n] - heading[i - 3] + math.pi) % (2 * math.pi) - math.pi
        if abs(turn) > 6 * STEP_M / CORNER_RADIUS:
            centre.append(lefts[i] - width / 2 if turn > 0 else rights[i] + width / 2)
            sure.append(1.0)
        else:
            centre.append((lefts[i] + rights[i]) / 2)
            sure.append(max(0.02, min(1.0, spread[i] / width) ** 3))
    centre = _smooth(centre, sure, 5.0)
    left = _smooth([min(max(c + width / 2, l), c + width / 2 + EXTRA) for c, l in zip(centre, lefts)], ones, 2.0)
    right = _smooth([max(min(c - width / 2, r), c - width / 2 - EXTRA) for c, r in zip(centre, rights)], ones, 2.0)

    def edge(offsets: list[float]) -> list[Fix]:
        assert origin is not None
        return [((i + 0.5) / n, origin[0] + (ys[i] + d * math.cos(heading[i])) / METRES_PER_DEGREE, origin[1] + (xs[i] - d * math.sin(heading[i])) / east)
                for i, d in enumerate(offsets)]
    return Surface(edge(left), edge(right), width, len(laps))
