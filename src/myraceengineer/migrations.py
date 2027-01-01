"""Ältere Einstellungsdateien auf den aktuellen Aufbau bringen.

In der Datei steht oben "version". Ändert sich der Aufbau oder kommt eine Ansageart dazu, die auch bei bestehenden
Nutzern eingeschaltet sein soll: einen Schritt schreiben, unten an STEPS anhängen und einen Test ergänzen. VERSION
zählt dann von selbst hoch. Ein neuer Schlüssel mit Standardwert braucht keinen Schritt.

Die Schritte arbeiten auf den rohen Daten aus der Datei: Werte können fehlen oder falsch sein (geprüft wird danach).
Fertige Schritte bleiben, wie sie sind, und benutzen keine Standardwerte aus settings.py, die sich noch ändern können.
"""

from __future__ import annotations

from collections.abc import Callable

from myraceengineer.friends import slug

# Aufbau bis Version 9: Ansagen je Modus
_TRAINING, _COACHING, _RACE = ("voice", "callouts"), ("mode", "coaching_callouts"), ("mode", "race_callouts")


def _add(raw: dict, places: tuple[tuple[str, str], ...], *kinds: str) -> None:
    """Neue Ansagearten einschalten, wo schon eine Auswahl gespeichert ist; sonst gilt der Standard."""
    for section, key in places:
        chosen = raw.get(section, {}).get(key)
        if isinstance(chosen, list):
            chosen += [k for k in kinds if k not in chosen]


def _weather(raw: dict) -> None:
    _add(raw, (_TRAINING, _COACHING, _RACE), "weather")


def _traffic(raw: dict) -> None:
    _add(raw, (_RACE,), "traffic")


def _contact(raw: dict) -> None:
    """Früher ein gemeinsamer Schalter für alle Modi."""
    engineer = raw.get("engineer", {})
    if engineer.get("contact_comments") in ("dry", "strong"):
        defaults = {_TRAINING: ["sectors", "laps", "incidents", "gaps", "weather"], _COACHING: ["laps", "incidents", "gaps", "weather"],
                    _RACE: ["laps", "fuel", "incidents", "gaps", "traffic", "briefing", "weather"]}
        for (section, key), kinds in defaults.items():
            raw.setdefault(section, {}).setdefault(key, kinds)
        _add(raw, (_TRAINING, _COACHING, _RACE), "contact")
    elif engineer.get("contact_comments") == "off":
        engineer["contact_comments"] = "dry"


def _pit(raw: dict) -> None:
    _add(raw, (_RACE,), "pit")


def _spotter(raw: dict) -> None:
    _add(raw, (_TRAINING, _COACHING, _RACE), "spotter", "flags", "damage")
    _add(raw, (_RACE,), "progress")


def _discord(raw: dict) -> None:
    _add(raw, (_TRAINING, _COACHING), "discord")  # im Rennen ab Werk aus


def _friends(raw: dict) -> None:
    _add(raw, (_TRAINING, _COACHING, _RACE), "friends")  # ohne eingetragene Freunde bleibt es still


def _rejoin(raw: dict) -> None:
    _add(raw, (_TRAINING, _COACHING, _RACE), "rejoin")


def _qualifying(raw: dict) -> None:
    """Im Qualifying galt bisher die Auswahl fürs Training."""
    kinds = raw.get("voice", {}).get("callouts")
    if isinstance(kinds, list):
        raw.setdefault("mode", {}).setdefault("qualifying_callouts", list(kinds))


def _callouts_section(raw: dict) -> None:
    """Die Ansagen aller Modi stehen zusammen in "callouts" statt verteilt in "voice" und "mode"."""
    chosen = {}
    for mode, (section, key) in {"training": _TRAINING, "qualifying": ("mode", "qualifying_callouts"), "race": _RACE,
                                 "coaching": _COACHING}.items():
        kinds = raw.get(section, {}).pop(key, None)
        if kinds is not None:
            chosen[mode] = kinds
    if chosen:
        raw["callouts"] = chosen
    raw.get("mode", {}).pop("callouts_version", None)


def _asetek(raw: dict) -> None:
    """Die Ansage zum Preset war ein Schalter für alle Modi und ist jetzt je Modus wählbar."""
    section = raw.get("asetek", {})
    wanted = section.pop("announce", True) is not False
    chosen = raw.setdefault("callouts", {})
    if wanted:
        for kinds in chosen.values():
            if isinstance(kinds, list) and "asetek" not in kinds:
                kinds.append("asetek")
        return
    around = ["weather", "spotter", "flags", "damage"]
    for mode, kinds in {"training": ["sectors", "laps", "incidents", "gaps", *around, "discord", "friends", "rejoin"],
                        "qualifying": ["sectors", "laps", "incidents", "gaps", *around, "friends", "rejoin"],
                        "race": ["laps", "fuel", "incidents", "gaps", "traffic", "pit", "briefing", *around, "progress", "friends", "rejoin"],
                        "coaching": ["laps", "incidents", "gaps", *around, "discord", "friends", "rejoin"]}.items():
        chosen.setdefault(mode, kinds)  # sonst gälte der Standard, und die Ansage wäre wieder an


