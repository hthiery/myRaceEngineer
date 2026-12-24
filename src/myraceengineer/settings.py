"""Einstellungen: Datenmodell, Prüfung, Speichern als JSON und Benachrichtigung bei Änderungen."""

from __future__ import annotations

import copy
import json
import re
import threading
from collections.abc import Callable
from pathlib import Path

from myraceengineer.alerts import SITUATIONS
from myraceengineer.buttons import ACTIONS, valid_binding
from myraceengineer.damage import OPTIONS as DAMAGE_OPTIONS
from myraceengineer.flags import OPTIONS as FLAG_OPTIONS
from myraceengineer.penalties import KINDS as PENALTY_KINDS

MAX_CONTACT_TEXTS = 20
MAX_CONTACT_TEXT = 200  # Zeichen
CALLOUT_KINDS = ("sectors", "laps", "corners", "fuel", "incidents", "contact", "gaps", "traffic", "pit", "briefing", "weather",
                 "spotter", "flags", "damage", "progress", "discord", "friend")
MODES = ("auto", "training", "coaching", "race")
MODE_NAMES = {"training": "Training", "coaching": "Coaching", "race": "Rennen"}  # für die Konsole
# Referenz für Live-Delta und Kurven-Tipps: Session-Bestzeit, persönliche Bestzeit aller Sessions, Garage61
REFERENCES = ("own", "alltime", "garage61")


def effective_mode(active: str, session_type: str | None) -> str:
    """Tatsächlicher Modus: bei "auto" Rennen, wenn iRacing eine Rennsession meldet, sonst Training.

    Coaching wird immer von Hand gewählt.
    """
    if active != "auto":
        return active
    return "race" if session_type and "race" in session_type.lower() else "training"

DEFAULTS: dict = {
    "voice": {
        "enabled": True,
        "driver": "",  # so spricht der Renningenieur dich an; leer = ohne Namen
        "lang": "de",
        "name": "",  # leer = erste Stimme passend zur Sprache
        "rate": 1,
        "volume": 100,
        "radio": True,  # Funkeffekt, nur bei Piper-Stimmen
        "varied": True,  # Ansagen abwechselnd formulieren
        "callouts": ["sectors", "laps", "incidents", "gaps", "weather", "spotter", "flags", "damage", "discord", "friend"],  # Ansagen im Training; Kurven-Tipps gibt es im Coaching
    },
    "engineer": {
        "sectors": 3,
        "min_corner_loss": 0.1,  # s
        "corner_timing": "before",  # Kurven-Tipps: "before" = vor der Kurve, "after" = nach der Runde
        "corner_tips": 2,  # höchstens so viele Kurven-Tipps pro Runde
        "brake_cue": "voice",  # Signal am Bremspunkt der Referenz, nur im Coaching: "voice", "tone" oder "off"
        "brake_lead": 0.3,  # s, so viel früher kommt es (Reaktionszeit)
        "brake_feedback": True,  # nach der Kurve: richtig, zu viel oder zu wenig gebremst (Coaching)
        "ask_button": "",  # Knopf/Taste: Ansage für die nächste Kurve abfragen (siehe buttons.py)
        "ahead_button": "",  # ebenso: wer in der Wertung vor mir ist, mit Abstand
        "behind_button": "",  # ebenso: wer hinter mir ist
        # Boxenbefehle, Abfragen, Funkstille und "Sprechen" (siehe commands.py)
        **{f"{a}_button": "" for a in ACTIONS if a not in ("corner", "ahead", "behind")},
        "traffic_gap": 3.0,  # s: so nah werden Überrundende, Überrundete und andere Klassen gemeldet; 0 = aus
        "contact_comments": "dry",  # Ton der Ansage "contact" nach klaren Kontakten: "dry" (trocken) oder "strong" (deftig)
        "contact_texts": [],  # eigene Texte, wenn dich jemand getroffen hat; {nummer} und {name} = der andere
        "penalty_at": 0,  # Strafe ab so vielen Incidents; 0 = Grenzen aus iRacing
        "penalty_every": 0,  # danach alle so viele Incidents wieder eine; 0 = nur einmal
        "penalty_kind": "drive_through",  # oder "stop_go"
    },
    "mode": {
        "active": "auto",  # "auto" = nach iRacing-Sessionart, "training", "coaching" oder "race"
        # Coaching: Kurven-Tipps zur Referenz kommen immer, diese Ansagen zusätzlich
        "coaching_callouts": ["laps", "incidents", "gaps", "weather", "spotter", "flags", "damage", "discord", "friend"],
        # Im Rennen nur diese Ansagen; Referenz ist immer die eigene Bestzeit (kein Garage61)
        "race_callouts": ["laps", "fuel", "incidents", "gaps", "traffic", "pit", "briefing", "weather",
                          "spotter", "flags", "damage", "progress", "friend"],
        "callouts_version": 7,  # Stand der Ansagearten, siehe _migrate()
    },
    "garage61": {
        "token": "",  # persönlicher Zugangstoken; wird nie vollständig an den Browser geschickt
        "reference": "own",  # "own" = Session-Bestzeit, "alltime" = persönliche Bestzeit, "garage61"
        "drivers": "visible",  # "me" = nur eigene, "team" = ein Team, "visible" = alles Sichtbare
        "team": "",  # Team-Slug bei drivers = "team"
        # Fest gewählte Referenzrunde (leer = schnellste Runde mit sichtbarer Telemetrie)
        "lap_id": "",
        "lap_time": 0.0,
        "lap_driver": "",
        "lap_car": 0,  # Garage61-Auto-ID der gewählten Runde
        "lap_track": 0,  # Garage61-Strecken-ID der gewählten Runde
    },
}

