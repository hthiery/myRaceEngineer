"""Versteht frei formulierte Fragen und Befehle: "Reicht der Tank noch?" und "Wie viel Sprit?" meinen dasselbe.

Jede Absicht hat Hinweise mit Gewicht. Im Satz gefundene Hinweise zählen zusammen; ähnlich geschriebene Wörter zählen etwas
weniger, denn die Spracherkennung verhört sich. Klar Erkanntes gilt sofort, Unsicheres wird nachgefragt, geraten wird nie.
Reine Textverarbeitung: Mikrofon, Sprachausgabe und Session kennt dieses Modul nicht.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher

from myraceengineer import practice, switches
from myraceengineer.numberwords import number_words

SURE = 0.85  # ab hier wird sofort geantwortet
MAYBE = 0.5  # ab hier wird nachgefragt
CLOSE = 0.72  # so nah am Besten kommt auch der Zweite infrage
SIMILAR = 0.8  # so ähnlich muss ein verhörtes Wort sein
SIMILAR_LENGTH = 0.82  # bei anderer Länge etwas ähnlicher: "schlafen" ist kein "schaden"
SIMILAR_JOINED = 0.9  # zwei zusammengezogene Wörter ähneln leichter zufällig etwas
MIN_FUZZY = 5  # Zeichen; kürzere Wörter müssen genau stimmen
EXACT = frozenset(("regen", "regnen", "zustand"))  # zu nah an "reden", "Rennen" und "Stand", um sie ähnlich gelten zu lassen
MAX_GAP = 2
GAP_QUALITY = 0.95
ANSWER_S = 12.0  # so lange gilt eine Rückfrage

# "mein stimmt" und "vielte": So hört Vosk "mein Stint" und "wievielte", die beide in seinem Wortschatz fehlen.
# Absicht -> Hinweise (Gewicht, Wendungen). Von einem Hinweis zählt die beste Wendung.
# 2 = das Thema selbst, 1 = eindeutige Wendung, darunter nur ein Anhaltspunkt; 3 = geht dem Thema vor.
Hints = tuple[tuple[float, tuple[str, ...]], ...]
Own = Mapping[str, Iterable[str]]  # Absicht -> eigene Wendungen des Benutzers, siehe listen.phrases in den Einstellungen
OWN_WEIGHT = 2.0
Names = Mapping[str, Iterable[str]]  # Freund -> so wird er genannt, siehe friends.call_names()
INTENTS: dict[str, dict[str, Hints]] = {
    "de": {
        "fuel": ((2, ("sprit", "benzin", "kraftstoff", "treibstoff", "tank", "tankfüllung", "tankinhalt", "tankstand")),
                 (4.5, ("muss ich tanken", "muss ich noch tanken", "muss ich nachtanken", "muss ich noch nachtanken",
                       "wie viel muss ich tanken", "wie viel muss ich noch tanken", "muss ich bis zum ziel", "muss ich bis ins ziel", "muss ich bis zum ende", "wie viel tanken bis")),
                 (0.3, ("reicht", "reichen", "liter", "wie weit", "verbrauch", "leer", "komme ich", "komm ich"))),
        "position": ((2, ("platz", "position", "platzierung", "rang", "der wievielte", "die wievielte", "wievielter bin", "vielte bin")),
                     (1, ("wo bin ich", "wo liege ich", "wo stehe ich", "wo lieg ich", "wo steh ich", "wie liege ich", "wie stehe ich"))),
        "last_lap": ((2, ("letzte runde", "letzten runde", "rundenzeit", "letzte zeit", "vorige runde")),
                     (1, ("war die runde", "war meine runde", "meine zeit", "gute runde", "wie schnell war ich", "zeit gefahren", "das eine runde")),
                     (0.6, ("wie schnell", "wie gut war")), (0.2, ("runde", "zeit", "war"))),
        "time_left": ((1, ("wie lange noch", "wie lang noch", "restzeit", "restliche zeit", "runden noch", "noch runden", "ende des rennens", "zu ende", "zeit noch",
                           "noch zeit", "minuten noch", "noch minuten", "bis zum ende", "bis zum ziel", "bis ins ziel", "wie lange geht", "wie lang geht", "wie lange dauert", "wie lang dauert", "was kommt noch", "wann ist schluss", "wann ist ende", "rennen vorbei")),
                      (0.3, ("noch", "übrig", "wie lange"))),
        "start": ((2, ("wann start", "wann starten", "wann beginnt", "wann geht los", "wann geht's los", "wann fängt an", "wann grün", "startzeit", "rennstart", "rennbeginn", "beginn des rennens")),
                  (4.5, ("bis zum start", "bis start", "zum rennstart", "bis es losgeht", "bis zum beginn"))),  # geht "wie lange noch" vor
        "clock": ((1, ("uhrzeit", "uhr", "wie spät")),),  # nur 1: "Um wie viel Uhr ist Fahrerwechsel?" fragt nach dem Stint
        "ahead": ((2, ("vor mir", "vordermann", "vorne", "vorn", "voraus", "vor uns")), (1.2, ("weit zum nächsten", "abstand zum nächsten")), (0.6, ("abstand", "lücke")), (0.2, ("wer", "wie weit"))),
        "behind": ((2, ("hinter mir", "hintermann", "hinten", "hinter uns", "verfolger")), (0.6, ("abstand", "lücke")), (0.2, ("wer", "wie weit"))),
        "corner": ((2, ("kurve", "kurven", "kehre", "schikane", "bremspunkt")), (0.3, ("nächste", "nächsten", "tipp", "bremsen"))),
        "stint": ((2, ("stint", "stintplan", "fahrerwechsel", "bin ich dran", "ich dran", "löst mich ab", "ablösung", "nächste fahrer", "nächster fahrer",
                       "wer fährt als nächstes", "wer fährt danach", "mein stimmt", "meinem stimmt", "wann steige ich aus", "wann steig ich aus", "wann darf ich raus", "muss ich noch fahren", "fahre ich noch", "übernimmt")), (0.6, ("box", "boxenstopp", "wechsel")), (0.2, ("wann",))),
        "repeat": ((2, ("noch einmal", "sag das", "du das sagen", "was hast du gesagt", "hast du gesagt", "wie bitte", "nicht verstanden", "nicht gehört")),
                   (4.5, ("wiederhole", "wiederholen"))),  # sonst steckt "wieder" darin: "Kannst du wieder ..."
        "incidents": ((2, ("incident", "incidents", "zwischenfall", "zwischenfälle", "vorfälle", "strafpunkte", "wie viele x", "inzidenz", "inzidenzen")),),  # so hört das deutsche Sprachmodell "Incidents", das Wort selbst kennt es nicht
        "weather": ((2, ("wetter", "regen", "regnet", "regnen", "strecke nass", "strecke trocken", "strecke feucht", "strecke rutschig", "warm ist die strecke", "heiß ist die strecke",
                         "streckentemperatur", "es nass")),
                    (4.5, ("brauche ich regenreifen", "brauch ich regenreifen", "muss ich regenreifen", "zustand der strecke", "zustand strecke", "streckenzustand"))),
        "damage": ((2, ("schaden", "schäden", "kaputt", "beschädigt", "beschädigung", "defekt", "motor", "überhitzt", "zu heiß", "mit dem auto los", "auto los", "geht es dem auto", "geht's dem auto",
                        "auto in ordnung", "auto okay", "auto heil", "auto noch ganz", "zustand", "fahrzeugzustand", "geht es dem fahrzeug", "fahrzeug in ordnung")),
                   (4.5, ("dauert die reparatur", "dauert reparatur", "lange reparatur", "dauert das reparieren", "wird repariert", "muss ich reparieren", "muss was repariert",
                          "muss etwas repariert",  # sonst wäre es ein Boxenbefehl
                          "etwas kaputt", "was kaputt", "kaputt gegangen"))),  # „Unfall“ versteht die Erkennung oft als „Vorfälle“
        # So hört das deutsche Sprachmodell "Force Feedback": "vorige Feedback", "fort Feedback" oder "Vorfälle Feedback" (deshalb 3), "FFB" als "f b" und "clippt" als "klipp"
        "ffb": ((3, ("feedback",)), (2, ("ffb", "f b", "lenkkraft", "lenk kraft", "lenkkräfte", "lenkrad eingestellt", "lenkung eingestellt", "stark ist lenkrad", "stark ist lenkung")),),
        "clipping": ((4.5, ("clipping", "clippt", "clippen", "klipp")),),  # geht vor: "Clippt das Force Feedback?"
        "name": ((2, ("heißt du", "du heißt", "dein name", "deinen namen", "nennst du dich", "wer bist du")),),
        "food": ((2, ("du gegessen",)),),
        "everything": ((2, ("antwort auf alles", "antwort auf alle fragen", "sinn des lebens")),),
        "quiet_on": ((2, ("funkstille", "in ruhe", "gib ruhe", "sei still", "sei ruhig", "sei leise", "still sein", "ruhig sein", "leise sein", "nichts hören", "halt den mund", "halt die klappe", "nicht reden",
                          "nicht mehr reden", "rede nicht", "nicht sprechen", "hör auf zu reden", "nichts mehr sagen", "schweig", "stumm", "keine ansagen",
                          "rede weniger", "red weniger", "weniger reden", "redest zu viel", "redest mir zu viel", "rede mir zu viel", "ist mir zu viel", "ist das zu viel", "halt maul", "nicht so viel", "du nervst")),
                     (0.6, ("ruhe", "klappe"))),  # allein zu wenig: So hört Vosk auch manch anderes kurze Wort, deshalb wird nachgefragt
        "quiet_off": ((3, ("wieder reden", "wieder sprechen", "wieder ansagen", "rede wieder", "red wieder", "sprich wieder", "melde dich wieder", "darfst wieder",
                           "kannst wieder", "funkstille aus", "funkstille beenden", "funkstille vorbei", "funkstille ende", "funkstille aufheben",
                           "keine funkstille", "nicht mehr still", "nicht mehr ruhig", "nicht mehr stumm")),
                      (1, ("kannst reden", "darfst reden", "kannst sprechen", "darfst sprechen"))),
        "pit": ((3, ("tanken", "nachtanken", "volltanken", "auftanken", "voll tanken", "tank voll machen", "tank auffüllen", "reifen", "reifenwechsel", "regenreifen", "trockenreifen", "slicks", "reparieren", "reparatur", "schnellreparatur", "scheibe", "frontscheibe", "windschutzscheibe")),),
    },
    "en": {
        "fuel": ((2, ("fuel", "gas", "petrol", "tank")), (4.5, ("do i need to refuel", "do i have to refuel", "need fuel", "need more fuel")),
                 (0.3, ("enough", "litres", "liters", "gallons", "how far", "empty", "consumption", "make it"))),
        "position": ((2, ("position", "place", "placed", "rank")), (1, ("where am i", "how am i doing"))),
        "last_lap": ((2, ("last lap", "lap time", "laptime", "previous lap", "last time")), (1, ("was that lap", "was my lap", "my time")),
                     (0.6, ("how fast", "how quick")), (0.2, ("lap", "time", "was"))),
        "time_left": ((1, ("how long", "time left", "laps left", "time remaining", "laps remaining", "laps to go", "time to go", "many laps", "much time",
                           "much longer", "race over", "until the end", "to the end", "to the finish")), (0.3, ("left", "remaining", "still"))),
        "start": ((2, ("when start", "when does start", "when begin", "when do we go", "when go green", "start time", "race start", "start of the race")),
                  (4.5, ("to the start", "until the start", "till the start", "before the start", "until we start", "time does the race start"))),
        "clock": ((1, ("what time is it", "what is the time", "what's the time", "time of day", "o'clock", "clock")),),
        "ahead": ((2, ("ahead", "in front", "front of me")), (0.6, ("gap", "distance")), (0.2, ("who", "how far"))),
        "behind": ((2, ("behind", "chasing me")), (0.6, ("gap", "distance")), (0.2, ("who", "how far"))),
        "corner": ((2, ("corner", "turn", "chicane", "braking point", "hairpin")), (0.3, ("next", "tip", "brake"))),
        "stint": ((2, ("stint", "stint plan", "driver change", "driver swap", "am i up", "my turn", "takes over", "taking over", "next driver", "who drives next", "when do i get out", "do i get out",
                       "who is driving next")), (0.6, ("box", "pit", "pit stop")), (0.2, ("when",))),
        "damage": ((2, ("damage", "damaged", "broken", "engine", "overheating", "too hot", "wrong with the car", "how is the car", "car okay", "car ok", "car all right", "condition")),
                   (4.5, ("long are the repairs", "long are repairs", "repairs take", "repair take", "long to repair", "need repairs", "need to repair", "have to repair"))),
        "repeat": ((2, ("repeat", "say again", "say that again", "once more", "did you say", "did not get that", "didn't get that")),),
        "incidents": ((2, ("incident", "incidents", "penalty points", "many x")),),
        "weather": ((2, ("weather", "rain", "raining", "track wet", "track dry", "track damp", "track slippery", "track temperature", "get wet", "hot is the track")), (4.5, ("need wet tyres", "need wet tires", "condition of the track", "track condition", "track conditions"))),
        "ffb": ((2, ("feedback", "ffb", "f f b", "steering force", "wheel force", "wheel strength", "strong is the wheel", "strong is the steering")),),
        "clipping": ((4.5, ("clipping", "clips", "clip")),),
        "name": ((2, ("your name", "who are you", "are you called")),),
        "food": ((2, ("did you eat", "have you eaten")),),
        "everything": ((2, ("answer to everything", "meaning of life")),),
        "quiet_on": ((2, ("radio silence", "quiet", "silence", "shut up", "stop talking", "do not talk", "don't talk", "no talking", "talk less", "talk too much", "talking too much", "talk so much", "leave me alone", "mute")),),
        "quiet_off": ((3, ("talk again", "speak again", "can talk", "may talk", "start talking", "silence off", "end radio silence", "silence over", "no more silence",
                           "come back", "unmute")),),
        "pit": ((3, ("refuel", "add fuel", "fill up", "fill the tank", "tyres", "tires", "tyre", "tire", "wets", "slicks", "repair", "repairs", "windscreen", "windshield")),),
    },
}
# Sagen nichts über den Inhalt und stehen sonst mitten in einer Wendung ("sei mal ruhig")
FILLERS = {"de": frozenset(("mal", "nochmal", "denn", "eigentlich", "doch", "jetzt", "gerade", "grad", "eben", "äh", "ähm")),
           "en": frozenset(("just", "now", "currently", "uh", "um", "please"))}
# Zusammen mit dem Namen eines Freundes: die erste passende gilt. Ohne Namen gilt davon nichts, deshalb steht es nicht in INTENTS.
FRIEND = {
    "de": {"friend_pit": ("box", "an boxen", "in boxen", "boxengasse", "boxenstopp"),
           "friend_gap": ("wie weit", "abstand", "vorsprung", "rückstand", "vor mir", "hinter mir", "wie nah"),
           "friend_lap": ("wie schnell", "rundenzeit", "rundenzeiten", "letzte runde", "bestzeit", "beste runde", "zeit", "zeiten", "gefahren"),
           "friend": ("platz", "position", "platzierung", "rang", "wievielte", "wievielter", "vielte", "wo ist", "wo liegt", "wo steht", "wo fährt", "wo bleibt", "wie liegt", "wie steht")},
    "en": {"friend_pit": ("pit", "pits", "pitting", "box"),
           "friend_gap": ("how far", "gap", "ahead of me", "behind me", "how close"),
           "friend_lap": ("how fast", "how quick", "lap time", "lap times", "last lap", "best lap", "time"),
           "friend": ("position", "place", "where is", "where's", "how is")},
}
SMALL_TALK = ("name", "food", "everything")  # feste Antwort, auch ohne Session
YES = {"de": ("ja", "jawohl", "genau", "richtig", "stimmt", "jo", "jep", "korrekt", "bitte"), "en": ("yes", "yeah", "yep", "correct", "right", "exactly", "please")}
NO = {"de": ("nein", "ne", "nee", "nö", "falsch", "egal", "vergiss", "abbrechen"), "en": ("no", "nope", "wrong", "never", "forget", "cancel")}

# Für die Spracherkennung: häufige Wörter rund um die Fragen. Ohne sie presst sie Fremdes in die Wörter, die etwas auslösen.
COMMON = {
    "de": ("ich du er sie es wir der die das den dem des da ein eine einen einer mein meine meinem mir mich dir ist sind war hab habe haben hat bin wird wie was wer wo wann wohin "
           "warum viel viele wieviel wieviele welche welchem welcher welchen wievielte noch bis zum zur zu auf für mit nach von in im an am und oder aber gib sag sage frag bitte danke nicht "
           "kein keine schon bald gleich groß weit weg schnell gut hier so auch nur neu neue neuen nächste nächster letzte letzten rennen rennens runde runden auto autos fahrzeug fahrzeugs fahrzeuges idiot essen "
           "kommt komme komm macht mach geht gehen dauert liegt fährt fahre fahren muss kann kannst darf soll wieder jemand einer alles druck wetter regen zwei drei vier fünf zehn "
           "voll tanke putzen putze reinigen reinige sauber wischen repariere schnelle genug schluss will wollen möchte "
           "vorderachse hinterachse vorderreifen hinterreifen hinter trocken trockene links linke linken rechts rechte rechten vordere vorderen hintere hinteren ohne wechseln wechsle bestellen bestellt abbestellen abwählen bestelle wähle ab frische alle beide beiden keinen seite rennende "
           "minuten stunde stunden sekunden meter kilometer fahrer wechsel box boxen stopp zeit stand füllung inhalt punkt "
           "unfall unfälle gegangen gewesen bei beim meinen sehr hoffentlich "
           "kaffee tee trinken hole holen hol heute morgen gestern abend schön schöner fenster tür aufmachen"),
    "en": ("i you he she it we they the a an my me your is are was were have has had do does did am be will can could may should how what who where when why which much many more left "
           "still until to for with of in on at and or but give tell say please thanks not no any some already soon big far away fast good here there new next last race lap laps car cars "
           "driver drivers idiot food weather rain come comes make makes go going get out need want again everything two three four five ten minutes hour hours seconds time point change plan stop "
           "full add fill up "
           "clean quick "
           "wet dry slick switch left lefts right rights front fronts rear rears without order ordered cancel clear fresh all four only both side "
           "coffee tea drink today tomorrow yesterday evening nice lovely window door open"),
}


# Nur als ganzer Satz: In "Was ist kaputt?" steckt das Wort auch
WHOLE = {"de": {"was": "repeat", "hä": "repeat"}, "en": {"what": "repeat", "pardon": "repeat"}}

_COMMON = {lang: frozenset((*common.split(), *YES[lang], *NO[lang], *(w.casefold() for w in number_words(lang)))) for lang, common in COMMON.items()}


def vocabulary(lang: str) -> list[str]:
    """Alle Wörter, die für die Zuordnung zählen, dazu gewöhnliche; was die Erkennung nicht kennt, lässt sie selbst weg."""
    known = {w for hints in INTENTS[lang].values() for _, phrases in hints for p in phrases for w in words(p)}
    known |= {w for phrases in FRIEND[lang].values() for p in phrases for w in words(p)}
    known |= set(number_words(lang))  # alle: Eine Zahl, die fehlt, hört die Erkennung als ähnliche, "zwölf" als "zwei"
    return sorted(known | switches.vocabulary(lang) | practice.vocabulary(lang) | set(WHOLE[lang]) | set(COMMON[lang].split()) | FILLERS[lang] | set(YES[lang]) | set(NO[lang]))


@dataclass(frozen=True)
class Heard:
    """sure: genau eine Absicht. ask: ein oder zwei Vorschläge zum Nachfragen. no: Rückfrage verneint. unknown: nichts erkannt."""

    kind: str
    intents: tuple[str, ...] = ()
    confidence: float = 0.0
    who: str = ""  # bei "friend…": nach wem gefragt wird


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.replace("’", "'").casefold())


def _alike(heard: str, wanted: str) -> float:
    """1 = dasselbe Wort, sonst die Ähnlichkeit; 0 = ein anderes."""
    if heard == wanted:
        return 1.0
    if len(heard) < MIN_FUZZY or len(wanted) < MIN_FUZZY:
        return 0.0
    if heard.startswith(wanted):  # "Spritstand", "Kurvenausgang"
        return 1.0
    if wanted in EXACT:
        return 0.0
    ratio = SequenceMatcher(None, heard, wanted, autojunk=False).ratio()
    return ratio if ratio >= (SIMILAR if len(heard) == len(wanted) else SIMILAR_LENGTH) else 0.0


def _from(phrase: list[str], heard: list[str], start: int) -> float:
    """Wendung ab diesem Wort; insgesamt dürfen MAX_GAP Wörter dazwischenstehen ("Runden sind es noch")."""
    quality, at, skipped = _alike(heard[start], phrase[0]), start, 0
    for wanted in phrase[1:]:
        if not quality:
            return 0.0
        options = [(_alike(h, wanted), -gap) for gap, h in enumerate(heard[at + 1:at + 2 + MAX_GAP - skipped])]
        found, gap = max(options, default=(0.0, 0))
        quality, at, skipped = min(quality, found), at + 1 - gap, skipped - gap
    return quality * (GAP_QUALITY if skipped else 1.0)


def _find(phrase: list[str], heard: list[str]) -> float:
    """Wie gut die Wendung im Satz vorkommt; die Erkennung trennt auch Zusammengesetztes ("Vorder Mann")."""
    best = max((_from(phrase, heard, i) for i in range(len(heard))), default=0.0)
    if len(phrase) == 1 and best < 1:
        joined = max((_alike(a + b, phrase[0]) for a, b in zip(heard, heard[1:])), default=0.0)
        best = max(best, joined if joined >= SIMILAR_JOINED else 0.0)
    return best


def content(text: str, lang: str) -> list[str]:
    """Die Wörter, auf die es ankommt."""
    return [w for w in words(text) if w not in FILLERS[lang]]


def rank(text: str, lang: str, own: Own | None = None) -> list[tuple[str, float, float]]:
    """Alle infrage kommenden Absichten, die beste zuerst: (Absicht, Punkte zum Vergleichen, Sicherheit 0 bis 1)."""
    heard, found = content(text, lang), []
    for intent, hints in INTENTS[lang].items():
        # Eigenes nur aus Allerweltswörtern steckt in zu vielen Sätzen: Das gilt nur als ganzer Satz, siehe understand()
        if mine := tuple(" ".join(c) for p in (own or {}).get(intent, ()) if not _COMMON[lang].issuperset(c := content(p, lang))):
            hints = (*hints, (OWN_WEIGHT, mine))
        hits = sorted(((weight * quality, min(1.0, weight) * quality) for weight, phrases in hints
                       if (quality := max(_find(words(p), heard) for p in phrases))), reverse=True)
        if hits:
            found.append((intent, sum(points for points, _ in hits), min(1.0, hits[0][1] + 0.5 * sum(sure for _, sure in hits[1:]))))
    return sorted(found, key=lambda x: -x[1])


def _friend(said: list[str], lang: str, names: Names) -> tuple[str, str] | None:
    """(Thema aus FRIEND, Freund), nach dem gefragt wird. Namen müssen genau stimmen, geraten wird keiner."""
    for who, called in names.items():
        for name in sorted((words(c) for c in called), key=len, reverse=True):
            at = next((i for i in range(len(said) - len(name) + 1) if name and said[i:i + len(name)] == name), None)
            if at is None:
                continue
            rest = said[:at] + said[at + len(name):]
            for topic, phrases in FRIEND[lang].items():
                if any(_find(words(p), rest) >= GAP_QUALITY for p in phrases):
                    return topic, who
    return None


def learned(text: str, lang: str, own: Own | None) -> bool:
    """Genau so hat der Benutzer es einer Absicht beigebracht."""
    said = content(text, lang)
    return any(content(p, lang) == said for phrases in (own or {}).values() for p in phrases)


def understand(text: str, lang: str, own: Own | None = None, names: Names | None = None) -> Heard:
    said = content(text, lang)
    for intent, phrases in (own or {}).items():
        if any(content(p, lang) == said for p in phrases):  # genau so gelernt
            return Heard("sure", (intent,), 1.0)
    if whole := WHOLE[lang].get(" ".join(words(text))):
        return Heard("sure", (whole,), 1.0)
    if friend := _friend(said, lang, names or {}):
        return Heard("sure", friend[:1], 1.0, friend[1])
    ranked = [r for r in rank(text, lang, own) if r[2] >= MAYBE]
    if not ranked:
        return Heard("unknown")
    intent, points, confidence = ranked[0]
    rivals = [r[0] for r in ranked[1:] if r[1] >= CLOSE * points]
    if rivals:
        return Heard("ask", (intent, rivals[0]), confidence)
    return Heard("sure" if confidence >= SURE else "ask", (intent,), confidence)


class Dialog:
    """Merkt sich die letzte Rückfrage, damit "ja", "nein" oder eines der beiden Themen als Antwort genügt."""

    def __init__(self) -> None:
        self._asked: tuple[str, ...] = ()
        self._until = 0.0

    def hear(self, text: str, lang: str, now: float, own: Own | None = None, names: Names | None = None) -> Heard:
        asked = self._asked if now < self._until else ()
        self._asked = ()
        said = words(text)
        result = understand(text, lang, own, names)
        if asked and result.kind != "sure":
            if said and said[0] in NO[lang]:
                return Heard("no")
            named = [r[0] for r in rank(text, lang, own) if r[0] in asked]
            if len(asked) == 1 and (named or (said and said[0] in YES[lang])):
                return Heard("sure", asked, 1.0)
            if len(named) == 1:
                return Heard("sure", (named[0],), 1.0)
        if result.kind == "ask":
            self._asked, self._until = result.intents, now + ANSWER_S
        return result
