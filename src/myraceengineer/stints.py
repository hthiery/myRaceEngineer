"""Stintplan für lange Rennen: Fahrerwechsel und Pflichtstopps planen und daran erinnern.

iRacing nennt weder Pflichtstopps noch alle angemeldeten Teamfahrer, beides wird eingestellt.
Die Zeiten zählen ab Rennstart. Jeder Fahrer lässt die App mit demselben Plan laufen und trägt
unter ``me`` seinen Namen ein; dann bekommt der Wartende seine eigenen Erinnerungen.
"""

from __future__ import annotations

HEADS_UP_S = 600.0  # so lange vorher hört der nächste Fahrer, dass er bald dran ist
DEFAULT_LAP_S = 100.0  # bis die erste Rundenzeit bekannt ist
MIN_LAST_STINT_S = 120.0  # kurz vor dem Ziel wird nicht mehr gewechselt

TEXTS = {
    "de": {
        "plan": "Stintplan: {n} Fahrerwechsel. Der erste nach etwa {m} Minuten, dann {name}.",
        "plan_stops": "Stintplan: {n} Pflichtstopps. Der erste nach etwa {m} Minuten.",
        "soon": "Box in etwa {laps} Runden, {what}.",
        "box": "Diese Runde an die Box, {what}.",
        "late": "Der Boxenstopp ist überfällig, {what}.",
        "change": "Fahrerwechsel auf {name}",
        "stop": "Pflichtstopp",
        "you_heads_up": "Du bist in etwa {m} Minuten dran.",
        "you_ready": "Mach dich bereit, gleich ist Fahrerwechsel. Du übernimmst.",
    },
    "en": {
        "plan": "Stint plan: {n} driver changes. The first after about {m} minutes, then {name}.",
        "plan_stops": "Stint plan: {n} mandatory stops. The first after about {m} minutes.",
        "soon": "Box in about {laps} laps, {what}.",
        "box": "Box this lap, {what}.",
        "late": "The pit stop is overdue, {what}.",
        "change": "driver change to {name}",
        "stop": "mandatory stop",
        "you_heads_up": "You are up in about {m} minutes.",
        "you_ready": "Get ready, the driver change is coming. You take over.",
    },
}


def plan(cfg: dict, total_s: float | None) -> list[dict]:
    """Stints mit Fahrer und Zeiten in s ab Rennstart; leer, wenn nichts zu planen ist."""
    if not total_s:
        return []
    drivers = cfg.get("drivers") or []
    changes = [m * 60.0 for m in cfg.get("change_minutes") or []]
    if not changes and len(drivers) > 1 and cfg.get("stint_minutes"):
        step = cfg["stint_minutes"] * 60.0
        changes = [step * i for i in range(1, int(total_s / step) + 1)]
    changes = sorted(c for c in changes if 0 < c <= total_s - MIN_LAST_STINT_S)
    stops = cfg.get("mandatory_stops") or 0
    if stops > len(changes):  # Pflichtstopps gleichmäßig verteilen
        changes = [total_s * i / (stops + 1) for i in range(1, stops + 1)]
    if not changes:
        return []
    edges = [0.0, *changes, total_s]
    return [{"driver": drivers[i % len(drivers)] if drivers else "", "start": a, "end": b}
            for i, (a, b) in enumerate(zip(edges, edges[1:]))]


def _same(a: str, b: str) -> bool:
    return bool(a and b) and a.strip().casefold() == b.strip().casefold()


class StintWatcher:
    """Aus Zeit seit Rennstart und Boxenbesuchen die fälligen Erinnerungen."""

    def __init__(self) -> None:
        self.view: dict | None = None  # Plan fürs Dashboard
        self.override: dict | None = None  # Demo
        self._key: tuple | None = None
        self._done = 0  # erledigte Wechsel
        self._told: set[str] = set()

    def update(self, cfg: dict | None, t: float, total_s: float | None, lap_time: float | None,
               on_pit_road: bool = False, lang: str = "de") -> list[str]:
        cfg = cfg and (self.override or cfg)  # None = unter "Funktionen" ausgeschaltet
        stints = plan(cfg, total_s) if cfg else []
        if not stints:
            self.view, self._key = None, None
            return []
        key = tuple((s["driver"], round(s["start"])) for s in stints)
        texts, said = TEXTS.get(lang, TEXTS["de"]), []
        if key != self._key:
            self._key, self._told = key, set()
            self._done = sum(1 for s in stints[:-1] if t > s["end"] + 60)  # später eingestiegen
            count, first = len(stints) - 1, stints[1]
            change = any(not _same(a["driver"], b["driver"]) for a, b in zip(stints, stints[1:]))
            said.append(texts["plan" if change else "plan_stops"].format(
                n=count, m=round(first["start"] / 60), name=first["driver"].split(" ")[0]))
        lap = lap_time or DEFAULT_LAP_S
        window = cfg.get("window_laps", 2) * lap
        if self._done < len(stints) - 1:
            due = stints[self._done]["end"]
            if on_pit_road and t >= due - window - lap:
                self._done += 1
                self._told = set()
            else:
                said += self._remind(cfg, stints, t, due, lap, window, texts)
        self._set_view(cfg, stints, t, lap_time)
        return said

    def _remind(self, cfg: dict, stints: list[dict], t: float, due: float, lap: float,
                window: float, texts: dict) -> list[str]:
        now, after = stints[self._done]["driver"], stints[self._done + 1]["driver"]
        change = not _same(now, after) and bool(after)
        steps = []
        if change and _same(after, cfg.get("me", "")):  # ich bin als Nächster dran und warte
            steps = [("heads_up", due - HEADS_UP_S, "you_heads_up"), ("ready", due - window - 2 * lap, "you_ready")]
        else:
            steps = [("soon", due - window - lap, "soon"), ("box", due - lap, "box"), ("late", due + window, "late")]
        current = [(name, text) for name, at, text in steps if t >= at and name not in self._told]
        if not current:
            return []
        self._told.update(name for name, _ in current)
        what = texts["change"].format(name=after.split(" ")[0]) if change else texts["stop"]
        return [texts[current[-1][1]].format(what=what, laps=max(1, round((due - t) / lap)),
                                             m=max(1, round((due - t) / 60)))]

    def _set_view(self, cfg: dict, stints: list[dict], t: float, lap_time: float | None) -> None:
        rows = []
        for i, s in enumerate(stints):
            status = "done" if i < self._done else "current" if i == self._done else "next" if i == self._done + 1 else "planned"
            rows.append({"driver": s["driver"], "from_min": round(s["start"] / 60), "to_min": round(s["end"] / 60),
                         "from_lap": round(s["start"] / lap_time) + 1 if lap_time else None,
                         "me": _same(s["driver"], cfg.get("me", "")), "status": status})
        open_change = self._done < len(stints) - 1
        self.view = {"rows": rows, "next_in": max(0.0, stints[self._done]["end"] - t) if open_change else None,
                     "next_driver": stints[self._done + 1]["driver"] if open_change else None}
