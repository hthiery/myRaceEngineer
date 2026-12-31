"""Was der Setup-Assistent während der Fahrt meldet: ob eine Änderung geholfen hat und was als Nächstes dran ist.

Gemeldet wird nach 3 sauberen Runden mit einem Setup und noch einmal nach 6, wenn sich das Ergebnis dann geändert hat.
"""

from __future__ import annotations

from collections import Counter

from myraceengineer.events import SetupHelped, SetupNews
from myraceengineer.setup_advice import MIN_LAPS, SURE_LAPS


def helped(compare: dict | None) -> SetupHelped | None:
    """Das Urteil über die letzte Änderung; None, wenn vorher nichts auffällig war."""
    if not compare or not compare["rows"]:
        return None
    if not compare["fair"]:
        return "unclear"
    better, worse = (sum(row["state"] == state for row in compare["rows"]) for state in ("better", "worse"))
    return "better" if better > worse else "worse" if worse > better else "mixed" if better else "same"


class SetupWatcher:
    def __init__(self) -> None:
        self._laps: Counter[str] = Counter()  # Setup -> saubere Runden seit dem Start der App
        self._told: dict[str, SetupNews] = {}

    def update(self, report: dict) -> SetupNews | None:
        """Nach jeder sauberen Runde mit dem Bericht des Assistenten."""
        setup = report.get("setup")
        if setup is None:
            return None
        self._laps[setup] += 1
        if report["state"] != "ok" or self._laps[setup] not in (MIN_LAPS, SURE_LAPS):
            return None
        fresh = report["laps"] == self._laps[setup]  # sonst liegt die Änderung schon länger zurück
        first = report["tips"][0] if report["tips"] else None
        news = SetupNews(helped(report["compare"]) if fresh else None, first["lever"] + first["way"] if first else None)
        if news == self._told.get(setup, SetupNews(None, None)):
            return None
        self._told[setup] = news
        return news
