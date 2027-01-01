"""Funktionen per Sprache ein- und ausschalten: "Kurvennamen an", "Schalte den Spotter aus".

Ein Befehl besteht aus der Funktion, "an" oder "aus" und sonst nur Füllwörtern; dann gilt er sofort. Steht etwas anderes dabei,
wird nachgefragt, und Fragen ("Wie sieht das Wetter aus?") sind nie ein Befehl. Reine Textverarbeitung, umgeschaltet wird im Controller.
"""

from __future__ import annotations

from dataclasses import dataclass

KINDS = ("spotter", "weather", "gaps", "discord", "friends", "traffic", "flags", "sectors", "laps")  # Ansagen, gelten je Modus
CONFIRM_S = 12.0  # so lange gilt eine Rückfrage
MAX_EXTRA = 2  # mehr fremde Wörter: Da ging es um etwas anderes

# Funktion -> so heißt sie. Dahinter, was das deutsche Sprachmodell stattdessen hört: "Spotter", "Coaching", "Discord" und "Bremssignal" kennt es nicht.
TOPICS: dict[str, dict[str, tuple[str, ...]]] = {
    "de": {
        "corner_names": ("kurvennamen", "kurvenname", "namen der kurven", "kurven namen", "kurve namen", "kurven name", "kurven nahmen", "kurven nahm", "kurve nahm", "kurven am", "kurve am"),
        "coaching": ("coaching", "coach ihn", "coach in", "coach im", "coach"),
        "brake_signal": ("bremssignal", "bremssignale", "bremston", "brems signal", "bremse signal", "bremsen signal", "bremst signal", "bremst signals", "bremse knall"),
        "spotter": ("spotter", "spotte"),
        "weather": ("wetter", "wetteransagen"),
        "gaps": ("abstände", "abstand", "abstandsansagen"),
        "discord": ("discord", "disco ort", "disco"),
        "friends": ("freunde", "freunden"),
        "traffic": ("verkehr", "verkehrsansagen"),
        "flags": ("flaggen", "flagge"),
        "sectors": ("sektoren", "sektorzeiten", "sektor zeiten"),
        "laps": ("rundenzeiten", "runden zeiten", "rundenzeit"),
    },
    "en": {
        "corner_names": ("corner names", "corner name", "names of the corners", "turn names"),
        "coaching": ("coaching", "coach"),
        "brake_signal": ("brake signal", "braking signal", "brake cue", "brake tone"),
        "spotter": ("spotter",),
        "weather": ("weather",),
        "gaps": ("gaps", "gap"),
        "discord": ("discord",),
        "friends": ("friends",),
        "traffic": ("traffic",),
        "flags": ("flags", "flag"),
        "sectors": ("sectors", "sector times"),
        "laps": ("lap times", "lap time"),
    },
}
_ON = {"de": ("an", "ein", "einschalten", "anschalten", "anmachen", "aktivieren", "aktiviere"), "en": ("on", "enable", "activate")}
_OFF = {"de": ("aus", "ab", "ausschalten", "abschalten", "ausmachen", "deaktivieren", "deaktiviere", "hinaus"),  # "coach hinaus" = "Coaching aus"
        "en": ("off", "disable", "deactivate")}
_SMALL = {"de": frozenset("bitte mal die den das der jetzt wieder ansagen ansage alle schalte schalt schalten mach mache machen stell stelle stellen du kannst".split()),
          "en": frozenset("please the now again callouts callout all turn switch put set can you my".split())}
_QUESTION = {"de": frozenset("wie was wer wo wann warum wieso welche welcher welches wieviel ist sind war hat habe haben sieht sehen kommt kommen geht gehen reicht reichen wird".split()),
             "en": frozenset("how what who where when why which is are was were has have does do did will".split())}


@dataclass(frozen=True)
class Switch:
    topic: str  # aus TOPICS
    on: bool
    sure: bool = True  # False: erst nachfragen


def vocabulary(lang: str) -> set[str]:
    return {w for names in TOPICS[lang].values() for name in names for w in name.split()} | {*_ON[lang], *_OFF[lang]} | _SMALL[lang]


def parse(said: list[str], lang: str) -> Switch | None:
    """said: die Wörter des Satzes. None = kein Befehl zum Umschalten."""
    if _QUESTION[lang].intersection(said):
        return None
    found = max(((len(name), topic, i) for topic, names in TOPICS[lang].items() for name in map(str.split, names)
                 for i in range(len(said) - len(name) + 1) if said[i:i + len(name)] == name), default=None)
    if found is None:
        return None
    length, topic, at = found
    rest = said[:at] + said[at + length:]
    if any(name in rest for names in TOPICS[lang].values() for name in names):  # zwei auf einmal: lieber gar nicht als halb
        return None
    on, off = any(w in _ON[lang] for w in rest), any(w in _OFF[lang] for w in rest)
    if on == off:
        return None
    extra = [w for w in rest if w not in _SMALL[lang] and w not in _ON[lang] and w not in _OFF[lang]]
    return Switch(topic, on, not extra) if len(extra) <= MAX_EXTRA else None


def changes(switch: Switch, settings: dict, mode: str, cue: str = "voice") -> dict:
    """Änderung an den Einstellungen; cue: Art des Bremssignals, wenn es wieder angeht. Ansagen gelten für den Modus."""
    if switch.topic == "corner_names":
        return {"engineer": {"corner_names": switch.on}}
    if switch.topic == "coaching":
        return {"mode": {"coaching": switch.on}}
    if switch.topic == "brake_signal":
        now = settings["engineer"]["brake_cue"]
        return {"engineer": {"brake_cue": "off" if not switch.on else cue if now == "off" else now}}
    kinds = [k for k in settings["callouts"][mode] if k != switch.topic]
    return {"callouts": {mode: [*kinds, switch.topic] if switch.on else kinds}}


def answer(switch: Switch, mode: str | None) -> str:
    """Schlüssel in phrases.TEXT; mode None = keine Session."""
    if switch.on and switch.topic == "coaching" and mode in ("race", "qualifying"):
        return "sw_on_training"
    if switch.on and switch.topic == "brake_signal" and mode not in ("coaching", None):
        return "sw_on_coaching"
    return "sw_on" if switch.on else "sw_off"
