"""Stintplan für lange Rennen: wer wann fährt, Pflichtstopps, und wann daran zu erinnern ist.

iRacing nennt weder Pflichtstopps noch die geplante Reihenfolge, beides steht in den Einstellungen. Alle Zeiten zählen in s
ab Grün. Der Plan gilt für das Auto, nicht für den Fahrer: Läuft die App bei jedem im Team mit demselben Plan, hört der
Fahrer, wann er an die Box muss, und der Wartende, wann er dran ist.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta

from myraceengineer.events import StintEvent, StintKind

HEADS_UP_S = 600.0  # so lange vorher hört der nächste Fahrer, dass er bald dran ist
DEFAULT_LAP_S = 100.0  # bis die erste Rundenzeit bekannt ist
MIN_LAST_STINT_S = 120.0  # kurz vor dem Ziel wird nicht mehr gewechselt
START_LATE_S = 7200.0  # so lange nach der geplanten Uhrzeit gilt der Rennstart noch als verspätet, danach als der von morgen
MIN_TANK_S = 120.0  # kürzer ist keine Tankfüllung, sondern ein Messfehler
JOINED_LATE_S = 60.0  # so lange überfällig: der Wechsel war, bevor die App lief
SAME_STOP_LAPS = 0.5  # wer nach dem Stopp kürzer gefahren ist, war noch nicht unterwegs


PLAN_KEYS = ("drivers", "stint_by", "stint_minutes", "change_minutes", "stops", "rows")  # ändert sich davon etwas, ist es ein neuer Plan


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


def resume(cfg: dict, total_s: float | None, past: Sequence[Stint]) -> list[Stint]:
    """Plan mit festen Wechselzeiten; was gefahren ist, steht darin, wie es wirklich war."""
    stints = plan(cfg, total_s)
    if not past or not stints:
        return stints
    at, start = min(len(past), len(stints) - 1), past[-1].end
    return [*past, replace(stints[at], start=start, end=max(start, stints[at].end)), *stints[at + 1:]]


def replan(cfg: dict, total_s: float, past: Sequence[Stint], t: float, driver: str) -> list[dict]:
    """Ein im Rennen geänderter Plan mit festen Zeiten als Tabelle: nach den gefahrenen Stints geht es mit dem weiter, der gerade fährt."""
    start, drivers = past[-1].end, cfg["drivers"]
    rows = [{"driver": s.driver, "minutes": max(1.0, (s.end - s.start) / 60)} for s in past]
    if cfg["stint_minutes"] and not cfg["change_minutes"] and not cfg["stops"]:  # gleich lange Stints: ab dem letzten Wechsel gezählt
        at = next((i for i, n in enumerate(drivers) if same(n, driver)), 0)
        left = max(1, math.ceil((total_s - start - MIN_LAST_STINT_S) / (cfg["stint_minutes"] * 60)))
        return rows + [{"driver": _driver(drivers, at + i), "minutes": cfg["stint_minutes"]} for i in range(left)]
    stints = _by_time(cfg, total_s)
    # Der laufende ist der erste, der nicht vorbei ist und überwiegend nach dem letzten Wechsel liegt
    at = next((i for i, s in enumerate(stints) if s.end + JOINED_LATE_S >= t and (s.start + s.end) / 2 > start), len(stints) - 1)
    now = {"driver": next((n for n in drivers if same(n, driver)), stints[at].driver), "minutes": max(1.0, (stints[at].end - start) / 60)}
    return [*rows, now, *({"driver": s.driver, "minutes": max(1.0, (s.end - s.start) / 60)} for s in stints[at + 1:])]


def moves(cfg: dict) -> bool:
    """Verschiebt sich der Rest des Plans, wenn ein Stint länger oder kürzer war? Nur feste Wechselzeiten bleiben stehen."""
    return bool(cfg["rows"]) or cfg["stint_by"] == "fuel"


def _tank(cfg: dict, tank_s: float | None) -> float:
    return max(MIN_TANK_S, tank_s or cfg["stint_minutes"] * 60.0)


def table(cfg: dict, tank_s: float | None = None, past: Sequence[Stint] = ()) -> list[Stint]:
    """Die selbst eingetragenen Stints hintereinander, ohne Rücksicht auf die Rennlänge. past: gefahrene, sie ersetzen ihre Zeilen."""
    stints = list(past)
    for row in cfg["rows"][len(past):]:
        stints.append(_row_stint(cfg, row, stints[-1].end if stints else 0.0, tank_s))
    return stints


def _row_stint(cfg: dict, row: dict, start: float, tank_s: float | None) -> Stint:
    tank = not row["minutes"]
    return Stint(row["driver"], start, start + (_tank(cfg, tank_s) if tank else row["minutes"] * 60.0), tank)


def _row(cfg: dict, i: int) -> dict | None:
    """Zeile i der Tabelle. Danach geht es von vorn los, wenn der letzte Stint nur einen Tank lang ist; sonst reicht er bis ins Ziel."""
    rows = cfg["rows"]
    if i < len(rows):
        return rows[i]
    return rows[i % len(rows)] if cfg.get("cycle") or not rows[-1]["minutes"] else None


def _by_rows(cfg: dict, total_s: float, tank_s: float | None, past: Sequence[Stint], left_at: float | None) -> list[Stint]:
    """Die eigene Tabelle bis ins Ziel: Was danach käme, entfällt."""
    stints = list(past)
    while (row := _row(cfg, len(stints))) and (len(stints) == len(past) or stints[-1].end < total_s):
        stint = _row_stint(cfg, row, stints[-1].end if stints else 0.0, tank_s)
        if stint.tank and len(stints) == len(past) and left_at is not None:
            stint = replace(stint, end=left_at)
        stints.append(stint)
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


def planned_clock(cfg: dict) -> tuple[int, int] | None:
    """Eingetragene Uhrzeit des Rennstarts als Stunde und Minute."""
    hour, _, minute = cfg.get("start_time", "").partition(":")
    return (int(hour), int(minute)) if minute else None


def starts_at(clock: str, now: datetime) -> float | None:
    """Unixzeit zum Rennstart "HH:MM" (Ortszeit), der als Nächstes ansteht oder sich gerade verspätet; None ohne Uhrzeit."""
    if not clock:
        return None
    today = now.replace(hour=int(clock[:2]), minute=int(clock[3:]), second=0, microsecond=0)
    days = (today + timedelta(days=d) for d in (-1, 0, 1))
    return next(d for d in days if (now - d).total_seconds() < START_LATE_S).timestamp()


def ahead(cfg: dict, total_s: float | None, tank_s: float | None, now: datetime) -> dict | None:
    """Der Plan vor dem Rennen, gebaut wie StintWatcher.view; None, wenn es nichts zu zeigen gibt.
    starts: Unixzeit des Rennstarts, falls eingetragen."""
    stints = plan(cfg, total_s, tank_s) or table(cfg, tank_s)  # eigene Zeilen auch ohne Rennlänge
    if not cfg["enabled"] or not stints:
        return None
    rows = [{"driver": s.driver, "start": s.start, "end": s.end, "me": same(s.driver, cfg["me"]), "state": "next" if i == 0 else "later"}
            for i, s in enumerate(stints)]
    return {"name": cfg.get("name", ""), "rows": rows, "starts": starts_at(cfg.get("start_time", ""), now)}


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
        self._rows: list[dict] | None = None  # Tabelle, wie sie nach einem ungeplanten Wechsel gilt
        self._cycle = False  # danach von vorn
        self._driver = ""  # wer zuletzt im Auto saß, soweit er im Plan steht
        self._entry: float | None = None  # seit wann das Auto in der Box ist
        self._was_in_pits = True  # wer in der Box losfährt, hat noch nicht gestoppt
        self._undo: tuple[list[Stint], list[dict] | None, bool] | None = None  # Stand vor dem letzten Stopp, solange danach niemand gefahren ist
        self._driven = 0.0  # s auf der Strecke seit dem letzten Stopp
        self._recalled = False  # Stand von vor dem Neustart der App, wer jetzt fährt, ist noch nicht geprüft

    def memory(self) -> dict | None:
        """Was nach einem Neustart der App noch gelten soll; None, solange noch kein Stint gefahren ist."""
        if self._key is None or not self._past and self._rows is None:
            return None
        return {"plan": list(self._key), "past": [asdict(s) for s in self._past], "rows": self._rows and [dict(r) for r in self._rows],
                "cycle": self._cycle, "driver": self._driver}

    def recall(self, saved: dict, t: float) -> None:
        """Stand aus memory() übernehmen, wenn er zur Rennzeit t passt."""
        past = [Stint(**s) for s in saved["past"]]
        if past and past[-1].end > t:
            return  # Rennen neu gestartet, oder die Rennzeit zählt erst ab dem Start der App (Rennen nach Runden)
        self._key, self._past, self._done = tuple(saved["plan"]), past, len(past)
        self._rows, self._cycle, self._driver = saved["rows"], saved["cycle"], saved["driver"]
        self._now, self._recalled = t, True

    def update(self, cfg: dict, t: float, total_s: float | None, lap_time: float | None, in_pits: bool | None, driving: bool,
               driver: str = "", running: bool = True, tank_s: float | None = None, left_s: float | None = None) -> list[StintEvent]:
        """t: s seit Grün, in_pits: das eigene Auto ist in der Boxengasse (None = gerade nicht zu sehen), driving: du sitzt selbst darin.
        driver: wer laut iRacing gerade im Auto sitzt. running: False in der Startaufstellung, dann bleibt es still.
        tank_s: so lange reicht ein voller Tank, left_s: so lange noch der jetzige (inf = bis ins Ziel)."""
        if t < self._now - 5:
            self.clear()
        passed, self._now = t - self._now, t
        cfg = self.override or cfg
        if in_pits is None:  # beim Fahrerwechsel verschwindet das Auto kurz: es ist, wo es war
            in_pits = self._was_in_pits
        entered, left = in_pits and not self._was_in_pits, self._was_in_pits and not in_pits
        self._was_in_pits = in_pits
        if entered:
            self._entry = t
        # Nur die Einstellungen: In Rennen nach Runden verschieben sich die Zeiten mit jeder Rundenzeit.
        key = tuple(str(cfg[k]) for k in PLAN_KEYS)
        replanned = self._key is not None  # im Rennen umgeplant: gefahrene Stints bleiben, wie sie waren
        if key != self._key:
            self._rows, self._undo = None, None
            if replanned and self._past and cfg["enabled"] and total_s and not moves(cfg):
                self._rows, self._cycle = replan(cfg, total_s, self._past, t, driver or self._driver), False
        self._driven += 0.0 if in_pits else passed
        if self._driven > SAME_STOP_LAPS * (lap_time or DEFAULT_LAP_S):
            self._undo = None
        self._same_stop(cfg, driver)
        cfg = self._adapted(cfg)
        moving = moves(cfg)
        left_at = None if left_s is None or in_pits else t + left_s  # in der Box wird vielleicht noch getankt

        def planned() -> list[Stint]:
            return plan(cfg, total_s, tank_s, self._past, left_at) if moving else resume(cfg, total_s, self._past)

        stints = planned() if cfg["enabled"] else []
        if not stints:
            self.view = None
            if not (cfg["enabled"] and moving) and not self._past:  # die Reichweite schwankt, der Plan kommt vielleicht gleich wieder
                self._key = None
            return []
        events: list[StintEvent] = []
        if running:
            if key != self._key:
                self._key, self._told = key, set()
                if not replanned:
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
            lap = lap_time or DEFAULT_LAP_S
            before = list(self._past), self._rows and [dict(r) for r in self._rows], self._cycle
            if self._advance(cfg, stints, t, lap, entered, left, driver):
                if len(self._past) > len(before[0]):
                    self._undo, self._driven = before, 0.0
                cfg, self._told = self._adapted(cfg), set()
                moving, left_at = moves(cfg), None  # der Tankinhalt gehörte noch zum alten Stint
                stints = planned() or stints
                self._done = min(self._done, len(stints) - 1)
            elif self._done < len(stints) - 1 and not in_pits:
                events += self._remind(cfg, stints, t, lap, driving)
        if not in_pits:
            self._entry = None
        self._show(cfg, stints, t)
        return events

    @staticmethod
    def _swap(now: Stint, after: Stint) -> bool:
        """Wechselt der Fahrer? Sonst ist es ein Stopp, und er fährt weiter."""
        return bool(after.driver) and not same(now.driver, after.driver)

    def _adapted(self, cfg: dict) -> dict:
        return cfg if self._rows is None else {**cfg, "rows": self._rows, "cycle": self._cycle}

    def _same_stop(self, cfg: dict, driver: str) -> None:
        """Der Stopp ist schon gezählt, und erst danach sitzt ein anderer im Auto: Es war derselbe Stopp, kein weiterer Stint."""
        known = any(same(n, driver) for n in (*cfg["drivers"], *(r["driver"] for r in cfg["rows"])))
        if self._undo is None or not known or not self._driver or same(driver, self._driver):
            return
        self._entry = self._past[-1].end
        self._past, self._rows, self._cycle = self._undo
        self._done, self._undo = len(self._past), None

    def _advance(self, cfg: dict, stints: list[Stint], t: float, lap: float, entered: bool, left: bool, driver: str) -> bool:
        """Ist der laufende Stint vorbei, oder sitzt ein anderer im Auto als geplant? Dann wird der Plan angepasst."""
        now, after = stints[self._done], stints[self._done + 1] if self._done < len(stints) - 1 else None
        swap, window = after is not None and self._swap(now, after), cfg["window_laps"] * lap
        # Ohne Fahrernamen aus iRacing: Als Stopp zählt jeder Boxenbesuch, als Fahrerwechsel erst einer in der zweiten Hälfte, vorher
        # war es eine Reparatur. Bei Tankstopps und in der Tabelle gilt das immer, sonst verschöbe die Reparatur den ganzen Rest.
        came = t if self._entry is None else self._entry
        if self._recalled and driver:  # gewechselt, während die App nicht lief: wann, sagt höchstens der Plan
            came, self._recalled = min(t, max(now.start, now.end)), False
        late = not swap and not now.tank and not cfg["rows"] or came >= min((now.start + now.end) / 2, now.end - window - lap)
        seated = next((n for n in (*cfg["drivers"], *(s.driver for s in stints)) if same(n, driver)), "")
        before, self._driver = self._driver, seated or self._driver
        if seated and not same(seated, now.driver):
            changed = bool(before) and not same(before, seated)  # wirklich gewechselt, egal wie früh
            if changed or late and after is not None and same(seated, after.driver):
                self._finish(now, came)
                if changed and not late and not moves(cfg):
                    self._own_rows(cfg, stints)  # früher als geplant: die festen Zeiten passen nicht mehr
            self._seat(cfg, stints, seated)
            return True
        if after is None or not late:
            return False
        if seated and swap:  # der Wechsel zeigt sich am Namen; fährt derselbe wieder los, hat er nur getankt
            if not left or self._entry is None:
                return False
            self._finish(now, came)
            self._seat(cfg, stints, seated)
            return True
        if entered:
            self._finish(now, t)
        return entered

    def _finish(self, now: Stint, end: float) -> None:
        start = self._past[-1].end if self._past else now.start  # bei festen Zeiten weicht der geplante Beginn ab
        self._past.append(replace(now, start=start, end=max(start, end)))
        self._done += 1

    def _own_rows(self, cfg: dict, stints: list[Stint]) -> list[dict]:
        """Den geltenden Plan als Tabelle festhalten, damit er sich ab hier verschieben lässt."""
        if self._rows is None:
            if cfg["rows"]:
                self._rows, self._cycle = [dict(r) for r in cfg["rows"]], not cfg["rows"][-1]["minutes"]
            else:
                even = cfg["stint_by"] == "time" and not cfg["change_minutes"] and not cfg["stops"]
                self._rows = [{"driver": s.driver, "minutes": 0 if s.tank or i == len(stints) - 1 and cfg["stint_by"] == "fuel" and not cfg["stops"]
                               else cfg["stint_minutes"] if even else max(1.0, (s.end - s.start) / 60)} for i, s in enumerate(stints)]
                self._cycle = even or cfg["stint_by"] == "fuel"
                while self._cycle and len(self._rows) % len(cfg["drivers"]):  # ganze Runden, damit die Reihenfolge danach stimmt
                    self._rows.append({"driver": _driver(cfg["drivers"], len(self._rows)), "minutes": self._rows[0]["minutes"]})
        while len(self._rows) <= self._done:
            self._rows.append(dict(_row({"rows": self._rows, "cycle": self._cycle}, len(self._rows)) or self._rows[-1]))
        return self._rows

    def _seat(self, cfg: dict, stints: list[Stint], driver: str) -> None:
        """driver fährt den laufenden Stint. War er erst später dran, wird sein nächster Stint vorgezogen: So behält jeder seine Anzahl."""
        if self._done < len(stints) and same(stints[self._done].driver, driver):
            return
        rows = self._own_rows(cfg, stints)
        at = next((i for i in range(self._done, len(rows)) if same(rows[i]["driver"], driver)), None)
        rows.insert(self._done, rows.pop(at) if at is not None else {"driver": driver, "minutes": rows[self._done]["minutes"]})

    def _remind(self, cfg: dict, stints: list[Stint], t: float, lap: float, driving: bool) -> list[StintEvent]:
        now, after = stints[self._done], stints[self._done + 1]
        swap, window = self._swap(now, after), cfg["window_laps"] * lap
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
        self.view = {"name": cfg.get("name", ""), "rows": rows, "at": t, "next_in": stints[self._done].end - t if self._done < len(stints) - 1 else None}
