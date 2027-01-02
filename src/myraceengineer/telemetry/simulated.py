"""Simulierte Telemetrie: zum Entwickeln und Testen ohne laufendes iRacing."""

from __future__ import annotations

import math
import random
import time
from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from myraceengineer.cornernames import SIMULATOR
from myraceengineer.pitorders import Order
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.watchers.damage import WARNINGS
from myraceengineer.watchers.flags import FLAGS
from myraceengineer.watchers.gaps import CarState
from myraceengineer.watchers.pitstop import EXTRAS, TYRES

# Geschwindigkeitsprofil einer fiktiven Strecke: (Rundenanteil, Zielgeschwindigkeit km/h)
_PROFILE: list[tuple[float, float]] = [
    (0.00, 240), (0.12, 260), (0.18, 95),   # Start/Ziel-Gerade, Kurve 1
    (0.25, 180), (0.33, 120), (0.42, 210),  # Kurve 2, Gerade
    (0.50, 70), (0.58, 190), (0.66, 150),   # Haarnadel, Schikane-Anfahrt
    (0.72, 110), (0.85, 250), (0.93, 200),  # Schikane, Gegengerade
    (1.00, 240),
]


FUEL_PER_LAP = 2.6  # l, ungefährer Verbrauch auf der erfundenen Strecke
OFF_S, OFF_LOSS_S = 5.0, 4.8  # so lange ist der Vordermann neben der Strecke, so viel verliert er dabei
TIME_STEPS = 400  # so fein ist die Umrechnung von Ort in Zeitanteil
OFF_AHEAD_S, OFF_BEHIND_S = 7.5, 2.0  # erst wenn der Vordermann so weit weg und hinter dir so viel Platz ist
CATCH_S, CATCH_GAP_S = 9.0, 0.6  # so lange dauert das Einholen des Vordermanns, so nah bist du danach
BUMP_DELAY_S = 2.0  # so lange nach dem Auslösen kommt der Kontakt
SIM_LAP_TIME = 88.0  # s, etwa so schnell sind die Gegner auf der erfundenen Strecke
# Erfunden; ohne Ziffern, weil der Renningenieur nur den Nachnamen sagt
OPPONENTS = ("Tim Keller", "Jonas Brandt", "Lena Vogel", "Marco Rossi", "Paul Winter", "Nina Berger", "Erik Lund",
             "Luca Moretti", "Anna Falk", "Ben Harris")
# Verkehr fürs Rennen: (Startvorsprung in Runden, Rundenzeit s, Schwankungsphase, Klasse, Name)
FAST_CLASS_LAP = 76.0
TRAFFIC = ((-0.3, FAST_CLASS_LAP, 0.0, 1, "Kai Sommer"), (-0.07, 112.0, 1.0, 0, "Otto Lang"))


# Boxengasse der erfundenen Rennen (Rundenanteile): Anfahrt, Einfahrt, Standplatz, Ausfahrt
PIT_NEAR, PIT_IN, PIT_STALL, PIT_OUT = 0.92, 0.95, 0.995, 0.04
PIT_LIMIT = 80 / 3.6  # m/s
PIT_BRAKE = 25.0  # m/s², so bremst du vor der Einfahrt
PIT_FLOW, PIT_BASE_S, PIT_TANK = 2.7, 3.0, 100.0  # l/s, s ohne Tanken, l
PIT_PUMP_S, PIT_END_S = 0.8, 0.5  # s bis zum Beginn des Tankens und danach bis zur Freigabe, wie in iRacing
REJOIN_GAP_S = 3.5  # s: so viel später als du ist das Auto an der Ausfahrt
EXIT_END_S = 12.0  # s nach der letzten Boxenausfahrt endet der Ablauf mit exits
PIT_STAY_S = 38.0  # so lange sind die Gegner in der Boxengasse
RIVAL_STOPS = {1: 2, 4: 3, 6: 4}  # Gegner -> Runde, an deren Ende er stoppt


BUMP_IDX = 60  # ausgelöste Autos zählen ab hier
SIDES = {"left": 2, "right": 3, "both": 4}  # irsdk_CarLeftRight
FLAG_S = 10.0  # so lange wird eine ausgelöste Flagge gezeigt
SPIN_M, SPIN_S = 750.0, 1.5  # so weit vor dir steht bei Gelb ein Auto, so viel später kommt die Flagge
PACE_KMH, PACE_LAUNCH_S, PACE_GREEN_S = 90.0, 6.0, 8.0  # Safety-Car: Tempo, s bis dahin, s von der Box bis Grün
YELLOW_S = 16.0
LAUNCH_S = 9.5  # so lange beschleunigen alle nach Grün aus dem Stand auf Renntempo
LINE_GAP = 0.004  # so weit (in Runden) steht der Erste im Grid vor der Linie
FINISH_EXTRA_S = 4.0  # so lange läuft die Demo nach der Zielflagge weiter
RACE_OVER_S = 3.0  # so lange nach dir kommen die Letzten ins Ziel; in iRacing meist ein bis zwei Minuten
_FLAG_BITS = {name: mask & -mask for name, mask, _ in FLAGS}
ENGINE_BITS: dict[str, int] = {kind: mask for kind, mask, _, _ in WARNINGS}


def _stop(t: float, begin: float, lap_time: float) -> tuple[float, bool]:
    """Fahrzeit eines Gegners, der ab begin durch die Boxengasse fährt, und ob er gerade drin ist."""
    normal = 0.08 * lap_time
    if t <= begin:
        return t, False
    if t < begin + PIT_STAY_S:
        return begin + (t - begin) * normal / PIT_STAY_S, True
    return t - PIT_STAY_S + normal, False


@dataclass(frozen=True)
class Scenario:
    """Kurzer Ablauf für die Demo; Längen in Runden, damit er auf jeder Strecke passt."""

    laps: int  # nach so vielen Runden endet die Demo
    race_laps: int  # so lang ist das Rennen, wichtig für Sprit und Restzeit
    fuel_laps: float
    start_pct: float = 0.0  # > 0: fliegend mitten im Rennen, Verbrauch und Rundenzeit sind schon bekannt
    events: tuple[tuple[float, str, object], ...] = ()  # (s nach dem Start, Ereignis, Wert), siehe inject()
    repair: float = 0.0  # s Reparatur beim Boxenstopp
    pit_stops: bool = False
    traffic: bool = False
    spacing: float = 0.012  # Abstand der Gegner in Runden; größer = weniger Platzwechsel
    alone: bool = False  # du startest mitten zwischen zwei Gegnern statt dicht an einem
    limiter_late: float = 0.0  # s nach der Boxenausfahrt, erst dann geht der Limiter aus
    session_type: str = "Race"
    stint_change: float = 0.0  # Runden nach dem Beginn ist ein Fahrerwechsel geplant, siehe demo.py
    exits: tuple[str, ...] = ()  # jede Runde ein Boxenstopp, bei der Ausfahrt kommt: siehe EXIT_CARS, "clear" = niemand

    @property
    def finish(self) -> bool:
        """Endet die Demo mit dem Rennen?"""
        return self.laps >= self.race_laps

    def source_args(self, lap_time: float, per_lap: float) -> dict:
        return {"laps": self.laps, "race_seconds": (self.race_laps - self.start_pct - 0.4) * lap_time,
                "fuel": self.fuel_laps * per_lap, "start_pct": self.start_pct, "events": self.events,
                "repair": self.repair, "limiter_late": self.limiter_late, "exits": self.exits, "pit_stops": self.pit_stops, "traffic": self.traffic, "grid": False,
                "finish": self.finish, "spacing": self.spacing, "alone": self.alone, "race_before": self.race_laps * lap_time if self.start_pct else 0.0,
                "opponents": 9, "session_type": self.session_type}


