"""Stintplan zum Weitergeben im Team, als Datei oder über die Team-Verbindung.

Enthalten ist nur, was für alle gilt. Was jeder für sich einstellt (Vorwarnung), bleibt draußen, ebenso Profil, Freunde
und Zugangsdaten. Eine fremde Datei wird wie jede Eingabe geprüft; Felder, die hier nicht stehen, werden ignoriert.
"""

from __future__ import annotations

import json
import time

from myraceengineer.settings import DEFAULTS, SettingsError, validate

FORMAT = "myRaceEngineer-stintplan"
VERSION = 1  # erhöhen, wenn eine ältere App die Datei falsch verstehen würde
SHARED = ("name", "for_team", "drivers", "rows", "stint_by", "stint_minutes", "change_minutes", "stops", "event_id", "start_time", "race_minutes")


def differs(a: dict, b: dict) -> bool:
    return any(a[key] != b[key] for key in SHARED if key != "for_team")  # ein umbenanntes Team hat denselben Plan


def has_plan(stints: dict) -> bool:
    return bool(stints["drivers"] or stints["rows"] or stints["stops"])


def stamp(stints: dict) -> int:
    """Zeitpunkt für eine Änderung an diesem Plan; auch bei falsch gehender Uhr neuer als der bisherige."""
    return max(int(time.time() * 1000), stints["changed"] + 1)


def pack(stints: dict) -> dict:
    """stints: geprüfter Bereich der Einstellungen."""
    return {"format": FORMAT, "version": VERSION, "stints": {key: stints[key] for key in SHARED}}


def unpack(text: str, settings: dict) -> dict:
    """Bereich "stints" mit dem Plan aus der Datei, eingeschaltet; Eigenes kommt aus settings. SettingsError, wenn es keiner ist."""
    try:
        data = json.loads(text.removeprefix("\ufeff"))
    except (ValueError, RecursionError):
        raise SettingsError("Die Datei ist kein Stintplan") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("stints"), dict):
        raise SettingsError("Die Datei ist kein Stintplan")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise SettingsError("Die Datei ist kein Stintplan")
    if version > VERSION:
        raise SettingsError("Der Stintplan stammt aus einer neueren Version der App")
    shared = {key: data["stints"].get(key, DEFAULTS["stints"][key]) for key in SHARED}  # Fehlendes nicht aus dem eigenen Plan mischen
    if not has_plan(shared):
        raise SettingsError("Die Datei enthält keinen Plan")
    try:
        return validate({"stints": {**shared, "enabled": True}}, settings)["stints"]
    except SettingsError:
        raise
    except (ValueError, OverflowError):  # NaN und 1e999 sind für json.loads Zahlen
        raise SettingsError("Der Stintplan enthält ungültige Zahlen") from None
