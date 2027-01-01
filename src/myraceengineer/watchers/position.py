"""Wo das Auto quer zur Strecke ist: auf der Linie, daneben oder in der Boxengasse.

iRacing liefert live keine Position, nur den Rundenanteil. Tempo und Himmelsrichtung des Autos gibt es aber, und damit lässt
sich der Weg mitrechnen. Den Fehler dabei gleicht der Rundenanteil aus: Er sagt, wie weit das Auto längs der Strecke ist, und weil
die Strecke Kurven hat, stimmt nach zwei, drei davon auch die Lage quer dazu. In echten Fahrten lag das Ergebnis meist einen halben
Meter neben der aufgezeichneten Position, selten mehr als zwei. In der Boxengasse hilft zusätzlich, wo sie in früheren Fahrten lag.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import deque
from collections.abc import Sequence

from myraceengineer.telemetry import TelemetrySample

Fix = tuple[float, float, float]  # Rundenanteil, Breite und Länge in Grad
Spot = tuple[float, float, float]  # Rundenanteil, Meter nach Osten und nach Norden

METRES_PER_DEGREE = 111195.0
CHORD_M = 15.0  # so weit vor und hinter dem Auto wird die Richtung der Strecke gemessen, in app.js genauso
PIT_GAP_M = 60.0  # größere Lücken in der Boxengasse: Dort ist sie nicht bekannt
REMEMBER = 3600  # Messpunkte, um nachzurechnen, sobald die Linie bekannt ist: eine Minute
CORRECT_EVERY = 6  # Messpunkte
DRIFT = 0.004  # m² Unsicherheit je gefahrenem Meter
NOISE = 9.0  # m², so weit traut die Rechnung dem Rundenanteil und der Boxengasse
ON_LINE, IN_LANE, ANYWHERE = 25.0, 9.0, 400.0  # m², Unsicherheit am Anfang
KNOWN = 36.0  # m², darüber gilt die Lage als unbekannt
LOST_M = 60.0  # passt der Rundenanteil so wenig, steht das Auto woanders, etwa nach dem Abschleppen
PAUSE_S = 0.5


class Route:
    """Linie der Karte und, soweit bekannt, die Boxengasse. line und pit nach Rundenanteil geordnet."""

    def __init__(self, line: Sequence[Fix], pit: Sequence[Fix] = ()) -> None:
        self.source, self.lane_source = line, pit
        _, self.lat, self.lon = line[0]
        self.east = METRES_PER_DEGREE * math.cos(math.radians(self.lat))
        self.line = self._closed(line)
        self.pit = self._closed(pit) if pit else []
        self.length = sum(math.dist(a[1:], b[1:]) for a, b in zip(self.line[1:], self.line[2:-1]))

    def _closed(self, fixes: Sequence[Fix]) -> list[Spot]:
        """In Metern; davor und dahinter noch je ein Punkt, damit es über Start und Ziel weitergeht."""
        spots = [(pct, (lon - self.lon) * self.east, (lat - self.lat) * METRES_PER_DEGREE) for pct, lat, lon in fixes]
        (p0, *first), (p1, *last) = spots[0], spots[-1]
        return [(p1 - 1, last[0], last[1]), *spots, (p0 + 1, first[0], first[1])]

    @staticmethod
    def _between(spots: list[Spot], pct: float) -> tuple[Spot, Spot, float]:
        i = min(max(bisect_right(spots, (pct % 1.0, math.inf)), 1), len(spots) - 1)
        a, b = spots[i - 1], spots[i]
        return a, b, min(max((pct % 1.0 - a[0]) / (b[0] - a[0]), 0.0), 1.0) if b[0] > a[0] else 0.0

    def at(self, pct: float) -> tuple[float, float]:
        (_, x0, y0), (_, x1, y1), k = self._between(self.line, pct)
        return x0 + k * (x1 - x0), y0 + k * (y1 - y0)

    def along(self, pct: float) -> tuple[float, float]:
        """Fahrtrichtung als Strecke der Länge 1."""
        near = CHORD_M / self.length
        (ax, ay), (bx, by) = self.at(pct - near), self.at(pct + near)
        size = math.hypot(bx - ax, by - ay) or 1.0
        return (bx - ax) / size, (by - ay) / size

    def lane(self, pct: float) -> tuple[float, float] | None:
        """Boxengasse an diesem Rundenanteil."""
        if not self.pit:
            return None
        (_, x0, y0), (_, x1, y1), k = self._between(self.pit, pct)
        return (x0 + k * (x1 - x0), y0 + k * (y1 - y0)) if math.hypot(x1 - x0, y1 - y0) <= PIT_GAP_M else None


class PositionWatcher:
    """Rechnet die Lage mit jedem Messpunkt weiter (ein Kalman-Filter mit zwei Werten: Ost und Nord)."""

    def __init__(self) -> None:
        self._route: Route | None = None
        self._recent: deque[TelemetrySample] = deque(maxlen=REMEMBER)
        self._last: TelemetrySample | None = None
        self._at: list[float] | None = None
        self._sure = [[0.0, 0.0], [0.0, 0.0]]  # Kovarianz
        self._count = 0

    def use(self, route: Route) -> None:
        """Linie der Karte; die bisherige Lage bleibt."""
        if route is self._route:
            return
        old, self._route = self._route, route
        if old is None:
            samples, self._last = list(self._recent), None
            self._recent.clear()
            for s in samples:
                self.feed(s)
        elif self._at is not None:
            self._at = [(self._at[0] / old.east + old.lon - route.lon) * route.east, self._at[1] + (old.lat - route.lat) * METRES_PER_DEGREE]
            if self._last is not None and self._last.on_pit_road and self._unsure(route, self._last) > KNOWN:
                self._begin(route, self._last)  # die Boxengasse kommt nach, sobald sie geschätzt ist; im Stand ist sie der einzige Anhalt

    def feed(self, s: TelemetrySample) -> None:
        route = self._route
        if route is None:
            self._recent.append(s)
            return
        last, self._last = self._last, s
        if s.yaw_north is None or s.velocity_x is None or s.velocity_y is None:
            self._at = None
            return
        dt = s.session_time - last.session_time if last is not None else -1.0
        if not 0 <= dt <= PAUSE_S and not (last is not None and dt > 0 and abs(s.lap_dist_pct - last.lap_dist_pct) * route.length < 2):
            self._at = None
        if self._at is None:
            self._begin(route, s)
            return
        if dt > PAUSE_S:  # ausgestiegen und an derselben Stelle wieder eingestiegen
            return
        sin, cos = math.sin(s.yaw_north), math.cos(s.yaw_north)
        self._at[0] += (s.velocity_x * sin - s.velocity_y * cos) * dt
        self._at[1] += (s.velocity_x * cos + s.velocity_y * sin) * dt
        for i in (0, 1):
            self._sure[i][i] += DRIFT * s.speed * dt
        self._count += 1
        if self._count % CORRECT_EVERY:
            return
        (x, y), (dx, dy) = route.at(s.lap_dist_pct), route.along(s.lap_dist_pct)
        ahead = (x - self._at[0]) * dx + (y - self._at[1]) * dy
        if abs(ahead) > LOST_M:
            self._begin(route, s)  # auch im Stand: Beim Einsteigen stimmt der erste Rundenanteil manchmal noch nicht
            return
        if s.speed < 1:
            return
        self._correct(dx, dy, ahead)
        if s.on_pit_road and (lane := route.lane(s.lap_dist_pct)):
            self._correct(-dy, dx, (self._at[0] - lane[0]) * dy - (self._at[1] - lane[1]) * dx)

    def _begin(self, route: Route, s: TelemetrySample) -> None:
        lane = route.lane(s.lap_dist_pct) if s.on_pit_road else None
        self._at = list(lane or route.at(s.lap_dist_pct))
        unsure = IN_LANE if lane else ANYWHERE if s.on_pit_road or s.off_track else ON_LINE
        self._sure = [[unsure, 0.0], [0.0, unsure]]

    def _correct(self, dx: float, dy: float, metres: float) -> None:
        """In dieser Richtung liegt das Auto so viele Meter weiter."""
        assert self._at is not None
        p = self._sure
        spread = (p[0][0] * dx + p[0][1] * dy, p[1][0] * dx + p[1][1] * dy)
        total = dx * spread[0] + dy * spread[1] + NOISE
        for i in (0, 1):
            self._at[i] += spread[i] / total * metres
        self._sure = [[p[i][j] - spread[i] * spread[j] / total for j in (0, 1)] for i in (0, 1)]

    def _unsure(self, route: Route, s: TelemetrySample) -> float:
        """Unsicherheit quer zur Strecke in m²."""
        (dx, dy), p = route.along(s.lap_dist_pct), self._sure
        return p[0][0] * dy * dy - 2 * p[0][1] * dx * dy + p[1][1] * dx * dx

    def view(self) -> dict[str, float | None]:
        """beside: Meter links der Linie, nose: wohin das Auto zeigt, gegenüber der Strecke nach links gedreht (rad). None = unbekannt."""
        s, route = self._last, self._route
        if s is None or route is None:
            return {"beside": None, "nose": None}
        (x, y), (dx, dy) = route.at(s.lap_dist_pct), route.along(s.lap_dist_pct)
        beside = nose = None
        if s.yaw_north is not None:
            turned = math.pi / 2 - s.yaw_north - math.atan2(dy, dx)
            nose = round(math.remainder(turned, 2 * math.pi), 3)
        if self._at is not None:
            if self._unsure(route, s) <= KNOWN:
                beside = (self._at[1] - y) * dx - (self._at[0] - x) * dy
        elif s.on_pit_road and (lane := route.lane(s.lap_dist_pct)):  # ältere Aufzeichnung in der Demo
            beside = (lane[1] - y) * dx - (lane[0] - x) * dy
        return {"beside": None if beside is None else round(beside, 1), "nose": nose}
