"""Alle gewerteten Runden deines Autos in dieser Session und wer sie gefahren ist, auch bei Fahrerwechseln.

Quelle ist die letzte Rundenzeit des Autos laut iRacing: Sie kommt auch an, während ein Teamkollege fährt.
"""

from __future__ import annotations

MAX_LAPS = 400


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

    @property
    def best(self) -> float | None:
        return min((x["time"] for x in self.laps), default=None)

    def update(self, session: int | None, now: float, lap: int, last_lap: float | None, driver: str, me: bool) -> bool:
        """lap: die laufende Runde. True, wenn eine Runde dazugekommen ist. Nur aufrufen, wenn das Auto zu sehen ist."""
        if session != self._session or now < self._time - 5:  # Qualifying -> Rennen, oder neu gestartet
            self._clear(session)
        self._time = now
        before, self._driver = self._driver, (driver, me)
        new = self._seen and bool(last_lap) and last_lap != self._last
        self._seen, self._last = True, last_lap or self._last
        if not new:
            return False
        name, mine = before or (driver, me)  # nach einem Wechsel ist die erste neue Zeit noch vom Vorgänger
        self.laps = [{"lap": max(0, lap - 1), "time": last_lap, "driver": name, "me": mine}, *self.laps][:MAX_LAPS]
        return True

    def memory(self) -> dict:
        return {"session": self._session, "time": self._time, "laps": self.laps}

    def recall(self, saved: dict) -> None:
        """Stand aus memory() vor einem Neustart der App."""
        self._clear(saved["session"])
        self._time, self.laps = saved["time"], saved["laps"]
        if self.laps:
            self._last, self._seen = self.laps[0]["time"], True
            self._driver = self.laps[0]["driver"], self.laps[0]["me"]
