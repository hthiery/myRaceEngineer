"""Warnband der Live-Ansicht: höchstens zwei Meldungen, die wichtigsten gewinnen.

Vorrang: Strafe oder Disqualifikation, Flaggen, wer dich überrundet (auch schnellere Klassen), Schäden, falsche
Reifen, knapper Sprit oder fälliger Boxenstopp, kurz vor der Strafgrenze. Strafen und Grenze stehen nur kurz da, der Rest,
solange er gilt. Die Texte macht das Dashboard aus "kind".
"""

from __future__ import annotations

# Situationen in der Reihenfolge ihres Vorrangs; jede ist je Modus wählbar (Einstellungen "alerts")
SITUATIONS = ("penalty", "flags", "lapped", "faster_class", "damage", "tyres", "fuel", "limit")
RACE_ONLY = ("penalty", "lapped", "limit")  # gibt es nur im Rennen, daher in Training und Qualifying nicht wählbar
LIMIT_S = 10.0
MAX_SHOWN = 2  # so viele Meldungen haben im Band übereinander Platz
_SITUATION = {"dq": "penalty", "penalty": "penalty", "leader": "lapped", "lapping": "lapped",
              "faster_class": "faster_class", "limit": "limit"}


class IncidentAlert:
    """Merkt sich eine neue Strafe oder die nahe Grenze für einige Sekunden (Sitzungszeit)."""

    def __init__(self) -> None:
        self._rules: dict | None = None
        self._before: dict | None = None
        self._now = 0.0
        self._until = 0.0
        self._alert: dict | None = None

    def update(self, now: float | None, limit: dict | None, rules: dict | None, cfg: dict) -> None:
        """limit: penalties.status, rules: penalties.rules, cfg: Einstellungen "alerts"; einmal pro Sekunde."""
        if now is None:
            return
        if limit is None or rules != self._rules or now < self._now - 1.0:  # andere Session oder Regel
            self._before = self._alert = None
        before, self._before, self._rules, self._now = self._before, limit, rules, now
        if limit is None or before is None or rules is None:
            return
        count = limit["count"]
        if rules["dq"] and before["count"] < rules["dq"] <= count:
            self._show({"kind": "dq", "level": "red", "count": count}, cfg["penalty_s"])
        elif limit["given"] > before["given"]:
            self._show({"kind": "penalty", "level": "red", "penalty": rules["kind"], "count": count}, cfg["penalty_s"])
        elif count > before["count"] and limit["left"] and limit["left"] <= cfg["limit_left"]:
            self._show({"kind": "limit", "level": "yellow", "penalty": limit["kind"], "left": limit["left"]}, LIMIT_S)

    def _show(self, alert: dict, seconds: float) -> None:
        self._alert, self._until = alert, self._now + seconds

    def current(self) -> dict | None:
        return self._alert if self._alert is not None and self._now < self._until else None


def needs_slot(cfg: dict, mode: str) -> bool:
    """Den Platz des Bandes freihalten, sobald in diesem Modus eine Meldung gewählt ist: es kann jederzeit erscheinen."""
    return bool(cfg[mode])


def choose(cfg: dict, mode: str, incident: dict | None, traffic: dict | None, weather: dict | None,
           fuel: dict | None, flag: dict | None = None, damage: dict | None = None) -> list[dict]:
    """Die wichtigsten in diesem Modus gewählten Meldungen, wichtigste zuerst."""
    shown = cfg[mode]
    found: dict[str, dict] = {}
    if weather and (weather.get("verdict") or "").startswith("wrong"):
        found["tyres"] = {"kind": weather["verdict"], "level": "yellow", "wetness": weather["wetness"]}
    if incident is not None:
        found[_SITUATION[incident["kind"]]] = incident
    if traffic and traffic["behind"]:
        found[_SITUATION[traffic["behind"]["kind"]]] = {**traffic["behind"], "level": "blue"}
    left, goal = (fuel or {}).get("laps_left"), (fuel or {}).get("laps_to_go")
    if fuel and fuel.get("box"):
        found["fuel"] = {"kind": "box", "level": "yellow", **fuel["box"]}
    elif left is not None and left < cfg["fuel_laps"] and (left < goal if goal is not None else mode != "race"):
        # ohne Ziel (Testfahrt ohne Zeitlimit) zählt nur die Reichweite; im Rennen ist es dann noch unbekannt
        found["fuel"] = {"kind": "fuel", "level": "yellow", "laps_left": left, "laps_to_go": goal}
    # Blau steht schon da, wenn der Überrundende angezeigt wird
    if flag is not None and not (flag["kind"] == "flag_blue" and "lapped" in found and "lapped" in shown):
        found["flags"] = flag
    if damage is not None and not (damage["kind"] == "car_repair" and "flags" in shown and (flag or {}).get("kind") == "flag_repair"):
        found["damage"] = damage
    return [found[k] for k in SITUATIONS if k in shown and k in found][:MAX_SHOWN]
