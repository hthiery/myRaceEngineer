"""Ereignisse, die die Beobachter liefern und der Renningenieur in Worte fasst.

Jedes Ereignis hat eine Art (`kind`) und genau die Angaben, die dazu gehören. Arten mit gleichen Angaben teilen sich
eine Klasse. Spotter, Flaggen und Wetter melden nur einen Namen und brauchen keine; die Abstände stehen in watchers/gaps.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Literal

Side = Literal["ahead", "behind"]

# --- Boxengasse und Strategie (pit.py) -------------------------------------------------

PitKind = Literal["window", "next", "box_again", "entry_mark", "approach", "speeding", "stall", "stall_mark", "repair", "repair_opt",
                  "service", "soon", "soon_optional", "go", "limiter_off", "limiter_late"]


@dataclass(frozen=True, slots=True)
class PitEvent:
    kind: PitKind
    metres: int | None = None  # bis zur Einfahrt oder zum Standplatz
    limit: int | None = None  # km/h
    seconds: float | None = None


@dataclass(frozen=True, slots=True)
class PitBox:
    """Am Ende dieser Runde an die Box."""
    kind: ClassVar[str] = "box"
    litres: int
    full: bool  # volltanken, mehr passt nicht hinein
    position: int | None  # Platz nach dem Stopp, wenn der Zeitverlust bekannt ist


@dataclass(frozen=True, slots=True)
class PitExit:
    """Zurück auf der Strecke."""
    kind: ClassVar[str] = "exit"
    position: int | None
    short: int | None  # fehlende Liter bis ins Ziel, 0 = reicht, None = nichts dazu sagen


# --- Boxenausfahrt (rejoin.py) ---------------------------------------------------------

RejoinRole = Literal["rival", "lapping", "lapped", "class", "class_slow"]


@dataclass(frozen=True, slots=True)
class RejoinClear:
    kind: ClassVar[str] = "clear"
    again: bool  # vorher war ein Auto angesagt


@dataclass(frozen=True, slots=True)
class RejoinCar:
    kind: ClassVar[str] = "car"
    gap: float  # s
    role: RejoinRole | None  # nur im Rennen
    name: str
    position: int | None
    more: int  # weitere Autos dahinter


# --- Schäden (damage.py) ---------------------------------------------------------------

DamageKind = Literal["repair", "repair_opt", "water", "oil", "oil_pressure", "fuel_pressure"]


@dataclass(frozen=True, slots=True)
class DamageEvent:
    kind: DamageKind
    value: float | None = None  # °C


# --- Rennverlauf (progress.py) ---------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Remaining:
    """Restzeit in Minuten oder Restrunden."""
    kind: Literal["minutes", "laps"]
    n: int


@dataclass(frozen=True, slots=True)
class HalfTime:
    kind: ClassVar[str] = "half"
    minutes: int | None = None  # Rest, höchstens eines von beiden
    laps: int | None = None


@dataclass(frozen=True, slots=True)
class PlaceChange:
    kind: Literal["gained", "lost"]
    n: int  # Plätze
    position: int  # neuer Platz


@dataclass(frozen=True, slots=True)
class RaceSummary:
    kind: ClassVar[str] = "summary"
    position: int | None
    gained: int | None  # Plätze seit dem Start, negativ = verloren


ProgressEvent = Remaining | HalfTime | PlaceChange | RaceSummary

# --- Ende einer Session (session_end.py) -----------------------------------------------

SessionKind = Literal["training", "qualifying", "race"]


@dataclass(frozen=True, slots=True)
class SessionEnd:
    kind: SessionKind


@dataclass(frozen=True, slots=True)
class SessionTimeLeft:
    kind: SessionKind
    minutes: int

# --- Andere Fahrer (live.py, friendwatch.py, discord.py) -------------------------------

FriendKind = Literal["here", "gone", "back", "pit_in", "pit_out", "off", "up", "down"]
StartKind = Literal["seconds", "ready", "formation", "pace_car", "soon", "pace_out", "pace_speed"]  # "pace_car": es fährt in die Box
# "plan" am Anfang; an den Fahrer: "soon", "box", "late"; an den Nächsten, der noch wartet: "heads_up", "ready"
StintKind = Literal["plan", "soon", "box", "late", "heads_up", "ready"]
DiscordKind = Literal["joined", "left", "speaking", "silent", "channel"]


@dataclass(frozen=True, slots=True)
class StartEvent:
    """Vor dem Rennstart und zum Safety-Car, siehe watchers/start.py."""
    kind: StartKind
    seconds: int = 0  # nur bei "seconds"
    standing: bool = True  # stehender Start; sonst folgt die Einführungsrunde
    kmh: int = 0  # nur bei "pace_speed"


@dataclass(frozen=True, slots=True)
class StintEvent:
    """Stintplan, siehe stints.StintWatcher."""
    kind: StintKind
    driver: str = ""  # wer übernimmt; leer = nur ein Stopp
    minutes: int = 0  # bis dahin, bei "plan" seit dem Start
    laps: int = 0
    count: int = 0  # nur bei "plan": wie viele Wechsel oder Stopps
    nickname: str = ""  # Rufname von driver; leer = der Vorname gilt


@dataclass(frozen=True, slots=True)
class NeighbourPit:
    """Vorder- oder Hintermann fährt an die Box."""
    side: Side
    name: str
    nickname: str = ""  # leer = kein Freund


@dataclass(frozen=True, slots=True)
class FriendEvent:
    kind: FriendKind
    idx: int  # Auto
    name: str
    position: int | None = None  # neuer Platz bei "up" und "down"


@dataclass(frozen=True, slots=True)
class FriendLap:
    kind: ClassVar[str] = "lap"
    idx: int
    name: str
    time: float
    best: bool  # neue persönliche Bestzeit
    position: int  # 0 = unbekannt
    gap: float | None  # s, positiv = vor dir
    laps: int  # ganze Runden Abstand


@dataclass(frozen=True, slots=True)
class StraightSpeed:
    diff: float  # km/h am Ende der Geraden, positiv = schneller als in der Runde davor
    speed: float  # km/h
    line: bool  # Start und Ziel liegen darauf
    tow: bool = False  # mit Windschatten
    tow_before: bool = False  # ebenso in der Runde davor


SetupHelped = Literal["better", "worse", "same", "mixed", "unclear"]


@dataclass(frozen=True, slots=True)
class SetupNews:
    helped: SetupHelped | None  # hat die letzte Änderung geholfen? None = keine Änderung zu beurteilen
    tip: str | None  # nächster Schritt, wie in setup_advice: "front_arb-"


@dataclass(frozen=True, slots=True)
class DiscordEvent:
    kind: DiscordKind
    name: str = ""  # leer bei "channel": Kanal gewechselt
    id: str = ""  # Discord-ID, nur bei "joined" und "left"
    names: tuple[str, ...] = ()  # alle Namen, unter denen ein Freund zugeordnet sein kann
