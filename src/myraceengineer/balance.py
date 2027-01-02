"""Fahrverhalten aus gefahrenen Runden: Wo schiebt das Auto, wo kommt das Heck, und liegt es am Setup oder am Fahren?

Grundlage ist der Lenkwinkel. Bei mäßiger Querbeschleunigung braucht das Auto für eine Krümmung immer denselben; dieser
Zusammenhang wird aus den Runden selbst bestimmt (fit). Lenkt der Fahrer am Limit deutlich mehr, untersteuert es; lenkt
er weniger oder gegen, übersteuert es. Rutscher und Dreher zeigt der Winkel zwischen Nase und Fahrtrichtung.
Ältere Aufzeichnungen haben keine Drehrate: Dann ersetzt sie die Seitenkraft, und Übersteuern bleibt unbeantwortet.
"""

from __future__ import annotations

import csv
import math
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median

from myraceengineer.analysis import Corner

PHASES = ("entry", "mid", "exit")
SLOW_KMH, FAST_KMH = 120.0, 180.0  # darunter langsame, darüber schnelle Kurve
CORNERING = 5.0  # m/s² Querbeschleunigung, ab hier zählt es als Kurvenfahrt
MIN_SPEED = 12.0  # m/s; langsamer sind die Winkel nicht zu gebrauchen
MIN_POINTS = 12  # Messpunkte je Kurve, 0,2 s
UNDER, OVER = 0.35, -0.25  # so viel mehr oder weniger Lenkwinkel als nötig fällt auf
OFTEN = 0.6  # Anteil der Runden, in denen es auftreten muss
SLIDE_DEG, SPIN_DEG = 8.0, 75.0
SLIDE_GAP = 180  # Messpunkte; was so dicht folgt, ist derselbe Rutscher
STYLE_SPREAD = 0.25  # so verschieden müssen die Runden sein, um Fahrstile zu vergleichen


@dataclass(frozen=True, slots=True)
class Channels:
    """Die Messwerte einer Runde, die hier gebraucht werden; Drehrate und Winkel fehlen in älteren Aufzeichnungen.

    Der Setup-Assistent hält viele Runden im Speicher, deshalb Zahlenfelder: Listen brauchten das Vierfache.
    """

    pct: array[float]
    speed: array[float]
    steer: array[float]
    curve: array[float]  # Krümmung der Linie, 1/m, positiv = links
    lat: array[float]
    throttle: array[float]
    brake: array[float]
    slip: array[float] | None  # Grad zwischen Nase und Fahrtrichtung
    abs: bytes | None  # je Messpunkt 0 oder 1
    contact: bytes
    fuel: float | None = None  # l zu Beginn der Runde


@dataclass(frozen=True, slots=True)
class Phase:
    ratio: float  # zusätzlicher Lenkwinkel im Verhältnis zum nötigen
    speed: float  # m/s


@dataclass(frozen=True, slots=True)
class Slide:
    lap: int  # Rundennummer
    pct: float
    kmh: float
    angle: float
    throttle: float
    brake: float
    spin: bool

    @property
    def phase(self) -> str:
        return "entry" if self.brake > 0.05 else "exit" if self.throttle > 0.3 else "mid"


Fit = tuple[float, float]


def hit(report: int) -> bool:
    """Hat iRacing eine Berührung mit einem Auto gemeldet? Dann sagt ein Dreher nichts über das Setup."""
    return report & 0xFF in (0x07, 0x08)


def read(file: Path) -> Channels:
    with Path(file).open(newline="", encoding="utf-8") as fh:
        rows = csv.reader(fh)
        names = {n: i for i, n in enumerate(next(rows, []))}
        data = [r for r in rows if len(r) == len(names)]

    def column(name: str) -> list[float]:
        i = names[name]
        return [float(r[i]) for r in data]

    def optional(name: str) -> list[float] | None:
        i = names.get(name)
        return None if i is None or not data or any(r[i] == "" for r in data) else [float(r[i]) for r in data]

    def flag(name: str) -> list[bool] | None:
        i = names.get(name)
        return None if i is None or not data or data[0][i] == "" else [r[i] == "True" for r in data]

    speed, lat = column("speed"), column("lat_accel")
    yaw, vx, vy = optional("yaw_rate"), optional("velocity_x"), optional("velocity_y")
    curve = [y / max(v, 5.0) for y, v in zip(yaw, speed)] if yaw else [a / max(v, 5.0) ** 2 for a, v in zip(lat, speed)]
    slip = [math.degrees(math.atan2(y, x)) if v > 1 else 0.0 for x, y, v in zip(vx, vy, speed)] if vx and vy else None
    fuel = optional("fuel_level")
    reports = optional("incident_report") or [0.0] * len(data)
    pit = flag("on_pit_road") or [False] * len(data)
    speed = [0.0 if p else v for p, v in zip(pit, speed)]  # Boxengasse zählt wie Stillstand
    regulating = flag("abs_active")
    return Channels(array("d", column("lap_dist_pct")), array("d", speed), array("d", column("steering")), array("d", curve), array("d", lat),
                    array("d", column("throttle")), array("d", column("brake")), array("d", slip) if slip and yaw else None,
                    bytes(regulating) if regulating else None, bytes(hit(int(r)) for r in reports),
                    fuel[0] if fuel else None)