DEFAULTS["app"] = {  # nur Tray-Anwendung
    "lan": False,  # Dashboard für andere Geräte im Netzwerk, ohne Passwort
    "open_browser": True,  # beim Start das Dashboard öffnen
    "developer": False,  # Entwickler-Seite auf eigenem Port, nur auf diesem Rechner (devtools.py)
}

DEFAULTS["display"] = {  # Dashboard, für alle Browser gemeinsam
    "lang": "",  # Sprache der Oberfläche: "de", "en" oder leer = wie im Browser
    "theme": "",  # "light", "dark" oder leer = wie im System
    "flipped": False,  # Live-Ansicht: Wichtiges unten
    "demo_scenario": "race",  # Ablauf der Demo, siehe demo.py
    "demo_track": None,  # Strecke der Demo; "" = erfundene, None = zuletzt gefahrene
}

DEFAULTS["alerts"] = {  # Warnband der Live-Ansicht, siehe alerts.py
    **dict.fromkeys(SITUATIONS, True),
    "penalty_s": 15,  # s, so lange steht eine Strafe da
    "fuel_laps": 2.5,  # Sprit für weniger Runden
    "limit_left": 5,  # so viele Incidents vor der Strafgrenze
}

DEFAULTS["spotter"] = {  # siehe spotter.py
    "clear": True,  # auch ansagen, wenn wieder frei ist
    "repeat_s": 5,  # s: "Immer noch links", solange jemand neben dir bleibt; 0 = aus
    "display": True,  # farbiger Balken am Rand der Live-Ansicht
}

DEFAULTS["flags"] = {  # Ansage und Warnband, siehe flags.py
    **dict.fromkeys(FLAG_OPTIONS, True),
    "distance": True,  # bei Gelb die Entfernung zur Gefahrenstelle, siehe hazard.py
}

DEFAULTS["damage"] = {  # siehe damage.py
    **dict.fromkeys(DAMAGE_OPTIONS, True),
    "water_max": 0,  # °C, ab hier warnen; 0 = nur die Warnung des Autos
    "oil_max": 0,
    "repeat_s": 120,  # s, so oft wiederholen, solange es zu heiß ist; 0 = nur einmal
}

