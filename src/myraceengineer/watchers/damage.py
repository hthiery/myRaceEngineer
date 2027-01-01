"""Schäden und Motorwarnungen: EngineWarnings von iRacing, dazu auf Wunsch eigene Temperaturgrenzen."""

from __future__ import annotations

from myraceengineer.events import DamageEvent, DamageKind

# (Meldung, Bits nach irsdk_EngineWarnings, Einstellung, Stufe), wichtigste zuerst
WARNINGS: tuple[tuple[DamageKind, int, str, str], ...] = (
    ("repair", 0x80, "body", "red"),
    ("oil_pressure", 0x04, "pressure", "red"),
    ("water", 0x01, "water", "red"),
    ("oil", 0x40, "oil", "red"),
    ("fuel_pressure", 0x02, "pressure", "yellow"),
    ("repair_opt", 0x100, "body", "yellow"),
)
OPTIONS = ("body", "water", "oil", "pressure")
_STALLED = 0x08
HOLD_S = 2.0  # so lange muss eine Warnung stehen
MIN_RPM = 1500  # darunter ist fehlender Druck normal
_REPAIRS = ("repair", "repair_opt")


class DamageWatcher:
    def __init__(self) -> None:
        self._now = 0.0
        self._since: dict[str, float] = {}
        self._said: dict[str, float] = {}
        self._values: dict[str, float | None] = {}
        self._known = False

    def update(self, now: float, info: dict, rpm: float, in_pits: bool, cfg: dict) -> list[DamageEvent]:
        bits = info.get("engine")
        if now < self._now:  # neue Session
            DamageWatcher.__init__(self)
        self._now, self._values = now, {"water": info.get("water"), "oil": info.get("oil")}
        if bits is None:
            return []
        self._known = True
        events = []
        for kind, mask, option, _ in WARNINGS:
            active = bool(bits & mask)
            if kind.endswith("pressure"):
                active = active and rpm >= MIN_RPM and not bits & _STALLED
            limit, value = cfg.get(f"{kind}_max"), self._values.get(kind)
            if limit and value is not None:
                active = active or value >= limit
            if not active:
                self._since.pop(kind, None)
                if kind in _REPAIRS:
                    self._said.pop(kind, None)  # repariert: ein neuer Schaden wird wieder gemeldet
                continue
            since = self._since.setdefault(kind, now)
            if not cfg[option] or in_pits or now - since < HOLD_S:
                continue
            if kind == "repair_opt" and "repair" in self._since:
                continue  # die nötige Reparatur ist schon angesagt
            last = self._said.get(kind)
            if last is None or kind not in _REPAIRS and cfg["repeat_s"] and now - last >= cfg["repeat_s"]:
                self._said[kind] = now
                events.append(DamageEvent(kind, value))
        return events

    def active(self) -> list[str]:
        """Alles, was gerade ansteht, unabhängig von den Einstellungen für Ansage und Warnband."""
        return [kind for kind, *_ in WARNINGS if self._now - self._since.get(kind, self._now) >= HOLD_S]

    def report(self) -> list[tuple[str, float | None]] | None:
        """Für die Frage danach: alles, was ansteht, mit Temperatur; None, solange iRacing nichts dazu geliefert hat."""
        return [(kind, self._values.get(kind)) for kind in self.active()] if self._known else None

    def alert(self, cfg: dict) -> dict | None:
        """Wichtigste anstehende Warnung fürs Warnband."""
        for kind, _, option, level in WARNINGS:
            if cfg[option] and self._now - self._since.get(kind, self._now) >= HOLD_S:
                return {"kind": f"car_{kind}", "level": level, "value": self._values.get(kind)}
        return None
