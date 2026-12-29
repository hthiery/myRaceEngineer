"""Was beim Boxenstopp passiert: Tanken, Reifen und Reparatur, fürs Dashboard und für die Wartenden im Team.

Grundlage sind die Häkchen im Boxenmenü (PitSvFlags). An echten Stopps gemessen: Das eines Reifens verschwindet, sobald an ihm
gearbeitet wird, und bestellen lässt sich auch noch, während die Mannschaft arbeitet. Die Tankmenge meldet iRacing auch ohne
Häkchen; sie zählt nur mit. Die Reparaturzeiten laufen herunter und stehen nach der Abfahrt auf 0.
"""

from __future__ import annotations

import math

TYRES = {"lf": 0x01, "rf": 0x02, "lr": 0x04, "rr": 0x08}  # irsdk_PitSvFlags
FUEL = 0x10
EXTRAS = {"tearoff": 0x20, "fast_repair": 0x40}
STATES = ("coming", "now", "done")  # auf dem Weg zum Platz, am Platz, vorbei


class PitStop:
    def __init__(self) -> None:
        self.view: dict | None = None  # laufender oder letzter Stopp
        self._begin()

    def _begin(self) -> None:
        self._ordered: set[str] = set()
        self._worked: set[str] = set()  # daran wird gearbeitet, oder es ist fertig
        self._since: float | None = None  # Sitzungszeit der Ankunft am Platz
        self._level: float | None = None  # l bei der Ankunft
        self._added = 0.0
        self._amount: float | None = None

    def clear(self) -> None:
        """Neue Session."""
        self.__init__()  # type: ignore[misc]

    def update(self, now: float, lap: int, on_road: bool, level: float | None, info: dict, remaining: int | None) -> None:
        """Mehrmals pro Sekunde, solange du im Auto sitzt."""
        here = bool(info.get("in_stall"))
        if self.view is not None and self.view["state"] != "done" and not here and (self._since is not None or not on_road):
            # losgefahren; ohne Halt (Durchfahrtsstrafe) war es kein Stopp
            self.view = {**self.view, "state": "done", "remaining": None} if self._since is not None else None
            self._begin()
            return
        if not on_road and not here or self.view is not None and self.view["state"] == "done" and not here and lap - self.view["lap"] < 2:
            return  # auf der Strecke, oder noch auf dem Weg vom Platz zur Ausfahrt
        if self.view is None or self.view["state"] == "done":
            self._begin()
        if here and self._since is None:
            self._since, self._level = now, level
        self._jobs(info.get("work") or 0, here and bool(info.get("service")))
        if level is not None and self._level is not None:
            self._added = max(self._added, level - self._level)
        if "fuel" in self._ordered and info.get("fuel_add"):
            self._amount = info["fuel_add"]
        self.view = {
            "state": "now" if here else "coming",
            "lap": lap,
            "seconds": round(now - self._since) if self._since is not None else None,
            "remaining": remaining,
            "tyres": {k: k in self._worked for k in TYRES if k in self._ordered},
            "fuel": {"amount": self._amount, "added": round(self._added, 1), "done": "fuel" in self._worked} if "fuel" in self._ordered else None,
            "extras": {k: k in self._worked for k in EXTRAS if k in self._ordered},
            "repair": math.ceil(info.get("repair") or 0),
            "repair_opt": math.ceil(info.get("repair_opt") or 0),
            "repaired": bool(self.view and self.view["state"] == "now" and (self.view["repaired"] or self.view["repair"])),
        }

    def _jobs(self, work: int, service: bool) -> None:
        for kind, bit in {**TYRES, "fuel": FUEL, **EXTRAS}.items():
            if work & bit:
                self._ordered.add(kind)
                self._worked.discard(kind)
            elif kind in self._ordered and kind not in self._worked:
                if service:
                    self._worked.add(kind)
                else:  # wieder abgewählt
                    self._ordered.discard(kind)
