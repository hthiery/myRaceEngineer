"""Zahlwörter von 1 bis 100, zum Erkennen und zum Verstehen gesprochener Mengen."""

from __future__ import annotations

UNITS = {"de": ("ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"),
         "en": ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")}
TEENS = {"de": ("zehn", "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn"),
         "en": ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")}
TENS = {"de": ("zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig"),
        "en": ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")}
HUNDRED = {"de": "hundert", "en": "hundred"}


def number_words(lang: str) -> dict[str, int]:
    """Alle Zahlwörter von 1 bis 100, die aus einem Wort bestehen, in üblicher Schreibweise."""
    out = {word: n for n, word in enumerate((*UNITS[lang], *TEENS[lang]), 1)} | {word: 10 * n for n, word in enumerate(TENS[lang], 2)} | {HUNDRED[lang]: 100}
    if lang == "de":
        out |= {f"{one}und{ten}": 10 * i + n for i, ten in enumerate(TENS["de"], 2) for n, one in enumerate(UNITS["de"], 1)} | {"einhundert": 100}
    return out
