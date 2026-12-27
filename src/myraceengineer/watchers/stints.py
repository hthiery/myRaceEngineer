"""Stintplan für lange Rennen: wer wann fährt, Pflichtstopps, und wann daran zu erinnern ist.

iRacing nennt weder Pflichtstopps noch die geplante Reihenfolge, beides steht in den Einstellungen. Alle Zeiten zählen in s
ab Grün. Der Plan gilt für das Auto, nicht für den Fahrer: Läuft die App bei jedem im Team mit demselben Plan, hört der
Fahrer, wann er an die Box muss, und der Wartende, wann er dran ist.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from myraceengineer.events import StintEvent, StintKind

HEADS_UP_S = 600.0  # so lange vorher hört der nächste Fahrer, dass er bald dran ist
DEFAULT_LAP_S = 100.0  # bis die erste Rundenzeit bekannt ist
MIN_LAST_STINT_S = 120.0  # kurz vor dem Ziel wird nicht mehr gewechselt
MIN_TANK_S = 120.0  # kürzer ist keine Tankfüllung, sondern ein Messfehler
JOINED_LATE_S = 60.0  # so lange überfällig: der Wechsel war, bevor die App lief


@dataclass(frozen=True, slots=True)
class Stint:
    driver: str  # "" = kein Fahrer eingetragen
    start: float
    end: float
    tank: bool = False  # endet, weil der Tank leer ist


def plan(cfg: dict, total_s: float | None, tank_s: float | None = None, past: Sequence[Stint] = (),
         left_at: float | None = None) -> list[Stint]:
    """Stints des Rennens; leer, wenn es nichts zu planen gibt. cfg: Bereich "stints" der Einstellungen.

    tank_s: so lange reicht ein voller Tank, unbekannt gilt die eingetragene Stintlänge. past und left_at zählen nur, wenn
    moves() stimmt: gefahrene Stints, und wann der Tank des laufenden leer ist."""
    if not total_s:
        return []
    if cfg["rows"]:
        stints = _by_rows(cfg, total_s, tank_s, past, left_at)
    else:
        stints = _by_fuel(cfg, total_s, tank_s, past, left_at) if cfg["stint_by"] == "fuel" else _by_time(cfg, total_s)
    return stints if len(stints) > 1 else []


def moves(cfg: dict) -> bool:
    """Verschiebt sich der Rest des Plans, wenn ein Stint länger oder kürzer war? Nur feste Wechselzeiten bleiben stehen."""
    return bool(cfg["rows"]) or cfg["stint_by"] == "fuel"


def _tank(cfg: dict, tank_s: float | None) -> float:
    return max(MIN_TANK_S, tank_s or cfg["stint_minutes"] * 60.0)


def table(cfg: dict, tank_s: float | None = None, past: Sequence[Stint] = (), left_at: float | None = None) -> list[Stint]:
    """Die selbst eingetragenen Stints hintereinander, ohne Rücksicht auf die Rennlänge."""
    stints = list(past)
    for i, row in enumerate(cfg["rows"][len(past):]):
        start, tank = stints[-1].end if stints else 0.0, not row["minutes"]
        end = start + (_tank(cfg, tank_s) if tank else row["minutes"] * 60.0)
        stints.append(Stint(row["driver"], start, left_at if tank and i == 0 and left_at is not None else end, tank))
    return stints


def _by_rows(cfg: dict, total_s: float, tank_s: float | None, past: Sequence[Stint], left_at: float | None) -> list[Stint]:
    """Wie table(), aber bis ins Ziel: Was danach käme, entfällt; reichen die Zeilen nicht, fährt der Letzte weiter."""
    stints = [s for i, s in enumerate(table(cfg, tank_s, past, left_at)) if i < len(past) or s.start < total_s]
    if len(stints) == len(past):  # mehr Stopps als Zeilen
        stints.append(Stint(past[-1].driver, past[-1].end, total_s))
    stints[-1] = replace(stints[-1], end=max(stints[-1].start, total_s))
    return stints


def _by_time(cfg: dict, total_s: float) -> list[Stint]:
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
        stints += [Stint(_driver(drivers, i), edges[i] + k * length, edges[i] + (k + 1) * length) for k in range(n)]
    return stints


def _by_fuel(cfg: dict, total_s: float, tank_s: float | None, past: Sequence[Stint], left_at: float | None) -> list[Stint]:
    """Jeder Stint dauert, bis der Tank leer ist."""
    start = past[-1].end if past else 0.0
    step = _tank(cfg, tank_s)
    first = start + step if left_at is None else left_at
    ends, tank = [], True
    while first < total_s:  # auch kurz vor dem Ziel: ohne Sprit geht es nicht weiter
        ends.append(first)
        first += step
    missing = cfg["stops"] - len(past)
    if missing > len(ends):  # mehr Pflichtstopps als Tankstopps: gleich lange, kürzere Stints
        length, tank = max(0.0, total_s - start) / (missing + 1), False
        ends = [start + length * (i + 1) for i in range(missing)]
    edges = [start, *ends, max(start, total_s)]
    return [*past, *(Stint(_driver(cfg["drivers"], len(past) + i), a, b, tank) for i, (a, b) in enumerate(zip(edges, edges[1:])))]


def _driver(drivers: list[str], i: int) -> str:
    return drivers[i % len(drivers)] if drivers else ""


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
        self._past: list[Stint] = []  # so wurden die erledigten Stints wirklich gefahren
        self._told: set[str] = set()
        self._was_in_pits = True  # wer in der Box losfährt, hat noch nicht gestoppt

    def update(self, cfg: dict, t: float, total_s: float | None, lap_time: float | None, in_pits: bool, driving: bool,
               driver: str = "", running: bool = True, tank_s: float | None = None, left_s: float | None = None) -> list[StintEvent]:
        """t: s seit Grün, in_pits: das eigene Auto ist in der Boxengasse, driving: du sitzt selbst darin.
        driver: wer laut iRacing gerade im Auto sitzt. running: False in der Startaufstellung, dann bleibt es still.
        tank_s: so lange reicht ein voller Tank, left_s: so lange noch der jetzige (inf = bis ins Ziel)."""
        if t < self._now - 5:
            self.clear()
        self._now = t
        cfg = self.override or cfg
        entered, self._was_in_pits = in_pits and not self._was_in_pits, in_pits
        moving = moves(cfg)
        left_at = None if left_s is None or in_pits else t + left_s  # in der Box wird vielleicht noch getankt

        def planned() -> list[Stint]:
            return plan(cfg, total_s, tank_s, self._past, left_at) if moving else plan(cfg, total_s)

        stints = planned() if cfg["enabled"] else []
        if not stints:
            self.view = None
            if not (cfg["enabled"] and moving):  # die Reichweite schwankt, der Plan kommt vielleicht gleich wieder
                self._key = None
            return []
        events: list[StintEvent] = []
        if running:
            # Nur die Einstellungen: In Rennen nach Runden verschieben sich die Zeiten mit jeder Rundenzeit.
            key = tuple(str(cfg[k]) for k in ("drivers", "stint_by", "stint_minutes", "change_minutes", "stops", "rows"))
            if key != self._key:
                replanned = self._key is not None and bool(cfg["rows"])
                self._key, self._told = key, set()
                if not replanned:  # sonst im Rennen umgeplant: gefahrene Stints bleiben, wie sie waren
                    stints = plan(cfg, total_s, tank_s) or stints  # was schon vorbei ist, geht von vollen Tanks aus
                    self._done = sum(t > s.end + JOINED_LATE_S for s in stints[:-1])
                    self._past = stints[:self._done]
                    stints = planned() or stints
                if not self._done:
                    swap = next((b for a, b in zip(stints, stints[1:]) if self._swap(a, b)), None)
                    first = swap or stints[1]
                    if swap or not stints[0].tank or cfg["stops"]:  # reine Tankstopps sagt schon die Boxenstrategie an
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
        # Bei Tankstopps und in der eigenen Tabelle gilt das immer, sonst verschöbe die Reparatur den ganzen Rest.
        early_ok = not swap and not now.tank and not cfg["rows"]
        late_enough = early_ok or t >= min((now.start + now.end) / 2, now.end - window - lap)
        if late_enough and (entered or swap and same(driver, after.driver)):
            self._done += 1
            self._told = set()
            self._past.append(replace(now, end=t))
            return []
        steps: list[tuple[StintKind, float]]
        if driving and now.tank and not swap:
            return []  # nur tanken: das sagt schon die Boxenstrategie an, mit der Menge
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
