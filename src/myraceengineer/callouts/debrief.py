"""Zusammenfassung nach der Fahrt: was besser wurde, wo noch am meisten Zeit liegt und wo die Runden am stärksten schwanken.

Innerhalb einer Session ist der Unterschied zwischen zwei Runden in einer Kurve meist Zufall: In den eigenen Aufzeichnungen
streuten die Zeiten je Kurve um 0,1 bis 0,4 s. „Besser“ heißt es deshalb nur, wenn sich die zweite Hälfte der Runden
deutlich von der ersten abhebt. Sonst bleibt es bei dem, was sicher ist: dem typischen Rückstand zur Referenz.
"""

from __future__ import annotations

from array import array
from collections.abc import Sequence
from dataclasses import dataclass, replace
from math import erfc, sqrt
from statistics import median
from typing import Any

from myraceengineer.analysis import Corner, CornerComparison, LapTrace, compare_corners
from myraceengineer.callouts.base import PRIO_LAP
from myraceengineer.callouts.coaching import BOTCHED_LAP, CoachingCallouts, _Driven, _typical
from myraceengineer.conditions import other_weather, slower
from myraceengineer.laps import Lap, ReferenceLap
from myraceengineer.phrases import speak_amount

KEPT_LAPS = 60  # je Runde etwa 400 KB
MIN_LAPS = 4  # so viele brauchbare Runden braucht die Zusammenfassung
MIN_TREND_LAPS = 8  # und so viele die Aussage, was besser wurde
MIN_GAIN = 0.1  # s, weniger ist keine Erwähnung wert
MAX_CHANCE = 0.05  # so wahrscheinlich darf der Unterschied je Kurve Zufall sein
MIN_SPREAD = 0.2  # s zwischen dem schnellsten und dem langsamsten Viertel der Runden
SHOWN = 3  # Kurven je Liste
SPEAK_NEW_LAPS = 4  # so viele neue Runden seit der letzten Zusammenfassung, sonst bleibt es still


def chance(before: Sequence[float], after: Sequence[float]) -> float:
    """Wie wahrscheinlich ein solcher Unterschied zwischen zwei Gruppen zufällig ist (Rangsummentest, angenähert)."""
    n, m = len(before), len(after)
    if not n or not m:
        return 1.0
    higher = sum(1.0 if a > b else 0.5 if a == b else 0.0 for a in before for b in after)
    off = max(0.0, abs(higher - n * m / 2) - 0.5)
    return erfc(off / sqrt(n * m * (n + m + 1) / 12) / sqrt(2))


def spread(values: Sequence[float]) -> float:
    """Abstand zwischen dem schnellsten und dem langsamsten Viertel; einzelne Patzer zählen so nicht."""
    s = sorted(values)
    quarter = len(s) // 4
    return s[-1 - quarter] - s[quarter]


def _compact(trace: LapTrace) -> LapTrace:
    """Dieselbe Runde mit einem Bruchteil des Speichers; sie bleibt die ganze Session."""
    def packed(code: str, values: Sequence[float]) -> Any:  # verhält sich beim Lesen wie die Liste
        return array(code, values)

    return replace(trace, pct=packed("d", trace.pct), time=packed("d", trace.time), lat_accel=packed("f", trace.lat_accel),
                   channels={k: packed("f", v) for k, v in trace.channels.items()})


@dataclass(frozen=True)
class Debrief:
    laps: int
    best: float  # s, schnellste Runde davon
    trend: bool  # genug Runden für die Aussage, was besser wurde
    better: list[tuple[Corner, float]]  # s schneller als am Anfang
    work: list[CornerComparison]  # typischer Rückstand zur Referenz
    spread: list[tuple[Corner, float]]  # s