def _alert_modes(raw: dict) -> None:
    """Jede Meldung des Warnbands war ein Schalter für alle Modi und ist jetzt je Modus wählbar."""
    section = raw.get("alerts", {})
    kinds = ["penalty", "flags", "lapped", "faster_class", "damage", "tyres", "fuel", "limit"]
    switches = {k: section.pop(k) for k in kinds if k in section}
    if all(on is not False for on in switches.values()):
        return  # nichts abgeschaltet: es gilt der Standard
    wanted = [k for k in kinds if switches.get(k) is not False]
    for mode in ("training", "qualifying", "race", "coaching"):
        section.setdefault(mode, [k for k in wanted if mode in ("race", "coaching") or k not in ("penalty", "lapped", "limit")])


def _session_end(raw: dict) -> None:
    for kinds in raw.get("callouts", {}).values():
        if isinstance(kinds, list) and "session" not in kinds:
            kinds.append("session")


def _start(raw: dict) -> None:
    kinds = raw.get("callouts", {}).get("race")
    if isinstance(kinds, list) and "start" not in kinds:
        kinds.append("start")


def _stints(raw: dict) -> None:
    kinds = raw.get("callouts", {}).get("race")
    if isinstance(kinds, list) and "stints" not in kinds:
        kinds.append("stints")


def _team(raw: dict) -> None:
    for kinds in raw.get("callouts", {}).values():
        if isinstance(kinds, list) and "team" not in kinds:
            kinds.append("team")


def _team_plans(raw: dict) -> None:
    """Jedes Team hat jetzt seinen eigenen Stintplan, und eines ist aktiv. Der bisherige Plan, der Name auf dem Broker und
    Teammitglieder ohne Team brauchen dafür eines."""
    def section(name: str) -> dict:
        return raw.get(name, {})

    listed, names = section("friends").get("list"), section("friends").get("teams")
    friends = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    members = [f for f in friends if f.get("team") is True]
    own = [f["teams"] for f in members if isinstance(f.get("teams"), list)]
    found = {x.casefold(): x for group in [names if isinstance(names, list) else [], *own] for x in reversed(group) if isinstance(x, str) and x.strip()}
    teams = [x for x in (names if isinstance(names, list) else []) if isinstance(x, str) and x.strip()]
    teams += [x for key, x in found.items() if key not in {n.casefold() for n in teams}]
    link, plan = section("team"), section("stints")
    broker, wanted = link.get("name"), plan.get("for_team")
    on_broker = next((x for x in teams if broker and slug(x) == broker), None)
    if isinstance(broker, str) and broker and on_broker is None:
        teams.append(on_broker := broker)
    loose = [f for f in members if not f.get("teams")]
    if not teams and (loose or any(plan.get(key) for key in ("drivers", "rows", "stops"))):
        teams.append("Team")
    if not teams:
        return
    chosen = next((x for x in teams if isinstance(wanted, str) and x.casefold() == wanted.casefold()), None)
    active = on_broker if on_broker and link.get("enabled") else chosen or on_broker or teams[0]
    for f in loose:
        f["teams"] = [active]
    raw.setdefault("friends", {})["teams"] = teams
    raw.pop("teams", None)
    raw["teams"] = {"active": active, "plans": {}}  # muss nach "friends" stehen


def _setup(raw: dict) -> None:
    """Der Setup-Assistent meldet sich beim Fahren; im Qualifying und im Rennen nicht."""
    for mode in ("training", "coaching"):
        kinds = raw.get("callouts", {}).get(mode)
        if isinstance(kinds, list) and "setup" not in kinds:
            kinds.append("setup")


def _coaching(raw: dict) -> None:
    """Der Modus folgt immer der Sessionart; geblieben ist nur, ob im Training Coaching gilt."""
    mode = raw.get("mode", {})
    if "active" in mode:
        mode["coaching"] = mode.pop("active") == "coaching"


# STEPS[n] macht aus Version n die Version n + 1
STEPS: tuple[Callable[[dict], None], ...] = (
    _weather, _traffic, _contact, _pit, _spotter, _discord, _friends, _rejoin, _qualifying, _callouts_section, _asetek, _alert_modes, _session_end, _start, _stints, _team, _team_plans, _setup, _coaching)
VERSION = len(STEPS)


def file_version(raw: dict) -> int:
    """Version einer gelesenen Datei; bis 9 stand sie in mode.callouts_version, ganz am Anfang nirgends."""
    mode = raw.get("mode")
    found = raw["version"] if "version" in raw else mode.get("callouts_version", 0) if isinstance(mode, dict) else 0
    return found if isinstance(found, int) and not isinstance(found, bool) and found >= 0 else 0


def migrate(raw: dict) -> int:
    """Bringt raw auf den aktuellen Aufbau, ohne "version"; liefert die Version, die es vorher hatte."""
    version = file_version(raw)
    raw.pop("version", None)
    broken = {name: values for name, values in raw.items() if not isinstance(values, dict)}
    for name in broken:
        del raw[name]  # kein Bereich, damit kann kein Schritt etwas anfangen
    for step in STEPS[version:]:
        step(raw)
    for name, values in broken.items():
        raw.setdefault(name, values)  # wird bei der Prüfung gemeldet
    return version
