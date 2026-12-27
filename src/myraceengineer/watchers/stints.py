"""Stintplan für lange Rennen: wer wann fährt, Pflichtstopps, und wann daran zu erinnern ist.

iRacing nennt weder Pflichtstopps noch die geplante Reihenfolge, beides steht in den Einstellungen. Alle Zeiten zählen in s
ab Grün. Der Plan gilt für das Auto, nicht für den Fahrer: Läuft die App bei jedem im Team mit demselben Plan, hört der
Fahrer, wann er an die Box muss, und der Wartende, wann er dran ist.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from myraceengineer.events import StintEvent, StintKind

HEADS_UP_S = 600.0  # so lange vorher hört der nächste Fahrer, dass er bald dran ist
DEFAULT_LAP_S = 100.0  # bis die erste Rundenzeit bekannt ist
MIN_LAST_STINT_S = 120.0  # kurz vor dem Ziel wird nicht mehr gewechselt
JOINED_LATE_S = 60.0  # so lange überfällig: der Wechsel war, bevor die App lief


@dataclass(frozen=True, slots=True)
class Stint:
    driver: str  # "" = kein Fahrer eingetragen
    start: float
    end: float


def plan(cfg: dict, total_s: float | None) -> list[Stint]:
    """Stints des Rennens; leer, wenn es nichts zu planen gibt. cfg: Bereich "stints" der Einstellungen."""
    if not total_s:
        return []
    drivers = cfg["drivers"]
    changes = [m * 60.0 for m in cfg["change_minutes"]]
    if not changes and len(drivers) > 1 and cfg["stint_minutes"]:
        step = cfg["stint_minutes"] * 60.0
        changes = [step * i for i in range(1, int(total_s / step) + 1)]
    edges = [0.0, *sorted(c for c in changes if 0 < c <= total_s - MIN_LAST_STINT_S), total_s]
    parts = [1] * (len(edges) - 1)
    while len(edges) - 1 + sum(p - 1 for p in parts) <= cfg["stops"]:  # fehlende Pflichtstopps: den längsten Stint teilen
        longest = max(range(len(parts)), key=lambda i: (edges[i + 1] - edges[i]) / parts[i])
        parts[longest] += 1
    stints = []
    for i, n in enumerate(parts):
        length = (edges[i + 1] - edges[i]) / n
        stints += [Stint(drivers[i % len(drivers)] if drivers else "", edges[i] + k * length, edges[i] + (k + 1) * length)
                   for k in range(n)]
    return stints if len(stints) > 1 else []


def applies(cfg: dict, event_ids: Collection[int]) -> bool:
    """Gilt der Plan in dieser Session? Ohne Event-ID in jedem Rennen. event_ids: ihre Nummern laut iRacing."""
    return not cfg["event_id"] or cfg["event_id"] in event_ids


def same(a: str, b: str) -> bool:
    return bool(a and b) and " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


class StintWatcher:
    """Folgt dem Plan und liefert die fälligen Erinnerungen."""

    def __init__(self) -> None:
        self.view: dict | None = None  # Plan fürs Dashboard
        self.override: dict | None = None  # Plan der Demo
        self.clear()

    def clear(self) -> None:
        """Kein Rennen oder ein neues."""
        self.view = None
        self._key: tuple | None = None
        self._now = 0.0
        self._done = 0  # erledigte Wechsel und Stopps
        self._told: set[str] = set()
        self._was_in_pits = True  # wer in der Box losfährt, hat noch nicht gestoppt

    def update(self, cfg: dict, t: float, total_s: float | None, lap_time: float | None, in_pits: bool, driving: bool,
               driver: str = "", running: bool = True) -> list[StintEvent]:
        """t: s seit Grün, in_pits: das eigene Auto ist in der Boxengasse, driving: du sitzt selbst darin.
        driver: wer laut iRacing gerade im Auto sitzt. running: False in der Startaufstellung, dann bleibt es still."""
        if t < self._now - 5:
            self.clear()
        self._now = t
        cfg = self.override or cfg
        entered, self._was_in_pits = in_pits and not self._was_in_pits, in_pits
        stints = plan(cfg, total_s) if cfg["enabled"] else []
        if not stints:
            self.view = self._key = None
            return []
        events: list[StintEvent] = []
        if running:
            # Nur die Einstellungen: In Rennen nach Runden verschieben sich die Zeiten mit jeder Rundenzeit.
            key = tuple(str(cfg[k]) for k in ("drivers", "stint_minutes", "change_minutes", "stops"))
            if key != self._key:
                self._key, self._told = key, set()
                self._done = sum(t > s.end + JOINED_LATE_S for s in stints[:-1])
                if not self._done:
                    swap = next((b for a, b in zip(stints, stints[1:]) if self._swap(a, b)), None)
                    first = swap or stints[1]
                    events.append(StintEvent("plan", first.driver if swap else "", minutes=round(first.start / 60),
                                             count=sum(self._swap(a, b) for a, b in zip(stints, stints[1:])) if swap else len(stints) - 1))
            self._done = min(self._done, len(stints) - 1)
            if self._done < len(stints) - 1:
                events += self._follow(cfg, stints, t, lap_time or DEFAULT_LAP_S, entered, driving, driver)
        self._show(cfg, stints, t)
        return events

    @staticmethod
    def _swap(now: Stint, after: Stint) -> bool:
        """Wechselt der Fahrer? Sonst ist es ein Stopp, und er fährt weiter."""
        return bool(after.driver) and not same(now.driver, after.driver)

    def _follow(self, cfg: dict, stints: list[Stint], t: float, lap: float, entered: bool, driving: bool,
                driver: str) -> list[StintEvent]:
        now, after = stints[self._done], stints[self._done + 1]
        swap, window = self._swap(now, after), cfg["window_laps"] * lap
        # Als Stopp zählt jeder Boxenbesuch, als Fahrerwechsel erst einer in der zweiten Hälfte: vorher war es eine Reparatur.
        late_enough = not swap or t >= min((now.start + now.end) / 2, now.end - window - lap)
        if late_enough and (entered or swap and same(driver, after.driver)):
            self._done += 1
            self._told = set()
            return []
        steps: list[tuple[StintKind, float]]
        if driving:
            steps = [("soon", now.end - window - lap), ("box", now.end - lap), ("late", now.end + window + lap / 2)]
        elif swap and same(after.driver, cfg["me"]):
            steps = [("heads_up", now.end - HEADS_UP_S), ("ready", now.end - window - 2 * lap)]
        else:
            return []  # ein anderer fährt, und du bist noch nicht dran
        fresh = [kind for kind, at in steps if t >= at and kind not in self._told]
        if not fresh:
            return []
        self._told.update(fresh)
        return [StintEvent(fresh[-1], after.driver if swap else "", minutes=max(1, round((now.end - t) / 60)),
                           laps=max(1, round((now.end - t) / lap)))]

    def _show(self, cfg: dict, stints: list[Stint], t: float) -> None:
        rows = [{"driver": s.driver, "start": s.start, "end": s.end, "me": same(s.driver, cfg["me"]),
                 "swap": i > 0 and self._swap(stints[i - 1], s),
                 "state": "done" if i < self._done else "now" if i == self._done else "next" if i == self._done + 1 else "later"}
                for i, s in enumerate(stints)]
        self.view = {"rows": rows, "at": t, "next_in": stints[self._done].end - t if self._done < len(stints) - 1 else None}
