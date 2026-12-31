"""Reifenbestellung per Sprache ausprobieren (Entwickler-Seite): sprechen oder tippen und sehen, was bestellt würde.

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
from myraceengineer.pitorders import ASK, NONE, Order, parse
from myraceengineer.settings import SettingsStore
from myraceengineer.understanding import INTENTS
from myraceengineer.voice.speaker import NullSpeaker
from myraceengineer.watchers.pitstop import TYRES

EXAMPLES = {
    "de": ("Reifen wechseln", "Alle Reifen wechseln", "Reifen vorne wechseln", "Reifen hinten wechseln", "Reifen links wechseln", "Reifen rechts wechseln",
           "Reifen vorne links wechseln", "Reifen vorne rechts wechseln", "Reifen hinten links wechseln", "Reifen hinten rechts wechseln",
           "Auf Regenreifen wechseln", "Auf Trockenreifen wechseln", "Nur links", "Keine Reifen", "Welche Reifen sind bestellt?",
           "Wie sind meine Reifen?", "Die Reifen bauen hinten ab"),
    "en": ("Change tyres", "Change all tyres", "Change front tyres", "Change rear tyres", "Change left tyres", "Change right tyres",
           "Change left front tyre", "Change right front tyre", "Change left rear tyre", "Change right rear tyre",
           "Switch to wet tyres", "Switch to dry tyres", "Only left", "No tyres", "What tyres are ordered?",
           "How are my tyres?", "My rear tyres are gone"),
}
WAIT_S = HOLD_S + 6.0  # s: so lange kann nach dem Druck auf den Knopf noch ein Text kommen


def meaning(text: str, lang: str) -> dict:
    """Was ein Satz bedeutet: "order" mit Reifen und Sorte, "ask" = Frage nach der Bestellung oder "none" = bestellt nichts."""
    order = parse(text, lang)
    if isinstance(order, Order):
        return {"kind": "order", "wheels": [k for k in TYRES if k in order.wheels], "compound": order.compound}
    return {"kind": "ask" if order == ASK else "none", "wheels": [], "compound": ""}


class TyreTest:
    def __init__(self, store: SettingsStore, listener: Listener, driving: Callable[[], bool], busy: Callable[[], bool], speak: Callable[[str], object]) -> None:
        """driving: Session oder Demo läuft; busy: der Personentest braucht die Spracheingabe."""
        self._store, self._listener, self._driving, self._busy, self._speak = store, listener, driving, busy, speak
        self._lock = threading.RLock()
        self._menu = Order(NONE, "dry")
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
                    "menu": {"wheels": [k for k in TYRES if k in self._menu.wheels], "compound": self._menu.compound},
                    "result": self._result, "examples": [{"text": text, **meaning(text, lang)} for text in EXAMPLES[lang]]}

    def press(self) -> None:
        with self._lock:
            if self._busy():
                raise ValueError("Der Personentest läuft gerade")
            if (state := self._listener.state()) != "ready":
                raise ValueError({"off": "Die Spracheingabe ist aus. Einschalten: Einstellungen → Eingaben", "no_model": "Das Sprachmodell fehlt. Laden: Einstellungen → Eingaben"}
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
            self._menu, self._wets, self._result = Order(NONE, "dry"), wets, None

    def _info(self) -> dict:
        return {"work": sum(TYRES[k] for k in self._menu.wheels), "compounds": ["dry", "wet"] if self._wets else ["dry"], "compound": self._menu.compound}

    def _judge(self, text: str, hint: str) -> None:
        settings = self._store.get()
        lang = settings["voice"]["lang"]
        self._count += 1
        result = {"id": self._count, "text": text, "hint": hint, "topics": [], "answer": "", "kind": "silent", "wheels": [], "compound": "", "done": False}
        if text:
            sent: list[Order] = []

            def order(wanted: Order) -> bool:
                sent.append(wanted)
                return True

            engineer = RaceEngineer(NullSpeaker(), lang=lang, callouts=frozenset())
            session = LiveSession(engineer=engineer)
            session.pit_orders, session.last_seen, session.phrases = True, time.monotonic(), settings["listen"]["phrases"]
            session.order_tyres = order
            session._pit_info = self._info()
            heard, answer = session.on_spoken(text)
            if sent:
                self._menu = Order(sent[0].wheels, sent[0].compound or self._menu.compound)
                engineer.on_tyre_order(True, sent[0], self._info())
                answer = engineer.last_text or ""
            result |= {**meaning(text, lang), "topics": [i for i in heard.intents if i in INTENTS[lang]], "answer": answer, "done": bool(sent)}
            if answer and settings["voice"]["enabled"]:
                self._speak(answer)
        self._result = result
