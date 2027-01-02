"""Einstellungen: Datenmodell, Prüfung, Speichern als JSON und Benachrichtigung bei Änderungen."""

from __future__ import annotations

import copy
import json
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from myraceengineer import asetek
from myraceengineer.alerts import RACE_ONLY, SITUATIONS
from myraceengineer.buttons import ACTIONS, valid_binding
from myraceengineer.files import write_text
from myraceengineer.friends import slug
from myraceengineer.migrations import VERSION, migrate
from myraceengineer.penalties import KINDS as PENALTY_KINDS
from myraceengineer.setup_advice import LEVERS
from myraceengineer.understanding import INTENTS, content
from myraceengineer.watchers.damage import OPTIONS as DAMAGE_OPTIONS
from myraceengineer.watchers.flags import OPTIONS as FLAG_OPTIONS

MAX_CONTACT_TEXTS = 20
MAX_CONTACT_TEXT = 200  # Zeichen
MAX_FRIENDS = 60
MAX_FRIEND_NAME = 60  # Zeichen
MAX_NICKNAME = 30
MAX_TEAMS = 20
MAX_TEAM_NAME = 40
MAX_STINTS = 40
MAX_PATH = 500  # Zeichen
MAX_PATTERNS = 50
MAX_STOP_CARS = 200
CALLOUT_KINDS = ("sectors", "laps", "corners", "fuel", "incidents", "contact", "gaps", "traffic", "pit", "briefing", "weather",
                 "spotter", "flags", "damage", "progress", "discord", "friends", "rejoin", "asetek", "session", "start", "stints", "team", "setup")
MODE_NAMES = {"training": "Training", "qualifying": "Qualifying", "race": "Rennen", "coaching": "Coaching"}  # für die Konsole
# Referenz für Live-Delta und Kurven-Tipps: Session-Bestzeit, persönliche Bestzeit aller Sessions, Garage61
REFERENCES = ("own", "alltime", "garage61")


def effective_mode(session_type: str | None, coaching: bool = False) -> str:
    """Rennen oder Qualifying, wenn iRacing eine solche Session meldet, sonst Training, auf Wunsch mit Coaching."""
    kind = (session_type or "").lower()  # "Practice", "Lone Qualify", "Open Qualify", "Race", ...
    return "race" if "race" in kind else "qualifying" if "qual" in kind else "coaching" if coaching else "training"

