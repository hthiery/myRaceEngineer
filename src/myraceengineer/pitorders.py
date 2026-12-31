"""Reifen für den nächsten Boxenstopp bestellen: was gemeint ist und ob iRacing es übernommen hat.

Bestellt wird immer der ganze Satz: "nur links" heißt links wechseln und rechts nicht. Ist nicht eindeutig, welche Reifen gemeint
sind, oder steckt noch anderes im Satz ("Die Reifen hinten bauen ab"), wird nichts bestellt. Ob es geklappt hat, zeigen erst die Häkchen im Boxenmenü (PitSvFlags); iRacing antwortet nicht.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from myraceengineer.understanding import content
from myraceengineer.watchers.pitstop import TYRES

Wheels = frozenset[str]
ALL: Wheels = frozenset(TYRES)
NONE: Wheels = frozenset()
SIDES = {"left": frozenset(("lf", "lr")), "right": frozenset(("rf", "rr")), "front": frozenset(("lf", "rf")), "rear": frozenset(("lr", "rr"))}
ACROSS = (("left", "right"), ("front", "rear"))


@dataclass(frozen=True, slots=True)
class Order:
    wheels: Wheels
    compound: str = ""  # "wet", "dry" oder leer = Mischung bleibt


WAIT_S = 2.0  # s: so lange darf das Boxenmenü für die Änderung brauchen

ASK, UNCLEAR = "ask", "unclear"  # gefragt, was bestellt ist; oder nicht zu verstehen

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


def parse(text: str, lang: str) -> Order | str | None:
    """Gewünschte Reifen, ASK, UNCLEAR oder None, wenn es nicht um Reifen geht."""
    said = _joined(content(text, lang), lang)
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
        return UNCLEAR if sides or compounds else Order(NONE)  # "nicht links" lässt offen, was mit rechts ist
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
