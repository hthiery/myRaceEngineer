"""Kurve zum Üben per Sprache wählen: "Diese Kurve üben", "Nächste Kurve üben", "Übe Kurve fünf", "Alle Kurven".

Reine Textverarbeitung; welche Kurve gemeint ist, weiß erst das Coaching (callouts/coaching.py).
"""

from __future__ import annotations

from myraceengineer.numberwords import number_words

LAST, NEXT, ALL = "last", "next", "all"
Wish = str | int  # LAST, NEXT, ALL oder die Nummer der Kurve

_CORNER = {"de": ("kurve", "kurven", "kehre", "schikane"), "en": ("corner", "corners", "turn", "turns", "chicane", "hairpin")}
_PRACTISE = {"de": ("üben", "übe", "übung", "trainieren", "trainiere"), "en": ("practice", "practise", "practicing", "practising", "train", "training")}
_NEXT = {"de": ("nächste", "nächsten", "kommende", "kommenden"), "en": ("next", "upcoming")}
_ALL = {"de": ("alle", "allen"), "en": ("all", "every")}
_STOP = {"de": ("nicht", "aus", "ende", "beenden", "beende", "aufhören", "schluss", "genug", "stopp"), "en": ("stop", "off", "end", "finish", "done", "enough", "no")}
_SMALL = {"de": frozenset("bitte mal wieder jetzt die tipps für zu zurück".split()), "en": frozenset("please now again the tips for to back".split())}
_QUESTION = {"de": frozenset("wie was wer wo wann warum wieso welche welcher welches wieviel".split()),
             "en": frozenset("how what who where when why which".split())}
_EXTRA = {"de": ("eins", "diese", "dieser", "letzte", "letzten", "vorige"), "en": ("this", "that", "last", "previous", "work", "on")}


def vocabulary(lang: str) -> set[str]:
    return {w for group in (_CORNER, _PRACTISE, _NEXT, _ALL, _STOP, _EXTRA) for w in group[lang]} | _SMALL[lang]


def parse(said: list[str], lang: str) -> Wish | None:
    """said: die Wörter des Satzes. None = es geht nicht ums Üben."""
    if lang == "en" and "work on" in " ".join(said):
        said = " ".join(said).replace("work on", "practise").split()
    corner, practise = (next((i for i, w in enumerate(said) if w in group[lang]), None) for group in (_CORNER, _PRACTISE))
    if _QUESTION[lang].intersection(said):
        return None
    if practise is None:  # "Wieder alle Kurven", aber nicht "Zeit in allen Kurven"
        rest = [w for w in said if w not in _SMALL[lang]]
        return ALL if corner is not None and len(rest) == 2 and rest[0] in _ALL[lang] and rest[1] in _CORNER[lang] else None
    if any(w in _STOP[lang] for w in said) and (corner is not None or len(said) <= 3) or corner is not None and any(w in _ALL[lang] for w in said):
        return ALL
    if corner is None:
        return None
    numbers = {**number_words(lang), **({"eins": 1} if lang == "de" else {})}
    after = said[corner + 1] if corner + 1 < len(said) else ""
    if after in numbers or after.isdecimal():
        return numbers[after] if after in numbers else int(after)
    return NEXT if any(w in _NEXT[lang] for w in said) else LAST
