"""Abfragen und Befehle per Knopf oder Taste, zusätzlich zu Kurve, Vorder- und Hintermann."""

from __future__ import annotations

# Aktion -> Hauptschalter auf der Seite "Funktionen"; die Einstellung heißt engineer.<Aktion>_button
ACTIONS = {
    **dict.fromkeys(("fuel_status", "position", "last_lap", "time_left"), "queries"),
    "talk_on": "voice_commands",  # zuhören, siehe voicecmd.py
}
