"""Fahrbahn einer Strecke, geschätzt aus den eigenen Fahrten.

iRacing verrät nicht, wo der Streckenrand liegt, schreibt aber zu jedem Messpunkt, ob das Auto auf der Strecke war. Alle Spuren
zusammen zeigen, wie weit sie mindestens reicht. Wo du nie am Rand warst, gilt die Breite, die sich an den gut befahrenen Stellen
ergibt. Das Ergebnis passt auf ein, zwei Meter und ist zum Ansehen gedacht, nicht zum Messen.

Randsteine kennt iRacing ebenfalls nicht, meldet aber je Reifen, ob er über einen Rüttelstreifen rollt. Eingezeichnet werden sie
deshalb nur dort, wo du sie schon berührt hast. Dort liegt dann auch der Rand der Fahrbahn fest.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Fix = tuple[float, float, float]  # Rundenanteil, Breite und Länge in Grad
Track = tuple[int, float, float, float]  # laufende Nummer der Runde, dann wie Fix
Rumble = tuple[float, float, float, int]  # wie Fix, dazu die Reifen auf einem Rüttelstreifen: LEFT, RIGHT oder beides

LEFT, RIGHT = 1, 2

METRES_PER_DEGREE = 111195.0
STEP_M = 5.0  # Abschnitte entlang der Strecke
HALF_CAR = 1.0  # m, die Position ist die Mitte des Autos
WHEEL = 0.8  # m von dort bis zur Mitte eines Reifens
NARROWEST, WIDEST = 10.0, 18.0  # m, so breit ist eine Rennstrecke üblicherweise
EXTRA = 4.0  # m, um die eine Stelle breiter sein darf, etwa an einer Einmündung
CORNER_RADIUS = 200.0  # m, engere Stellen sind Kurven: Dort reicht die Spur am Scheitel bis an den inneren Rand
MIN_LAPS = 5
KERB_LAPS = 2  # so viele Runden müssen an einer Stelle gerüttelt haben
KERB_GAP = 2  # Abschnitte; kürzere Lücken zwischen zwei Treffern gehören zum selben Randstein
KERB_APART = 2.5  # m quer zur Strecke, ab da sind es zwei verschiedene
KERB_FAR = 12.0  # m neben der üblichen Linie: weiter weg gehört es zur Auslaufzone
KERB_NARROWEST, KERB_WIDEST = 0.8, 2.5  # m


@dataclass(frozen=True)
class Kerb:
    side: str  # "left" oder "right" in Fahrtrichtung
    first: int  # Abschnitte der Ränder; last < first: über Start und Ziel hinweg
    last: int
    width: float  # m, vom Rand der Fahrbahn nach außen
    share: float  # Anteil der Runden, in denen du ihn berührt hast


@dataclass(frozen=True)
class Surface:
    left: list[Fix]  # Ränder in Fahrtrichtung
    right: list[Fix]
    width: float  # m, übliche Breite
    laps: int  # aus so vielen Runden
    kerbs: tuple[Kerb, ...] = ()
    pit: tuple[Fix, ...] = ()  # Mitte der Boxengasse, soweit du sie schon gefahren bist

    def touched(self, rumbles: Iterable[Rumble]) -> set[Kerb]:
        """Die Randsteine, über die ein Reifen hier gerollt ist."""
        n, hits = len(self.left), set()
        for pct, lat, lon, wheels in rumbles:
            i = min(int(pct * n), n - 1)
            (_, lat0, lon0), (_, lat1, lon1) = self.right[i], self.left[i]
            east = METRES_PER_DEGREE * math.cos(math.radians(lat))
            x, y = (lon1 - lon0) * east, (lat1 - lat0) * METRES_PER_DEGREE
            width = math.hypot(x, y)
            at = ((lon - lon0) * east * x + (lat - lat0) * METRES_PER_DEGREE * y) / width  # m links vom rechten Rand
            hits |= {(i, "left" if at + side > width / 2 else "right") for side in _wheels(wheels)}
        return {k for k in self.kerbs if any(side == k.side and (i - k.first + 1) % n <= (k.last - k.first) % n + 2 for i, side in hits)}


def pit_lane(drives: Iterable[Sequence[Fix]], length_m: float) -> tuple[Fix, ...]:
    """Boxengasse aus den Messpunkten je Fahrt. Stand das Auto dort lange, zählt die Stelle trotzdem nur einmal."""
    n = round(length_m / STEP_M)
    bins: dict[int, list[Fix]] = {}
    for drive in drives:
        mine: dict[int, list[Fix]] = {}
        for fix in drive:
            mine.setdefault(min(int(fix[0] * n), n - 1), []).append(fix)
        for i, fixes in mine.items():
            bins.setdefault(i, []).append(fixes[len(fixes) // 2])
    return tuple(((i + 0.5) / n, _middle([f[1] for f in fixes]), _middle([f[2] for f in fixes])) for i, fixes in sorted(bins.items()))


def _wheels(wheels: int) -> list[float]:
    """Wie weit links der Mitte des Autos diese Reifen stehen."""
    return [side for bit, side in ((LEFT, WHEEL), (RIGHT, -WHEEL)) if wheels & bit]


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


@dataclass(frozen=True)
class _Hit:
    """Randstein in einem Abschnitt: welche Runden ihn trafen und wo er quer zur Strecke liegt, in Metern links der Grundlinie."""
    at: int
    laps: set[int]
    low: float
    middle: float
    high: float


def _hits(at: int, wheels: list[tuple[float, int]]) -> list[_Hit]:
    """wheels: wie weit links der Grundlinie ein Reifen rüttelte und in welcher Runde."""
    groups: list[list[tuple[float, int]]] = []
    for wheel in sorted(wheels):
        if groups and wheel[0] - groups[-1][-1][0] <= KERB_APART:
            groups[-1].append(wheel)
        else:
            groups.append([wheel])
    hits = []
    for group in groups:
        places, laps = [d for d, _ in group], {lap for _, lap in group}
        tenth = len(places) // 10
        if len(laps) >= KERB_LAPS and abs(_middle(places)) <= KERB_FAR:
            hits.append(_Hit(at, laps, places[tenth], _middle(places), places[-1 - tenth]))
    return hits


def _chains(bins: list[list[_Hit]]) -> list[list[_Hit]]:
    """Treffer, die zum selben Randstein gehören: kurz hintereinander und auf gleicher Höhe; auch über Start und Ziel hinweg."""
    n = len(bins)
    chains: list[list[_Hit]] = []
    for hits in bins:
        for hit in hits:
            near = [c for c in chains if 0 < hit.at - c[-1].at <= KERB_GAP + 1 and abs(hit.middle - c[-1].middle) <= KERB_APART]
            if near:
                min(near, key=lambda c: abs(hit.middle - c[-1].middle)).append(hit)
            else:
                chains.append([hit])
    for end in chains:
        for start in chains:
            if start is not end and start[0].at + n - end[-1].at <= KERB_GAP + 1 and abs(start[0].middle - end[-1].middle) <= KERB_APART:
                end += start
                chains.remove(start)
                return [c for c in chains if len(c) > 1]
    return [c for c in chains if len(c) > 1]


def _side(chain: list[_Hit]) -> str:
    """Auf welcher Seite der Fahrbahn er liegt. Mittendrin fahren oft alle darüber, am Anfang und Ende kommen sie aber von der Strecke."""
    third = max(1, len(chain) // 3)
    return "left" if sum(h.middle for h in chain[:third] + chain[-third:]) > 0 else "right"


def estimate(tracks: Iterable[Track], length_m: float, rumbles: Iterable[tuple[int, Rumble]] = ()) -> Surface | None:
    """tracks: Messpunkte auf der Strecke, ohne Boxengasse; rumbles: Nummer der Runde und wo es gerüttelt hat.

    None, wenn die Messpunkte für eine Schätzung nicht reichen.
    """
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

    # Randsteine: Wo ein Reifen rüttelt, ist der Rand der Fahrbahn
    wheels: list[list[tuple[float, int]]] = [[] for _ in range(n)]
    for lap, (pct, lat, lon, bits) in rumbles:
        i = min(int(pct * n), n - 1)
        x, y = (lon - origin[1]) * east, (lat - origin[0]) * METRES_PER_DEGREE
        d = (y - ys[i]) * math.cos(heading[i]) - (x - xs[i]) * math.sin(heading[i])
        wheels[i] += [(d + side, lap) for side in _wheels(bits)]
    kerbs = []
    edges: dict[str, dict[int, float]] = {"left": {}, "right": {}}
    for chain in sorted(_chains([_hits(i, w) for i, w in enumerate(wheels)]), key=lambda c: -len(set().union(*(h.laps for h in c)))):
        side = _side(chain)
        near = {h.at: h.low if side == "left" else h.high for h in chain}
        other = edges["right" if side == "left" else "left"]
        if any(i in edges[side] or (i in other and abs(d - other[i]) < NARROWEST / 2) for i, d in near.items()):
            continue  # dort liegt schon einer, den mehr Runden getroffen haben
        edges[side].update(near)
        width = min(max(_middle([h.high - h.low for h in chain]), KERB_NARROWEST), KERB_WIDEST)
        kerbs.append(Kerb(side, chain[0].at, chain[-1].at, round(width, 1), round(len(set().union(*(h.laps for h in chain))) / len(laps), 2)))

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
        lefts[i], rights[i] = edges["left"].get(i, lefts[i]), edges["right"].get(i, rights[i])
    spread = [a - b for a, b in zip(lefts, rights)]
    width = min(max(sorted(reached)[int(0.9 * n)], NARROWEST), WIDEST)

    # Mitte der Fahrbahn: in Kurven am inneren Rand ausgerichtet, sonst zwischen den Spuren, je breiter sie sind, desto sicherer
    centre, sure = [], []
    for i in range(n):
        turn = (heading[(i + 3) % n] - heading[i - 3] + math.pi) % (2 * math.pi) - math.pi
        if i in edges["left"] or i in edges["right"]:
            centre.append(_middle([e + half for e, half in ((edges["left"].get(i), -width / 2), (edges["right"].get(i), width / 2)) if e is not None]))
            sure.append(5.0)
        elif abs(turn) > 6 * STEP_M / CORNER_RADIUS:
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
    return Surface(edge(left), edge(right), width, len(laps), tuple(kerbs))
