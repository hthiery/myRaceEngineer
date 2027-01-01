"""Tempo auf den Geraden: Wie schnell warst du am Ende, verglichen mit der Runde davor?

Eine Gerade ist hier ein längeres Stück mit Vollgas; sie endet, wo du bremst oder vom Gas gehst. So braucht es weder
eine Streckenkarte noch eine Referenz. Verglichen wird nur mit derselben Stelle genau eine Runde vorher. Was eine
Boxengasse, ein Ausritt oder ein Incident verfälscht hat, zählt in keiner der beiden Runden.
"""

from __future__ import annotations

import math

from myraceengineer.events import StraightSpeed
from myraceengineer.telemetry.models import TelemetrySample

FULL = 0.95  # so viel Gas ist Vollgas
BRAKING = 0.05
SHIFT_S = 0.4  # s: kürzer vom Gas ist nur ein Schaltvorgang
MIN_TIME_S = 5.0  # s Vollgas, darunter ist es keine längere Gerade
MIN_LENGTH_M = 300.0
SAME_END_M = 120.0  # m: so weit dürfen die Enden zweier Runden auseinanderliegen
MAX_DIFF = 25.0  # km/h: darüber war eine der Runden gebummelt oder behindert
TOW_S = 1.0  # s: so dicht dahinter fährst du im Windschatten
TOW_SHARE = 0.4  # über so viel der Geraden muss er da sein


class StraightWatcher:
    def __init__(self) -> None:
        self._laps = 0  # Überfahrten der Linie
        self._prev: TelemetrySample | None = None
        self._done: list[tuple[float, float, bool]] = []  # Ende in Runden, Höchsttempo in km/h, Windschatten
        self._spoiled = True  # seit dem Start oder der Boxengasse noch keine ganze Gerade
        self._stop()

    def _stop(self) -> None:
        self._from: tuple[float, float] | None = None  # Anfang: Sitzungszeit und Runden
        self._full = (0.0, 0.0)  # zuletzt Vollgas, ebenso
        self._top = 0.0
        self._line = False
        self._tow = [0, 0]  # Meldungen mit Auto davor, alle

    def on_gap(self, seconds: float | None) -> None:
        """Abstand zum nächsten Auto davor auf der Strecke, einige Male pro Sekunde; None = keines."""
        if self._from is not None:
            self._tow[0] += seconds is not None and seconds <= TOW_S
            self._tow[1] += 1

    def feed(self, s: TelemetrySample, length_m: float | None) -> StraightSpeed | None:
        """Bei jedem Messpunkt; am Ende einer Geraden der Vergleich mit der Runde davor."""
        prev, self._prev = self._prev, s
        if prev is None or not length_m:
            return None
        step = s.lap_dist_pct - prev.lap_dist_pct
        crossed = step < -0.5
        if s.session_time < prev.session_time or not -0.001 <= step + crossed <= 0.05:  # neue Session, zurückgesetzt
            StraightWatcher.__init__(self)
            self._prev = s
            return None
        self._laps += crossed
        self._line |= crossed
        here = self._laps + s.lap_dist_pct
        hit = s.incidents is not None and prev.incidents is not None and s.incidents > prev.incidents
        if s.on_pit_road or s.off_track or hit:
            self._spoiled = True
        if s.throttle >= FULL and s.brake < BRAKING:
            if self._from is None:
                self._stop()
                self._from = s.session_time, here
            self._full = s.session_time, here
            self._top = max(self._top, s.speed_kmh)
            return None
        if self._from is None or (s.brake < BRAKING and s.session_time - self._full[0] < SHIFT_S):
            return None
        return self._finish(length_m)

    def _finish(self, length_m: float) -> StraightSpeed | None:
        (begin, start), (end, at) = self._from or (0.0, 0.0), self._full
        top, line, spoiled = self._top, self._line, self._spoiled
        tow = self._tow[1] > 0 and self._tow[0] >= TOW_SHARE * self._tow[1]
        self._stop()
        self._spoiled = False
        if spoiled or end - begin < MIN_TIME_S or (at - start) * length_m < MIN_LENGTH_M:
            return None
        before = min(self._done, key=lambda d: abs(at - 1 - d[0]), default=(-math.inf, 0.0, False))
        self._done = [d for d in self._done if at - d[0] < 1.5] + [(at, top, tow)]
        if abs(at - 1 - before[0]) * length_m > SAME_END_M or abs(top - before[1]) > MAX_DIFF:
            return None
        return StraightSpeed(top - before[1], top, line, tow, before[2])