DEFAULTS: dict = {  # in der Datei steht davor noch "version", siehe migrations.py
    "mode": {
        "coaching": False,  # Kurven-Tipps im Training; Qualifying und Rennen erkennt die App selbst, siehe effective_mode()
    },
    "callouts": {  # welche Ansagen in welchem Modus kommen
        "training": ["sectors", "laps", "incidents", "gaps", "weather", "spotter", "flags", "damage", "discord", "friends", "rejoin", "asetek", "session", "team", "setup"],
        "qualifying": ["sectors", "laps", "incidents", "gaps", "weather", "spotter", "flags", "damage", "friends", "rejoin", "asetek", "session", "team"],
        # Im Rennen ist die Referenz immer die eigene Bestzeit (kein Garage61)
        "race": ["laps", "fuel", "incidents", "gaps", "traffic", "pit", "briefing", "weather",
                 "spotter", "flags", "damage", "progress", "friends", "rejoin", "asetek", "session", "start", "stints", "team"],
        # Kurven-Tipps zur Referenz kommen im Coaching immer dazu
        "coaching": ["laps", "incidents", "gaps", "weather", "spotter", "flags", "damage", "discord", "friends", "rejoin", "asetek", "session", "team", "setup"],
    },
    "profile": {  # wer du bist; iRacing füllt leere Felder, siehe profile.py
        "name": "",  # voller Name wie in iRacing
        "iracing_id": 0,  # 0 = noch unbekannt
    },
    "voice": {
        "enabled": True,
        "engineer_name": "Thorsten",  # so nennt er sich auf „Wie heißt du?“; leer = ohne Namen
        "driver": "",  # so spricht der Renningenieur dich an; leer = ohne Namen
        "lang": "de",
        "name": "",  # leer = erste Stimme passend zur Sprache
        "rate": 1,
        "volume": 100,
        "radio": True,  # Funkeffekt, nur bei Piper-Stimmen
        "varied": True,  # Ansagen abwechselnd formulieren
    },
    "engineer": {
        "sectors": 3,
        "min_corner_loss": 0.1,  # s
        "corner_timing": "before",  # Kurven-Tipps: "before" = vor der Kurve, "after" = nach der Runde
        "corner_tips": 2,  # höchstens so viele Kurven-Tipps pro Runde
        "brake_cue": "voice",  # Signal am Bremspunkt der Referenz, nur im Coaching: "voice", "tone" oder "off"
        "brake_lead": 0.3,  # s, so viel früher kommt es (Reaktionszeit)
        "brake_feedback": True,  # nach der Kurve: richtig, zu viel oder zu wenig gebremst (Coaching)
        "gear_feedback": True,  # nach der Kurve: der Gang der Referenz, wenn es ein anderer war (Coaching)
        "straight_feedback": True,  # nach einer längeren Geraden: wie viel schneller oder langsamer als in der Runde davor (Coaching)
        "straight_min_diff": 3,  # km/h, darunter bleibt es still
        "debrief": True,  # beim Aussteigen im Coaching: was besser wurde und wo noch am meisten Zeit liegt
        "corner_names": False,  # vor jeder Kurve ihren Namen ansagen; auch der Knopf corner_name_button schaltet das um
        "ask_button": "",  # Knopf/Taste: Ansage für die nächste Kurve abfragen (siehe buttons.py)
        "corner_name_button": "",  # ebenso: Kurvennamen ansagen, an und aus
        "coaching_button": "",  # ebenso: Coaching an und aus
        "practise_button": "",  # ebenso: die gerade gefahrene Kurve üben (Coaching), beim nächsten Druck wieder alle
        "ahead_button": "",  # ebenso: wer in der Wertung vor mir ist, mit Abstand
        "behind_button": "",  # ebenso: wer hinter mir ist
        "quiet_button": "",  # ebenso: Funkstille an und aus
        "pit_orders": False,  # den Boxenstopp per Knopf und Sprechtaste bestellen; das ändert das Boxenmenü in iRacing
        "tyres_button": "",  # ebenso: vier Reifen für den nächsten Stopp bestellen
        "no_tyres_button": "",  # ebenso: Reifen abbestellen
        "refuel_button": "",  # ebenso: so viel tanken, wie bis ins Ziel fehlt
        "no_fuel_button": "",  # ebenso: Tanken abbestellen
        "tearoff_button": "",  # ebenso: neue Scheibe, an und aus
        "fast_repair_button": "",  # ebenso: Schnellreparatur, an und aus
        "no_service_button": "",  # ebenso: alles abbestellen
        "talk_button": "",  # Sprechtaste der Spracheingabe, gilt solange sie gehalten wird
        "traffic_gap": 3.0,  # s: so nah werden Überrundende, Überrundete und andere Klassen gemeldet; 0 = aus
        "contact_comments": "dry",  # Ton der Ansage "contact" nach klaren Kontakten: "dry" (trocken) oder "strong" (deftig)
        "contact_texts": [],  # eigene Texte, wenn dich jemand getroffen hat; {nummer} und {name} = der andere
        "penalty_at": 0,  # Strafe ab so vielen Incidents; 0 = Grenzen aus iRacing
        "penalty_every": 0,  # danach alle so viele Incidents wieder eine; 0 = nur einmal
        "penalty_kind": "drive_through",  # oder "stop_go"
        "muted": [],  # Ansagearten, die in allen Modi aus sind; die Auswahl je Modus in "callouts" bleibt dabei erhalten
    },
    "garage61": {
        "token": "",  # persönlicher Zugangstoken; wird nie vollständig an den Browser geschickt
        "reference": "own",  # "own" = Session-Bestzeit, "alltime" = persönliche Bestzeit, "garage61"
        "fair": True,  # Temperatur, Sprit und Nässe der Referenz berücksichtigen, siehe conditions.py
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
    "update_check": True,  # auf GitHub nach einer neueren Version sehen (updates.py)
    "update_voice": True,  # und sie einmal je Start ansagen, nie während einer Session
    "storage_gb": 5,  # GB, ab dieser Menge an Aufzeichnungen Bescheid geben, siehe housekeeping.py; 0 = nie
    "storage_notice": True,  # Hinweis auf der Live-Seite und in der Titelleiste
    "storage_voice": True,  # und einmal nach dem Start ansagen, nie während einer Session
    "storage_cleanup": False,  # dann beim Start die ältesten Sessions löschen
}

DEFAULTS["display"] = {  # Dashboard, für alle Browser gemeinsam
    "lang": "",  # Sprache der Oberfläche: "de", "en" oder leer = wie im Browser
    "theme": "",  # "light", "dark" oder leer = wie im System
    "flipped": False,  # Live-Ansicht: Wichtiges unten
    "demo_scenario": "race",  # Ablauf der Demo, siehe demo.py
    "demo_track": None,  # Strecke der Demo; "" = erfundene, None = zuletzt gefahrene
}

DEFAULTS["alerts"] = {  # Warnband der Live-Ansicht, siehe alerts.py
    # Meldungen je Modus; Strafen und Überrundungen gibt es nur im Rennen (im Coaching, wenn du eines damit fährst)
    "training": [k for k in SITUATIONS if k not in RACE_ONLY],
    "qualifying": [k for k in SITUATIONS if k not in RACE_ONLY],
    "race": list(SITUATIONS),
    "coaching": list(SITUATIONS),
    "penalty_s": 15,  # s, so lange steht eine Strafe da
    "fuel_laps": 2.5,  # Sprit für weniger Runden
    "limit_left": 5,  # so viele Incidents vor der Strafgrenze
}

DEFAULTS["spotter"] = {  # siehe watchers/spotter.py
    "clear": True,  # auch ansagen, wenn wieder frei ist
    "repeat_s": 5,  # s: "Immer noch links", solange jemand neben dir bleibt; 0 = aus
    "display": True,  # farbiger Balken am Rand der Live-Ansicht
}

DEFAULTS["flags"] = {  # Ansage und Warnband, siehe watchers/flags.py
    **dict.fromkeys(FLAG_OPTIONS, True),
    "distance": True,  # bei Gelb die Entfernung zur Gefahrenstelle, siehe watchers/hazard.py
}

DEFAULTS["damage"] = {  # siehe watchers/damage.py
    **dict.fromkeys(DAMAGE_OPTIONS, True),
    "water_max": 0,  # °C, ab hier warnen; 0 = nur die Warnung des Autos
    "oil_max": 0,
    "repeat_s": 120,  # s, so oft wiederholen, solange es zu heiß ist; 0 = nur einmal
}

DEFAULTS["progress"] = {  # nur im Rennen, siehe watchers/progress.py
    "minutes": [30, 15, 10, 5, 2],  # Restzeiten, die angesagt werden
    "laps": [10, 5, 3, 2],  # ebenso Restrunden (in Rennen über eine feste Rundenzahl)
    "half": True,
    "position": True,  # Platz gewonnen oder verloren
    "summary": True,  # im Ziel: Platz, beste Runde, Incidents
}

DEFAULTS["briefing"] = {  # Teile der Ansage in der Startaufstellung, siehe briefing.py
    "position": True,
    "neighbours": True,  # wer vor und hinter dir steht
    "fuel": True,
    "fuel_laps": True,  # für wie viele Runden er reicht
    "fuel_finish": True,  # reicht er bis ins Ziel, sonst die fehlenden Liter
    "quali_fuel": True,  # Warnung: gleich viel im Tank wie im Qualifying
    "race": True,  # Renndauer und Runden
    "temps": True,
    "weather": True,  # und ob die Reifen passen
    "aids": True,  # Bremsbalance, Traktionskontrolle, ABS
}

DEFAULTS["start"] = {  # vor dem Rennstart und zum Safety-Car, siehe watchers/start.py
    "seconds": [60, 30],  # Restzeiten in der Startaufstellung, die angesagt werden
    "ready": True,  # "Mach dich bereit", kurz vor Grün
    "formation": True,  # die Einführungsrunde beginnt gleich
    "pace_speed": True,  # wie schnell es fährt
    "pace_car": True,  # das Safety-Car kommt bei Gelb auf die Strecke und fährt in die Box
    "display": True,  # Restzeit anstelle des Deltas
}

DEFAULTS["stints"] = {  # Stintplan für lange Rennen, siehe watchers/stints.py
    "enabled": False,
    "name": "",  # für das Event, z. B. "24 h Spa"
    "for_team": "",  # Team, dem der Plan gehört; setzt validate()
    "drivers": [],  # iRacing-Namen in der Reihenfolge der Stints, danach von vorn; zweimal hintereinander = Doppelstint
    "stint_by": "time",  # "time" = stint_minutes, "fuel" = bis der Tank leer ist (stint_minutes als Schätzung, bis der Verbrauch bekannt ist)
    "stint_minutes": 60,
    "change_minutes": [],  # feste Wechsel in Minuten seit dem Start, statt gleich langer Stints
    "rows": [],  # selbst bearbeitete Tabelle: {"driver", "minutes"} je Stint, 0 Minuten = bis der Tank leer ist; leer = Plan berechnen
    "stops": 0,  # Pflichtstopps; gibt es weniger Fahrerwechsel, kommen Stopps dazu
    "window_laps": 2,  # so viele Runden vor der letzten Runde kommt die erste Erinnerung
    "event_id": 0,  # nur für dieses iRacing-Event (SubSessionID oder SessionID) oder diese Liga (LeagueID); 0 = für jedes Rennen
    "start_time": "",  # Rennstart als HH:MM Ortszeit, nur für die Uhrzeiten in der Tabelle; leer = Zeit seit dem Start
    "race_minutes": 0,  # Rennlänge für die Vorschau; im Rennen zählt die von iRacing
    # Stand für den Abgleich im Team, setzt die App selbst (stintfile.py, teamlink.py)
    "changed": 0,  # letzte Änderung am Plan in ms seit 1970; 0 = noch nie
    "changed_by": "",  # wer ihn geändert hat; leer = du
    "team": "",  # mit diesem Team abgeglichen
}

MAX_PHRASES = 20  # eigene je Eingabe und Sprache
DEFAULTS["listen"] = {  # Spracheingabe, siehe listening.py
    "enabled": False,
    "microphone": "",  # Kennung aus voice/microphone.py; leer = Standardmikrofon
    "tones": True,  # Signalton, sobald das Mikrofon offen ist und wenn nichts verstanden wurde
    "phrases": {"de": {}, "en": {}},  # eigene Wörter und Wendungen je Absicht aus understanding.INTENTS, von der Entwickler-Seite
    "mute_discord": False,  # in Discord stumm, solange die Sprechtaste gehalten wird; braucht dort eine weitere Zustimmung
}
DEFAULTS["discord"] = {  # Sprachkanal des lokalen Discord-Clients, siehe discord.py
    "enabled": False,
    "client_id": "",  # eigene Anwendung aus dem Discord-Entwicklerportal
    "client_secret": "",
    "display": True,  # Zeile in der Live-Ansicht
}

DEFAULTS["team"] = {  # Renndaten und Stintplan im Team über einen MQTT-Broker, siehe teamlink.py
    "enabled": False,
    "host": "",
    "port": 8883,  # verschlüsselt; nur auf diesem Rechner (localhost) geht es ohne
    "user": "",
    "password": "",
    "name": "",  # bei allen im Team gleich; mit einem aktiven Team setzt ihn validate()
}

DEFAULTS["asetek"] = {  # Force-Feedback-Preset der Wheelbase, siehe asetek.py
    "enabled": False,
    "presets": dict.fromkeys(asetek.KINDS, ""),  # Fahrzeugart -> Name des Presets in RaceHub
    "cars": {},  # Autoname -> Preset, geht vor
    "loaded": "",  # zuletzt vom Fahrer als geladen bestätigt
}

DEFAULTS["maira"] = {  # Stärke und Clipping aus MAIRA in der Live-Ansicht, nur gelesen, siehe maira.py
    "enabled": False,
}

DEFAULTS["setups"] = {  # Setup-Ordner mit einem zweiten Ordner gleich halten, siehe setupsync.py
    "enabled": False,
    "folder": "",  # etwa ein Ordner aus Google Drive oder von einem NAS; eingebunden wird er außerhalb der App
    "iracing": "",  # Setup-Ordner von iRacing; leer = der übliche unter "Dokumente"
    "only": [],  # nur Setups, auf die eines dieser Muster passt, z. B. "bmwm4gt3" oder "*spa*"; leer = alle
    "skip": [],  # diese nicht, geht vor
    "stops": {},  # Auto -> {Schritt des Setup-Assistenten: Wert am Anschlag}, vom Nutzer gemeldet
}

DEFAULTS["friends"] = {  # siehe friends.py
    "teams": [],  # selbst angelegte Teams (Namen); wer dazugehört, steht je Freund in "teams"
    "list": [],  # {"nickname" (leer = Vorname), "iracing_name", "iracing_id" (0 = unbekannt), "garage61" (Kennung, Slug), "discord" (Name), "discord_id" ("" = unbekannt), "team", "teams" (Namen, nur mit "team"), "callouts" (Ansagen): gehört zu deinem Team}
}

DEFAULTS["teams"] = {  # siehe teams.py; nach "friends", weil _salvage() die Bereiche der Reihe nach prüft
    "active": "",  # aus friends.teams: Sein Plan steht in "stints", mit ihm verbindet sich die App
    "plans": {},  # Name -> Stintplan der anderen Teams, aufgebaut wie "stints"
}

SECRET_FIELDS = {("garage61", "token"), ("discord", "client_secret"), ("team", "password")}


def callouts_for(mode: str, settings: dict) -> list[str]:
    """Ansagen im jeweiligen Modus, ohne die ganz ausgeschalteten. Tipps zur Referenz gehören zum Coaching."""
    kinds = [*settings["callouts"][mode], *(["corners"] if mode == "coaching" else [])]
    return [k for k in kinds if k not in settings["engineer"]["muted"]]


def public_view(settings: dict) -> dict:
    """Einstellungen für den Browser: Geheimnisse maskiert."""
    view = copy.deepcopy(settings)
    for section, key in SECRET_FIELDS:
        value = view[section][key]
        view[section][key] = ""
        view[section][f"{key}_set"] = bool(value)
        view[section][f"{key}_hint"] = f"…{value[-4:]}" if len(value) >= 8 and key != "password" else ""  # ein Passwort ist oft kurz
    return view


class SettingsError(ValueError):
    pass


def _int(value, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value % 1 != 0:  # auch unendlich und nan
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


def _bools(values: dict, section: str, keys: Iterable[str]) -> None:
    for key in keys:
        if not isinstance(values[key], bool):
            raise SettingsError(f"{section}.{key}: true/false erwartet")


def _switches(section: str) -> list[str]:
    """Alle Schalter eines Bereichs, erkennbar am Standardwert."""
    return [key for key, default in DEFAULTS[section].items() if isinstance(default, bool)]


FRIEND_KEYS = {"nickname", "iracing_name", "iracing_id", "garage61", "discord", "discord_id", "team", "teams", "callouts"}


def _teams(names, what: str) -> list[str]:
    if not isinstance(names, list) or len(names) > MAX_TEAMS or not all(isinstance(n, str) and len(n) <= MAX_TEAM_NAME and n.isprintable() for n in names):
        raise SettingsError(f"{what}: höchstens {MAX_TEAMS} Namen mit {MAX_TEAM_NAME} druckbaren Zeichen erwartet")
    result: dict[str, str] = {}
    for name in (" ".join(n.split()) for n in names):
        if name:
            result.setdefault(name.casefold(), name)
    return list(result.values())


def _friends(entries) -> list[dict]:
    """Freundesliste prüfen; je Eintrag genügt der Name oder die ID."""
    if not isinstance(entries, list) or len(entries) > MAX_FRIENDS:
        raise SettingsError(f"Freunde: Liste mit höchstens {MAX_FRIENDS} Einträgen erwartet")
    result, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or not entry.keys() <= FRIEND_KEYS:
            raise SettingsError("Freunde: je Eintrag nickname, iracing_name, iracing_id, garage61, discord, discord_id, team, teams und callouts erwartet")
        name, team = entry.get("iracing_name", ""), entry.get("team", False)
        nickname, discord = entry.get("nickname", ""), entry.get("discord", "")
        for label, text, limit in (("Name", name, MAX_FRIEND_NAME), ("Rufname", nickname, MAX_NICKNAME), ("Discord-Name", discord, MAX_FRIEND_NAME)):
            if not isinstance(text, str) or len(text) > limit or not text.isprintable():
                raise SettingsError(f"Freunde: {label} mit höchstens {limit} druckbaren Zeichen erwartet")
        if not isinstance(team, bool):
            raise SettingsError("Freunde: team: true/false erwartet")
        callouts = entry.get("callouts", True)
        if not isinstance(callouts, bool):
            raise SettingsError("Freunde: callouts: true/false erwartet")
        slug = entry.get("garage61", "")
        if not isinstance(slug, str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,64}", slug):
            raise SettingsError("Freunde: ungültige Garage61-Kennung")
        discord_id = entry.get("discord_id", "")
        if not isinstance(discord_id, str) or not re.fullmatch(r"[0-9]{0,20}", discord_id):
            raise SettingsError("Freunde: ungültige Discord-ID")
        name, uid = " ".join(name.split()), _int(entry.get("iracing_id", 0), f"Freunde: iRacing-ID von {name or '?'}", 0, 10**9)
        if not name and not uid:
            raise SettingsError(f"Freunde: iRacing-Name oder iRacing-ID fehlt{f' bei {nickname}' if nickname else ''}")
        key = uid or name.casefold()  # Namensvettern mit verschiedenen IDs sind erlaubt
        if key in seen:
            raise SettingsError(f"Freunde: {name or uid} steht doppelt in der Liste")
        seen.add(key)
        result.append({"nickname": " ".join(nickname.split()), "iracing_name": name, "iracing_id": uid,
                       "garage61": slug, "discord": " ".join(discord.split()), "discord_id": discord_id if discord.strip() else "", "team": team,
                       "teams": _teams(entry.get("teams", []), "Freunde: teams") if team else [], "callouts": callouts})
    return result


def _asetek(a: dict) -> dict:
    def name(value, what: str, top: int = asetek.MAX_NAME) -> str:
        if not isinstance(value, str) or len(value.strip()) > top or not value.isprintable():
            raise SettingsError(f"Asetek, {what}: Text mit höchstens {top} Zeichen erwartet")
        return value.strip()

    if not isinstance(a["enabled"], bool):
        raise SettingsError("asetek.enabled: true/false erwartet")
    if not isinstance(a["presets"], dict) or not a["presets"].keys() <= set(asetek.KINDS):
        raise SettingsError("asetek.presets: unbekannte Fahrzeugart")
    if not isinstance(a["cars"], dict) or len(a["cars"]) > asetek.MAX_CARS:
        raise SettingsError(f"asetek.cars: höchstens {asetek.MAX_CARS} Autos")
    cars = {name(car, "Auto", 80): name(preset, "Preset") for car, preset in a["cars"].items()}
    return {**a, "loaded": name(a["loaded"], "geladenes Preset"),
            "presets": {kind: name(a["presets"].get(kind, ""), "Preset") for kind in asetek.KINDS},
            "cars": {car: preset for car, preset in cars.items() if car and preset}}


def _check_voice(v: dict) -> None:
    _bools(v, "voice", ("enabled", "radio", "varied"))
    if v["lang"] not in ("de", "en"):
        raise SettingsError("voice.lang: de oder en")
    if not isinstance(v["name"], str) or len(v["name"]) > 80 or any(c in v["name"] for c in "'\"`$;\r\n"):
        raise SettingsError("voice.name: ungültiger Stimmenname")
    for key in ("driver", "engineer_name"):
        if not isinstance(v[key], str) or len(v[key]) > 30 or any(not c.isalnum() and c not in " -'’." for c in v[key]):
            raise SettingsError(f"voice.{key}: höchstens 30 Buchstaben, Ziffern, Leerzeichen, Bindestriche oder Punkte")
        v[key] = " ".join(v[key].split())
    v["rate"] = _int(v["rate"], "voice.rate", -10, 10)
    v["volume"] = _int(v["volume"], "voice.volume", 0, 100)


def _check_callouts(c: dict) -> None:
    for mode, kinds in c.items():
        if not isinstance(kinds, list) or any(k not in CALLOUT_KINDS for k in kinds):
            raise SettingsError(f"callouts.{mode}: Liste aus {', '.join(CALLOUT_KINDS)}")
        # sortiert, ohne Doppelte; Kurven-Tipps kommen nur im Coaching von selbst und sind dort immer an
        c[mode] = [k for k in CALLOUT_KINDS if k in kinds and k != "corners"]


def _check_app(a: dict) -> None:
    _bools(a, "app", _switches("app"))
    a["storage_gb"] = _int(a["storage_gb"], "app.storage_gb", 0, 1000)


def _check_display(d: dict) -> None:
    if d["lang"] not in ("", "de", "en"):
        raise SettingsError("display.lang: de, en oder leer")
    if d["theme"] not in ("", "light", "dark"):
        raise SettingsError("display.theme: light, dark oder leer")
    _bools(d, "display", ("flipped",))
    if not isinstance(d["demo_scenario"], str) or len(d["demo_scenario"]) > 40:
        raise SettingsError("display.demo_scenario: ungültig")
    if d["demo_track"] is not None and (not isinstance(d["demo_track"], str) or len(d["demo_track"]) > 200):
        raise SettingsError("display.demo_track: ungültig")


def _check_alerts(a: dict) -> None:
    for mode in DEFAULTS["callouts"]:
        if not isinstance(a[mode], list) or any(k not in SITUATIONS for k in a[mode]):
            raise SettingsError(f"alerts.{mode}: Liste aus {', '.join(SITUATIONS)}")
        a[mode] = [k for k in SITUATIONS if k in a[mode] and (k not in RACE_ONLY or mode in ("race", "coaching"))]
    a["penalty_s"] = _int(a["penalty_s"], "alerts.penalty_s", 3, 120)
    a["fuel_laps"] = round(_float(a["fuel_laps"], "alerts.fuel_laps", 0.5, 10.0), 1)
    a["limit_left"] = _int(a["limit_left"], "alerts.limit_left", 1, 50)


def _check_spotter(s: dict) -> None:
    _bools(s, "spotter", _switches("spotter"))
    s["repeat_s"] = _int(s["repeat_s"], "spotter.repeat_s", 0, 60)


def _check_flags(f: dict) -> None:
    _bools(f, "flags", _switches("flags"))


def _check_damage(d: dict) -> None:
    _bools(d, "damage", _switches("damage"))
    for key, top in (("water_max", 200), ("oil_max", 250), ("repeat_s", 3600)):
        d[key] = _int(d[key], f"damage.{key}", 0, top)


def _check_progress(p: dict) -> None:
    _bools(p, "progress", _switches("progress"))
    for key, top in (("minutes", 1440), ("laps", 999)):
        values = p[key]
        if not isinstance(values, list) or len(values) > 12:
            raise SettingsError(f"progress.{key}: Liste mit höchstens 12 Zahlen erwartet")
        p[key] = sorted({_int(x, f"progress.{key}", 1, top) for x in values}, reverse=True)


def _check_briefing(b: dict) -> None:
    _bools(b, "briefing", DEFAULTS["briefing"])


def _check_start(s: dict) -> None:
    _bools(s, "start", _switches("start"))
    if not isinstance(s["seconds"], list) or len(s["seconds"]) > 6:
        raise SettingsError("start.seconds: Liste mit höchstens 6 Zahlen erwartet")
    s["seconds"] = sorted({_int(x, "start.seconds", 5, 600) for x in s["seconds"]}, reverse=True)


def _check_profile(p: dict) -> None:
    if not isinstance(p["name"], str) or len(p["name"]) > MAX_FRIEND_NAME or not p["name"].isprintable():
        raise SettingsError(f"profile.name: höchstens {MAX_FRIEND_NAME} druckbare Zeichen")
    p["name"] = " ".join(p["name"].split())
    p["iracing_id"] = _int(p["iracing_id"], "profile.iracing_id", 0, 10**9)


def _check_stints(s: dict) -> None:
    _bools(s, "stints", ("enabled",))
    names = s["drivers"]
    if not isinstance(names, list) or len(names) > MAX_STINTS or not all(isinstance(n, str) and len(n) <= MAX_FRIEND_NAME for n in names):
        raise SettingsError(f"stints.drivers: höchstens {MAX_STINTS} Namen mit {MAX_FRIEND_NAME} Zeichen erwartet")
    s["drivers"] = [clean for n in names if (clean := " ".join(n.split()))]
    rows = s["rows"]
    if not isinstance(rows, list) or len(rows) > MAX_STINTS or not all(isinstance(r, dict) and set(r) == {"driver", "minutes"} for r in rows):
        raise SettingsError(f"stints.rows: höchstens {MAX_STINTS} Stints mit driver und minutes erwartet")
    if not all(isinstance(r["driver"], str) and len(r["driver"]) <= MAX_FRIEND_NAME for r in rows):
        raise SettingsError(f"stints.rows: Name mit höchstens {MAX_FRIEND_NAME} Zeichen erwartet")
    s["rows"] = [{"driver": " ".join(r["driver"].split()), "minutes": _int(r["minutes"], "stints.rows", 0, 600)} for r in rows]
    if not isinstance(s["start_time"], str) or not re.fullmatch(r"(([01][0-9]|2[0-3]):[0-5][0-9])?", s["start_time"]):
        raise SettingsError("stints.start_time: Uhrzeit als HH:MM erwartet")
    for key in ("name", "for_team", "changed_by", "team"):
        if not isinstance(s[key], str) or len(s[key]) > MAX_FRIEND_NAME or not s[key].isprintable():
            raise SettingsError(f"stints.{key}: höchstens {MAX_FRIEND_NAME} druckbare Zeichen erwartet")
        s[key] = " ".join(s[key].split())
    if s["stint_by"] not in ("time", "fuel"):
        raise SettingsError("stints.stint_by: time oder fuel")
    if not isinstance(s["change_minutes"], list) or len(s["change_minutes"]) > MAX_STINTS:
        raise SettingsError(f"stints.change_minutes: Liste mit höchstens {MAX_STINTS} Zahlen erwartet")
    s["change_minutes"] = sorted({_int(x, "stints.change_minutes", 1, 2880) for x in s["change_minutes"]})
    for key, low, top in (("stint_minutes", 5, 600), ("stops", 0, MAX_STINTS), ("window_laps", 0, 10), ("race_minutes", 0, 2880), ("event_id", 0, 10**12), ("changed", 0, 10**14)):
        s[key] = _int(s[key], f"stints.{key}", low, top)


def _check_friends(f: dict) -> None:
    f["list"] = _friends(f["list"])
    f["teams"] = _teams([*_teams(f["teams"], "Teams"), *(name for friend in f["list"] for name in friend["teams"])], "Teams")  # benutzte gibt es immer
    spelled = {name.casefold(): name for name in f["teams"]}
    for friend in f["list"]:
        friend["teams"] = [spelled[name.casefold()] for name in friend["teams"]]


def _check_teams(t: dict) -> None:
    if not isinstance(t["active"], str) or not isinstance(t["plans"], dict):
        raise SettingsError("teams: active als Text und plans als Objekt erwartet")
    plans = {}
    for name, plan in t["plans"].items():
        if not isinstance(plan, dict) or not plan.keys() <= DEFAULTS["stints"].keys():
            raise SettingsError(f"teams.plans: ungültiger Stintplan für {name}")
        plans[name] = {**copy.deepcopy(DEFAULTS["stints"]), **plan}
        _check_stints(plans[name])
    t["plans"] = plans


def _link_teams(s: dict) -> None:
    """Nur Teams aus der Freundesliste zählen; das aktive bestimmt, wem der Plan gehört und wie es auf dem Broker heißt."""
    t, known = s["teams"], {name.casefold(): name for name in s["friends"]["teams"]}
    t["active"] = known.get(t["active"].casefold(), "")
    t["plans"] = {name: {**plan, "for_team": name} for key, plan in t["plans"].items() if (name := known.get(key.casefold())) and name != t["active"]}
    if t["active"]:
        s["stints"]["for_team"], s["team"]["name"] = t["active"], slug(t["active"])


def _check_asetek(a: dict) -> None:
    a.update(_asetek(a))


def _check_maira(m: dict) -> None:
    _bools(m, "maira", ("enabled",))


def _check_listen(x: dict) -> None:
    _bools(x, "listen", ("enabled", "tones", "mute_discord"))
    if not isinstance(x["microphone"], str) or len(x["microphone"]) > 200 or not (x["microphone"] == "" or x["microphone"].isprintable()):
        raise SettingsError("listen.microphone: ungültiges Mikrofon")
    phrases = x["phrases"]
    if not isinstance(phrases, dict) or set(phrases) != set(INTENTS) or not all(isinstance(own, dict) for own in phrases.values()):
        raise SettingsError("listen.phrases: für jede Sprache ein Objekt")
    for lang, own in phrases.items():
        for intent, items in own.items():
            if intent not in INTENTS[lang]:
                raise SettingsError(f"listen.phrases: unbekannte Eingabe {intent}")
            if (not isinstance(items, list) or len(items) > MAX_PHRASES
                    or not all(isinstance(p, str) and len(p) <= 60 and p.isprintable() and content(p, lang) for p in items)):
                raise SettingsError(f"listen.phrases: höchstens {MAX_PHRASES} Wendungen mit bis zu 60 Zeichen")


def setup_patterns(values: object) -> list[str]:
    """Muster für Setups bereinigen."""
    if not isinstance(values, list) or len(values) > MAX_PATTERNS or not all(isinstance(v, str) and len(v) <= MAX_PATH and v.isprintable() for v in values):
        raise SettingsError(f"Setup-Filter: höchstens {MAX_PATTERNS} Muster")
    return list(dict.fromkeys(p for v in values if (p := v.replace("\\", "/").strip(" /"))))


def _check_setups(s: dict) -> None:
    _bools(s, "setups", ("enabled",))
    for key in ("folder", "iracing"):
        if not isinstance(s[key], str):
            raise SettingsError(f"setups.{key}: Text erwartet")
        s[key] = s[key].strip(" ").strip('"').strip(" ")  # der Explorer kopiert Pfade mit Anführungszeichen
        if len(s[key]) > MAX_PATH or not s[key].isprintable():
            raise SettingsError(f"setups.{key}: ungültiger Pfad")
        if s[key] and not Path(s[key]).is_absolute():
            raise SettingsError("Setup-Ordner: bitte den vollständigen Pfad angeben, z. B. G:\\Meine Ablage\\Setups")
    for key in ("only", "skip"):
        s[key] = setup_patterns(s[key])
    s["stops"] = _setup_stops(s["stops"])


def _setup_stops(stops: object) -> dict[str, dict[str, str]]:
    """Anschläge bereinigen; Autos ohne Eintrag fallen weg."""
    def text(x: object, top: int) -> bool:
        return isinstance(x, str) and len(x) <= top and (x == "" or x.isprintable())

    if (not isinstance(stops, dict) or len(stops) > MAX_STOP_CARS
            or not all(car and text(car, 100) and isinstance(own, dict) for car, own in stops.items())
            or not all(step[:-1] in LEVERS and step[-1] in "+-" and text(value, 40) for own in stops.values() for step, value in own.items())):
        raise SettingsError("setups.stops: je Auto Schritte des Setup-Assistenten mit ihrem Wert")
    return {car: dict(own) for car, own in stops.items() if own}


def _check_discord(d: dict) -> None:
    _bools(d, "discord", ("enabled", "display"))
    if not isinstance(d["client_id"], str) or not re.fullmatch(r"([0-9]{15,25})?", d["client_id"]):
        raise SettingsError("Discord Client-ID: 15 bis 25 Ziffern")
    if not isinstance(d["client_secret"], str) or not re.fullmatch(r"[\x21-\x7e]{0,200}", d["client_secret"]):
        raise SettingsError("Discord Client-Secret: ungültig")


def _check_team(t: dict) -> None:
    _bools(t, "team", ("enabled",))
    if not isinstance(t["host"], str):
        raise SettingsError("team.host: Text erwartet")
    host = re.sub(r"^\w+://", "", t["host"].strip()).rstrip("/")  # so steht die Adresse oft in der Konsole des Anbieters
    if match := re.fullmatch(r"([^:]+):([0-9]{1,5})", host):
        host, t["port"] = match[1], int(match[2])
    if not re.fullmatch(r"([A-Za-z0-9]([A-Za-z0-9.-]{0,250}[A-Za-z0-9])?|::1)?", host):
        raise SettingsError("Team-Adresse: nur der Name des Brokers, z. B. abc.eu-central-1.emqxsl.com")
    t["host"], t["port"] = host.lower(), _int(t["port"], "team.port", 1, 65535)
    for key, label in (("user", "Benutzer"), ("password", "Passwort")):
        if not isinstance(t[key], str) or len(t[key]) > 200 or not t[key].isprintable():
            raise SettingsError(f"Team-{label}: höchstens 200 druckbare Zeichen")
    if not isinstance(t["name"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,40}", t["name"].strip()):
        raise SettingsError("Teamname: höchstens 40 Buchstaben (ohne Umlaute), Ziffern, - und _")
    t["name"] = t["name"].strip().lower()  # der Broker unterscheidet Groß- und Kleinschreibung


def _check_engineer(e: dict) -> None:
    e["sectors"] = _int(e["sectors"], "engineer.sectors", 1, 20)
    e["min_corner_loss"] = round(_float(e["min_corner_loss"], "engineer.min_corner_loss", 0.01, 2.0), 3)
    if e["corner_timing"] not in ("before", "after"):
        raise SettingsError("engineer.corner_timing: before oder after")
    e["corner_tips"] = _int(e["corner_tips"], "engineer.corner_tips", 1, 5)
    _bools(e, "engineer", ("brake_feedback", "gear_feedback", "straight_feedback", "debrief", "corner_names", "pit_orders"))
    e["straight_min_diff"] = _int(e["straight_min_diff"], "engineer.straight_min_diff", 1, 20)
    if e["brake_cue"] not in ("voice", "tone", "off"):
        raise SettingsError("engineer.brake_cue: voice, tone oder off")
    e["brake_lead"] = round(_float(e["brake_lead"], "engineer.brake_lead", 0.0, 1.5), 2)
    e["traffic_gap"] = round(_float(e["traffic_gap"], "engineer.traffic_gap", 0.0, 10.0), 1)
    if not isinstance(e["muted"], list) or any(c not in CALLOUT_KINDS for c in e["muted"]):
        raise SettingsError(f"engineer.muted: Liste aus {', '.join(CALLOUT_KINDS)}")
    e["muted"] = [c for c in CALLOUT_KINDS if c in e["muted"]]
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


def _check_mode(m: dict) -> None:
    _bools(m, "mode", ("coaching",))


def _check_garage61(g: dict) -> None:
    if not isinstance(g["token"], str) or len(g["token"]) > 512 or any(c.isspace() for c in g["token"]):
        raise SettingsError("garage61.token: ungültiger Token")
    if g["reference"] not in REFERENCES:
        raise SettingsError(f"garage61.reference: {', '.join(REFERENCES)}")
    _bools(g, "garage61", ("fair",))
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


# Bereich -> Prüfung; sie bereinigt die Werte an Ort und Stelle. Gemeldet wird der erste Fehler in dieser Reihenfolge.
_CHECKS: dict[str, Callable[[dict], None]] = {
    "voice": _check_voice,
    "callouts": _check_callouts,
    "app": _check_app,
    "display": _check_display,
    "alerts": _check_alerts,
    "spotter": _check_spotter,
    "flags": _check_flags,
    "damage": _check_damage,
    "progress": _check_progress,
    "briefing": _check_briefing,
    "start": _check_start,
    "profile": _check_profile,
    "stints": _check_stints,
    "friends": _check_friends,
    "teams": _check_teams,
    "asetek": _check_asetek,
    "maira": _check_maira,
    "listen": _check_listen,
    "setups": _check_setups,
    "discord": _check_discord,
    "team": _check_team,
    "engineer": _check_engineer,
    "mode": _check_mode,
    "garage61": _check_garage61,
}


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

    for section, check in _CHECKS.items():
        check(result[section])
    _link_teams(result)
    return result


def _drop_unknown(section: str, values: dict) -> tuple[dict, list[str]]:
    """Unbekannte Ansagearten, Meldungen und Felder von Freunden weglassen, damit sie nicht die ganze Liste kosten."""
    values, bad = dict(values), []
    if section in ("callouts", "alerts"):
        known = CALLOUT_KINDS if section == "callouts" else SITUATIONS
        for mode, kinds in values.items():
            if mode in DEFAULTS["callouts"] and isinstance(kinds, list):
                bad += [f"{section}.{mode}: {k}" for k in kinds if k not in known]
                values[mode] = [k for k in kinds if k in known]
    elif section == "engineer" and isinstance(values.get("muted"), list):
        bad += [f"engineer.muted: {k}" for k in values["muted"] if k not in CALLOUT_KINDS]
        values["muted"] = [k for k in values["muted"] if k in CALLOUT_KINDS]
    elif section == "friends" and isinstance(values.get("list"), list):
        entries = values["list"]
        unknown = {k for e in entries if isinstance(e, dict) for k in e if k not in FRIEND_KEYS}
        bad += [f"friends.list: {k}" for k in sorted(unknown)]
        values["list"] = [{k: v for k, v in e.items() if k in FRIEND_KEYS} if isinstance(e, dict) else e for e in entries]
    elif section == "teams" and isinstance(values.get("plans"), dict):
        plans = {name: plan for name, plan in values["plans"].items() if isinstance(plan, dict)}
        bad += [f"teams.plans: {k}" for k in sorted({k for plan in plans.values() for k in plan if k not in DEFAULTS["stints"]})]
        values["plans"] = {name: {k: v for k, v in plan.items() if k in DEFAULTS["stints"]} for name, plan in plans.items()}
    return values, bad


def _salvage(raw: dict) -> tuple[dict, list[str]]:
    """Alles Gültige aus einer Datei übernehmen; der Rest bekommt Standardwerte und wird genannt."""
    result, bad = copy.deepcopy(DEFAULTS), []

    def fits(section: str, values: dict) -> dict | None:
        try:
            return validate({section: values}, result)
        except (SettingsError, TypeError, AttributeError):  # völlig andere Art von Wert
            return None

    for section, values in raw.items():
        if isinstance(values, dict):
            values, dropped = _drop_unknown(section, values)
            bad += dropped
        if (new := fits(section, values)) is not None:
            result = new
            continue
        if section not in DEFAULTS or not isinstance(values, dict):
            bad.append(section)
            continue
        # meist stört genau ein Wert; manche gelten nur zusammen (etwa Runde und Rundenzeit), daher erst weglassen, dann einzeln
        single = next((k for k in values if fits(section, {x: y for x, y in values.items() if x != k}) is not None), None)
        if single is not None and (rest := fits(section, {x: y for x, y in values.items() if x != single})) is not None:
            result = rest
            bad.append(f"{section}.{single}")
            continue
        good: dict = {}
        for key, value in values.items():
            if fits(section, {**good, key: value}) is not None:
                good[key] = value
            else:
                bad.append(f"{section}.{key}")
        result = fits(section, good) or result
    return result, bad


def _to_json(value, indent: str = "") -> str:
    """Wie json.dumps mit Einrückung, aber einfache Listen stehen in einer Zeile."""
    inner = indent + "  "
    if isinstance(value, dict) and value:
        lines = (f"{inner}{json.dumps(k, ensure_ascii=False)}: {_to_json(v, inner)}" for k, v in value.items())
        return "{\n" + ",\n".join(lines) + f"\n{indent}}}"
    if isinstance(value, list) and any(isinstance(x, (dict, list)) for x in value):
        return "[\n" + ",\n".join(inner + _to_json(x, inner) for x in value) + f"\n{indent}]"
    return json.dumps(value, ensure_ascii=False)


class SettingsStore:
    """Hält die aktuellen Einstellungen, speichert sie und benachrichtigt Abonnenten."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.Lock()  # nur kurz: get() wartet nie auf die Festplatte
        self._updating = threading.Lock()  # eine Änderung nach der anderen, samt Speichern
        self._listeners: list[Callable[[dict, dict], None]] = []
        self._data = self._load()

    def _load(self) -> dict:
        if self.path is None or not self.path.is_file():
            return copy.deepcopy(DEFAULTS)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("kein JSON-Objekt")
        except (OSError, ValueError) as exc:
            print(f"Einstellungen in {self.path} nicht lesbar ({exc}) – verwende Standardwerte.{self._backup('defekt')}")
            return copy.deepcopy(DEFAULTS)
        version = migrate(raw)
        data, bad = _salvage(raw)
        if bad:
            newer = f" (die Datei stammt aus einer neueren Version der App: {version} statt {VERSION})" if version > VERSION else ""
            print(f"Einstellungen in {self.path}: {', '.join(bad)} ungültig oder unbekannt{newer} – dafür gelten Standardwerte."
                  f"{self._backup('defekt')}")
        if version < VERSION:
            print(f"Einstellungen von Version {version} auf {VERSION} umgestellt.{self._backup(f'v{version}')}")
        if bad or version < VERSION:
            try:
                self._save(data)
            except OSError as exc:
                print(f"Einstellungen nicht gespeichert: {exc}")
        return data

    def _backup(self, label: str) -> str:
        """Die Datei, wie sie ist, daneben kopieren, bevor sie überschrieben wird; liefert den Satz fürs Protokoll."""
        stamp = f"-{time.strftime('%Y%m%d-%H%M%S')}" if label == "defekt" else ""
        assert self.path is not None  # ohne Datei gibt es nichts zu sichern
        copy_to = self.path.with_name(f"{self.path.stem}.{label}{stamp}{self.path.suffix}")
        try:
            shutil.copy2(self.path, copy_to)
        except OSError as exc:
            return f" Sicherungskopie nicht möglich: {exc}"
        return f" Sicherungskopie: {copy_to.name}"

    def backups(self) -> list[Path]:
        """Sicherungskopien aus _backup(); sie enthalten dieselben Zugangsdaten wie die Datei."""
        if self.path is None:
            return []
        own = re.compile(rf"{re.escape(self.path.stem)}\.(v\d+|defekt-\d{{8}}-\d{{6}}){re.escape(self.path.suffix)}")
        return [p for p in sorted(self.path.parent.glob(f"{self.path.stem}.*")) if own.fullmatch(p.name)]

    def get(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, changes: dict, persist: bool = True) -> dict:
        """Änderungen prüfen, übernehmen, speichern und Abonnenten informieren."""
        with self._updating:
            old = self._data
            new = validate(changes, old)
            with self._lock:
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
        write_text(self.path, _to_json({"version": VERSION, **data}) + "\n")
