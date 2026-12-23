"""Boxenbefehle und Abfragen per Knopf, Taste oder Stimme.

Die Boxenbefehle gehen über die offizielle Schnittstelle an iRacing (``irsdk_BroadcastPitCommand``)
und wirken nur, während du im Auto sitzt.
"""

from __future__ import annotations

import math

# Befehl -> Nachrichten an die Box (Name aus irsdk.PitCommandMode, Wert)
TYRES = (("lf", 0), ("rf", 0), ("lr", 0), ("rr", 0))  # 0 = Reifendruck beibehalten
PIT = {
    "pit_tyres": TYRES, "pit_no_tyres": (("clear_tires", 0),),
    "pit_no_fuel": (("clear_fuel", 0),), "pit_repair": (("fr", 0),),
    "pit_windscreen": (("ws", 0),), "pit_clear": (("clear", 0),),
}
FUEL_ACTION = "pit_fuel"
QUERIES = ("fuel_status", "position", "last_lap", "time_left", "friend", "ffb")
ACTIONS = (*PIT, FUEL_ACTION, *QUERIES, "quiet", "talk_on", "ahead", "behind", "corner")


def fuel_litres(status: dict | None, tank: float | None) -> int:
    """So viel nachtanken, dass es bis ins Ziel reicht; ohne Restdistanz volltanken."""
    to_add = (status or {}).get("to_add")
    if to_add is None:
        level = (status or {}).get("level") or 0.0
        return math.ceil(tank - level) if tank else 0  # 0: iRacing behält die eingestellte Menge
    return math.ceil(min(to_add, tank) if tank else to_add)
