"""Standzeit beim Boxenstopp schätzen: wie lange die Arbeiten noch dauern.

iRacing meldet die Dauer nicht, aber die bestellten Arbeiten (PitSvFlags), die Tankmenge (PitSvFuel) und die
nötige Reparaturzeit. An echten Stopps gemessen: Das Häkchen eines Reifens verschwindet, sobald an ihm gearbeitet
wird, das fürs Tanken erst am Ende. Je nach Serie wird beim Tanken schon gewechselt oder erst danach. Bei einer
Pflichtreparatur kommen die Reifen erst nach ihr dran. Zwei Reifen kann die Mannschaft fast zugleich beginnen, beide
dauern zusammen dann so lange wie nacheinander. Tankrate und Zeit pro Reifen werden während des Stopps gemessen und
für den nächsten gemerkt.
"""

from __future__ import annotations

from statistics import median

TYRES, FUEL = 0x0F, 0x10  # irsdk_PitSvFlags
TYRE_S = 5.0  # s pro Reifen, solange nichts gemessen ist
START_S = 1.0  # s, bis die Mannschaft anfängt
END_S = 0.5  # s nach der letzten Arbeit bis zur Freigabe
RATE_AFTER_S = 1.5  # s tanken, bis die gemessene Rate stimmt
TYRE_RANGE, RATE_RANGE = (2.0, 20.0), (0.2, 10.0)  # s pro Reifen und l/s: was darüber oder darunter liegt, ist ein Messfehler
PAIR_S = 3.0  # s: so kurz nacheinander begonnene Reifen werden zugleich gewechselt
DECIDE_S = 7.0  # s: wurde bis dahin nur getankt, kommen die Reifen erst danach


class StopClock:
    def __init__(self) -> None:
        self._rate: float | None = None  # l/s, vom letzten Stopp
        self._tyre: float | None = None  # s pro Reifen, vom letzten Stopp
        self._after_fuel: bool | None = None  # Reifen erst nach dem Tanken?
        self._reset()

    def _reset(self) -> None:
        self._start: float | None = None
        self._level = 0.0  # l bei der Ankunft
        self._fill: tuple[float, float] | None = None  # (Zeit, Liter), als das Tanken begann
        self._pending = 0  # Reifen, die noch dran sind
        self._changes: list[tuple[float, int]] = []  # (Zeit, wie viele Reifen gerade begonnen wurden)
        self._paired = False  # die letzten wurden kurz nacheinander begonnen
        self._repaired: float | None = None  # so lange lief die Pflichtreparatur

    def stop(self) -> None:
        """Die Arbeiten sind zu Ende."""
        self._reset()

    def update(self, now: float, info: dict, level: float | None) -> float | None:
        """Während der Arbeiten mehrmals pro Sekunde: Sekunden bis zum Ende; None = noch nicht absehbar.

        Die freiwillige Reparatur zählt nicht mit, du kannst vorher losfahren.
        """
        work, add = info.get("work"), info.get("fuel_add")
        if work is None:
            return info.get("repair") or None
        work = work & (TYRES | FUEL)
        pending = (work & TYRES).bit_count()
        if self._start is None:
            self._start, self._level, self._pending = now, level or 0.0, pending
        repair = info.get("repair") or 0.0
        if repair:
            self._repaired = now
        since = now - (self._repaired or self._start)  # vorher fängt niemand mit den Reifen an
        if pending < self._pending:
            begun = self._pending - pending
            self._paired = bool(self._changes) and now - self._changes[-1][0] < PAIR_S
            if self._paired:
                at, count = self._changes[-1]
                self._changes[-1] = at, count + begun
            else:
                self._changes.append((now, begun))
            if len(self._changes) > 1:
                # vom Beginn der vorigen bis zum Beginn dieser Reifen
                spans = [(b[0] - a[0]) / a[1] for a, b in zip(self._changes, self._changes[1:])]
                self._tyre = min(max(median(spans), TYRE_RANGE[0]), TYRE_RANGE[1])
        self._pending = pending
        fuel_left = self._fuel_left(now, work, add, info.get("tank"), level)
        if fuel_left is None:
            return None
        if pending and fuel_left > 0 and since >= DECIDE_S and not self._changes:
            self._after_fuel = True
        elif self._changes and fuel_left > 0:
            self._after_fuel = False
        per = self._tyre or TYRE_S
        tyres_left = pending * per
        if self._changes:
            at, count = self._changes[-1]
            tyres_left += max(0.0, per * (count if pending or self._paired else 1) - (now - at))
        if repair and not self._changes:
            late_fuel = fuel_left > 0 and self._fill is None and now - self._start >= DECIDE_S  # auch das Tanken wartet
            during, after = (0.0, fuel_left) if late_fuel else (fuel_left, 0.0)
            then = after + tyres_left if self._after_fuel else max(after, tyres_left)
            if not then:
                return max(repair, during + END_S if during else 0.0)
            begin = max(repair, during) if self._after_fuel else repair
            return max(begin + START_S + then, during) + END_S
        if pending and fuel_left > 0 and not self._changes and self._after_fuel is None:
            return None  # erst sehen, ob beim Tanken schon gewechselt wird
        both = fuel_left + tyres_left if self._after_fuel and pending else max(fuel_left, tyres_left)
        waiting = max(0.0, START_S - since)
        left = max(both + waiting + END_S if both else 0.0, repair)
        return left or None  # nichts mehr bestellt, aber die Mannschaft arbeitet noch

    def _fuel_left(self, now: float, work: int, add: float | None, tank: float | None, level: float | None) -> float | None:
        """Sekunden, bis getankt ist; None, solange die Rate unbekannt ist."""
        if not work & FUEL or not add or level is None:
            return 0.0
        target = self._level + add
        if tank:
            target = min(tank, target)
        missing = target - level
        if missing <= 0.05:
            return 0.0
        if self._fill is None:
            if level > self._level + 0.01:
                self._fill = now, level
        elif now - self._fill[0] >= RATE_AFTER_S and level > self._fill[1]:
            self._rate = min(max((level - self._fill[1]) / (now - self._fill[0]), RATE_RANGE[0]), RATE_RANGE[1])
        return missing / self._rate if self._rate else None
