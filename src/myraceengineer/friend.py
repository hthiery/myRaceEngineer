"""Ein Freund im Blick: Bestzeiten beim Start, danach Rundenzeiten, Platz, Abstand und Ereignisse.

iRacing kennt keine Vorgeschichte anderer Fahrer. Die Zeiten beim Start stammen deshalb aus Garage61
(sofern seine Runden für dich sichtbar sind) und aus ``friend_times.json``: dort steht je Strecke und
Auto seine schnellste Runde aus den Sessions, in denen ihr zusammen gefahren seid.

Der ``FriendWatcher`` spricht nicht selbst, er meldet Ereignisse.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from myraceengineer.gaps import CarState

GONE_S = 10.0  # s nicht auf der Strecke, bevor er als weg gilt
OFF_REARM_S = 10.0  # s zwischen zwei Meldungen "neben der Strecke"
STEADY = 3  # Meldungen in Folge, bis ein neuer Platz gilt


def _words(name: str) -> list[str]:
    # iRacing hängt bei gleichen Namen Ziffern an ("Max Muster2")
    return [w for w in (w.rstrip("0123456789.").casefold() for w in name.split()) if w]


def matches(configured: str, driver: str) -> bool:
    """Alle Wörter des eingestellten Namens kommen im Fahrernamen vor (Vorname allein reicht)."""
    wanted, have = _words(configured), _words(driver)
    return bool(wanted) and all(w in have for w in wanted)


class FriendHistory:
    """Schnellste gesehene Runde je Name, Strecke und Auto, als JSON."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def times(self, name: str, track: str) -> list[dict]:
        """Seine Bestzeiten auf dieser Strecke, schnellste zuerst."""
        cars = self._load().get(" ".join(_words(name)), {}).get(track, {})
        return sorted(({"car": car, **entry} for car, entry in cars.items()), key=lambda e: e["lap_time"])

    def record(self, name: str, track: str, car: str, lap_time: float) -> None:
        data = self._load()
        cars = data.setdefault(" ".join(_words(name)), {}).setdefault(track, {})
        if car in cars and cars[car]["lap_time"] <= lap_time:
            return
        cars[car] = {"lap_time": lap_time, "date": time.strftime("%Y-%m-%d")}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:  # darf die Fahrt nicht stören
            print(f"\nZeiten des Freundes nicht gespeichert: {exc}")