# Wer bei der Boxenausfahrt kommt: (Runden Vorsprung, Rundenzeit s, Klasse, Name)
EXIT_CARS = {"rival": (0, SIM_LAP_TIME, 0, "Max Neumann"), "leader": (1, SIM_LAP_TIME, 0, "Felix Arndt")}


SCENARIOS = {
    # kurz vor Ende der Runde, der Tank ist fast leer: sofort an die Box
    # und bei der Ausfahrt kommt ein Gegner, der hinter dir platziert ist; der Limiter geht zu spät aus
    "pit": Scenario(laps=2, race_laps=16, fuel_laps=1.3, start_pct=0.7, pit_stops=True, limiter_late=2.4, events=((1.0, "car", "rejoin"),)),
    # der Sprit geht aus: erst reicht er noch, nach ein paar Sekunden ist er knapp, dann kommt die letzte Runde und der Stopp
    "fuel": Scenario(laps=3, race_laps=10, fuel_laps=2.65, start_pct=0.4, pit_stops=True, spacing=0.045),
    # drei Ausfahrten hintereinander: Gegner hinter dir platziert, frei, der Führende überrundet dich
    "pit_exit": Scenario(laps=5, race_laps=10, fuel_laps=11.5, start_pct=0.85,
                         exits=("rival", "clear", "leader")),
    # Auffahrunfall kurz nach dem Start, am Ende der Runde zur Reparatur
    "crash": Scenario(laps=2, race_laps=10, fuel_laps=11.5, repair=25.0,
                      events=((2.0, "contact", "behind"), (8.0, "damage", "repair"), (20.0, "pit", None))),
    "rain": Scenario(laps=3, race_laps=10, fuel_laps=11.5, events=((12.0, "weather", "wet"), (110.0, "weather", "dry"))),
    # der Führende und eine schnellere Klasse kommen von hinten
    "traffic": Scenario(laps=3, race_laps=10, fuel_laps=11.5, start_pct=0.8, traffic=True,
                        events=((25.0, "car", "leader"), (75.0, "car", "faster_class"))),
    "penalty": Scenario(laps=2, race_laps=10, fuel_laps=11.5,
                        events=((10.0, "incidents", 1), (30.0, "incidents", 4), (55.0, "incidents", 2), (95.0, "incidents", 4))),
    # Zweikämpfe: mal links, mal rechts, mal beides; du holst den Vordermann ein, danach fahren Vorder- und Hintermann an die Box
    "battle": Scenario(laps=2, race_laps=10, fuel_laps=11.5, start_pct=0.6, spacing=0.045,
                       events=((6.0, "beside", "left"), (13.0, "beside", "clear"), (20.0, "beside", "right"),
                               (24.0, "beside", "both"), (28.0, "beside", "left"), (32.0, "beside", "clear"),
                               (42.0, "car", "catch"), (60.0, "car", "pit_ahead"), (72.0, "car", "pit_behind"))),
    # dein Vordermann ist außer Sicht und kommt von der Strecke ab
    "ahead_off": Scenario(laps=2, race_laps=10, fuel_laps=11.5, start_pct=0.7, spacing=0.2, alone=True, events=((40.0, "car", "off_ahead"),)),
    "flags": Scenario(laps=1, race_laps=10, fuel_laps=11.5, start_pct=0.05, spacing=0.045,
                      events=((6.0, "flag", "yellow"), (22.0, "flag", "blue"), (36.0, "flag", "debris"), (50.0, "flag", "black"))),
    # nur, was das Safety-Car meldet: das Feld fährt in der Demo mit Renntempo weiter
    "safety_car": Scenario(laps=1, race_laps=10, fuel_laps=11.5, start_pct=0.05, spacing=0.045,
                           events=((6.0, "pace_car", "out"), (45.0, "pace_car", "in"))),
    "damage": Scenario(laps=2, race_laps=10, fuel_laps=11.5, start_pct=0.3, spacing=0.045, repair=20.0,
                       events=((5.0, "damage", "water"), (18.0, "damage", "none"), (22.0, "damage", "repair_opt"),
                               (34.0, "damage", "repair"), (36.0, "pit", None))),
    # die letzten Minuten bis zur Zielflagge
    "finish": Scenario(laps=3, race_laps=3, fuel_laps=4.5, start_pct=0.5, spacing=0.045),
    # Qualifying: Die Zeit läuft mitten in der Runde ab, vorbei ist es an der Linie
    "qualifying_end": Scenario(laps=2, race_laps=2, fuel_laps=4.5, start_pct=0.7, spacing=0.045, session_type="Open Qualify"),
    # Teamrennen: Der Fahrerwechsel ist fällig, am Ende der Runde geht es an die Box; danach fährt der Teamkollege, und du wartest
    "stints": Scenario(laps=5, race_laps=20, fuel_laps=12.5, start_pct=0.2, spacing=0.045, stint_change=1.4, events=((45.0, "pit", None),)),
}


# im ganzen Rennen: ein Zweikampf nach dem Start, später Gelb und eine Motorwarnung
RACE_EVENTS = ((16.0, "beside", "left"), (20.0, "beside", "clear"), (215.0, "flag", "yellow"), (240.0, "beside", "right"),
               (247.0, "beside", "clear"), (330.0, "damage", "water"), (345.0, "damage", "none"))


def _target_kmh(pct: float) -> float:
    for (p0, v0), (p1, v1) in zip(_PROFILE, _PROFILE[1:]):
        if p0 <= pct <= p1:
            t = (pct - p0) / (p1 - p0)
            return v0 + (v1 - v0) * t
    return _PROFILE[-1][1]


def _time_to_pct_table(steps: int = 400) -> list[float]:
    """Zeitanteil der Runde (0..1, gleichmäßig in steps) -> Rundenanteil, nach dem Speedprofil."""
    cum = [0.0]
    for i in range(steps):
        cum.append(cum[-1] + 1.0 / _target_kmh((i + 0.5) / steps))
    total = cum[-1]
    table, j = [], 0
    for k in range(steps + 1):
        target = k / steps * total
        while j < steps and cum[j + 1] < target:
            j += 1
        seg = cum[j + 1] - cum[j]
        table.append((j + (target - cum[j]) / seg) / steps if seg else j / steps)
    return table


_TIME_TO_PCT = _time_to_pct_table()


def _pct_at(time_frac: float) -> float:
    """Position auf der Runde für einen Zeitanteil 0..1 (linear interpoliert)."""
    x = (time_frac % 1.0) * (len(_TIME_TO_PCT) - 1)
    i = int(x)
    if i >= len(_TIME_TO_PCT) - 1:
        return _TIME_TO_PCT[-1]
    return _TIME_TO_PCT[i] + (_TIME_TO_PCT[i + 1] - _TIME_TO_PCT[i]) * (x - i)


