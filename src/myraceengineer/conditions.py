"""Bedingungen einer Runde: Asphalttemperatur, Sprit und Nässe. Wie fair ist der Vergleich mit einer Referenz?

Die beiden Zahlen sind an 153 eigenen Runden auf vier Strecken gemessen, in GT3 und Cup-Porsche. Sie sind grob, aber
besser als so zu tun, als wäre die Strecke immer gleich schnell. Was unbekannt ist, zählt nicht mit.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TypeVar

SLOWER_PER_DEGREE = 0.0008  # Anteil der Rundenzeit je Grad wärmerem Asphalt
SLOWER_PER_LITRE = 0.00015  # ebenso je Liter mehr im Tank
MAX_DEGREES = 20.0  # weiter trägt die Messung nicht
TEMP_NEAR, FUEL_NEAR = 5.0, 15.0  # °C und l: darunter gelten zwei Runden als gleich
WET = 3  # irsdk_TrackWetness: ab "sehr leicht nass" fährt sich das Auto anders
WORTH = 0.01  # um so viel darf eine Runde bei ähnlichen Bedingungen langsamer sein und wird trotzdem genommen

T = TypeVar("T")


@dataclass(frozen=True)
class Conditions:
    temp: float | None = None  # °C, Asphalt
    fuel: float | None = None  # l am Anfang der Runde
    wet: bool | None = None


def is_wet(wetness: int | None) -> bool | None:
    return wetness >= WET if wetness else None


def current(info: dict) -> Conditions:
    """Bedingungen jetzt, aus briefing_info() der Quelle."""
    return Conditions(info.get("track_temp"), info.get("fuel_level"), is_wet((info.get("weather") or {}).get("wetness")))


def other_weather(a: Conditions | None, b: Conditions | None) -> bool:
    """Eine Runde nass, die andere trocken: Dann sagt der Vergleich nichts aus."""
    return a is not None and b is not None and a.wet is not None and b.wet is not None and a.wet != b.wet


def slower(reference: Conditions | None, now: Conditions | None) -> float:
    """Um diesen Anteil ist eine Runde jetzt voraussichtlich langsamer als unter den Bedingungen der Referenz; negativ = schneller."""
    if reference is None or now is None:
        return 0.0
    share = 0.0
    if reference.temp is not None and now.temp is not None:
        share += SLOWER_PER_DEGREE * max(-MAX_DEGREES, min(MAX_DEGREES, now.temp - reference.temp))
    if reference.fuel is not None and now.fuel is not None:
        share += SLOWER_PER_LITRE * (now.fuel - reference.fuel)
    return share


def difference(reference: Conditions | None, now: Conditions | None) -> dict[str, int]:
    """Was sich spürbar unterscheidet: "temp" und "fuel", positiv = jetzt wärmer oder schwerer."""
    found = {}
    for key, limit in (("temp", TEMP_NEAR), ("fuel", FUEL_NEAR)):
        a, b = getattr(reference, key, None), getattr(now, key, None)
        if a is not None and b is not None and abs(b - a) >= limit:
            found[key] = round(b - a)
    return found


def fairest(laps: Iterable[T], now: Conditions | None, read: Callable[[T], tuple[float, Conditions]]) -> T | None:
    """Die Runde, an der du dich jetzt messen solltest; read liefert Rundenzeit und Bedingungen.

    Unter den etwa gleich guten, gemessen oder auf jetzt umgerechnet, geht die mit der ähnlichsten Temperatur vor: Ihre
    Brems- und Scheitelpunkte passen am besten. Umgerechnet allein zählt nicht, das ist nur geschätzt. Nasse und trockene Runden mischen sich nur, wenn es keine anderen gibt.
    """
    known = [(lap, *read(lap)) for lap in laps]
    same = [x for x in known if not other_weather(x[2], now)] or known
    if not same:
        return None
    rated = [(time * (1 + slower(c, now)), time, _far(c, now), lap) for lap, time, c in same]
    worth, driven = min(x[0] for x in rated) * (1 + WORTH), min(x[1] for x in rated) * (1 + WORTH)
    return min((x for x in rated if x[0] <= worth or x[1] <= driven), key=lambda x: (x[2], x[0]))[3]


def _far(c: Conditions, now: Conditions | None) -> int:
    """Wie weit die Temperatur weg ist, in Schritten von TEMP_NEAR; unbekannt zählt wie zwei Schritte."""
    return int(abs(c.temp - now.temp) // TEMP_NEAR) if c.temp is not None and now is not None and now.temp is not None else 2