def fit(laps: Sequence[Channels]) -> Fit | None:
    """steer = a * Krümmung + b * Querbeschleunigung, bestimmt dort, wo die Reifen noch Reserve haben."""
    kk = kl = ll = ks = ls = 0.0
    count = 0
    for c in laps:
        for v, k, lat, steer, brake in zip(c.speed, c.curve, c.lat, c.steer, c.brake):
            if v > 15 and 2 < abs(lat) < 9 and brake < 0.05:
                kk, kl, ll = kk + k * k, kl + k * lat, ll + lat * lat
                ks, ls = ks + k * steer, ls + lat * steer
                count += 1
    det = kk * ll - kl * kl
    if count < 300 or det <= 1e-9 * kk * ll:
        return None
    a, b = (ks * ll - ls * kl) / det, (kk * ls - kl * ks) / det
    return (a, b) if a > 0 else None


def phases(c: Channels, corner: Corner, model: Fit) -> dict[str, Phase] | None:
    """Lenkwinkel in den drei Dritteln der Kurvenfahrt; None, wenn hier keine gefahren wurde."""
    inside = [i for i, p in enumerate(c.pct) if corner.start_pct <= p < corner.end_pct
              and abs(c.lat[i]) > CORNERING and c.speed[i] > MIN_SPEED]
    if not inside:
        return None
    side = 1.0 if sum(c.lat[i] for i in inside) > 0 else -1.0
    inside = [i for i in inside if c.lat[i] * side > 0]
    if len(inside) < MIN_POINTS:
        return None
    third, out = len(inside) / 3, {}
    for n, name in enumerate(PHASES):
        part = inside[round(n * third):round((n + 1) * third)]
        needed = mean((model[0] * c.curve[i] + model[1] * c.lat[i]) * side for i in part)
        extra = mean(c.steer[i] * side for i in part) - needed
        out[name] = Phase(extra / (max(needed, 0.0) + 0.1), mean(c.speed[i] for i in part))
    return out


def slides(c: Channels, lap: int) -> list[Slide]:
    """Rutscher und Dreher, außer nach einer Berührung."""
    if c.slip is None:
        return []
    found: list[list[int]] = []
    for i, angle in enumerate(c.slip):
        if abs(angle) > SLIDE_DEG and c.speed[i] > MIN_SPEED or found and abs(angle) > SLIDE_DEG and i - found[-1][-1] < 5:
            if found and i - found[-1][-1] < SLIDE_GAP:
                found[-1].append(i)
            else:
                found.append([i])
    out = []
    for run in found:
        first = run[0]
        if len(run) < 5 or any(c.contact[max(0, first - 60):run[-1] + 60]):
            continue
        before = slice(max(0, first - 30), first + 1)  # was der Fahrer in der halben Sekunde davor getan hat
        angle = max(abs(c.slip[i]) for i in run)
        out.append(Slide(lap, c.pct[first], c.speed[first] * 3.6, angle, mean(c.throttle[before]), mean(c.brake[before]), angle > SPIN_DEG))
    return out


def abs_share(laps: Sequence[Channels]) -> float | None:
    """Anteil des kräftigen Bremsens, bei dem das ABS regelt."""
    hard = [on for c in laps if c.abs is not None for on, b, v in zip(c.abs, c.brake, c.speed) if b > 0.3 and v > MIN_SPEED]
    return sum(hard) / len(hard) if len(hard) > 120 else None


def speed_class(kmh: float) -> str:
    return "slow" if kmh < SLOW_KMH else "fast" if kmh > FAST_KMH else "medium"


def by_style(laps: Sequence[dict[str, Phase]], phase: str) -> bool:
    """Waren die Runden mit weniger Lenkwinkel hier genauso schnell? Dann bringt das Mehr an Lenkung nichts."""
    ordered = sorted((lap[phase] for lap in laps), key=lambda p: p.ratio)
    half = len(ordered) // 2
    if half < 2:
        return False
    calm, busy = ordered[:half], ordered[-half:]
    return (mean(p.ratio for p in busy) - mean(p.ratio for p in calm) > STYLE_SPREAD
            and mean(p.speed for p in calm) >= mean(p.speed for p in busy) * 0.998)


def corner_view(laps: Sequence[Channels], corner: Corner, model: Fit) -> dict | None:
    """Eine Kurve über alle Runden: je Abschnitt Lenkwinkel, Urteil und ob es eher am Fahren liegt."""
    driven = [p for c in laps if (p := phases(c, corner, model)) is not None]
    if len(driven) < max(2, len(laps) / 2):
        return None
    yaw = all(c.slip is not None for c in laps)
    kmh = median(p["mid"].speed for p in driven) * 3.6
    out = {}
    for name in PHASES:
        ratios = [p[name].ratio for p in driven]
        middle = median(ratios)
        state = ("understeer" if middle > UNDER and sum(r > UNDER for r in ratios) >= OFTEN * len(ratios) else
                 "oversteer" if yaw and middle < OVER and sum(r < OVER for r in ratios) >= OFTEN * len(ratios) else "ok")
        out[name] = {"ratio": round(middle, 2), "state": state, "style": state == "understeer" and by_style(driven, name)}
    return {"number": corner.number, "pct": corner.apex_pct, "kmh": round(kmh), "speed": speed_class(kmh), "phases": out}