DEFAULTS["progress"] = {  # nur im Rennen, siehe progress.py
    "minutes": [30, 15, 10, 5, 2],  # Restzeiten, die angesagt werden
    "laps": [10, 5, 3, 2],  # ebenso Restrunden (in Rennen über eine feste Rundenzahl)
    "half": True,
    "position": True,  # Platz gewonnen oder verloren
    "summary": True,  # im Ziel: Platz, beste Runde, Incidents
}

DEFAULTS["discord"] = {  # Sprachkanal des lokalen Discord-Clients, siehe discord.py
    "enabled": False,
    "client_id": "",  # eigene Anwendung aus dem Discord-Entwicklerportal
    "client_secret": "",
    "display": True,  # Zeile in der Live-Ansicht
}

DEFAULTS["commands"] = {  # siehe commands.py und voicecmd.py
    "auto_fuel": False,  # im Rennen beim Einfahren in die Box die nötige Spritmenge einstellen
    "microphone": "",  # Teil des Gerätenamens; leer = Windows-Standard
    "ffb_at_start": False,  # FFB-Stärke aus MAIRA beim Start ansagen
}

DEFAULTS["friend"] = {  # siehe friend.py
    "name": "",  # Name in iRacing, Vorname reicht, wenn er eindeutig ist; leer = aus
    "team": "",  # Garage61-Gruppe (Slug), aus der ausgewählt wurde
    "members": [],  # ganze Gruppe: alle Namen; leer = nur `name`
}

DEFAULTS["stints"] = {  # siehe stints.py
    "enabled": False,
    "race_minutes": 0,  # nur für die Vorschau vor dem Rennen; 0 = Länge aus iRacing
    "start_time": "",  # Rennstart als HH:MM, für Uhrzeiten in der Vorschau
    "drivers": [],  # Reihenfolge, der erste startet
    "me": "",  # mein Name in dieser Liste
    "stint_minutes": 45,
    "change_minutes": [],  # feste Zeitpunkte statt gleich langer Stints
    "window_laps": 2,
    "mandatory_stops": 0,
}

SECRET_FIELDS = {("garage61", "token"), ("discord", "client_secret")}


def callouts_for(mode: str, settings: dict) -> list[str]:
    """Ansagen im jeweiligen Modus. Tipps zur Referenz gehören zum Coaching."""
    if mode == "race":
        return settings["mode"]["race_callouts"]
    if mode == "coaching":
        return [*settings["mode"]["coaching_callouts"], "corners"]
    return settings["voice"]["callouts"]


def public_view(settings: dict) -> dict:
    """Einstellungen für den Browser: Geheimnisse maskiert."""
    view = copy.deepcopy(settings)
    for section, key in SECRET_FIELDS:
        value = view[section][key]
        view[section][key] = ""
        view[section][f"{key}_set"] = bool(value)
        view[section][f"{key}_hint"] = f"…{value[-4:]}" if len(value) >= 8 else ""
    return view


class SettingsError(ValueError):
    pass


