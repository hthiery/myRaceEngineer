"""Ende einer Session erkennen: Training, Qualifying oder Rennen ist vorbei oder gleich vorbei."""

from __future__ import annotations

from myraceengineer.events import SessionEnd, SessionKind, SessionTimeLeft

# iRacing SessionState: 1 = ins Auto steigen, 2 = Aufwärmen, 3 = Einführungsrunde, 4 = läuft, 5 = Zielflagge, 6 = Auslaufen
RUNNING, CHECKERED, COOLDOWN = 4, 5, 6

LEFT_MIN: dict[SessionKind, int] = {"training": 10, "qualifying": 5}  # min vor dem Ende; Restzeiten im Rennen: progress.py
LATE_S = 20.0  # s: So spät darf die Restzeit noch kommen, danach stimmt sie nicht mehr


class SessionEndWatcher:
    """Nach Ablauf der Zeit (Zielflagge) ist das Training vorbei. Im Qualifying zählt die angefangene Runde noch. Das
    Rennen läuft nach deinem Zieleinlauf für die anderen weiter; es endet erst mit COOLDOWN, dann springt auch die Restzeit
    wieder hoch. Wer erst nach dem Ende dazukommt, hört nichts mehr."""

    def __init__(self) -> None:
        self._num: int | None = None
        self._kind: SessionKind | None = None
        self._running = False  # lief die Session, als wir dabei waren, und ist ihr Ende noch nicht gemeldet?
        self._lap: int | None = None  # Runde beim Ablauf der Zeit

    def update(self, num: int | None, kind: SessionKind | None, state: int | None, lap: int | None) -> SessionEnd | None:
        """lap: laufende Runde, None = nicht auf der Strecke (Garage oder Box)."""
        if num is None or kind is None or not state:
            return None
        if num != self._num:
            before = self._kind if self._running and self._num is not None and num > self._num else None  # weitergeschaltet, ohne dass ein Ende zu sehen war
            self._num, self._kind, self._lap, self._running = num, kind, None, state < CHECKERED
            return SessionEnd(before) if before else None
        self._kind = kind
        if state < CHECKERED:
            self._running, self._lap = True, None
            return None
        if not self._running:
            return None
        if state < COOLDOWN and not self._done(lap):
            return None
        self._running = False
        return SessionEnd(kind)

    def _done(self, lap: int | None) -> bool:
        if self._kind == "training":
            return True
        if self._kind == "race":
            return False  # die anderen fahren noch
        if self._lap is None:
            self._lap = lap
        return lap is None or self._lap is None or lap > self._lap


class TimeLeftWatcher:
    """Training und Qualifying sind bald vorbei: einmal je Session. Wer später dazukommt, hört nichts."""

    def __init__(self) -> None:
        self._num: int | None = None
        self._left: float | None = None  # letzte Restzeit, während die Session lief

    def update(self, num: int | None, kind: SessionKind | None, state: int | None, left: float | None) -> SessionTimeLeft | None:
        """left: Restzeit in s; None = unbegrenzt oder unbekannt."""
        if num is None or kind is None or not state:
            return None
        if num != self._num:
            self._num, self._left = num, None
        if state != RUNNING or left is None:  # vor dem Start zählt iRacing etwas anderes herunter
            return None
        before, self._left = self._left, left
        mark = LEFT_MIN.get(kind)
        if mark is None or before is None or not before > mark * 60 >= left > mark * 60 - LATE_S:
            return None
        return SessionTimeLeft(kind, mark)
