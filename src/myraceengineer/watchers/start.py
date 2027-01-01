"""Rennstart: Restzeit in der Startaufstellung, stehender Start oder Einführungsrunde; dazu das Safety-Car, auch bei Gelb im Rennen.

So meldet es iRacing (ausgewertet an 286 eigenen Rennen): In SessionState 1 läuft SessionTimeRemain bis zum Ende der
Aufstellung herunter. Danach folgen 8 bis 10 s bis Grün (stehender Start) oder etwa 10 s bis zur Einführungsrunde. Vor
dem fliegenden Start setzt iRacing 11 bis 52 s vor Grün das Bit greenHeld. Sind alle da, endet die Aufstellung früher.
"""

from __future__ import annotations

from collections import deque

from myraceengineer.briefing import STATE_GET_IN_CAR, STATE_PARADE, STATE_RACING, STATE_WARMUP, is_race
from myraceengineer.events import StartEvent, StartKind

GREEN_HELD = 0x400  # irsdk_Flags
CAUTION = 0x4000 | 0x8000
MAX_WAIT_S = 3600.0  # längere Restzeiten heißen "unbegrenzt"
PACE_WINDOW_S = 10.0  # so lange wird das Tempo des Safety-Cars gemittelt; in Kurven ist es langsamer
PACE_LAUNCH_S = 6.0  # so lange nach dem Losfahren zählt sein Tempo noch nicht
PACE_STEADY_KMH = 10.0  # mehr Unterschied zwischen den Hälften: es beschleunigt noch
PACE_CHANGE_KMH = 20.0  # ab da wird ein neues Tempo angesagt
PACE_AGAIN_S = 30.0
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
            if held:
                once("soon", "ready")
        self._remain = remain
        self.view = {"phase": phase, "seconds": remain, "standing": standing is not False}
        return events


class PaceCarWatcher:
    """Safety-Car in der Einführungsrunde und bei Gelb im Rennen: kommt heraus, fährt wie schnell, fährt in die Box.

    Sein Tempo meldet iRacing nicht; es folgt aus der Position auf der Runde."""

    def __init__(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self._out = False  # auf der Strecke gesehen
        self._said_out = False
        self._since: float | None = None  # Sitzungszeit, seit der es auf der Strecke ist
        self._way: deque[tuple[float, float]] = deque()  # (Sitzungszeit, gefahrene Runden)
        self._pct = 0.0
        self._said_speed: tuple[float, int] | None = None  # (wann, km/h)

    def update(self, raw: dict | None, length: float | None, cfg: dict) -> list[StartEvent]:
        """raw wie von briefing_info(), etwa einmal pro Sekunde; length: Streckenlänge in m."""
        state = (raw or {}).get("state")
        if not raw or not is_race(raw.get("session_type")) or state not in (STATE_PARADE, STATE_RACING):
            self._reset()
            return []
        where, caution = raw.get("pace_car"), bool((raw.get("flags") or 0) & CAUTION)
        if where != "track":
            came_in = where == "pits" and self._out
            if came_in or not caution and state == STATE_RACING:
                self._reset()
            self._way.clear()
            return [StartEvent("pace_car")] if came_in and cfg["pace_car"] else []
        self._out = True
        if state == STATE_RACING and not caution:  # nach Grün noch auf dem Weg
            self._way.clear()
            return []
        events = []
        if state == STATE_RACING and not self._said_out:
            self._said_out = True
            if cfg["pace_car"]:
                events.append(StartEvent("pace_out"))
        kmh = self._speed(raw.get("time"), raw.get("pace_pct"), length)
        if kmh is not None and self._worth_saying(raw["time"], kmh):
            self._said_speed = raw["time"], kmh
            if cfg["pace_speed"]:
                events.append(StartEvent("pace_speed", kmh=kmh))
        return events

    def _worth_saying(self, now: float, kmh: int) -> bool:
        if self._said_speed is None:
            return True
        then, before = self._said_speed
        return now - then >= PACE_AGAIN_S and abs(kmh - before) >= PACE_CHANGE_KMH

    def _speed(self, now: float | None, pct: float | None, length: float | None) -> int | None:
        """Mittleres Tempo in km/h, auf 5 gerundet; None, solange es nicht feststeht."""
        if now is None or pct is None or not length:
            return None
        if self._since is None or now < self._since:
            self._since = now
        if now - self._since < PACE_LAUNCH_S:
            return None
        way = self._way
        if way and not 0 < now - way[-1][0] < PACE_WINDOW_S / 2:  # Lücke oder neue Session
            way.clear()
        way.append((now, way[-1][1] + (pct - self._pct + 0.5) % 1.0 - 0.5 if way else 0.0))  # über die Linie hinweg
        self._pct = pct
        while now - way[0][0] > PACE_WINDOW_S + 0.5:
            way.popleft()
        if now - way[0][0] < PACE_WINDOW_S - 1.0:
            return None
        middle = way[len(way) // 2]

        def kmh(a: tuple[float, float], b: tuple[float, float]) -> float:
            return (b[1] - a[1]) * length / (b[0] - a[0]) * 3.6

        speed = kmh(way[0], way[-1])
        if not 20 <= speed <= 300 or abs(kmh(way[0], middle) - kmh(middle, way[-1])) > PACE_STEADY_KMH:
            return None
        return 5 * round(speed / 5)