class DebriefCallouts(CoachingCallouts):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.debrief_spoken = True  # Einstellung engineer.debrief
        self._drives: list[_Driven] = []  # alle Runden dieser Session
        self._next_session = False  # die nächste Runde gehört schon zu einer anderen
        self._new_laps = 0  # seit der letzten gesprochenen Zusammenfassung
        self._debrief: tuple[tuple, Debrief | None] | None = None

    def new_session(self) -> None:
        """Training, Qualifying oder Rennen beginnt; die Zusammenfassung davor bleibt bis zur ersten neuen Runde."""
        self._next_session = True

    def _remember(self, lap: Lap) -> None:
        before = self._recent[-1] if self._recent else None
        super()._remember(lap)
        if not self._recent or self._recent[-1] is before:
            return
        if self._next_session:
            self._drives, self._next_session, self._new_laps = [], False, 0
        self._drives = [*self._drives[1 - KEPT_LAPS:], replace(self._recent[-1], trace=_compact(self._recent[-1].trace), compared={}, compared_ref=None)]
        self._new_laps += 1

    def debrief(self, reference: ReferenceLap | None) -> Debrief | None:
        """reference: woran auch die Tipps messen; None, solange es zu wenige Runden oder keine Referenz gibt."""
        key = reference, self._drives[-1] if self._drives else None, self.fair_reference, self.min_corner_loss
        if self._debrief is None or any(a is not b and a != b for a, b in zip(key, self._debrief[0])):
            self._debrief = key, self._summarize(reference) if reference is not None else None
        return self._debrief[1]

    def _summarize(self, reference: ReferenceLap) -> Debrief | None:
        if len(self._drives) < MIN_LAPS:
            return None
        now = self._drives[-1].conditions
        same = [d for d in self._drives if not other_weather(d.conditions, now)]
        best = min(d.lap_time for d in same)
        laps = [d for d in same if d.lap_time <= best * BOTCHED_LAP]
        ref_trace, corners = self._reference_corners(reference, laps[-1].trace)
        if len(laps) < MIN_LAPS or not corners:
            return None
        compared = []
        for d in laps:
            share = slower(reference.lap.conditions, d.conditions) if self.fair_reference else 0.0
            compared.append(compare_corners(ref_trace, d.trace, corners, self.track_length_m, share))
        better, work, uneven = [], [], []
        for i, c in enumerate(corners):
            rows = [r[i] for r, d in zip(compared, laps) if not d.incident_in(c.start_pct, c.end_pct)]
            if len(rows) < MIN_LAPS:
                continue
            losses = [r.time_loss for r in rows]
            half = len(losses) // 2
            first, second = losses[:half], losses[-half:]
            gain = median(first) - median(second)
            if len(losses) >= MIN_TREND_LAPS and gain >= MIN_GAIN and chance(first, second) <= MAX_CHANCE:
                better.append((c, gain))
            # Was schon besser wurde, zählt so, wie es jetzt ist
            typical = _typical(rows[-half:] if better and better[-1][0] is c else rows)
            if typical.time_loss >= max(self.min_corner_loss, MIN_GAIN):
                work.append(typical)
            if (width := spread(losses)) >= MIN_SPREAD:
                uneven.append((c, width))
        return Debrief(len(laps), best, len(laps) >= MIN_TREND_LAPS,
                       sorted(better, key=lambda x: -x[1])[:SHOWN],
                       sorted(work, key=lambda r: -r.time_loss)[:SHOWN],
                       sorted(uneven, key=lambda x: -x[1])[:SHOWN])

    def debrief_view(self, reference: ReferenceLap | None) -> dict | None:
        """Für die Live-Ansicht und die Analyse."""
        d = self.debrief(reference)
        if d is None:
            return None
        return {
            "laps": d.laps, "best": d.best, "trend": d.trend,
            "better": [{"corner": self._about("corner_only", c), "gain": gain} for c, gain in d.better],
            "work": [{"corner": self._about("corner_only", r.corner), "loss": r.time_loss, "tip": self._tip_text(r) if self._tip_parts(r) else None}
                     for r in d.work],
            "spread": [{"corner": self._about("corner_only", c), "seconds": width} for c, width in d.spread],
        }

    def announce_debrief(self, reference: ReferenceLap | None) -> str | None:
        """Im Coaching beim Aussteigen: das Wichtigste in zwei Sätzen."""
        if self.mode != "coaching" or "corners" not in self.callouts or not self.debrief_spoken or self._new_laps < SPEAK_NEW_LAPS:
            return None
        d = self.debrief(reference)
        if d is None or not (d.better or d.work):
            return None
        self._new_laps = 0
        parts = []
        if d.better:
            c, gain = d.better[0]
            parts.append(self._about("db_better", c, amount=speak_amount(gain, self.lang)))
        if d.work:
            r = d.work[0]
            parts.append(self._about("db_work", r.corner, amount=speak_amount(r.time_loss, self.lang)))
            if self._tip_parts(r):
                tip = self._tip_text(r)
                parts.append(tip[0].upper() + tip[1:] + ".")
        text = " ".join(parts)
        self._say(text, PRIO_LAP, "corner", ttl=30)
        return text