def _int(value, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise SettingsError(f"{name}: ganze Zahl erwartet")
    if not lo <= value <= hi:
        raise SettingsError(f"{name}: erlaubt {lo} bis {hi}")
    return int(value)


def _float(value, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SettingsError(f"{name}: Zahl erwartet")
    if not lo <= value <= hi:
        raise SettingsError(f"{name}: erlaubt {lo} bis {hi}")
    return float(value)


def validate(data: dict, base: dict | None = None) -> dict:
    """Prüft (Teil-)Einstellungen und liefert vollständige, bereinigte Einstellungen.

    Fehlende Werte kommen aus `base` (sonst Standard). Unbekannte Schlüssel sind ein Fehler,
    damit Tippfehler nicht still verloren gehen.
    """
    if not isinstance(data, dict):
        raise SettingsError("Objekt erwartet")
    result = copy.deepcopy(base or DEFAULTS)
    for section, values in data.items():
        if section not in DEFAULTS:
            raise SettingsError(f"Unbekannter Bereich: {section}")
        if not isinstance(values, dict):
            raise SettingsError(f"{section}: Objekt erwartet")
        values = dict(values)
        for section_key, key in SECRET_FIELDS:
            if section_key == section:
                # Anzeige-Hilfsfelder aus public_view() ignorieren
                values.pop(f"{key}_set", None)
                values.pop(f"{key}_hint", None)
        for key in values:
            if key not in DEFAULTS[section]:
                raise SettingsError(f"Unbekannte Einstellung: {section}.{key}")
        result[section].update(values)

    v = result["voice"]
    if not isinstance(v["enabled"], bool):
        raise SettingsError("voice.enabled: true/false erwartet")
    for key in ("radio", "varied"):
        if not isinstance(v[key], bool):
            raise SettingsError(f"voice.{key}: true/false erwartet")
    if v["lang"] not in ("de", "en"):
        raise SettingsError("voice.lang: de oder en")
    if not isinstance(v["name"], str) or len(v["name"]) > 80 or any(c in v["name"] for c in "'\"`$;\r\n"):
        raise SettingsError("voice.name: ungültiger Stimmenname")
    if not isinstance(v["driver"], str) or len(v["driver"]) > 30 or any(not c.isalnum() and c not in " -'’." for c in v["driver"]):
        raise SettingsError("voice.driver: höchstens 30 Buchstaben, Ziffern, Leerzeichen, Bindestriche oder Punkte")
    v["driver"] = " ".join(v["driver"].split())
    v["rate"] = _int(v["rate"], "voice.rate", -10, 10)
    v["volume"] = _int(v["volume"], "voice.volume", 0, 100)
    if not isinstance(v["callouts"], list) or any(c not in CALLOUT_KINDS for c in v["callouts"]):
        raise SettingsError(f"voice.callouts: Liste aus {', '.join(CALLOUT_KINDS)}")
    v["callouts"] = [c for c in CALLOUT_KINDS if c in v["callouts"] and c != "corners"]  # sortiert, ohne Doppelte

    for key in DEFAULTS["app"]:
        if not isinstance(result["app"][key], bool):
            raise SettingsError(f"app.{key}: true/false erwartet")

    d = result["display"]
    if d["lang"] not in ("", "de", "en"):
        raise SettingsError("display.lang: de, en oder leer")
    if d["theme"] not in ("", "light", "dark"):
        raise SettingsError("display.theme: light, dark oder leer")
    if not isinstance(d["flipped"], bool):
        raise SettingsError("display.flipped: true/false erwartet")
    if not isinstance(d["demo_scenario"], str) or len(d["demo_scenario"]) > 40:
        raise SettingsError("display.demo_scenario: ungültig")
    if d["demo_track"] is not None and (not isinstance(d["demo_track"], str) or len(d["demo_track"]) > 200):
        raise SettingsError("display.demo_track: ungültig")

    a = result["alerts"]
    for key in SITUATIONS:
        if not isinstance(a[key], bool):
            raise SettingsError(f"alerts.{key}: true/false erwartet")
    a["penalty_s"] = _int(a["penalty_s"], "alerts.penalty_s", 3, 120)
    a["fuel_laps"] = round(_float(a["fuel_laps"], "alerts.fuel_laps", 0.5, 10.0), 1)
    a["limit_left"] = _int(a["limit_left"], "alerts.limit_left", 1, 50)

    for section in ("spotter", "flags", "damage", "progress"):
        for key, default in DEFAULTS[section].items():
            if isinstance(default, bool) and not isinstance(result[section][key], bool):
                raise SettingsError(f"{section}.{key}: true/false erwartet")
    result["spotter"]["repeat_s"] = _int(result["spotter"]["repeat_s"], "spotter.repeat_s", 0, 60)
    for key, top in (("water_max", 200), ("oil_max", 250), ("repeat_s", 3600)):
        result["damage"][key] = _int(result["damage"][key], f"damage.{key}", 0, top)
    for key, top in (("minutes", 1440), ("laps", 999)):
        values = result["progress"][key]
        if not isinstance(values, list) or len(values) > 12:
            raise SettingsError(f"progress.{key}: Liste mit höchstens 12 Zahlen erwartet")
        result["progress"][key] = sorted({_int(x, f"progress.{key}", 1, top) for x in values}, reverse=True)

    cm = result["commands"]
    for key in ("auto_fuel", "ffb_at_start"):
        if not isinstance(cm[key], bool):
            raise SettingsError(f"commands.{key}: true/false erwartet")
    if not isinstance(cm["microphone"], str) or len(cm["microphone"]) > 100:
        raise SettingsError("commands.microphone: höchstens 100 Zeichen")

    fr = result["friend"]
    if not isinstance(fr["name"], str) or len(fr["name"]) > 60 or any(not c.isalnum() and c not in " -'’." for c in fr["name"]):
        raise SettingsError("friend.name: höchstens 60 Buchstaben, Ziffern, Leerzeichen, Bindestriche oder Punkte")
    fr["name"] = " ".join(fr["name"].split())
    if not isinstance(fr["team"], str) or len(fr["team"]) > 64:
        raise SettingsError("friend.team: höchstens 64 Zeichen")
    if not isinstance(fr["members"], list) or len(fr["members"]) > 60 or not all(isinstance(m, str) for m in fr["members"]):
        raise SettingsError("friend.members: höchstens 60 Namen erwartet")
    fr["members"] = [m for m in (" ".join(m.split()) for m in fr["members"]) if m and len(m) <= 60]

    st = result["stints"]
    if not isinstance(st["enabled"], bool):
        raise SettingsError("stints.enabled: true/false erwartet")
    if not isinstance(st["drivers"], list) or len(st["drivers"]) > 16 or not all(isinstance(d, str) and len(d) <= 60 for d in st["drivers"]):
        raise SettingsError("stints.drivers: höchstens 16 Namen")
    st["drivers"] = [" ".join(d.split()) for d in st["drivers"] if d.strip()]
    if not isinstance(st["me"], str) or len(st["me"]) > 60:
        raise SettingsError("stints.me: höchstens 60 Zeichen")
    if not isinstance(st["start_time"], str) or (st["start_time"] and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", st["start_time"])):
        raise SettingsError("stints.start_time: Uhrzeit wie 20:00")
    for key, low, high in (("race_minutes", 0, 2880), ("stint_minutes", 0, 600), ("window_laps", 0, 20), ("mandatory_stops", 0, 30)):
        if not isinstance(st[key], int) or isinstance(st[key], bool) or not low <= st[key] <= high:
            raise SettingsError(f"stints.{key}: ganze Zahl von {low} bis {high}")
    if not isinstance(st["change_minutes"], list) or len(st["change_minutes"]) > 30 or not all(
            isinstance(m, (int, float)) and 0 < m <= 2880 for m in st["change_minutes"]):
        raise SettingsError("stints.change_minutes: Minuten von 1 bis 2880")

    dc = result["discord"]
    for key in ("enabled", "display"):
        if not isinstance(dc[key], bool):
            raise SettingsError(f"discord.{key}: true/false erwartet")
    if not isinstance(dc["client_id"], str) or not re.fullmatch(r"([0-9]{15,25})?", dc["client_id"]):
        raise SettingsError("Discord Client-ID: 15 bis 25 Ziffern")
    if not isinstance(dc["client_secret"], str) or not re.fullmatch(r"[\x21-\x7e]{0,200}", dc["client_secret"]):
        raise SettingsError("Discord Client-Secret: ungültig")

    e = result["engineer"]
    e["sectors"] = _int(e["sectors"], "engineer.sectors", 1, 20)
    e["min_corner_loss"] = round(_float(e["min_corner_loss"], "engineer.min_corner_loss", 0.01, 2.0), 3)
    if e["corner_timing"] not in ("before", "after"):
        raise SettingsError("engineer.corner_timing: before oder after")
    e["corner_tips"] = _int(e["corner_tips"], "engineer.corner_tips", 1, 5)
    if not isinstance(e["brake_feedback"], bool):
        raise SettingsError("engineer.brake_feedback: true/false erwartet")
    if e["brake_cue"] not in ("voice", "tone", "off"):
        raise SettingsError("engineer.brake_cue: voice, tone oder off")
    e["brake_lead"] = round(_float(e["brake_lead"], "engineer.brake_lead", 0.0, 1.5), 2)
    e["traffic_gap"] = round(_float(e["traffic_gap"], "engineer.traffic_gap", 0.0, 10.0), 1)
    if e["contact_comments"] not in ("dry", "strong"):
        raise SettingsError("engineer.contact_comments: dry oder strong")
    texts = e["contact_texts"]
    if not isinstance(texts, list) or not all(isinstance(x, str) for x in texts):
        raise SettingsError("engineer.contact_texts: Liste von Texten erwartet")
    e["contact_texts"] = texts = list(dict.fromkeys(t for x in texts if (t := " ".join(x.split()))))
    if len(texts) > MAX_CONTACT_TEXTS or any(len(x) > MAX_CONTACT_TEXT for x in texts):
        raise SettingsError(f"Eigene Texte nach Kontakten: höchstens {MAX_CONTACT_TEXTS} Zeilen mit je {MAX_CONTACT_TEXT} Zeichen")
    for key in ("penalty_at", "penalty_every"):
        e[key] = _int(e[key], f"engineer.{key}", 0, 999)
    if e["penalty_kind"] not in PENALTY_KINDS:
        raise SettingsError(f"engineer.penalty_kind: {', '.join(PENALTY_KINDS)}")
    for key in ACTIONS.values():
        if not valid_binding(e[key]):
            raise SettingsError(f"engineer.{key}: ungültiger Knopf")

    m = result["mode"]
    if m["active"] not in MODES:
        raise SettingsError(f"mode.active: {', '.join(MODES)}")
    for key in ("race_callouts", "coaching_callouts"):
        if not isinstance(m[key], list) or any(c not in CALLOUT_KINDS for c in m[key]):
            raise SettingsError(f"mode.{key}: Liste aus {', '.join(CALLOUT_KINDS)}")
        m[key] = [c for c in CALLOUT_KINDS if c in m[key]]
    m["coaching_callouts"] = [c for c in m["coaching_callouts"] if c != "corners"]  # sind dort immer an

    m["callouts_version"] = _int(m["callouts_version"], "mode.callouts_version", 0, 1000)

    g = result["garage61"]
    if not isinstance(g["token"], str) or len(g["token"]) > 512 or any(c.isspace() for c in g["token"]):
        raise SettingsError("garage61.token: ungültiger Token")
    if g["reference"] not in REFERENCES:
        raise SettingsError(f"garage61.reference: {', '.join(REFERENCES)}")
    if g["drivers"] not in ("me", "team", "visible"):
        raise SettingsError("garage61.drivers: me, team oder visible")
    if not isinstance(g["team"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,80}", g["team"]):
        raise SettingsError("garage61.team: ungültiger Team-Slug")
    if g["drivers"] == "team" and not g["team"]:
        raise SettingsError("garage61.team: bitte ein Team wählen")
    if not isinstance(g["lap_id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,64}", g["lap_id"]):
        raise SettingsError("garage61.lap_id: ungültige Runden-ID")
    g["lap_time"] = _float(g["lap_time"], "garage61.lap_time", 0.0, 3600.0)
    if not isinstance(g["lap_driver"], str) or len(g["lap_driver"]) > 120:
        raise SettingsError("garage61.lap_driver: ungültig")
    g["lap_car"] = _int(g["lap_car"], "garage61.lap_car", 0, 10**9)
    g["lap_track"] = _int(g["lap_track"], "garage61.lap_track", 0, 10**9)
    if g["lap_id"] and g["lap_time"] <= 0:
        raise SettingsError("garage61.lap_time: fehlt für die gewählte Runde")
    if not g["lap_id"]:
        g.update(lap_time=0.0, lap_driver="", lap_car=0, lap_track=0)
    return result


def _migrate(raw) -> None:
    """Ansagen, die es beim Speichern noch nicht gab, sind sonst abgewählt statt neu."""
    if not isinstance(raw, dict) or any(not isinstance(v, dict) for v in raw.values()):
        return  # lehnt validate() ab
    version = raw.get("mode", {}).get("callouts_version", 0)
    if version == 0:
        for section, key in (("voice", "callouts"), ("mode", "coaching_callouts"), ("mode", "race_callouts")):
            kinds = raw.get(section, {}).get(key)
            if isinstance(kinds, list) and "weather" not in kinds:
                kinds.append("weather")
    if version in (0, 1):
        kinds = raw.setdefault("mode", {}).get("race_callouts")
        if isinstance(kinds, list) and "traffic" not in kinds:
            kinds.append("traffic")
    if version in (0, 1, 2):  # früher ein gemeinsamer Schalter für alle Modi
        engineer = raw.get("engineer", {})
        if engineer.get("contact_comments") in ("dry", "strong"):
            for section, key in (("voice", "callouts"), ("mode", "coaching_callouts"), ("mode", "race_callouts")):
                kinds = raw.setdefault(section, {}).setdefault(key, list(DEFAULTS[section][key]))
                if isinstance(kinds, list) and "contact" not in kinds:
                    kinds.append("contact")
        elif engineer.get("contact_comments") == "off":
            engineer["contact_comments"] = "dry"
    if version in (0, 1, 2, 3):
        mode = raw.setdefault("mode", {})
        kinds = mode.get("race_callouts")
        if isinstance(kinds, list) and "pit" not in kinds:
            kinds.append("pit")
    if version in (0, 1, 2, 3, 4):
        for section, key in (("voice", "callouts"), ("mode", "coaching_callouts"), ("mode", "race_callouts")):
            kinds = raw.get(section, {}).get(key)
            if isinstance(kinds, list):
                new = ["spotter", "flags", "damage"] + ["progress"] * (key == "race_callouts")
                kinds += [k for k in new if k not in kinds]
    if version in (0, 1, 2, 3, 4, 5):  # im Rennen ab Werk aus
        for section, key in (("voice", "callouts"), ("mode", "coaching_callouts")):
            kinds = raw.get(section, {}).get(key)
            if isinstance(kinds, list) and "discord" not in kinds:
                kinds.append("discord")
    if version in (0, 1, 2, 3, 4, 5, 6):  # ohne eingestellten Namen bleibt es still
        for section, key in (("voice", "callouts"), ("mode", "coaching_callouts"), ("mode", "race_callouts")):
            kinds = raw.get(section, {}).get(key)
            if isinstance(kinds, list) and "friend" not in kinds:
                kinds.append("friend")
        raw.setdefault("mode", {})["callouts_version"] = 7


class SettingsStore:
    """Hält die aktuellen Einstellungen, speichert sie und benachrichtigt Abonnenten."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._listeners: list[Callable[[dict, dict], None]] = []
        self._data = self._load()

    def _load(self) -> dict:
        if self.path is None or not self.path.is_file():
            return copy.deepcopy(DEFAULTS)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            _migrate(raw)
            return validate(raw)
        except (OSError, json.JSONDecodeError, SettingsError) as exc:
            print(f"Einstellungen in {self.path} ungültig ({exc}) – verwende Standardwerte.")
            return copy.deepcopy(DEFAULTS)

    def get(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, changes: dict, persist: bool = True) -> dict:
        """Änderungen prüfen, übernehmen, speichern und Abonnenten informieren."""
        with self._lock:
            old = self._data
            new = validate(changes, old)
            self._data = new
            if persist:
                self._save(new)
            listeners = list(self._listeners)
        for fn in listeners:
            fn(copy.deepcopy(old), copy.deepcopy(new))
        return copy.deepcopy(new)

    def subscribe(self, fn: Callable[[dict, dict], None]) -> None:
        self._listeners.append(fn)

    def unsubscribe(self, fn: Callable[[dict, dict], None]) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _save(self, data: dict) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)
