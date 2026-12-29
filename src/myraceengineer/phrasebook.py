"""Eigene Wendungen für die Spracheingabe lernen und vergessen, dazu die Sätze des Sprachtests.

Sie stehen in den Einstellungen unter listen.phrases und gelten sofort.
"""

from __future__ import annotations

from myraceengineer.settings import MAX_PHRASES, SettingsStore
from myraceengineer.understanding import INTENTS, content, understand, words

# Je Absicht höchstens ein Satz; nur mit Wörtern, die das Sprachmodell kennt.
SENTENCES: dict[str, tuple[tuple[str, str], ...]] = {
    "de": (("fuel", "Reicht der Sprit noch?"), ("position", "Auf welchem Platz bin ich?"), ("last_lap", "Wie war die letzte Runde?"),
           ("time_left", "Wie lange noch?"), ("ahead", "Wer ist vor mir?"), ("behind", "Wer ist hinter mir?"), ("corner", "Tipp für die nächste Kurve"),
           ("weather", "Regnet es?"), ("damage", "Was ist kaputt?"), ("quiet_on", "Funkstille bitte")),
    "en": (("fuel", "Do we have enough fuel?"), ("position", "What position am I in?"), ("last_lap", "How was my last lap?"),
           ("time_left", "How long to go?"), ("ahead", "Who is ahead of me?"), ("behind", "Who is behind me?"), ("corner", "Any tip for the next corner?"),
           ("weather", "Is it raining?"), ("damage", "Is the car damaged?"), ("quiet_on", "Radio silence please")),
}


class PhraseError(ValueError):
    pass


def learn(store: SettingsStore, intent: object, text: object, sentence: bool = False) -> tuple[str, list[str]]:
    """Wendung ergänzen; liefert sie bereinigt und andere Eingaben, nach denen sie auch klingt.

    sentence: so gehört und einer Eingabe zugeordnet; gilt dann nur noch für diese, auch wenn sie bisher anders verstanden wurde.
    """
    settings = store.get()
    lang, phrases = settings["voice"]["lang"], settings["listen"]["phrases"]
    if not isinstance(intent, str) or intent not in INTENTS[lang]:
        raise PhraseError(f"Unbekannte Eingabe: {intent}")
    text = " ".join(words(text)) if isinstance(text, str) else ""
    if not content(text, lang) or len(text) > 60:
        raise PhraseError("Text fehlt oder ist zu lang")
    before = understand(text, lang, phrases[lang])
    if before.kind == "sure" and before.intents == (intent,):
        raise PhraseError("Das versteht er schon")
    if sentence:
        phrases[lang] = {k: left for k, own in phrases[lang].items() if (left := [p for p in own if content(p, lang) != content(text, lang)])}
    own = phrases[lang].get(intent, [])
    if len(own) >= MAX_PHRASES:
        raise PhraseError(f"Höchstens {MAX_PHRASES} eigene je Eingabe")
    phrases[lang][intent] = [*own, text]
    store.update({"listen": {"phrases": phrases}})
    return text, [i for i in before.intents if i != intent]


def forget(store: SettingsStore, intent: object, text: object) -> None:
    settings = store.get()
    lang, phrases = settings["voice"]["lang"], settings["listen"]["phrases"]
    own = phrases[lang].get(intent, []) if isinstance(intent, str) else []
    if text not in own:
        raise PhraseError("Diese Wendung gibt es nicht")
    phrases[lang] = {k: left for k, v in phrases[lang].items() if (left := [p for p in v if k != intent or p != text])}
    store.update({"listen": {"phrases": phrases}})
