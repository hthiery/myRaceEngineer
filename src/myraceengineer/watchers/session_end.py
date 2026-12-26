"""Ende einer Session erkennen: Training, Qualifying oder Rennen ist vorbei."""

from __future__ import annotations

from myraceengineer.events import SessionEnd, SessionKind

# iRacing SessionState: 1 = ins Auto steigen, 2 = Aufwärmen, 3 = Einführungsrunde, 4 = läuft, 5 = Zielflagge, 6 = Auslaufen
CHECKERED, COOLDOWN = 5, 6


class SessionEndWatcher:
    """Nach Ablauf der Zeit (Zielflagge) ist das Training vorbei. Im Qualifying zählt die angefangene Runde noch, im Rennen
    die Fahrt bis ins Ziel. Wer erst nach dem Ende dazukommt, hört nichts mehr."""

    def __init__(self) -> None:
        self._num: int | None = None
        self._kind: SessionKind | None = None
        self._running = False  # lief die Session, als wir dabei waren, und ist ihr Ende noch nicht gemeldet?
        self._lap: int | None = None  # Runde beim Ablauf der Zeit

    def update(self, num: int | None, kind: SessionKind | None, state: int | None, lap: int | None, finished: bool) -> SessionEnd | None:
        """lap: laufende Runde, None = nicht auf der Strecke (Garage oder Box); finished: im Rennen selbst im Ziel."""
        if num is None or kind is None or not state:
            return None
        if num != self._num:
            before = self._kind if self._running and num > self._num else None  # weitergeschaltet, ohne dass ein Ende zu sehen war
            self._num, self._kind, self._lap, self._running = num, kind, None, state < CHECKERED
            return SessionEnd(before) if before else None
        self._kind = kind
        if state < CHECKERED:
            self._running, self._lap = True, None
            return None
        if not self._running:
            return None
        if state < COOLDOWN and not self._done(lap, finished):
            return None
        self._running = False
        return SessionEnd(kind)

    def _done(self, lap: int | None, finished: bool) -> bool:
        if self._kind == "training":
            return True
        if self._kind == "race":
            return finished
        if self._lap is None:
            self._lap = lap
        return lap is None or lap > self._lap
