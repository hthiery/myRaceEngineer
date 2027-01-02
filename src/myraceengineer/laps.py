"""Rundenerkennung und Live-Delta zu einer Referenzrunde."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field

from myraceengineer.conditions import Conditions
from myraceengineer.telemetry.models import TelemetrySample

# Eine Runde gilt als vollständig, wenn sie nahe der Ziellinie beginnt und endet.
_START_TOLERANCE = 0.03
_END_TOLERANCE = 0.97
_AWAY_S = 3.0  # s ohne Messpunkt: du saßt nicht im Auto
_STANDING = 0.5  # m/s: langsamer gilt als Stand
_STANDING_S = 1.0  # s zwischen zwei Messpunkten im Stand


@dataclass
class Lap:
    number: int
    samples: list[TelemetrySample] = field(default_factory=list)
    start_time: float | None = None  # interpolierter Zeitpunkt der Linienüberfahrt
    lap_time: float | None = None  # s, nur bei vollständigen Runden
    complete: bool = False
    pit: bool = False
    line: list[tuple[float, float, float]] | None = None  # Rundenanteil, Breite, Länge; nur aus Dateien, live gibt iRacing es nicht her
    conditions: Conditions | None = None  # None = unbekannt

    @property
    def incidents(self) -> int:
        """Incident-Punkte, die in dieser Runde dazugekommen sind (0, wenn unbekannt)."""
        counts = [s.incidents for s in self.samples if s.incidents is not None]
        return max(0, counts[-1] - counts[0]) if len(counts) >= 2 else 0

    @property
    def valid(self) -> bool:
        """Vollständig, ohne Boxengasse und ohne Incident (z. B. Abkürzen) – taugt als Referenz."""
        return self.complete and not self.pit and self.lap_time is not None and self.lap_time > 0 and self.incidents == 0


def _same_stand(a: TelemetrySample, b: TelemetrySample) -> bool:
    """Steht das Auto in beiden Messpunkten, ohne dass dazwischen etwas passiert ist?"""
    return (a.speed < _STANDING and b.speed < _STANDING and abs(a.lap_dist_pct - b.lap_dist_pct) < 0.001
            and (a.on_pit_road, a.off_track, a.incidents, a.incident_report)
            == (b.on_pit_road, b.off_track, b.incidents, b.incident_report))


def _crossing_time(prev: TelemetrySample, nxt: TelemetrySample) -> float:
    """Zeitpunkt des Überfahrens der Ziellinie zwischen zwei Samples (linear interpoliert)."""
    dist_before = 1.0 - prev.lap_dist_pct
    dist_after = nxt.lap_dist_pct
    total = dist_before + dist_after
    if total <= 0:
        return nxt.session_time
    frac = dist_before / total
    return prev.session_time + (nxt.session_time - prev.session_time) * frac


class LapDetector:
    """Zerlegt einen Sample-Strom in Runden.

    feed() gibt eine abgeschlossene Runde zurück, sobald die Ziellinie überfahren wird.
    """

    def __init__(self) -> None:
        self.current: Lap | None = None
        self._prev: TelemetrySample | None = None
        self._behind = False  # rückwärts über die Linie gerollt, etwa nach einem Dreher

    def feed(self, s: TelemetrySample) -> Lap | None:
        finished: Lap | None = None
        prev = self._prev

        if self.current is None or prev is None:
            self._begin(s, start_time=s.session_time if s.lap_dist_pct < _START_TOLERANCE else None)
        elif s.session_time < prev.session_time:
            # Reset / neue Session: laufende Runde verwerfen. Zuerst prüfen: Der Sprung vom Rundenende in die
            # Box oder Startaufstellung sieht sonst wie eine Zielüberfahrt aus und ergibt eine negative Zeit.
            self._begin(s, start_time=None)
        elif prev.lap > 0 and s.session_time - prev.session_time > _AWAY_S and s.lap - prev.lap > (1 if self._crossed_line(prev, s) else 0):
            # Ein Teamkollege ist inzwischen gefahren: Deine angefangene Runde endete beim Aussteigen, ihre Zeit ist unbekannt
            finished = self.current
            self._begin(s, start_time=None)
        elif (not s.on_pit_road and prev.lap_dist_pct < _START_TOLERANCE and s.lap_dist_pct > _END_TOLERANCE
              and s.session_time - prev.session_time <= 1.0):  # kein Sprung
            self._behind = True
        elif self._behind and self._crossed_line(prev, s):
            self._behind = False  # dieselbe Runde geht weiter, ihre Zeit läuft seit der ersten Überfahrt
        elif self._crossed_line(prev, s):
            finished = self.current
            crossing = _crossing_time(prev, s)
            if finished.start_time is not None and prev.lap_dist_pct >= _END_TOLERANCE:
                finished.complete = True
                finished.lap_time = crossing - finished.start_time
            self._begin(s, start_time=crossing)
        assert self.current is not None  # _begin() hat sie angelegt

        if not self._behind:
            self._keep(s)
        self.current.pit |= s.on_pit_road
        self._prev = s
        return finished

    def _keep(self, s: TelemetrySample) -> None:
        """Messpunkt behalten, im Stand nur etwa einen pro Sekunde: Minuten in der Box füllten sonst Speicher und Festplatte.

        Der letzte Messpunkt ist immer der neueste. Beginn und Ende des Stillstands bleiben deshalb genau.
        """
        samples = self.current.samples  # type: ignore[union-attr]
        if (len(samples) >= 2 and 0 <= s.session_time - samples[-2].session_time < _STANDING_S
                and _same_stand(samples[-2], samples[-1]) and _same_stand(samples[-1], s)):
            samples[-1] = s
        else:
            samples.append(s)

    def elapsed(self, s: TelemetrySample) -> float | None:
        """Zeit seit Beginn der laufenden Runde (None, wenn Rundenstart unbekannt)."""
        if self.current is None or self.current.start_time is None:
            return None
        return s.session_time - self.current.start_time

    def _begin(self, s: TelemetrySample, start_time: float | None) -> None:
        self.current = Lap(number=s.lap, start_time=start_time)
        self._behind = False

    @staticmethod
    def _crossed_line(prev: TelemetrySample, s: TelemetrySample) -> bool:
        # Großer Sprung von ~1.0 auf ~0.0 = Ziellinie. Rundenzähler allein ist
        # unzuverlässig (Box, Reset), daher auf die Position schauen.
        return prev.lap_dist_pct - s.lap_dist_pct > 0.5


class ReferenceLap:
    """Referenzrunde für Live-Delta: Zeit über Rundenanteil."""

    def __init__(self, lap: Lap) -> None:
        if not lap.valid:
            raise ValueError("Referenzrunde muss vollständig und gültig sein")
        self.lap = lap
        start = lap.start_time if lap.start_time is not None else lap.samples[0].session_time
        self._pct: list[float] = []
        self._t: list[float] = []
        last = -1.0
        for s in lap.samples:
            if s.lap_dist_pct > last:  # streng monoton halten
                self._pct.append(s.lap_dist_pct)
                self._t.append(s.session_time - start)
                last = s.lap_dist_pct

    @property
    def lap_time(self) -> float:
        return self.lap.lap_time  # type: ignore[return-value]

    def time_at(self, pct: float) -> float:
        """Interpolierte Rundenzeit der Referenz an Position pct."""
        p, t = self._pct, self._t
        if pct <= p[0]:
            return t[0] * (pct / p[0]) if p[0] > 0 else 0.0
        if pct >= p[-1]:
            return t[-1] + (self.lap_time - t[-1]) * ((pct - p[-1]) / (1 - p[-1]) if p[-1] < 1 else 0)
        i = bisect_left(p, pct)
        p0, p1 = p[i - 1], p[i]
        return t[i - 1] + (t[i] - t[i - 1]) * (pct - p0) / (p1 - p0)

    def delta(self, pct: float, elapsed: float) -> float:
        """Positiv = langsamer als Referenz."""
        return elapsed - self.time_at(pct)


def sector_cuts(sectors: int | Sequence[float]) -> tuple[float, ...]:
    """Innere Sektorgrenzen als Anteil der Runde; eine Zahl teilt in gleich lange Abschnitte."""
    if isinstance(sectors, int):
        return tuple(i / sectors for i in range(1, sectors))
    return tuple(sectors)
