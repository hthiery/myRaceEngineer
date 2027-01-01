"""Rennverlauf: Restzeit und Restrunden, Halbzeit, Platzwechsel und die Zusammenfassung im Ziel."""

from __future__ import annotations

from myraceengineer.events import HalfTime, PlaceChange, ProgressEvent, RaceSummary, Remaining

SETTLE_S = 4.0  # so lange muss ein neuer Platz bestehen
NEAR_HALF_S = 20.0  # liegt eine Restzeit so nah an der Halbzeit, kommt nur eine Ansage
FINISH_S = 1.0  # Zielflagge kurz nach der Linie: das war deine Zielrunde


class ProgressWatcher:
    def __init__(self) -> None:
        self._now = 0.0
        self._time: float | None = None
        self._laps: int | None = None
        self._half_told = False
        self._lap: int | None = None
        self._line_at = -1e9
        self._start_position: int | None = None
        self._position: int | None = None  # zuletzt bestätigter Platz
        self._candidate: tuple[int, float] | None = None
        self.finished = False

    def update(self, now: float, race: bool, lap: int, time_left: float | None, laps_left: int | None,
               total: tuple[float | None, int | None], position: int, grid: int | None, on_pit_road: bool, checkered: bool,
               cfg: dict) -> list[ProgressEvent]:
        """total: Dauer in s und Runden des Rennens, grid: Startplatz. Liefert, was der Renningenieur sagen soll."""
        if now < self._now or not race:
            ProgressWatcher.__init__(self)
        self._now = now
        if not race:
            return []
        if self._start_position is None and lap <= 1:
            self._start_position = grid or position or None
        if self._lap is not None and lap > self._lap:
            self._line_at = now
        self._lap = lap
        if self.finished:
            return []
        if checkered and now - self._line_at <= FINISH_S:
            self.finished = True
            gained = self._start_position - position if self._start_position and position else None
            return [RaceSummary(position or None, gained)] if cfg["summary"] else []
        return self._remaining(time_left, laps_left, total, cfg) + self._place(now, lap, position, on_pit_road, cfg)

    def _remaining(self, time_left: float | None, laps_left: int | None, total: tuple[float | None, int | None],
                   cfg: dict) -> list[ProgressEvent]:
        events: list[ProgressEvent] = []
        before, self._time = self._time, time_left
        laps_before, self._laps = self._laps, laps_left
        half: HalfTime | None = None
        if before is not None and time_left is not None and total[0] and before > total[0] / 2 >= time_left:
            minutes = round(time_left / 60)  # nur nennen, wenn es glatt aufgeht
            half = HalfTime(minutes=minutes if abs(time_left - minutes * 60) < 6 else None)
        elif laps_before is not None and laps_left is not None and total[1] and laps_before > total[1] / 2 >= laps_left > 1:
            half = HalfTime(laps=laps_left)
        if half and cfg["half"] and not self._half_told:
            self._half_told = True
            events.append(half)
        if before is not None and time_left is not None:
            for minutes in cfg["minutes"]:
                near = cfg["half"] and total[0] and abs(minutes * 60 - total[0] / 2) <= NEAR_HALF_S
                if before > minutes * 60 >= time_left and not near:
                    events.append(Remaining("minutes", minutes))
        if laps_before is not None and laps_left is not None and laps_left < laps_before and laps_left in cfg["laps"]:
            if not any(isinstance(e, HalfTime) for e in events):
                events.append(Remaining("laps", laps_left))
        return events

    def _place(self, now: float, lap: int, position: int, on_pit_road: bool, cfg: dict) -> list[ProgressEvent]:
        if not position:
            return []
        if on_pit_road or self._position is None or lap <= 1:  # Startgetümmel und Boxenstopp zählen nicht
            self._position, self._candidate = position, None
            return []
        if position == self._position:
            self._candidate = None
        elif self._candidate is None or self._candidate[0] != position:
            self._candidate = (position, now)
        elif now - self._candidate[1] >= SETTLE_S:
            gained, self._position, self._candidate = self._position - position, position, None
            if cfg["position"]:
                return [PlaceChange("gained" if gained > 0 else "lost", abs(gained), position)]
        return []
