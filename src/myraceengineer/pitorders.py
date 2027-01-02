"""Reifen, Sprit, Schnellreparatur und Scheibe für den nächsten Boxenstopp bestellen: was gemeint ist und ob iRacing es übernommen hat.

Bestellt wird immer der ganze Satz: "nur links" heißt links wechseln und rechts nicht. Ist nicht eindeutig, welche Reifen gemeint
sind, oder steckt noch anderes im Satz ("Die Reifen hinten bauen ab"), wird nichts bestellt. Beim Tanken zählt die Menge, die dazukommt.
Ob es geklappt hat, zeigt erst das Boxenmenü (PitSvFlags, PitSvFuel); iRacing antwortet nicht.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from myraceengineer.numberwords import number_words
from myraceengineer.understanding import content
from myraceengineer.watchers.pitstop import EXTRAS, FUEL, TYRES

Wheels = frozenset[str]
ALL: Wheels = frozenset(TYRES)
NONE: Wheels = frozenset()
SIDES = {"left": frozenset(("lf", "lr")), "right": frozenset(("rf", "rr")), "front": frozenset(("lf", "rf")), "rear": frozenset(("lr", "rr"))}
ACROSS = (("left", "right"), ("front", "rear"))


@dataclass(frozen=True, slots=True)
class Order:
    wheels: Wheels
    compound: str = ""  # "wet", "dry" oder leer = Mischung bleibt


@dataclass(frozen=True, slots=True)
class Fuel:
    litres: int  # die dazukommen sollen; 0 = nicht tanken
    full: bool = False  # so viel, wie hineinpasst; die Menge folgt aus der Tankgröße, siehe amount()
    finish: bool = False  # so viel, wie bis zum Ziel fehlt; die Menge folgt aus dem Verbrauch, siehe to_finish()


@dataclass(frozen=True, slots=True)
class Extra:
    """Häkchen für die Scheibe ("tearoff") oder die Schnellreparatur ("fast_repair"). Gewöhnliche Schäden repariert die Crew immer."""

    kind: str
    on: bool = True


Orders = tuple[Order | Fuel | Extra, ...]
NOTHING: Orders = (Order(NONE), Fuel(0), *(Extra(kind, on=False) for kind in EXTRAS))  # alles abbestellt
# Knopf -> Bestellung. Die Knöpfe für Scheibe und Schnellreparatur heißen wie in EXTRAS und schalten um.
BUTTONS: dict[str, Orders] = {"tyres": (Order(ALL),), "no_tyres": (Order(NONE),), "refuel": (Fuel(0, finish=True),), "no_fuel": (Fuel(0),), "no_service": NOTHING}
MAX_LITRES = 200  # mehr fasst kein Tank: ein Hörfehler

WAIT_S = 2.0  # s: so lange darf das Boxenmenü für die Änderung brauchen

ASK, UNCLEAR = "ask", "unclear"  # gefragt, was bestellt ist; oder nicht zu verstehen
ASK_FUEL, UNCLEAR_FUEL = "ask_fuel", "unclear_fuel"  # dasselbe beim Tanken
ASK_ALL, UNCLEAR_ALL = "ask_all", "unclear_all"  # gefragt nach allem; oder mehreres, Scheibe oder Reparatur nicht zu verstehen

_TYRE = {"de": ("reifen", "reifenwechsel", "vorderreifen", "hinterreifen"), "en": ("tyre", "tyres", "tire", "tires")}
_COMPOUND = {"de": {"wet": ("regenreifen",), "dry": ("trockenreifen", "slicks")},
             "en": {"wet": ("wets",), "dry": ("dries", "slicks")}}
# Die Erkennung trennt Zusammengesetztes: "Regen Reifen", "trocken Reifenwechsel"; statt "Regen" auch "reden"
_FIRST = {"de": {"regen": "regenreifen", "reden": "regenreifen", "trocken": "trockenreifen", "trockene": "trockenreifen", "hinter": "hinterreifen", "vorder": "vorderreifen"},
          "en": {"wet": "wets", "rain": "wets", "dry": "dries", "slick": "slicks"}}
_SIDE: dict[str, dict[str, tuple[str, ...]]] = {"de": {"left": ("links", "linke", "linken"), "right": ("rechts", "rechte", "rechten"),
                "front": ("vorne", "vorn", "vordere", "vorderen", "vorderachse", "vorderreifen"), "rear": ("hinten", "hintere", "hinteren", "hinterachse", "hinterreifen")},
         "en": {"left": ("left", "lefts"), "right": ("right", "rights"), "front": ("front", "fronts"), "rear": ("rear", "rears")}}
_NOT = {"de": ("kein", "keine", "keinen", "nicht", "ohne", "abbestellen", "abwählen"), "en": ("no", "not", "don't", "without", "cancel")}
_CANCEL = {"de": frozenset(("abbestellen", "abwählen")), "en": frozenset(("cancel",))}  # mit einem zweiten Nein ("nicht abbestellen") bleibt offen, was gelten soll
_BEFORE = {"de": ("kein", "keine", "keinen", "ohne"), "en": ("no", "without", "don't")}  # gehört zu dem, was danach kommt
_DO = {"de": ("wechseln", "wechsel", "wechsle", "reifenwechsel", "bestellen", "neue", "neuen", "frische", "alle", "vier", "bitte"),
       "en": ("change", "switch", "order", "new", "fresh", "all", "four", "please")}
_QUESTION = {"de": ("wie", "was", "welche", "warum", "wann", "sind", "ist", "muss", "soll", "sollen", "brauche", "brauchen", "hast", "habe", "haben"),
             "en": ("how", "what", "which", "why", "when", "are", "is", "do", "did", "should", "have")}
_ORDERED = {"de": ("bestellt",), "en": ("ordered",)}
_ONLY = {"de": "nur", "en": "only"}
_AND = {"de": ("und",), "en": ("and",)}
_ONTO = {"de": "auf", "en": "to"}
_SMALL = {"de": frozenset("die den der das beide beiden und auf an am seite mir uns ich wir will wollen möchte brauche brauchen beim zum nächsten box auch boxenstopp stopp stop "
                          "mach mache gib einen ein danke".split()),
          "en": frozenset("do the both and on to side me us i we want need at for next pit box stop give get put a set of my".split())}

# "Box, ..." und "Boxenstopp: ..." dürfen davorstehen und ändern nichts
_CALL = {"de": frozenset(("box", "boxen", "boxenstopp", "stopp", "stop")), "en": frozenset(("box", "pit", "stop"))}

_FILL = {"de": frozenset(("tanken", "tanke", "nachtanken", "auftanken", "volltanken")), "en": frozenset(("refuel", "fuel", "add", "fill"))}
_FULL = {"de": frozenset(("voll", "volltanken")), "en": frozenset(("full", "up"))}
_LITRES = {"de": frozenset(("liter", "l")), "en": frozenset(("litre", "litres", "liter", "liters", "l"))}
_TANK = {"de": frozenset(("sprit", "benzin", "kraftstoff", "tank")), "en": frozenset(("fuel", "gas", "tank"))}
_FUEL_SMALL = {"de": frozenset("ich wir will wollen möchte noch bitte den das box boxenstopp stopp stop beim zum nächsten machen mach mache danke nur mit".split()),
               "en": frozenset("i we want need please the it to with of a at next pit box stop only tank".split())}
_GOAL = {"de": frozenset(("ziel", "ende", "schluss", "rennende")), "en": frozenset(("finish", "end"))}
# "bist (im) Ziel": so kommt "bis zum Ziel" manchmal an
_GOAL_SMALL = {"de": frozenset("bis bist im ins in zum für fürs so viel genug rennen rennens des".split()), "en": frozenset(("until", "till", "for", "race"))}
_WANT = {"de": frozenset(("ich", "will", "möchte", "bitte", "noch")), "en": frozenset(("i", "want", "of"))}  # "Ich will vierzig Liter"

_EXTRA = {"de": {"tearoff": frozenset(("scheibe", "frontscheibe", "windschutzscheibe")), "fast_repair": frozenset(("reparatur", "schnellreparatur", "reparieren", "repariere"))},
          "en": {"tearoff": frozenset(("windscreen", "windshield")), "fast_repair": frozenset(("repair", "repairs"))}}
_EXTRA_SMALL = {"de": {"tearoff": frozenset("die der neue neuen sauber putzen putze reinigen reinige wischen wechseln wechsel machen mach mache bitte ich will wir wollen möchte auch beim nächsten stopp".split()),
                       "fast_repair": frozenset("die eine das den auto schaden schäden schnell schnelle bitte ich will wir wollen möchte machen mach mache auch beim nächsten stopp".split())},
                "en": {"tearoff": frozenset("the a new clean change i want also at next stop".split()), "fast_repair": frozenset("the a car damage fast quick i want also at next stop".split())}}

# "Alles abbestellen", "Bestell alles ab"; "bestellt" hört die Erkennung manchmal statt "bestell"
_EVERYTHING = {"de": "alles", "en": "everything"}
_CLEAR = {"de": (frozenset(("abbestellen",)), frozenset(("abwählen",)), *(frozenset((verb, "ab")) for verb in ("bestell", "bestelle", "bestellt", "wähl", "wähle"))),
          "en": (frozenset(("cancel",)), frozenset(("clear",)))}
_CLEAR_SMALL = {"de": frozenset("bitte wieder beim für den nächsten stopp boxenstopp".split()), "en": frozenset("please for the next pit stop".split())}


_BEFORE_LITRES = {"neuen": "neun", "einen": "ein"}  # "neuen Liter": So hört die Erkennung "neun Liter"
# casefold wie words(): aus "dreißig" wird "dreissig"
_NUMBER = {lang: {word.casefold(): n for word, n in number_words(lang).items()} for lang in ("de", "en")}


def _joined(said: list[str], lang: str) -> list[str]:
    out: list[str] = []
    for word in said:
        if out and word in _TYRE[lang] and (whole := _FIRST[lang].get(out[-1])):
            out[-1:] = [whole, "wechsel"] if word == "reifenwechsel" else [whole]
        elif lang == "de" and word == "von" and out and out[-1] in _TYRE[lang]:
            out.append("vorn")  # so hört die Erkennung "Reifen vorn links"
        else:
            out.append(word)
    return out


def _said(text: str, lang: str) -> list[str]:
    """Die Wörter ohne den Ruf "Box" am Anfang."""
    said = content(text, lang)
    while said and said[0] in _CALL[lang]:
        del said[0]
    return said


def _keeps(said: Iterable[str], lang: str) -> bool:
    """"Reifen nicht abbestellen": keine Bestellung, aber erst recht keine Abbestellung."""
    no = set(said) & set(_NOT[lang])
    return bool(no & _CANCEL[lang]) and not no <= _CANCEL[lang]


def _amount(said: list[str], lang: str) -> tuple[int | None, list[str]]:
    """Die genannte Zahl und die übrigen Wörter; None = keine oder keine eindeutige, dann bleiben die Zahlwörter übrig."""
    at = [i for i, w in enumerate(said) if w.isdecimal() or w in _NUMBER[lang]]
    if not at:
        return None, said
    span = said[at[0]:at[-1] + 1]
    values = [int(w) if w.isdecimal() else _NUMBER[lang][w] for w in span if w not in _AND[lang]] if all(w in _AND[lang] or i + at[0] in at for i, w in enumerate(span)) else []
    joined = [w for w in span if w in _AND[lang]]
    ones, tens = (values[-2:] if lang == "de" else values[:-3:-1]) if len(values) > 1 else (0, 0)
    if len(values) == 1:
        value = values[0]
    elif len(values) == 2 and 0 < ones < 10 and 20 <= tens < 100 and tens % 10 == 0 and (lang == "en") != bool(joined):  # "fünf und vierzig", "forty five"
        value = ones + tens
    elif len(values) == 2 and _NUMBER[lang].get(span[0]) == 100 and values[1] < 100 or len(values) == 2 and values == [1, 100] and not joined:  # "hundert zehn", "einhundert zwei", "one hundred"
        value = 100 + values[1] % 100
    else:
        return None, said
    return value, said[:at[0]] + said[at[-1] + 1:]


def parse_fuel(text: str, lang: str) -> Fuel | str | None:
    """Gewünschte Menge, ASK_FUEL, UNCLEAR_FUEL oder None, wenn es nicht ums Tanken geht."""
    said = _said(text, lang)
    if any(w in _ORDERED[lang] for w in said):
        return ASK_FUEL if not (_FILL[lang] | _TANK[lang] | _LITRES[lang]).isdisjoint(said) else None
    if lang == "de":  # so trennt die Erkennung "volltanken" und "auftanken", und so hört sie "ich will"
        said = [w for i, w in enumerate(said) if not (w in ("auf", "nach") and said[i + 1:i + 2] == ["tanken"] or w in ("wie", "viel") and said[:i] == ["ich"])]
        said = [_BEFORE_LITRES.get(w, w) if not _LITRES["de"].isdisjoint(said[i + 1:i + 2]) else w for i, w in enumerate(said)]
    litres, rest = _amount(said, lang)
    words = set(rest)
    fill, full = not words.isdisjoint(_FILL[lang]), not words.isdisjoint(_FULL[lang])
    if not fill:
        if litres is not None and _LITRES[lang] & words and words <= _LITRES[lang] | _TANK[lang] | _WANT[lang]:  # kurz: "Vierzig Liter"
            return Fuel(litres) if 0 < litres <= MAX_LITRES else UNCLEAR_FUEL
        if not (full and "tank" in words and (lang == "en" or words & {"machen", "mach", "mache", "bitte"})):  # "Tank voll machen"; "(Ist der) Tank voll" ist keine Bestellung
            return None
    negative, finish = not words.isdisjoint(_NOT[lang]), not words.isdisjoint(_GOAL[lang])
    if finish:
        words -= _GOAL[lang] | _GOAL_SMALL[lang]
    if not words <= _FILL[lang] | _FULL[lang] | _LITRES[lang] | _TANK[lang] | _FUEL_SMALL[lang] | set(_NOT[lang]):
        return UNCLEAR_FUEL
    if finish:
        return Fuel(0, finish=True) if litres is None and not full and not negative else UNCLEAR_FUEL
    if negative:
        return Fuel(0) if litres is None and not full and not _keeps(words, lang) else UNCLEAR_FUEL
    if full or "fill" in words and "tank" in words:
        return Fuel(0, full=True) if litres is None else UNCLEAR_FUEL
    return Fuel(litres) if litres is not None and 0 < litres <= MAX_LITRES else UNCLEAR_FUEL


def _parse_extra(text: str, lang: str, kind: str) -> Extra | str | None:
    """Scheibe oder Schnellreparatur an oder ab, ASK_ALL, UNCLEAR_ALL oder None, wenn es nicht darum geht."""
    said = set(_said(text, lang))
    if said.isdisjoint(_EXTRA[lang][kind]):
        return None
    if not said.isdisjoint(_ORDERED[lang]):
        return ASK_ALL
    if not said <= _EXTRA[lang][kind] | _EXTRA_SMALL[lang][kind] | set(_NOT[lang]) or _keeps(said, lang):
        return UNCLEAR_ALL
    return Extra(kind, on=said.isdisjoint(_NOT[lang]))


def _single(text: str, lang: str) -> list[Order | Fuel | Extra | str]:
    """Was der ganze Text für jedes Thema bedeutet, das darin vorkommt."""
    found = (parse(text, lang), parse_fuel(text, lang), *(_parse_extra(text, lang, kind) for kind in EXTRAS))
    return [f for f in found if f is not None]


def _part(said: list[str], lang: str) -> Order | Fuel | Extra | None:
    """Ein Teil eines Satzes mit mehreren Themen; None, wenn er für sich nicht genau eine Bestellung ist."""
    if said[-1] in _BEFORE[lang]:
        return None
    if len(said) == 1 and said[0] in _TYRE[lang]:  # "Reifen und Scheibe wechseln"
        return Order(ALL)
    found = _single(" ".join(said), lang)
    return found[0] if len(found) == 1 and not isinstance(found[0], str) else None


def _topic(order: Order | Fuel | Extra) -> int:
    return 0 if isinstance(order, Order) else 1 if isinstance(order, Fuel) else 2 + list(EXTRAS).index(order.kind)


def _clears(said: list[str], lang: str) -> bool:
    words = {w for w in said if w not in _CLEAR_SMALL[lang]}
    return any(words == {_EVERYTHING[lang], *verb} for verb in _CLEAR[lang])


def parse_all(text: str, lang: str) -> Orders | str | None:
    """Alles, was bestellt werden soll, nach Themen geordnet ("Volltanken, Reifen wechseln und Scheibe putzen"); sonst eine der Konstanten oben oder None."""
    said, found = _said(text, lang), _single(text, lang)
    if _clears(said, lang):
        return NOTHING
    if not found:
        return ASK_ALL if any(w in _ORDERED[lang] for w in said) and said[0] in _QUESTION[lang] else None
    if len(found) == 1:
        return found[0] if isinstance(found[0], str) else (found[0],)
    if any(w in _ORDERED[lang] for w in said):
        return ASK_ALL
    # Mehreres in einem Satz: Jeder Teil muss für sich eindeutig sein, und es darf nur eine Aufteilung geben
    ways: list[set[Orders]] = [set() for _ in said] + [{()}]  # ab diesem Wort bis zum Ende
    for at in reversed(range(len(said))):
        if said[at] in _AND[lang] and at:
            ways[at] |= ways[at + 1]
        for end in range(at + 1, len(said) + 1):
            if ways[end] and (order := _part(said[at:end], lang)) is not None:
                ways[at] |= {tuple(sorted((order, *rest), key=_topic)) for rest in ways[end] if _topic(order) not in map(_topic, rest)}
    return ways[0].pop() if len(ways[0]) == 1 else UNCLEAR_ALL


def parse(text: str, lang: str) -> Order | str | None:
    """Gewünschte Reifen, ASK, UNCLEAR oder None, wenn es nicht um Reifen geht."""
    said = _joined(_said(text, lang), lang)
    sides = [side for side, names in _SIDE[lang].items() if any(w in names for w in said)]
    short = len(said) > 1 and said[0] == _ONLY[lang] and all(any(w in names for names in _SIDE[lang].values()) for w in said[1:])  # "nur links"
    compounds = [kind for kind, names in _COMPOUND[lang].items() if any(w in names for w in said)]
    if not short and not compounds and not any(w in _TYRE[lang] for w in said):
        return None
    if any(w in _ORDERED[lang] for w in said):
        return ASK
    known = {*_TYRE[lang], *(w for names in _COMPOUND[lang].values() for w in names), *_NOT[lang], *_DO[lang], _ONLY[lang], *_SMALL[lang], *(w for names in _SIDE[lang].values() for w in names)}
    if said[0] in _QUESTION[lang] and not (lang == "en" and said[:2] == ["do", "not"]) or not known.issuperset(said):
        return UNCLEAR
    if any(w in _NOT[lang] for w in said):
        return UNCLEAR if sides or compounds or _keeps(said, lang) else Order(NONE)  # "nicht links" lässt offen, was mit rechts ist
    if compounds:  # eine andere Mischung gibt es nur für alle vier
        return UNCLEAR if sides or len(compounds) > 1 or not any(w in _DO[lang] for w in said) else Order(ALL, compounds[0])
    if not sides and _ONTO[lang] in said:  # "auf (Regen-)Reifen wechseln": ein Wort ging verloren, die alte Sorte wäre falsch
        return UNCLEAR
    wheels = ALL
    for pair in ACROSS:
        named = [side for side in pair if side in sides]
        if len(named) == 1:
            wheels &= SIDES[named[0]]
        elif named and len(sides) > 2:  # "vorne links und hinten rechts"
            return UNCLEAR
    # Unbekannte Wörter lässt die Erkennung weg: "Die Reifen (bauen) hinten (ab)" ist keine Bestellung, nur "Reifen hinten" schon
    places = {*_TYRE[lang], *_AND[lang], *(w for names in _SIDE[lang].values() for w in names)}
    return Order(wheels) if sides and places.issuperset(said) or _ONLY[lang] in said or any(w in _DO[lang] for w in said) else UNCLEAR


def ordered(work: int | None) -> Wheels | None:
    """Reifen mit Häkchen im Boxenmenü."""
    return None if work is None else frozenset(k for k, bit in TYRES.items() if work & bit)


def key(wheels: Iterable[str]) -> str:
    """Schlüssel der Ansage dazu; "" = eine Mischung, für die es keinen festen Satz gibt."""
    wheels = frozenset(wheels)
    if len(wheels) == 1:
        return next(iter(wheels))
    return "all" if wheels == ALL else "none" if not wheels else next((side for side, both in SIDES.items() if both == wheels), "")


class OrderCheck:
    """Wartet nach einer Bestellung, bis das Boxenmenü sie zeigt."""

    def __init__(self) -> None:
        self._wanted: Order | None = None
        self._until = 0.0

    def expect(self, order: Order, now: float) -> None:
        self._wanted, self._until = order, now + WAIT_S

    def update(self, now: float, work: int | None, compound: str | None) -> tuple[bool, Order] | None:
        """(geklappt, was bestellt war), einmal je Bestellung; None = nichts zu melden."""
        if self._wanted is None:
            return None
        order = self._wanted
        done = ordered(work) == order.wheels and order.compound in ("", compound)
        if not done and now < self._until:
            return None
        self._wanted = None
        return done, order


def amount(order: Fuel, tank: float | None) -> Fuel | None:
    """Die Menge für iRacing, höchstens eine Tankfüllung; None = für "voll" fehlt die Tankgröße."""
    if not tank:
        return None if order.full else order
    most = math.ceil(tank)
    return Fuel(most, full=True) if order.full or order.litres >= most else order


def to_finish(fuel: dict | None, tank: float | None, rest: float) -> tuple[Fuel, str] | None:
    """Die Menge, die bis zum Ziel fehlt, mit Reserve; None = Verbrauch oder Renndauer unbekannt.

    fuel: FuelTracker.status(); rest: Rundenanteil bis zum Stopp. Dazu "ok" = reicht, "later" = passt erst bei einem späteren Stopp
    in den Tank, "short" = mehr als eine Füllung. Wann du stoppst, ändert die Menge nicht: Verbrauch und Bedarf sinken gleich.
    """
    if fuel is None or fuel["to_add"] is None:
        return None
    add = fuel["to_add"]
    if not tank:
        return Fuel(math.ceil(add), finish=True), "ok"
    level = max(0.0, fuel["level"] - rest * fuel["per_lap"])
    return Fuel(min(math.ceil(add), math.ceil(tank)), finish=True), "short" if add > tank else "later" if add > tank - level else "ok"


def ordered_fuel(info: dict) -> float | None:
    """Liter laut Boxenmenü; 0 = kein Häkchen beim Tanken, None = unbekannt."""
    work, add = info.get("work"), info.get("fuel_add")
    return None if work is None else 0.0 if not work & FUEL else add


class FuelCheck:
    """Wie OrderCheck, nur fürs Tanken."""

    def __init__(self) -> None:
        self._wanted: Fuel | None = None
        self._until = 0.0

    def expect(self, order: Fuel, now: float) -> None:
        self._wanted, self._until = order, now + WAIT_S

    def update(self, now: float, info: dict, level: float | None) -> bool | None:
        """Hat es geklappt? Einmal je Bestellung; level: Liter im Tank, denn iRacing darf auf den freien Platz kürzen."""
        if self._wanted is None:
            return None
        add, wanted, tank = ordered_fuel(info), self._wanted, info.get("tank")
        done = add is not None and (add == 0 if not wanted.litres else add > 0 and (abs(add - wanted.litres) <= 1 or tank is not None and level is not None and tank - level - 2 <= add < wanted.litres))
        if not done and now < self._until:
            return None
        self._wanted = None
        return done


def ordered_extra(info: dict, kind: str) -> bool | None:
    """Steht das Häkchen? None = unbekannt. Bei der Schnellreparatur steht es auch, wenn es keine gibt; dann zählt es nicht."""
    work = info.get("work")
    return None if work is None else bool(work & EXTRAS[kind]) and (kind != "fast_repair" or info.get("fast_repairs") != 0)


class ExtraCheck:
    """Wie OrderCheck, nur für Scheibe und Schnellreparatur."""

    def __init__(self) -> None:
        self._wanted: dict[str, tuple[bool, float]] = {}

    def expect(self, order: Extra, now: float) -> None:
        self._wanted[order.kind] = order.on, now + WAIT_S

    def update(self, now: float, info: dict) -> list[tuple[bool, str]]:
        """(geklappt, "tearoff" oder "fast_repair"), einmal je Bestellung."""
        ready = [(ordered_extra(info, kind) == on, kind) for kind, (on, until) in self._wanted.items() if ordered_extra(info, kind) == on or now >= until]
        for _, kind in ready:
            del self._wanted[kind]
        return ready

    def toggled(self, kind: str, info: dict) -> Extra:
        """Das Gegenteil von dem, was bestellt ist; was das Boxenmenü noch nicht zeigt, zählt schon."""
        on = self._wanted[kind][0] if kind in self._wanted else ordered_extra(info, kind)
        return Extra(kind, on=not on)


class ClearCheck:
    """Wie OrderCheck, wenn alles abbestellt wurde."""

    def __init__(self) -> None:
        self._until: float | None = None

    def expect(self, now: float) -> None:
        self._until = now + WAIT_S

    def update(self, now: float, info: dict) -> bool | None:
        """Ist alles weg? Einmal je Bestellung."""
        if self._until is None:
            return None
        done = ordered(info.get("work")) == NONE and ordered_fuel(info) == 0 and not any(ordered_extra(info, kind) for kind in EXTRAS)
        if not done and now < self._until:
            return None
        self._until = None
        return done
