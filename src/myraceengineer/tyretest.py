"""Den Boxenstopp per Sprache bestellen, zum Ausprobieren (Entwickler-Seite): sprechen oder tippen und sehen, was bestellt würde.

Der Satz geht denselben Weg wie im Rennen, bestellt wird aber nur in einem nachgebauten Boxenmenü, nie in iRacing. Die Seite fragt den Zustand
laufend ab und hält damit den Probebetrieb der Spracheingabe am Leben. Läuft eine Session, gilt er nur für den Knopf auf der Seite: Die Sprechtaste am
Lenkrad bestellt dann weiter wirklich.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from myraceengineer.engineer import RaceEngineer
from myraceengineer.listening import HOLD_S, TRIAL_S, Listener
from myraceengineer.live import LiveSession
from myraceengineer.pitorders import ASK, ASK_ALL, ASK_FUEL, NONE, Extra, Fuel, Order, parse_all
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.understanding import INTENTS
from myraceengineer.voice.speaker import NullSpeaker
from myraceengineer.watchers.fuel import FuelTracker
from myraceengineer.watchers.pitstop import EXTRAS, FUEL, TYRES

EXAMPLES = {
    "de": ("Reifen wechseln", "Alle Reifen wechseln", "Reifen vorne wechseln", "Reifen hinten wechseln", "Reifen links wechseln", "Reifen rechts wechseln",
           "Reifen vorne links wechseln", "Reifen vorne rechts wechseln", "Reifen hinten links wechseln", "Reifen hinten rechts wechseln",
           "Auf Regenreifen wechseln", "Auf Trockenreifen wechseln", "Nur links", "Keine Reifen", "Welche Reifen sind bestellt?",
           "20 Liter tanken", "30 Liter tanken", "40 Liter tanken", "Ich will 50 tanken", "Voll tanken", "Tanke bis zum Ziel", "Nicht tanken", "Wie viel tanken ist bestellt?",
           "Scheibe putzen", "Keine Scheibe", "Schnellreparatur", "Keine Reparatur", "Was ist bestellt?",
           "Box, voll tanken, Reifen wechseln und Scheibe putzen", "Muss ich tanken?", "Wie sind meine Reifen?", "Die Reifen bauen hinten ab", "Alles abbestellen"),
    "en": ("Change tyres", "Change all tyres", "Change front tyres", "Change rear tyres", "Change left tyres", "Change right tyres",
           "Change left front tyre", "Change right front tyre", "Change left rear tyre", "Change right rear tyre",
           "Switch to wet tyres", "Switch to dry tyres", "Only left", "No tyres", "What tyres are ordered?",
           "Add 20 litres", "Add 30 litres", "Add 40 litres", "I want 50 litres", "Fill it up", "Fuel to the end", "No fuel", "How much fuel is ordered?",
           "Clean the windscreen", "No windscreen", "Fast repair", "No repair", "What is ordered?",
           "Box, fill it up, change tyres and clean the windscreen", "Do I need to refuel?", "How are my tyres?", "My rear tyres are gone", "Cancel everything"),
}
TANK = 100  # l, so viel fasst das Auto auf dieser Seite
NEEDED = 62  # l, so viel fehlt ihm bis zum Ziel
WAIT_S = HOLD_S + 6.0  # s: so lange kann nach dem Druck auf den Knopf noch ein Text kommen


def meaning(text: str, lang: str) -> dict:
    """Was ein Satz bedeutet: "order" mit Reifen, Sorte, Sprit und Weiterem, "ask", "ask_fuel" und "ask_all" = Frage nach der Bestellung oder "none" = bestellt nichts.

    tyres: geht es um Reifen? litres: None = nicht ums Tanken, 0 = nicht tanken; full: volltanken; finish: bis zum Ziel; extras: Scheibe und Schnellreparatur, an oder ab.
    """
    found = parse_all(text, lang)
    orders = found if isinstance(found, tuple) else ()
    tyres = next((o for o in orders if isinstance(o, Order)), None)
    fuel = next((o for o in orders if isinstance(o, Fuel)), None)
    return {"kind": "order" if orders else found if found in (ASK, ASK_FUEL, ASK_ALL) else "none",
            "tyres": tyres is not None, "wheels": [k for k in TYRES if tyres and k in tyres.wheels], "compound": tyres.compound if tyres else "",
            "litres": None if fuel is None else fuel.litres, "full": fuel is not None and fuel.full, "finish": fuel is not None and fuel.finish,
            "extras": {o.kind: o.on for o in orders if isinstance(o, Extra)}}


class _Race(FuelTracker):
    """Erfundenes Rennen, damit "bis zum Ziel" etwas auszurechnen hat."""

    def status(self, s: TelemetrySample | None) -> dict:
        return {"level": 10.0, "per_lap": 3.0, "to_add": float(NEEDED)}


class TyreTest:
    def __init__(self, store: SettingsStore, listener: Listener, driving: Callable[[], bool], busy: Callable[[], bool], speak: Callable[[str], object]) -> None:
        """driving: Session oder Demo läuft; busy: der Personentest braucht die Spracheingabe."""
        self._store, self._listener, self._driving, self._busy, self._speak = store, listener, driving, busy, speak
        self._lock = threading.RLock()
        self._menu = Order(NONE, "dry")
        self._litres = 0
        self._extras: set[str] = set()
        self._wets = True
        self._result: dict | None = None
        self._count = 0
        self._seen: int | None = None  # Nummer des zuletzt Gehörten
        self._polled = self._waiting = float("-inf")  # letzte Abfrage der Seite; bis dann wird Gesprochenes erwartet

    def status(self) -> dict:
        """Für die offene Seite, einige Male pro Sekunde."""
        with self._lock:
            now, listen = time.monotonic(), self._listener.status()
            number = (listen["heard"] or {}).get("id", 0)
            ours = not self._busy() and (now < self._waiting or not self._driving())
            fresh = self._seen is not None and number != self._seen and now - self._polled < TRIAL_S
            self._seen, self._polled = number, now
            if ours and fresh:
                self._waiting = float("-inf")
                self._judge(listen["heard"]["text"], listen["heard"].get("hint", ""))
            if not self._busy():
                self._listener.set_trial(now < self._waiting or not self._driving())
            lang = self._store.get()["voice"]["lang"]
            return {"state": listen["state"], "error": listen["error"], "driving": self._driving(), "wets": self._wets,
                    "menu": {"wheels": [k for k in TYRES if k in self._menu.wheels], "compound": self._menu.compound, "litres": self._litres, "full": self._litres >= TANK, "extras": sorted(self._extras)},
                    "result": self._result, "examples": [{"text": text, **meaning(text, lang)} for text in EXAMPLES[lang]]}

    def press(self) -> None:
        with self._lock:
            if self._busy():
                raise ValueError("Der Personentest läuft gerade")
            if (state := self._listener.state()) != "ready":
                raise ValueError({"off": "Die Spracheingabe ist aus. Einschalten: Einstellungen → Tasten & Sprache", "no_model": "Das Sprachmodell fehlt. Laden: Einstellungen → Tasten & Sprache"}
                                 .get(state, "Die Spracheingabe ist noch nicht bereit"))
            self.status()  # ab hier zählt nur Neues
            self._waiting = time.monotonic() + WAIT_S
            self._listener.set_trial(True)
            self._listener.press()

    def release(self) -> None:
        with self._lock:
            if time.monotonic() < self._waiting:
                self._listener.release()

    def text(self, text: object) -> None:
        if not isinstance(text, str) or not text.strip() or len(text) > 200:
            raise ValueError("Text fehlt oder ist zu lang")
        with self._lock:
            self._judge(text.strip(), "")

    def reset(self, wets: bool) -> None:
        """Boxenmenü leeren; wets: Gibt es für das Auto Regenreifen?"""
        with self._lock:
            self._menu, self._litres, self._extras, self._wets, self._result = Order(NONE, "dry"), 0, set(), wets, None

    def _info(self) -> dict:
        return {"work": sum(TYRES[k] for k in self._menu.wheels) | (FUEL if self._litres else 0) | sum(EXTRAS[k] for k in self._extras), "fast_repairs": 1,
                "fuel_add": float(self._litres), "tank": float(TANK),
                "compounds": ["dry", "wet"] if self._wets else ["dry"], "compound": self._menu.compound}

    def _judge(self, text: str, hint: str) -> None:
        settings = self._store.get()
        lang = settings["voice"]["lang"]
        self._count += 1
        result = {"id": self._count, "text": text, "hint": hint, "topics": [], "answer": "", "kind": "silent", "tyres": False, "wheels": [], "compound": "", "litres": None, "full": False, "finish": False, "extras": {}, "done": False}
        if text:
            sent: list[Order] = []
            fuel: list[int] = []
            extras: dict[str, bool] = {}

            def order(wanted: Order) -> bool:
                sent.append(wanted)
                return True

            def order_fuel(litres: int) -> bool:
                fuel.append(litres)
                return True

            def order_extra(kind: str, on: bool) -> bool:
                extras[kind] = on
                return True

            engineer = RaceEngineer(NullSpeaker(), lang=lang, callouts=frozenset())
            session = LiveSession(engineer=engineer)
            session.pit_orders, session.last_seen, session.phrases = True, time.monotonic(), settings["listen"]["phrases"]
            session.order_tyres, session.order_fuel, session.order_extra = order, order_fuel, order_extra
            session._pit_info, session.fuel = self._info(), _Race()
            heard, answer = session.on_spoken(text)
            parts: list[str] = []  # was das Boxenmenü danach zeigt
            if sent:
                self._menu = Order(sent[0].wheels, sent[0].compound or self._menu.compound)
                engineer.on_tyre_order(True, sent[0], self._info())
                parts.append(engineer.last_text or "")
            if fuel:
                self._litres = fuel[0]
                engineer.on_fuel_order(True, self._info(), session._reach)
                parts.append(engineer.last_text or "")
            for kind, on in extras.items():
                self._extras = self._extras | {kind} if on else self._extras - {kind}
                engineer.on_extra_order(True, kind, self._info())
                parts.append(engineer.last_text or "")
            answer = " ".join(parts) or answer
            result |= {**meaning(text, lang), "topics": [i for i in heard.intents if i in INTENTS[lang]], "answer": answer, "done": bool(sent or fuel or extras)}
            if answer and settings["voice"]["enabled"]:
                self._speak(answer)
        self._result = result
