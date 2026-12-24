"""Abfragen und Befehle per Knopf oder Taste, zusätzlich zu Kurve, Vorder- und Hintermann."""

from __future__ import annotations

import math

# Boxenbefehl -> Nachrichten an die Box (Name aus irsdk.PitCommandMode, Wert). Sie gehen über die offizielle
# Schnittstelle (irsdk_BroadcastPitCommand) und wirken nur, während du im Auto sitzt.
PIT = {
    "pit_tyres": (("lf", 0), ("rf", 0), ("lr", 0), ("rr", 0)),  # 0 = Reifendruck beibehalten
    "pit_no_tyres": (("clear_tires", 0),), "pit_no_fuel": (("clear_fuel", 0),), "pit_repair": (("fr", 0),),
    "pit_windscreen": (("ws", 0),), "pit_clear": (("clear", 0),),
}

# Aktion -> Hauptschalter auf der Seite "Funktionen"; die Einstellung heißt engineer.<Aktion>_button
ACTIONS = {
    **dict.fromkeys(("fuel_status", "position", "last_lap", "time_left"), "queries"),
    **dict.fromkeys((*PIT, "pit_fuel"), "pit_commands"),
}


def fuel_litres(status: dict | None, tank: float | None) -> int:
    """So viel nachtanken, dass es bis ins Ziel reicht; ohne Restdistanz volltanken."""
    to_add = (status or {}).get("to_add")
    if to_add is None:
        level = (status or {}).get("level") or 0.0
        return math.ceil(tank - level) if tank else 0  # 0: iRacing behält die eingestellte Menge
    return math.ceil(min(to_add, tank) if tank else to_add)