class FriendWatcher:
    def __init__(self) -> None:
        self.history: FriendHistory | None = None  # setzt der LiveController
        self.track = ""
        self._name = ""
        self.view: dict | None = None  # letzter Stand fürs Overlay
        self._reset()

    def _reset(self) -> None:
        self.view = None
        self._idx: int | None = None
        self._last_time: float | None = None
        self._best: float | None = None
        self._restart()

    def _restart(self) -> None:
        """Was an der Sessionzeit hängt: beginnt sie neu (z. B. Training -> Rennen), gilt es nicht mehr."""
        self._t = float("-inf")
        self._seen: float | None = None  # zuletzt auf der Strecke
        self._gone = False
        self._in_pit: bool | None = None
        self._off = False
        self._off_told = float("-inf")
        self._position = 0
        self._pending = (0, 0)  # neuer Platz, wie oft gesehen

    def update(self, t: float, name: str, cars: list[CarState], player_idx: int, rows: list[dict],
               lap_time: float | None, race: bool) -> list[dict]:
        if name != self._name:
            self._name = name
            self._reset()
        if t < self._t:
            self._restart()
        self._t = t
        if not name:
            return []
        row = next((r for r in rows if not r.get("me") and matches(name, r.get("name", ""))), None)
        if row is None:
            self.view = None  # nicht (mehr) in der Session
            return []
        first = self._idx != row["idx"]
        if first:
            self._reset()
            self._idx, self._last_time = row["idx"], row.get("last")
        car = next((c for c in cars if c.idx == row["idx"]), None)
        me = next((c for c in cars if c.idx == player_idx), None)
        where = self._where(row, car, me, rows, lap_time, race)
        self.view = {"name": name.split()[0], **where, "last": row.get("last"), "best": row.get("best")}
        events: list[dict] = [{"kind": "here", **where}] if first else []

        best = row.get("best")
        if best and (self._best is None or best < self._best):
            self._best = best
            if self.history is not None and self.track and row.get("car"):
                self.history.record(name, self.track, row["car"], best)

        last = row.get("last")
        if last and last != self._last_time:
            self._last_time = last
            events.append({"kind": "lap", "time": last, "best": bool(best) and last <= best + 0.001, **where})

        if car is None:
            if self._seen is not None and not self._gone and t - self._seen >= GONE_S:
                self._gone, self._in_pit, self._off = True, None, False
                events.append({"kind": "gone"})
            return events
        self._seen = t
        if self._gone:
            self._gone = False
            events.append({"kind": "back"})
        if self._in_pit is not None and car.on_pit_road != self._in_pit:
            events.append({"kind": "pit_in" if car.on_pit_road else "pit_out"})
        self._in_pit = car.on_pit_road
        if car.off_track and not self._off and t - self._off_told >= OFF_REARM_S:
            self._off_told = t
            events.append({"kind": "off"})
        self._off = car.off_track
        if race:
            events += self._places(where["position"])
        return events

    def _places(self, position: int) -> list[dict]:
        if not position:
            return []
        if not self._position or position == self._position:
            self._position, self._pending = position, (0, 0)
            return []
        count = self._pending[1] + 1 if self._pending[0] == position else 1
        self._pending = (position, count)
        if count < STEADY:
            return []
        kind = "up" if position < self._position else "down"
        self._position, self._pending = position, (0, 0)
        return [{"kind": kind, "position": position}]

    @staticmethod
    def _where(row: dict, car: CarState | None, me: CarState | None, rows: list[dict],
               lap_time: float | None, race: bool) -> dict:
        """Platz (Rennen: in der Klasse, sonst nach Bestzeit) und Abstand zu dir; positiv = er ist vorne."""
        position = (car.class_position or car.position) if race and car else 0
        if not race and row.get("best"):
            position = 1 + sum(1 for r in rows if r.get("same_class", True) and r.get("best") and r["best"] < row["best"])
        gap, laps = None, 0
        if car is not None and me is not None and lap_time:
            diff = (car.lap + car.pct) - (me.lap + me.pct)
            if not race:  # im Training zählt nur, wo er auf der Strecke ist
                diff = (diff + 0.5) % 1.0 - 0.5
            laps = int(abs(diff))
            gap = diff * lap_time
        return {"position": position, "gap": gap, "laps": laps}


def watched(cfg: dict) -> list[str]:
    """Wen die Einstellung meint: die ganze Gruppe oder einen Fahrer."""
    return list(cfg.get("members") or []) or ([cfg["name"]] if cfg.get("name") else [])


class FriendGroup:
    """Ein FriendWatcher je Name; history und track gelten für alle."""

    def __init__(self) -> None:
        self.history: FriendHistory | None = None  # setzt der LiveController
        self.track = ""
        self._watchers: dict[str, FriendWatcher] = {}

    def update(self, t: float, names: list[str], cars: list[CarState], player_idx: int, rows: list[dict],
               lap_time: float | None, race: bool) -> list[tuple[str, list[dict]]]:
        self._watchers = {n: self._watchers.get(n) or FriendWatcher() for n in names}
        seen = []
        for name, watcher in self._watchers.items():
            watcher.history, watcher.track = self.history, self.track
            events = watcher.update(t, name, cars, player_idx, rows, lap_time, race)
            if events:
                seen.append((name, events))
        return seen

    @property
    def view(self) -> dict | None:
        """Stand fürs Overlay und die Abfrage: wer dir auf der Strecke am nächsten ist."""
        views = [w.view for w in self._watchers.values() if w.view]
        return min(views, key=lambda v: float("inf") if v["gap"] is None else abs(v["gap"]), default=None)
