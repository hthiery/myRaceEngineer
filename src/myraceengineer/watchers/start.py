"""Rennstart: Restzeit in der Startaufstellung, stehender Start oder Einführungsrunde hinter dem Safety-Car.

So meldet es iRacing (ausgewertet an 286 eigenen Rennen): In SessionState 1 läuft SessionTimeRemain bis zum Ende der
Aufstellung herunter. Danach folgen 8 bis 10 s bis Grün (stehender Start) oder etwa 10 s bis zur Einführungsrunde. Vor
dem fliegenden Start setzt iRacing 11 bis 52 s vor Grün das Bit greenHeld. Sind alle da, endet die Aufstellung früher.
"""

from __future__ import annotations

from myraceengineer.briefing import STATE_GET_IN_CAR, STATE_PARADE, STATE_WARMUP, is_race
from myraceengineer.events import StartEvent, StartKind

GREEN_HELD = 0x400  # irsdk_Flags
MAX_WAIT_S = 3600.0  # längere Restzeiten heißen "unbegrenzt"
LATE_S = 3.0  # kommt die Restzeit so viel zu spät an, passt die Ansage nicht mehr


def grid_remain(state: int | None, remain: float | None, now: float | None) -> float | None:
    """Sekunden bis zum Ende der Startaufstellung.

    In Rennen über eine Rundenzahl meldet iRacing keine Restzeit. Die Aufstellung dauert dort 60 oder 120 s; welches von
    beiden gilt, steht erst nach einer Minute fest."""
    if state != STATE_GET_IN_CAR:
        return None
    if remain is not None and 0 <= remain < MAX_WAIT_S:
        return remain
    return 120.0 - now if now is not None and 61.0 < now <= 120.0 else None


def until_race(sessions: list[dict], num: int | None, remain: float | None) -> float | None:
    """Sekunden, bis die Rennsession beginnt: Rest dieser Session und die Dauer der dazwischen. Endet eine früher, geht es früher los.

    sessions: {"type", "seconds"} in der Reihenfolge von iRacing. None im Rennen, ohne Rennen oder wenn eine Dauer fehlt."""
    race = next((i for i, s in enumerate(sessions) if is_race(s["type"])), None)
    if race is None or num is None or not 0 <= num < race or remain is None:
        return None
    between = [s["seconds"] for s in sessions[num + 1:race]]
    return None if None in between else remain + sum(between)


class StartWatcher:
    def __init__(self) -> None:
        self.view: dict | None = None  # für die Live-Ansicht: phase, seconds, standing
        self._reset()

    def _reset(self) -> None:
        self.view = None
        self._remain: float | None = None
        self._told: set[str] = set()
        self._paced = False  # war das Safety-Car in der Einführungsrunde schon auf der Strecke?

    def update(self, raw: dict | None, cfg: dict) -> list[StartEvent]:
        """raw wie von briefing_info(), etwa einmal pro Sekunde."""
        state = (raw or {}).get("state")
        if not raw or not is_race(raw.get("session_type")) or state not in (STATE_GET_IN_CAR, STATE_WARMUP, STATE_PARADE):
            self._reset()
            return []
        standing, remain = raw.get("standing_start"), raw.get("grid_remain")
        held = bool((raw.get("flags") or 0) & GREEN_HELD)
        events: list[StartEvent] = []

        def once(kind: StartKind, option: str) -> None:
            if kind not in self._told:
                self._told.add(kind)
                if cfg[option]:
                    events.append(StartEvent(kind, standing=standing is not False))

        phase = "grid"
        if state == STATE_GET_IN_CAR:
            before = self._remain
            events += [StartEvent("seconds", n, standing is not False) for n in cfg["seconds"]
                       if None not in (before, remain) and before > n >= remain > n - LATE_S][-1:]
        elif state == STATE_WARMUP:
            ready: StartKind = "formation" if standing is False else "ready"
            phase = ready
            once(ready, ready)
        else:
            phase = "soon" if held else "formation"
            if raw.get("pace_car") == "track":
                self._paced = True
            elif raw.get("pace_car") == "pits" and self._paced:
                once("pace_car", "pace_car")
            if held:
                once("soon", "ready")
        self._remain = remain
        self.view = {"phase": phase, "seconds": remain, "standing": standing is not False}
        return events