class SimulatedSource:
    """Fährt Runden auf einer fiktiven 4-km-Strecke mit leichter Streuung pro Runde."""

    TRACK_LENGTH_M = 4000.0
    fuel_per_lap = FUEL_PER_LAP

    def __init__(
        self,
        laps: int | None = None,
        hz: float = 60.0,
        realtime: bool = True,
        seed: int | None = None,
        start_pct: float = 0.0,
        fuel: float = 60.0,
        race_seconds: float | None = None,
        incident_rate: float = 0.0,
        session_type: str = "Practice",
        opponents: int = 0,
        rain: bool = False,
        traffic: bool = False,
        pit_stops: bool = False,
        events: tuple[tuple[float, str, object], ...] = (),
        repair: float = 0.0,
        grid: bool = True,
        finish: bool = True,
        race_before: float = 0.0,
        spacing: float = 0.012,
        alone: bool = False,
        exits: tuple[str, ...] = (),
        limiter_late: float = 0.0,
    ) -> None:
        """fuel: Liter im Tank zu Beginn (Verbrauch ~2,6 l pro Runde).
        race_seconds: Session-Dauer; liefert dann die Restzeit wie iRacing.
        incident_rate: Wahrscheinlichkeit pro Runde für einen Incident (eigener Zufall,
        ändert die Rundenzeiten nicht).
        opponents: Anzahl Gegner; sie starten in einer Reihe um dich herum und fahren
        gleichmäßige Rundenzeiten um 1:28 (eigener Zufall, ändert deine Runden nicht).
        traffic: dazu ein Auto einer schnelleren Klasse und ein Nachzügler, den du überrundest.
        pit_stops: du und einige Gegner fahrt an die Box, du erst, wenn der Sprit ausgeht.
        events: (s, Ereignis, Wert) wie bei inject(), zur angegebenen Zeit ausgelöst.
        repair: s Reparatur beim ersten Boxenstopp. grid: das Rennen beginnt in der Startaufstellung: alle stehen vor der
        Linie, nach GRID_SECONDS kommt Grün. Renndauer, events und rain zählen erst ab da.
        finish: im Rennen endet die letzte Runde mit der Zielflagge. race_before: s, die vor dem Start schon gefahren sind.
        exits: für jede Runde ein Boxenstopp und wer bei der Ausfahrt kommt (EXIT_CARS oder "clear"); danach ist Schluss.
        limiter_late: s nach der Boxenausfahrt, bis der Limiter ausgeht; so lange bleibst du langsam.
        rain: ein Schauer nach RAIN; gefahren wird durchgehend auf Trockenreifen.
        """
        self._laps = laps
        self._dt = 1.0 / hz
        self._realtime = realtime
        self._rng = random.Random(seed)
        self._start_pct = start_pct
        self._fuel = fuel
        self._race_seconds = race_seconds
        self._incident_rate = incident_rate
        self._incident_rng = random.Random(None if seed is None else seed + 1000)
        self._session_type = session_type
        self._rain = rain
        self._pit_stops = pit_stops
        self._events = deque(events)
        self._repair = repair
        self._start_at = self.GRID_SECONDS if grid and "race" in session_type.lower() else 0.0  # s, dann kommt Grün
        self._finish = finish and laps is not None and "race" in session_type.lower()
        self._race_before = race_before
        self._flag: tuple[int, float, float] = (0, 0.0, 0.0)  # ausgelöste Flagge (Bits, von, bis)
        self._spun: float | None = None  # Runde und Rundenanteil des Autos, das bei Gelb steht
        self._safety_car: tuple[float, float] | None = None  # Safety-Car: seit wann auf der Strecke, ab wann auf dem Weg in die Box
        self._damage: str | None = None
        self._beside: str | None = None
        self._sent_in: dict[int, float] = {}  # per Ereignis an die Box geschickt: Gegner -> seine Fahrzeit dabei
        self._rejoin_car = False  # beim nächsten Boxenstopp kommt eins, wenn du hinausfährst
        self.idle: Callable[[], None] | None = None  # wie bei IRacingSource: einmal pro Sekunde, solange du nicht fährst
        self.stopping = False  # beendet samples() auch dann, wenn gerade keine Messpunkte kommen
        self.skip_to = 0.0  # s Sitzungszeit: bis dahin ohne Wartezeit durchrechnen, siehe behind()
        self.teammate = ""  # übernimmt nach dem nächsten Boxenstopp das Auto
        self._mate_lap: tuple[int, float | None] | None = None  # seine Runde und wann sie begann; None = du fährst
        self._my_lap: tuple[int, float] | None = None  # dasselbe, solange du fährst
        self._car_times: list[float] = []  # Rundenzeiten des Autos, egal wer fuhr
        self._idle_due = 0.0
        self._finished_at = math.inf  # s, im Ziel des Rennens
        self._exits = deque(exits)
        self._quit_at = math.inf if exits else None  # s, nach der letzten geplanten Ausfahrt; None = nach Runden
        self._limiter_late, self._limiter_until = limiter_late, 0.0
        self._pit_wanted = False  # von der Entwickler-Seite
        self._pit: str | None = None  # None, "near", "in", "stall" oder "out"
        self._pit_speed = 0.0
        self._pit_until = self._pit_at = 0.0
        self._pit_fuel = self._pit_add = 0.0  # s noch zu tanken; l bestellt
        self._pit_pump_at = 0.0
        self._repair_until = 0.0
        self._report = (-1.0, 0)  # (bis wann, Grund nach irsdk_IncidentFlags) eines ausgelösten Incidents
        orng = random.Random(None if seed is None else seed + 2000)
        # (Startvorsprung in Runden, Rundenzeit s, Schwankungsphase)
        self._opponents = [
            ((opponents // 2 - i) * spacing + (0.0003 if i % 2 else 0.0) + (0.0 if grid else spacing / 2 if alone else 0.006),  # sonst steht einer neben dir
             orng.uniform(86.5, 90.5), orng.uniform(0, 6.28), 0,
             OPPONENTS[i % len(OPPONENTS)])
            for i in range(opponents)
        ] + (list(TRAFFIC) if traffic else [])
        self._opponent_scale = 1.0  # Rundenzeiten der Gegner auf anderen Strecken
        # So weit (in Runden) stehst du im Grid vor der Linie, damit auch der Erste noch davor steht
        self._back = LINE_GAP + max((o[0] for o in self._opponents), default=0.0) if self._start_at else 0.0
        self._opponents = [(o[0] - self._back, *o[1:]) for o in self._opponents]
        self._first = (0.0, 0, self._opponent_pct(1.0 - self._back)) if self._start_at else (0.0, 1, start_pct)
        self._state: tuple[float, int, float] = self._first  # Zeit, Runde, Position des Spielers
        self._fuel_now, self._speed = fuel, 0.0
        self._injected: deque[tuple[str, float]] = deque()  # von der Entwickler-Seite, siehe inject()
        self._extras: set[str] = set()  # bestellt, siehe order_extra()
        self._fast_repairs = 1
        self._fuel_order: int | None = None  # l, siehe order_fuel(); None = so viel, wie bis zum Ziel fehlt
        self._tyres: frozenset[str] | None = None  # bestellt, siehe order_tyres(); None = beim Tanken alle vier
        self._compound = "dry"  # Mischung für den nächsten Stopp
        self._off_wanted = False  # der Vordermann soll von der Strecke abkommen, sobald er außer Sicht ist
        self._offs: dict[int, float] = {}  # Gegner -> Beginn seines Ausritts
        self._caught: dict[int, tuple[float, float]] = {}  # Gegner -> Beginn und Zeit, die er auf dich verliert
        self._time_table: list[float] = []  # Zeitanteil -> Ort, siehe _time_pct()
        self._bump: list | None = None  # [Zeitpunkt, Richtung (+1 = von hinten), Punkte schon gezählt]
        self._forced_weather: tuple[float, int] | None = None  # (Regen, Streckennässe)

    def _race_time(self, t: float) -> float:
        """Zeit seit Grün; in der Startaufstellung 0."""
        return max(0.0, t - self._start_at)

    def _launch(self, t: float) -> float:
        """Anteil am Renntempo: im Grid 0, nach Grün steigt er bis 1."""
        return min(1.0, self._race_time(t) / LAUNCH_S) if self._start_at else 1.0

    def _driven_time(self, t: float) -> float:
        """So lange wäre ein Gegner mit vollem Renntempo unterwegs, um gleich weit zu kommen."""
        since = self._race_time(t)
        if not self._start_at:
            return since
        return since * since / (2 * LAUNCH_S) if since < LAUNCH_S else since - LAUNCH_S / 2

    def inject(self, event: str, value: Any) -> None:
        """Ereignis auslösen: "incidents" (Punkte), "fuel" (Runden), "weather" ("wet", "dry", None = wie geplant)
        "car" ("leader", "faster_class": ein Auto, das dich gleich von hinten überholt; "rejoin": beim nächsten Boxenstopp
        kommt eins, wenn du hinausfährst, und ist hinter dir platziert; "catch": du holst den Vordermann ein; "off_ahead": er kommt von der Strecke ab, sobald er außer Sicht ist; "pit_ahead", "pit_behind": Vorder- oder Hintermann fährt an die Box) oder
        "pit" (am Ende der Runde an die Box), "beside" ("left", "right", "both", "clear": wer neben dir fährt), "flag" (Name aus flags.FLAGS, für einige Sekunden),
        "pace_car" ("out": Gelb, das Safety-Car kommt heraus, "in": es fährt in die Box, bald danach ist Grün),
        "damage" (Name aus damage.WARNINGS oder "none"), "contact" ("behind": gleich fährt dir jemand hinten drauf, "ahead": du fährst auf)."""
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if event == "incidents" and number and value in (1, 2, 4) or event == "fuel" and number and 0 < value <= 100:
            self._injected.append((event, value))
        elif event == "pit" and value is None:
            self._pit_wanted = True
        elif event == "weather" and value in ("wet", "dry", None):
            self._forced_weather = {"wet": (0.5, 5), "dry": (0.0, 1), None: None}[value]
        elif event == "car" and value in ("leader", "faster_class"):
            self._add_chaser(leader=value == "leader")
        elif event == "car" and value == "rejoin":
            self._rejoin_car = True
        elif event == "car" and value == "catch":
            self._catch()
        elif event == "car" and value == "off_ahead":
            self._off_wanted = True
        elif event == "car" and value in ("pit_ahead", "pit_behind"):
            self._send_in(-1 if value == "pit_ahead" else 1)
        elif event == "contact" and value in ("behind", "ahead"):
            self._bump = [self._state[0] + BUMP_DELAY_S, 1 if value == "behind" else -1, False]
        elif event == "beside" and value in (*SIDES, "clear"):
            self._beside = None if value == "clear" else str(value)
        elif event == "flag" and value in _FLAG_BITS:
            t, lap, pct = self._state
            if value == "yellow":
                self._spun = lap + pct + SPIN_M / (self.session_info().track_length_m or self.TRACK_LENGTH_M)
                self._flag = _FLAG_BITS[value], t + SPIN_S, t + SPIN_S + YELLOW_S
            else:
                self._flag = _FLAG_BITS[value], t, t + FLAG_S
        elif event == "pace_car" and value == "out":
            self._safety_car = self._state[0], math.inf
        elif event == "pace_car" and value == "in":
            if self._safety_car is not None:
                self._safety_car = self._safety_car[0], min(self._safety_car[1], self._state[0])
        elif event == "damage" and (value in ENGINE_BITS or value == "none"):
            self._damage = None if value == "none" else str(value)
        else:
            raise ValueError(f"Unbekanntes Ereignis: {event} {value}")

    def _pit_step(self, t: float, pct: float, speed: float, fuel: float, dt: float) -> tuple[float, float]:
        """Fahrt durch die Boxengasse: liefert das erlaubte Tempo und den Sprit; sonst beides unverändert."""
        if self._pit is None:
            if not PIT_NEAR <= pct < PIT_IN or not (self._pit_wanted or self._exits or self._out_of_fuel(t, pct, fuel)):
                return min(speed, PIT_LIMIT * 0.98) if t < self._limiter_until else speed, fuel
            self._pit, self._pit_wanted, self._pit_speed = "near", False, speed
        if self._pit == "near" and pct >= PIT_IN:
            self._pit = "in"
        if self._pit == "in" and pct >= PIT_STALL:
            self._pit = "stall"
            add = max(0.0, min(PIT_TANK, self._fuel_to_finish(t, 1.0) + self.fuel_per_lap) - fuel)
            if self._fuel_order is not None:
                add, self._fuel_order = min(self._fuel_order, PIT_TANK - fuel), None
            if "fast_repair" in self._extras and self._repair and self._fast_repairs:
                self._repair, self._fast_repairs = 0.0, self._fast_repairs - 1
            self._pit_until, self._pit_fuel = t + max(PIT_BASE_S, PIT_PUMP_S + add / PIT_FLOW + PIT_END_S, self._repair), add / PIT_FLOW
            self._pit_add, self._pit_pump_at, self._pit_at = add, t + PIT_PUMP_S, t
            self._repair_until, self._repair = t + self._repair, 0.0
        if self._pit == "stall":
            if t < self._pit_until + 1.0:  # Reaktionszeit nach dem Ende der Arbeiten
                pumped = min(dt, self._pit_fuel) if t >= self._pit_pump_at else 0.0
                self._pit_fuel -= pumped
                return 0.0, fuel + pumped * PIT_FLOW
            if self._damage in ("repair", "repair_opt"):
                self._damage = None  # in der Box repariert
            self._pit = "out"
            self._extras.clear()
            who = self._exits.popleft() if self._exits else "rival" if self._rejoin_car else "clear"
            self._rejoin_car = False
            if who != "clear" and len(self._opponents) < 25:
                laps_up, lap_time, class_id, name = EXIT_CARS[who]
                way = (PIT_OUT - pct) % 1.0
                until = way * (self.session_info().track_length_m or self.TRACK_LENGTH_M) / (PIT_LIMIT * 0.98)
                self._add_car(self._state[1] + pct + way + laps_up, t + until + REJOIN_GAP_S, lap_time, class_id, name)
        if self._pit == "out" and PIT_OUT <= pct < 0.5:
            self._pit, self._limiter_until = None, t + self._limiter_late
            if self.teammate and self._mate_lap is None:
                self._mate_lap, self._idle_due = (self._state[1], None), t
            if self._quit_at is not None and not self._exits:
                self._quit_at = min(self._quit_at, t + EXIT_END_S)
            return speed, fuel
        self._pit_speed = max(PIT_LIMIT * 0.98, self._pit_speed - PIT_BRAKE * dt)
        return min(speed, self._pit_speed), fuel

    def _fuel_to_finish(self, t: float, pct: float) -> float:
        if self._race_seconds is None:
            return 0.0
        lap_time = SIM_LAP_TIME * self._opponent_scale
        return (1 - pct + math.ceil(max(0.0, self._race_seconds - self._race_time(t) - (1 - pct) * lap_time) / lap_time)) * self.fuel_per_lap

    def _out_of_fuel(self, t: float, pct: float, fuel: float) -> bool:
        """Dieselbe Regel wie pit.stage: für eine weitere Runde reicht es nicht mehr."""
        return (self._pit_stops and fuel < self._fuel_to_finish(t, pct)
                and fuel - (1 - pct) * self.fuel_per_lap < 1.2 * self.fuel_per_lap)

    def pit_info(self) -> dict:
        return {"limit": PIT_LIMIT, "limiter": self._pit in ("in", "stall", "out") or self._state[0] < self._limiter_until,
                "approaching": self._pit == "near", "in_stall": self._pit == "stall",
                "service": self._pit == "stall" and self._state[0] < self._pit_until, "tank": PIT_TANK,
                "work": self._pit_work() | sum(EXTRAS[k] for k in self._extras), "compounds": ["dry", "wet"], "compound": self._compound, "wet_allowed": True, "fast_repairs": self._fast_repairs, "fuel_add": self._pit_add if self._fuel_order is None else float(self._fuel_order),
                "stall_pct": PIT_STALL, "entry_pct": PIT_IN, "exit_pct": PIT_OUT,
                "repair": self._repair or max(0.0, self._repair_until - self._state[0]), "repair_opt": 0.0}

    def _pit_work(self) -> int:
        """irsdk_PitSvFlags: tanken und dabei die Reifen wechseln, einen nach dem anderen."""
        wheels = frozenset(TYRES) if self._tyres is None else self._tyres
        if self._pit_fuel <= 0:
            return (0x10 if self._fuel_order else 0) | (0 if self._tyres is None else sum(TYRES[k] for k in wheels))
        share = (self._state[0] - self._pit_at) / max(self._pit_until - self._pit_at, 0.1)
        if share >= 0.9:
            self._tyres = None if self._tyres is None else frozenset()  # gewechselt
        return 0x10 | sum(TYRES[k] for i, k in enumerate(("lf", "rf", "rr", "lr")) if k in wheels and share < 0.08 + i * 0.22)

    def order_tyres(self, order: Order) -> bool:
        """Wie IRacingSource.order_tyres."""
        self._tyres, self._compound = order.wheels, order.compound or self._compound
        return True

    def order_fuel(self, litres: int) -> bool:
        """Wie IRacingSource.order_fuel."""
        self._fuel_order = litres
        return True

    def order_extra(self, kind: str, on: bool) -> bool:
        """Wie IRacingSource.order_extra."""
        self._extras = self._extras | {kind} if on else self._extras - {kind}
        return True

    def track_info(self) -> dict:
        """Wie IRacingSource.track_info."""
        t, lap, _ = self._state
        bits = 0
        if "race" in self._session_type.lower():
            if t < self._start_at:
                bits |= 0x20000000 if t < self._start_at - 2 else 0x40000000  # startReady, startSet
            elif self._start_at and t < self._start_at + 8:
                bits |= 0x80000000 | 0x4  # startGo, green
            if self._finish and self._laps is not None:
                bits |= 0x1 if lap > self._laps else 0x2 if lap == self._laps and self._laps > 1 else 0
        if self._flag[1] <= t < self._flag[2]:
            bits |= self._flag[0]
        if self._safety_car is not None and t < self._safety_car[1] + PACE_GREEN_S:
            bits |= 0x4000  # irsdk_caution
        hot = self._damage if self._damage in ("water", "oil") else None
        return {"side": self._side(), "flags": bits, "engine": ENGINE_BITS.get(self._damage or "", 0),
                "water": 124.0 if hot == "water" else 86.0, "oil": 142.0 if hot == "oil" else 98.0}

    def _side(self) -> int:
        """irsdk_CarLeftRight, nur ausgelöst: die erfundenen Gegner fahren durch dich hindurch."""
        return SIDES.get(self._beside or "", 1)

    def _spun_car(self, t: float) -> list[CarState]:
        """Das Auto, wegen dem Gelb gezeigt wird."""
        if self._spun is None or t >= self._flag[2]:
            return []
        return [CarState(idx=BUMP_IDX + 5, number="96", name="Test Dreher", lap=int(self._spun), pct=self._spun % 1.0)]

    def _beside_cars(self, lap: int, pct: float) -> list[CarState]:
        """Die ausgelösten Autos neben dir, damit die Anzeige zur Ansage passt."""
        p = lap + pct + 0.5 / (self.session_info().track_length_m or self.TRACK_LENGTH_M)
        return [CarState(idx=BUMP_IDX + 1 + i, number=str(97 + i), name=f"Test {name}", lap=int(p), pct=p % 1.0)
                for i, (side, name) in enumerate((("left", "Links"), ("right", "Rechts"))) if self._beside in (side, "both")]

    def _bumped(self, s: TelemetrySample) -> TelemetrySample:
        """Meldung und Ruck ausgelöster Ereignisse; ohne eines bleibt der Messpunkt, wie er ist."""
        if s.session_time <= self._report[0]:
            s = replace(s, incident_report=self._report[1])
        bump = self._bump
        since = s.session_time - bump[0] if bump is not None else -1.0
        if bump is None or not 0 <= since < 2:
            return s
        push = (2.0 if bump[1] > 0 else -5.0) * min(1.0, since / 0.1, (2 - since) / 1.5)  # m/s
        return replace(s, speed=max(0.0, s.speed + push), long_accel=push * 10 if since < 0.1 else s.long_accel,
                       incident_report=0x08 if since < 1 else 0)

    def _bump_car(self, t: float, lap: int, pct: float) -> list[CarState]:
        """Das Auto zum ausgelösten Kontakt: kommt näher, berührt dich und fällt zurück."""
        bump = self._bump
        if bump is None or not -BUMP_DELAY_S <= t - bump[0] <= 5:
            return []
        dist = 4.6 + (4.0 * (bump[0] - t) if t < bump[0] else 6.0 * (t - bump[0]))
        p = lap + pct - bump[1] * dist / (self.session_info().track_length_m or self.TRACK_LENGTH_M)
        return [CarState(idx=BUMP_IDX, number="99", name="Test Rempler", lap=int(p), pct=p % 1.0)]

    def _apply_injected(self, incidents: int, fuel: float) -> tuple[int, float]:
        while self._events and self._state[0] >= self._start_at + self._events[0][0]:
            self.inject(*self._events.popleft()[1:])
        bump = self._bump
        if bump is not None and not bump[2] and self._state[0] >= bump[0] + 0.1:
            bump[2] = True
            incidents += 4
        while self._injected:
            event, value = self._injected.popleft()
            if event == "incidents":
                incidents += int(value)
                self._report = (self._state[0] + 0.2, {1: 0x02, 2: 0x01, 4: 0x08}[int(value)])
            else:
                fuel = value * self.fuel_per_lap
        return incidents, fuel

    def _add_chaser(self, leader: bool) -> None:
        """Neues Auto 3,5 s hinter dir; als Führender eine Runde voraus."""
        if len(self._opponents) >= 25:
            raise ValueError("Schon genug Autos auf der Strecke")
        t, lap, pct = self._state
        self._add_car(lap + pct + (1 if leader else 0) - 3.5 / (SIM_LAP_TIME * self._opponent_scale), t, FAST_CLASS_LAP,
                      0 if leader else 1, "Test Auto")

    def _add_car(self, progress: float, t: float, lap_time: float, class_id: int, name: str) -> None:
        """Neues Auto, das zur Zeit t bei `progress` (Runde + Rundenanteil) ist."""
        lap_time *= self._opponent_scale
        target = progress - 1 - self._start_pct
        whole, lo, hi = math.floor(target), 0.0, 1.0
        for _ in range(20):  # Zeitanteil zur gesuchten Position
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self._opponent_pct(mid) < target - whole else (lo, mid)
        car = (whole + lo - self._driven_time(t) / lap_time, lap_time / self._opponent_scale, 0.0, class_id, name)
        self._opponents = [*self._opponents, car]  # cars() liest in einem anderen Thread

    def connect(self) -> bool:
        return True

    def session_info(self) -> SessionInfo:
        return SessionInfo(
            track="Simulator Ring",
            car="Simulator GT3",
            track_length_m=self.TRACK_LENGTH_M,
            session_type=self._session_type,
            track_name=SIMULATOR,
        )

    def current_session_type(self) -> str:
        return self._session_type

    def samples(self) -> Iterator[TelemetrySample]:
        dt = self._dt
        t, lap, pct = self._first
        speed = 0.0 if self._start_at else _target_kmh(pct) / 3.6
        form = self._rng.uniform(0.97, 1.02)  # Tagesform je Runde
        next_wall = time.perf_counter()
        end: float | None = None  # nach der letzten Runde noch mindestens ein Sample hinter der Linie liefern
        fuel = self._fuel
        incidents = 0
        incident_at = self._next_incident()

        while not self.stopping:
            target = _target_kmh(pct) / 3.6 * form
            diff = target - speed
            # Begrenzte Beschleunigung / Verzögerung
            accel = max(-14.0, min(7.0, diff * 3.0))
            standing = t < self._start_at
            if standing:
                accel = 0.0
            slowest = 5.0 if self._launch(t) >= 1.0 else 0.0
            speed = max(slowest, speed + accel * dt) if self._pit != "stall" else 0.0
            throttle = max(0.0, min(1.0, 0.35 + accel / 7.0)) if accel >= 0 and not standing else 0.0
            brake = max(0.0, min(1.0, -accel / 14.0)) if not standing else 1.0
            gear = max(1, min(6, int(speed * 3.6 // 45) + 1))
            rpm = 3500 + (speed * 3.6 % 45) / 45 * 4500
            curvature = abs(math.sin(pct * math.pi * 7)) * (1 - min(1.0, speed / 70))
            steering = curvature * 0.6 * (1 if int(pct * 7) % 2 else -1)

            yield from self._seat(self._bumped(TelemetrySample(
                session_time=t,
                lap=lap,
                lap_dist_pct=pct,
                speed=speed,
                throttle=throttle,
                brake=brake,
                clutch=1.0,
                steering=steering,
                gear=gear,
                rpm=rpm,
                lat_accel=speed * speed * curvature / 160.0,  # bleibt unter der Schwelle für schnelle Kurven
                long_accel=accel,
                yaw_rate=math.copysign(speed * curvature / 160.0, steering),
                velocity_x=speed,
                velocity_y=0.0,
                abs_active=brake > 0.9,
                yaw_north=-2 * math.pi * pct % (2 * math.pi),  # die erfundene Strecke ist ein Kreis nach links
                on_pit_road=self._pit in ("in", "stall", "out"),
                fuel_level=round(fuel, 4),
                incidents=incidents,
                session_time_remain=max(0.0, self._race_seconds - self._race_time(t)) if self._race_seconds else None,
            )))
            self._state, self._speed = (t, lap, pct), speed
            self._fuel_now = fuel
            if self._over(t, end):
                break

            t += dt
            if not standing:
                speed, fuel = self._pit_step(t, pct, speed, fuel, dt)
            fuel = max(0.0, fuel - 0.058 * (0.1 + throttle) * dt)  # l/s, abhängig vom Gas
            prev_pct = pct
            pct += speed * dt / self.TRACK_LENGTH_M
            if incident_at is not None and prev_pct < incident_at <= pct:
                incidents += self._incident_rng.choice((1, 2, 4))
                incident_at = None
            incidents, fuel = self._apply_injected(incidents, fuel)
            if pct >= 1.0:
                pct -= 1.0
                lap += 1
                form = self._rng.uniform(0.97, 1.02)
                incident_at = self._next_incident()
                end = self._end(t, lap)

            if self._realtime:
                next_wall = self._pace(next_wall + dt)

    @property
    def position(self) -> float:
        """Sitzungszeit in s; beim Spulen schon die Stelle, zu der es geht."""
        return max(self.skip_to, self._state[0])

    def behind(self) -> float:
        """So viele Sekunden sind beim Spulen noch aufzuholen, sonst 0."""
        return max(0.0, self.skip_to - self._state[0])

    def _pace(self, due: float) -> float:
        """Bis zum nächsten Messpunkt warten; liefert, wann er fällig war. Beim Spulen gibt es keine Wartezeit."""
        now = time.perf_counter()
        if self.behind():
            return now
        if due > now:
            time.sleep(due - now)
        return due

    def _seat(self, s: TelemetrySample) -> Iterator[TelemetrySample]:
        """Fährt der Teamkollege, gibt es wie bei iRacing keine Messpunkte, nur einmal pro Sekunde idle()."""
        if self._mate_lap is None:
            if self._my_lap is None or s.lap != self._my_lap[0]:
                if self._my_lap is not None and s.lap == self._my_lap[0] + 1:
                    self._car_times.append(s.session_time - self._my_lap[1])
                self._my_lap = s.lap, s.session_time
            yield s
            return
        lap, since = self._mate_lap
        if s.lap != lap:
            if since is not None:  # die erste Runde begann in der Box
                self._car_times.append(s.session_time - since)
            self._mate_lap = s.lap, s.session_time
        if self.idle is not None and s.session_time >= self._idle_due:
            self._idle_due = s.session_time + 1.0
            self.idle()

    def cars(self) -> tuple[list[CarState], int]:
        """Alle Autos zum Zeitpunkt des letzten Samples; Spieler hat Index 0."""
        t, lap, pct = self._state
        progress, pits = [(0, lap + pct, 0, "Du")], {0} if self._pit in ("in", "stall", "out") else set()
        for i, (start, lap_time, phase, class_id, name) in enumerate(self._opponents, start=1):
            lap_time *= self._opponent_scale
            # Zeitanteil -> Position nach dem Speedprofil; etwas Schwankung, damit Abstände atmen
            driven, in_pit = self._rival_time(i, start, self._driven_time(t), lap_time)
            laps_done = start + driven / lap_time + 0.002 * math.sin(driven / lap_time * 6.28 + phase)
            whole = math.floor(laps_done)
            p = 1 + whole + self._opponent_pct(laps_done - whole) + self._start_pct
            progress.append((i, p, class_id, name))
            if in_pit:
                pits.add(i)
        race = "race" in self._session_type.lower()
        order = sorted(progress, key=lambda x: -x[1])
        cars = []
        for car in progress:
            idx, p, class_id, name = car
            pos = order.index(car) + 1 if race else 0
            class_pos = [c for c in order if c[2] == class_id].index(car) + 1 if race else 0
            cars.append(CarState(idx=idx, number=str(idx if idx else 7), name=name,
                                 lap=int(p), pct=p % 1.0, time_pct=self._time_pct(p % 1.0), position=pos, class_position=class_pos, class_id=class_id,
                                 on_pit_road=idx in pits, off_track=self._is_off(idx),
                                 class_lap_time=(FAST_CLASS_LAP if class_id else SIM_LAP_TIME) * self._opponent_scale,
                                 **(self._rival_laps(idx, int(p)) if idx else self._car_laps())))
        if self._off_wanted:
            self._send_off(cars)
        return cars + self._bump_car(t, lap, pct) + self._beside_cars(lap, pct) + self._spun_car(t), 0

    def rename_nearby(self, names: list[str]) -> None:
        """Die Gegner, die beim Start am nächsten sind, heißen wie `names`: so kommen Freunde in die Demo."""
        order = sorted(range(len(self._opponents)), key=lambda i: abs(self._opponents[i][0] + self._back))
        opponents = list(self._opponents)
        for i, name in zip(order, names):
            opponents[i] = (*opponents[i][:4], name)
        self._opponents = opponents

    def _car_laps(self) -> dict:
        return {"last_lap": self._car_times[-1], "best_lap": min(self._car_times)} if self._car_times else {}

    def _rival_laps(self, idx: int, lap: int) -> dict:
        """Letzte und beste Rundenzeit eines Gegners; erfunden um seine Durchschnittszeit, Boxenstopps fehlen darin."""
        done = lap - (2 if self._start_pct else 1)  # die angebrochene Runde beim fliegenden Start zählt nicht
        if done < 1 or idx > len(self._opponents):
            return {}
        _, lap_time, phase, *_ = self._opponents[idx - 1]
        times = [lap_time * self._opponent_scale * (1 + 0.004 * math.sin(2.0 * n + phase)) for n in range(1, done + 1)]
        return {"last_lap": times[-1], "best_lap": min(times)}

    def _catch(self) -> None:
        """Dein Vordermann verliert in den nächsten Sekunden so viel Zeit, dass du dicht hinter ihm bist."""
        rival = self._rival_ahead()
        if rival is not None and rival.idx not in self._caught:
            gap = rival.lead(next(c for c in self.cars()[0] if c.idx == 0)) * self._opponents[rival.idx - 1][1] * self._opponent_scale
            self._caught[rival.idx] = self._driven_time(self._state[0]), max(0.0, gap - CATCH_GAP_S)

    def _rival_ahead(self) -> CarState | None:
        cars, _ = self.cars()
        me = next(c for c in cars if c.idx == 0)
        return next((c for c in cars if c.class_id == me.class_id and 0 < c.class_position == me.class_position - 1 and c.idx <= len(self._opponents)), None)

    def _send_off(self, cars: list[CarState]) -> None:
        """Den Vordermann von der Strecke schicken; wechselt er mitten im Ausritt, wäre davon nichts zu hören."""
        me = cars[0]
        same = {c.class_position: c for c in cars if c.class_id == me.class_id}
        ahead, behind = same.get(me.class_position - 1), same.get(me.class_position + 1)
        lap_time = SIM_LAP_TIME * self._opponent_scale
        if (ahead is not None and ahead.idx not in self._offs and OFF_AHEAD_S <= ahead.lead(me) * lap_time < lap_time / 2
                and (behind is None or me.lead(behind) * lap_time >= OFF_BEHIND_S)):
            self._off_wanted, self._offs[ahead.idx] = False, self._driven_time(self._state[0])

    def _is_off(self, i: int) -> bool:
        return i in self._offs and 0 <= self._driven_time(self._state[0]) - self._offs[i] < OFF_S

    def _after_catch(self, i: int, t: float) -> float:
        begin, loss = self._caught.get(i, (0.0, 0.0))
        off = OFF_LOSS_S * min(1.0, max(0.0, t - self._offs.get(i, t)) / OFF_S)
        return t - loss * min(1.0, max(0.0, t - begin) / CATCH_S) - off

    def _send_in(self, places: int) -> None:
        """Den Gegner so viele Plätze hinter dir (negativ: vor dir) an die Box schicken, falls es ihn gibt; jeden nur einmal."""
        cars, _ = self.cars()
        want = next(c for c in cars if c.idx == 0).class_position + places
        idx = next((c.idx for c in cars if want > 0 and c.class_id == 0 and c.class_position == want), None)
        if idx is not None and idx <= len(self._opponents) and idx not in self._sent_in:
            start, lap_time, *_ = self._opponents[idx - 1]
            self._sent_in[idx], _ = self._planned_stop(idx, start, self._after_catch(idx, self._driven_time(self._state[0])), lap_time * self._opponent_scale)

    def _rival_time(self, i: int, start: float, t: float, lap_time: float) -> tuple[float, bool]:
        """Fahrzeit abzüglich der Boxenstopps und ob der Gegner gerade in der Boxengasse ist."""
        driven, in_pit = self._planned_stop(i, start, self._after_catch(i, t), lap_time)
        begin = self._sent_in.get(i)
        if begin is None:
            return driven, in_pit
        driven, sent = _stop(driven, begin, lap_time)
        return driven, in_pit or sent

    def _planned_stop(self, i: int, start: float, t: float, lap_time: float) -> tuple[float, bool]:
        """Fahrzeit abzüglich des Boxenstopps und ob der Gegner gerade in der Boxengasse ist."""
        if not self._pit_stops or self._start_pct or i not in RIVAL_STOPS:
            return t, False
        return _stop(t, (RIVAL_STOPS[i] - 0.04 - start) * lap_time, lap_time)

    def _opponent_pct(self, time_frac: float) -> float:
        return _pct_at(time_frac)

    def _time_pct(self, pct: float) -> float:
        """Umkehrung von _opponent_pct: Anteil der Rundenzeit, den ein Auto bis zu dieser Stelle braucht."""
        if not self._time_table:
            self._time_table = [*(self._opponent_pct(k / TIME_STEPS) for k in range(TIME_STEPS)), 1.0]
        i = min(max(bisect_right(self._time_table, pct) - 1, 0), TIME_STEPS - 1)
        a, b = self._time_table[i], self._time_table[i + 1]
        return (i + min(max((pct - a) / (b - a), 0.0), 1.0) if b > a else i) / TIME_STEPS

    GRID_SECONDS = 50.0  # so lange stehst du in der Startaufstellung; das Start-Briefing dauert etwa 25 s
    LIGHTS_SECONDS = 9.0  # davon nach dem Ende des Countdowns bis Grün, wie bei iRacing

    def briefing_info(self) -> dict:
        """Wie IRacingSource.briefing_info; das Rennen beginnt in der Startaufstellung."""
        t = self._state[0]
        pace, pace_pct = self._pace_car()
        race = "race" in self._session_type.lower()
        grid = class_grid = None
        others: dict[str, dict | None] = {"grid_ahead": None, "grid_behind": None}
        if race and self._opponents:
            cars, _ = self.cars() if t > 0 else self._grid_cars()
            grid, class_grid = next((c.position, c.class_position) for c in cars if c.idx == 0)
            for c in cars:
                if abs(c.position - grid) == 1:
                    others["grid_ahead" if c.position < grid else "grid_behind"] = {"name": c.name, "user_id": c.user_id}
        return {
            "session_num": 0, "session_type": self._session_type, "event_ids": [], "user": None, **others,
            "state": self._session_state(), "speed": self._speed, "on_pit_road": self._pit in ("in", "stall", "out"),
            "car_in_pits": self._pit in ("in", "stall", "out"), "car_driver": self.teammate if self._mate_lap is not None else None, "car_driver_id": None,
            "grid_remain": self._start_at - self.LIGHTS_SECONDS - t if self._session_state() == 1 else None,
            "standing_start": True, "pace_car": pace, "pace_pct": pace_pct, "flags": self.track_info()["flags"],
            "grid_position": grid, "grid_class_position": class_grid,
            "field_size": len(self._opponents) + 1, "class_size": sum(o[3] == 0 for o in self._opponents) + 1,
            "fuel_level": round(self._fuel_now, 2), "tank": PIT_TANK,
            "laps_total": self._laps if race and self._race_seconds is None else None,
            "time_total": self._race_seconds and self._race_seconds + self._race_before,
            "race_time_total": self._race_seconds and self._race_seconds + self._race_before if race else None,
            "until_race": None,  # nur eine Session
            "brake_bias": 54.5, "tc": 3.0, "abs": 2.0, "track_temp": 31.4, "air_temp": 19.0,
            "time": t, "weather": self._weather(t),
            "time_remain": max(0.0, self._race_seconds - self._race_time(t)) if self._race_seconds else None,
            "laps_remain": None,
            # erfunden und niedrig, damit man die Grenze in der Demo auch erlebt
            "incidents": {"team": None, "first": 6, "every": 4, "dq": None} if race and (self._incident_rate or not self._start_at) else None,
        }

    def _pace_car(self) -> tuple[str | None, float | None]:
        """Wo das Safety-Car ist ("track", "pits") und seine Position auf der Runde."""
        if self._safety_car is None:
            return None, None
        since = self._state[0] - self._safety_car[0]
        driven = PACE_KMH / 3.6 * (since * since / (2 * PACE_LAUNCH_S) if since < PACE_LAUNCH_S else since - PACE_LAUNCH_S / 2)
        pct = (PIT_OUT + driven / (self.session_info().track_length_m or self.TRACK_LENGTH_M)) % 1.0
        return "track" if self._state[0] < self._safety_car[1] else "pits", pct

    def _session_state(self) -> int:
        """Wie SessionState von iRacing: 1 = Startaufstellung, 2 = gleich kommt Grün, 4 = läuft, 5 = Zielflagge, 6 = das Rennen ist für alle vorbei."""
        t, lap, _ = self._state
        if t < self._start_at:
            return 1 if t < self._start_at - self.LIGHTS_SECONDS else 2
        if "race" in self._session_type.lower():
            if t >= self._finished_at + RACE_OVER_S:
                return 6
            return 5 if self._finish and self._laps is not None and lap > self._laps else 4
        return 5 if self._time_up(t) else 4

    def _time_up(self, t: float) -> bool:
        return bool(self._race_seconds and self._race_time(t) >= self._race_seconds)

    # (ab Sekunde, Regen, Streckennässe nach irsdk_TrackWetness)
    RAIN = ((0.0, 0.0, 1), (120.0, 0.3, 1), (150.0, 0.4, 2), (170.0, 0.5, 3), (210.0, 0.5, 4), (260.0, 0.4, 5),
            (330.0, 0.0, 4), (380.0, 0.0, 3), (430.0, 0.0, 2))

    def _weather(self, t: float) -> dict:
        t = self._race_time(t)
        _, rain, wetness = next(x for x in reversed(self.RAIN) if t >= x[0]) if self._rain else self.RAIN[0]
        if self._forced_weather is not None:
            rain, wetness = self._forced_weather
        return {"wetness": wetness, "rain": rain, "declared_wet": wetness >= 3, "tyre": "dry", "wets": True,
                "on_pit_road": self._pit is not None}

    def setup_info(self) -> dict | None:
        """Festes Beispiel-Setup, aufgebaut wie bei iRacing."""
        return {"name": "simulator.sto", "fixed": False, "modified": False, "tyres": None, "values": {
            "TiresAero.LeftFront.StartingPressure": "159 kPa", "TiresAero.RightFront.StartingPressure": "159 kPa",
            "TiresAero.LeftRear.StartingPressure": "159 kPa", "TiresAero.RightRear.StartingPressure": "159 kPa",
            "Chassis.LeftFront.Camber": "-4.0 deg", "Chassis.RightFront.Camber": "-4.0 deg",
            "Chassis.Rear.RearWingAngle": "8 deg", "Chassis.InCarAdjustments.BrakePressureBias": "54.5%",
        }}

    def _grid_cars(self):
        saved = self._state
        self._state = self._first
        try:
            return self.cars()
        finally:
            self._state = saved

    def _end(self, t: float, lap: int) -> float | None:
        """Wann die Demo endet; None, solange noch Runden zu fahren sind."""
        if self._laps is None or lap <= self._laps:
            return None
        if self._finish:
            self._finished_at = t
            return t + RACE_OVER_S + FINISH_EXTRA_S
        return t + FINISH_EXTRA_S if self._time_up(t) and "race" not in self._session_type.lower() else t

    def _over(self, t: float, end: float | None) -> bool:
        return end is not None and t >= end or self._quit_at is not None and t >= self._quit_at

    def _next_incident(self) -> float | None:
        if self._incident_rng.random() < self._incident_rate:
            return self._incident_rng.uniform(0.05, 0.95)
        return None

    def close(self) -> None:
        pass
