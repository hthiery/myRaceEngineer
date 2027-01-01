"""Was alle Ansagen brauchen: Sprache, eingeschaltete Arten, Funkstille, Verlauf und das Sprechen selbst."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

from myraceengineer.phrases import TEXT, Phrases
from myraceengineer.settings import DEFAULTS
from myraceengineer.voice.speaker import Speaker

# Das kommt auch bei Funkstille; Antworten auf Knopfdruck ebenso
QUIET_KINDS = frozenset({"spotter", "flags", "damage", "pit", "rejoin", "team"})

# Nur im Augenblick wahr: "Links!" darf später niemand wiederholen
FLEETING = frozenset({"spotter", "rejoin", "corner_name"})

PRIO_DISCORD = 0
PRIO_FRIENDS = 1
PRIO_SECTOR = 1
PRIO_CORNER = 2
PRIO_LAP = 3
PRIO_FUEL = 2
PRIO_INCIDENT = 3
PRIO_GAP = 2
PRIO_CLOSE = 3
PRIO_WEATHER = 3
PRIO_PIT = 4  # vor allem anderen: Tempolimit und Einfahrt dulden keinen Aufschub
PRIO_SPOTTER = 6
PRIO_FLAG = 5
PRIO_START = 5
PRIO_DAMAGE = 4
PRIO_PROGRESS = 2
PRIO_REJOIN = 5  # vor dem Boxenstopp: gleich bist du auf der Strecke

EVEN_THRESHOLD = 0.05  # s, darunter ist es gleich schnell


def spoken_name(name: str) -> str:
    """Nachname zum Ansagen; iRacing hängt bei gleichen Namen Ziffern an ("Max Muster2")."""
    words = [w for w in (word.rstrip("0123456789") for word in name.split())
             if w and w.lower().rstrip(".") not in ("jr", "sr", "ii", "iii", "iv")]
    return words[-1] if words else ""


def address(text: str, driver: str, end: bool = False) -> str:
    """Fahrer mit Namen ansprechen, vor dem Satz oder am Ende vor dem Satzzeichen; ohne Namen unverändert.

    Am Ende steht nach dem Komma ein geschütztes Leerzeichen: daran erkennt spoken() die Anrede und lässt die Sprechpause weg."""
    if not driver:
        return text
    return f"{text[:-1]},\u00a0{driver}{text[-1]}" if end else f"{driver}, {text}"


class Announcer:
    def __init__(self, speaker: Speaker, lang: str, callouts: Iterable[str], history: int, track_length_m: float | None = None) -> None:
        if lang not in TEXT:
            raise ValueError(f"Sprache nicht unterstützt: {lang}")
        self.speaker = speaker
        self.lang = lang
        self.callouts = frozenset(callouts)
        self.track_length_m = track_length_m
        self.driver = ""  # Name für die Anrede
        self.name = str(DEFAULTS["voice"]["engineer_name"])  # so heißt er selbst
        self.mode = "training"
        self.quiet = False  # Funkstille: nur noch QUIET_KINDS und Antworten
        self.history: deque[dict] = deque(maxlen=history)
        self.behind: Callable[[], float] = lambda: 0.0  # s, die eine Demo beim Spulen noch aufholt; so lange bleibt es still
        self.last_text = ""  # letzte Ansage zum Wiederholen
        self._varied = False
        self._t = Phrases(lang, self._varied)

    def toggle_quiet(self) -> str:
        """Funkstille an oder aus; gilt bis zum Ende der Session."""
        return self.set_quiet(not self.quiet)

    def set_quiet(self, quiet: bool) -> str:
        self.quiet = quiet
        if self.quiet and (drop := getattr(self.speaker, "drop_below", None)):
            drop(PRIO_PIT)  # was noch wartet, käme sonst danach
        text = self._t["quiet_on" if self.quiet else "quiet_off"]
        self._say(text, PRIO_PIT, "info", answer=True)
        return text

    def _incident_word(self, n: int) -> str:
        return self._t["incident_1" if n == 1 else "incidents_n"]

    def _say(self, text: str, priority: int, kind: str, upset: bool = False, ttl: float | None = None, answer: bool = False,
             breaks: bool = False, mood: str = "") -> None:
        """answer: vom Fahrer verlangt, kommt auch bei Funkstille. breaks: Wichtigeres darf zwischen die Sätze.
        mood: "happy" oder "sad" klingt erfreut oder enttäuscht."""
        if self.quiet and not answer and kind not in QUIET_KINDS:
            return
        if kind not in FLEETING:
            self.last_text = text
        behind = self.behind()
        self.history.append({"time": time.time() - behind, "kind": kind, "text": text})
        if behind:
            return
        extra: dict[str, Any] = {} if ttl is None else {"ttl": ttl}
        if breaks:
            extra["breaks"] = True
        if mood:
            extra["mood"] = mood
        self.speaker.say(text, priority, upset=upset, **extra)
