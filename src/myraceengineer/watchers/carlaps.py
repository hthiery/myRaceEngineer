"""Alle gewerteten Runden deines Autos in dieser Session und wer sie gefahren ist, auch bei Fahrerwechseln.

Quelle ist die letzte Rundenzeit des Autos laut iRacing: Sie kommt auch an, während ein Teamkollege fährt. Runden mit
Fahrerwechsel oder Abschleppen wertet iRacing nicht; sie stehen mit "approx" und der Zeit zwischen den Zielüberfahrten da.
"""

from __future__ import annotations

MAX_LAPS = 400
WAIT_S = 10.0  # s nach der Zielüberfahrt: Kommt bis dahin keine Zeit, wurde die Runde nicht gewertet


class CarLaps:
    def __init__(self) -> None:
        self.laps: list[dict] = []  # {"lap", "time", "driver", "me"}, neueste zuerst
        self._clear(None)

    def _clear(self, session: int | None) -> None:
        self.laps = []
        self._session, self._time = session, 0.0
        self._last: float | None = None  # zuletzt gemeldete Rundenzeit
        self._seen = False  # bis dahin ist nicht bekannt, von wem sie ist
        self._driver: tuple[str, bool] | None = None
        self._lap: int | None = None  # laufende Runde und wann sie begann; None = nicht gesehen
        self._since: float | None = None
        self._starter: tuple[str, bool] | None = None  # wer sie begonnen hat
        self._open: tuple[float, dict] | None = None  # beendete Runde, deren Zeit noch fehlt, und bis wann darauf zu warten ist

    @property
    def best(self) -> float | None:
        return min((x["time"] for x in self.laps if not x.get("approx")), default=None)

    def update(self, session: int | None, now: float, lap: int, last_lap: float | None, driver: str, me: bool) -> bool:
        """lap: die laufende Runde. True, wenn eine Runde dazugekommen ist. Nur aufrufen, wenn das Auto zu sehen ist."""
        if session != self._session or now < self._time - 5:  # Qualifying -> Rennen, oder neu gestartet
            self._clear(session)
        self._time = now
        before, self._driver = self._driver, (driver, me)
        new = self._seen and bool(last_lap) and last_lap != self._last
        self._seen, self._last = True, last_lap or self._last
        self._count(now, lap, (driver, me))
        if not new:
            return self._unscored(now)
        self._open = None
        name, mine = before or (driver, me)  # nach einem Wechsel ist die erste neue Zeit noch vom Vorgänger
        self.laps = [{"lap": max(0, lap - 1), "time": last_lap, "driver": name, "me": mine}, *self.laps][:MAX_LAPS]
        return True

    def _count(self, now: float, lap: int, driver: tuple[str, bool]) -> None:
        """Zielüberfahrten mitzählen, auf etwa eine Sekunde genau."""
        if lap == self._lap:
            return
        crossed = self._lap is not None and lap == self._lap + 1
        if crossed and self._lap and self._since is not None and self._starter is not None:
            name, me = self._starter
            self._open = now + WAIT_S, {"lap": self._lap, "time": now - self._since, "driver": name, "me": me, "approx": True}
        self._lap, self._since, self._starter = lap, now if crossed else None, driver

    def _unscored(self, now: float) -> bool:
        if self._open is None or now < self._open[0]:
            return False
        entry, self._open = self._open[1], None
        if self.laps and self.laps[0]["lap"] >= entry["lap"]:
            return False
        self.laps = [entry, *self.laps][:MAX_LAPS]
        return True

    def memory(self) -> dict:
        return {"session": self._session, "time": self._time, "laps": self.laps}

    def recall(self, saved: dict) -> None:
        """Stand aus memory() vor einem Neustart der App."""
        self._clear(saved["session"])
        self._time, self.laps = saved["time"], saved["laps"]
        if self.laps:
            self._last, self._seen = next((x["time"] for x in self.laps if not x.get("approx")), None), True
            self._driver = self.laps[0]["driver"], self.laps[0]["me"]
