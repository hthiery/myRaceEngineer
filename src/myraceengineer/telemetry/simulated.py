"""Simulierte Telemetrie: zum Entwickeln und Testen ohne laufendes iRacing."""

from __future__ import annotations

import math
import random
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, replace

from myraceengineer.gaps import CarState
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample

# Geschwindigkeitsprofil einer fiktiven Strecke: (Rundenanteil, Zielgeschwindigkeit km/h)
_PROFILE: list[tuple[float, float]] = [
    (0.00, 240), (0.12, 260), (0.18, 95),   # Start/Ziel-Gerade, Kurve 1
    (0.25, 180), (0.33, 120), (0.42, 210),  # Kurve 2, Gerade
    (0.50, 70), (0.58, 190), (0.66, 150),   # Haarnadel, Schikane-Anfahrt
    (0.72, 110), (0.85, 250), (0.93, 200),  # Schikane, Gegengerade
    (1.00, 240),
]


FUEL_PER_LAP = 2.6  # l, ungefährer Verbrauch auf der erfundenen Strecke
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
PIT_STAY_S = 38.0  # so lange sind die Gegner in der Boxengasse
RIVAL_STOPS = {1: 2, 4: 3, 6: 4}  # Gegner -> Runde, an deren Ende er stoppt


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

    def source_args(self, lap_time: float, per_lap: float) -> dict:
        return {"laps": self.laps, "race_seconds": (self.race_laps - self.start_pct - 0.4) * lap_time,
                "fuel": self.fuel_laps * per_lap, "start_pct": self.start_pct, "events": self.events,
                "repair": self.repair, "pit_stops": self.pit_stops, "traffic": self.traffic, "grid": False,
                "opponents": 9, "session_type": "Race"}


SCENARIOS = {
    # kurz vor Ende der Runde, der Tank ist fast leer: sofort an die Box
    "pit": Scenario(laps=2, race_laps=16, fuel_laps=1.3, start_pct=0.7, pit_stops=True),
    # Auffahrunfall kurz nach dem Start, am Ende der Runde zur Reparatur
    "crash": Scenario(laps=2, race_laps=10, fuel_laps=11.5, repair=25.0,
                      events=((2.0, "contact", "behind"), (20.0, "pit", None))),
    "rain": Scenario(laps=3, race_laps=10, fuel_laps=11.5, events=((12.0, "weather", "wet"), (110.0, "weather", "dry"))),
    # der Führende und eine schnellere Klasse kommen von hinten
    "traffic": Scenario(laps=3, race_laps=10, fuel_laps=11.5, start_pct=0.8, traffic=True,
                        events=((25.0, "car", "leader"), (75.0, "car", "faster_class"))),
    "penalty": Scenario(laps=2, race_laps=10, fuel_laps=11.5,
                        events=((10.0, "incidents", 1), (30.0, "incidents", 4), (55.0, "incidents", 2), (95.0, "incidents", 4))),
}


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
        repair: s Reparatur beim ersten Boxenstopp. grid: im Rennen erst einige Sekunden in der Startaufstellung.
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
        self._grid = grid
        self._pit_wanted = False  # von der Entwickler-Seite
        self._pit: str | None = None  # None, "near", "in", "stall" oder "out"
        self._pit_speed = 0.0
        self._pit_until = 0.0
        self._pit_fuel = 0.0
        self._repair_until = 0.0
        self._report = (-1.0, 0)  # (bis wann, Grund nach irsdk_IncidentFlags) eines ausgelösten Incidents
        orng = random.Random(None if seed is None else seed + 2000)
        # (Startvorsprung in Runden, Rundenzeit s, Schwankungsphase)
        self._opponents = [
            ((opponents // 2 - i) * 0.012 + (0.0003 if i % 2 else 0.0) + (0.0 if grid else 0.006),  # sonst steht einer neben dir
             orng.uniform(86.5, 90.5), orng.uniform(0, 6.28), 0,
             OPPONENTS[i % len(OPPONENTS)])
            for i in range(opponents)
        ] + (list(TRAFFIC) if traffic else [])
        self._opponent_scale = 1.0  # Rundenzeiten der Gegner auf anderen Strecken
        self._state: tuple[float, int, float] = (0.0, 1, start_pct)  # Zeit, Runde, Position des Spielers
        self._fuel_now = fuel
        self._injected: deque[tuple[str, float]] = deque()  # von der Entwickler-Seite, siehe inject()
        self._bump: list | None = None  # [Zeitpunkt, Richtung (+1 = von hinten), Punkte schon gezählt]
        self._forced_weather: tuple[float, int] | None = None  # (Regen, Streckennässe)

    def inject(self, event: str, value: object) -> None:
        """Ereignis auslösen: "incidents" (Punkte), "fuel" (Runden), "weather" ("wet", "dry", None = wie geplant)
        "car" ("leader", "faster_class": ein Auto, das dich gleich von hinten überholt) oder
        "pit" (am Ende der Runde an die Box), "contact" ("behind": gleich fährt dir jemand hinten drauf, "ahead": du fährst auf)."""
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if event == "incidents" and number and value in (1, 2, 4) or event == "fuel" and number and 0 < value <= 100:
            self._injected.append((event, value))
        elif event == "pit" and value is None:
            self._pit_wanted = True
        elif event == "weather" and value in ("wet", "dry", None):
            self._forced_weather = {"wet": (0.5, 5), "dry": (0.0, 1), None: None}[value]
        elif event == "car" and value in ("leader", "faster_class"):
            self._add_chaser(leader=value == "leader")
        elif event == "contact" and value in ("behind", "ahead"):
            self._bump = [self._state[0] + BUMP_DELAY_S, 1 if value == "behind" else -1, False]
        else:
            raise ValueError(f"Unbekanntes Ereignis: {event} {value}")

    def _pit_step(self, t: float, pct: float, speed: float, fuel: float, dt: float) -> tuple[float, float]:
        """Fahrt durch die Boxengasse: liefert das erlaubte Tempo und den Sprit; sonst beides unverändert."""
        if self._pit is None:
            if not PIT_NEAR <= pct < PIT_IN or not (self._pit_wanted or self._out_of_fuel(t, pct, fuel)):
                return speed, fuel
            self._pit, self._pit_wanted, self._pit_speed = "near", False, speed
        if self._pit == "near" and pct >= PIT_IN:
            self._pit = "in"
        if self._pit == "in" and pct >= PIT_STALL:
            self._pit = "stall"
            add = max(0.0, min(PIT_TANK, self._fuel_to_finish(t, 1.0) + self.fuel_per_lap) - fuel)
            self._pit_until, self._pit_fuel = t + max(PIT_BASE_S + add / PIT_FLOW, self._repair), add / PIT_FLOW
            self._repair_until, self._repair = t + self._repair, 0.0
        if self._pit == "stall":
            if t < self._pit_until + 1.0:  # Reaktionszeit nach dem Ende der Arbeiten
                pumped = min(dt, self._pit_fuel)
                self._pit_fuel -= pumped
                return 0.0, fuel + pumped * PIT_FLOW
            self._pit = "out"
        if self._pit == "out" and PIT_OUT <= pct < 0.5:
            self._pit = None
            return speed, fuel
        self._pit_speed = max(PIT_LIMIT * 0.98, self._pit_speed - PIT_BRAKE * dt)
        return min(speed, self._pit_speed), fuel

    def _fuel_to_finish(self, t: float, pct: float) -> float:
        if self._race_seconds is None:
            return 0.0
        lap_time = SIM_LAP_TIME * self._opponent_scale
        return (1 - pct + math.ceil(max(0.0, self._race_seconds - t - (1 - pct) * lap_time) / lap_time)) * self.fuel_per_lap

    def _out_of_fuel(self, t: float, pct: float, fuel: float) -> bool:
        """Dieselbe Regel wie pit.stage: für eine weitere Runde reicht es nicht mehr."""
        return (self._pit_stops and fuel < self._fuel_to_finish(t, pct)
                and fuel - (1 - pct) * self.fuel_per_lap < 1.2 * self.fuel_per_lap)

    def pit_info(self) -> dict:
        return {"limit": PIT_LIMIT, "limiter": None, "approaching": self._pit == "near", "in_stall": self._pit == "stall",
                "service": self._pit == "stall" and self._state[0] < self._pit_until, "tank": PIT_TANK,
                "stall_pct": PIT_STALL, "exit_pct": PIT_OUT,
                "repair": self._repair or max(0.0, self._repair_until - self._state[0]), "repair_opt": 0.0}

    def _bumped(self, s: TelemetrySample) -> TelemetrySample:
        """Meldung und Ruck ausgelöster Ereignisse; ohne eines bleibt der Messpunkt, wie er ist."""
        if s.session_time <= self._report[0]:
            s = replace(s, incident_report=self._report[1])
        bump = self._bump
        since = s.session_time - bump[0] if bump is not None else -1.0
        if not 0 <= since < 2:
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
        return [CarState(idx=60, number="99", name="Test Rempler", lap=int(p), pct=p % 1.0)]

    def _apply_injected(self, incidents: int, fuel: float) -> tuple[int, float]:
        while self._events and self._state[0] >= self._events[0][0]:
            self.inject(*self._events.popleft()[1:])
        bump = self._bump
        if bump is not None and not bump[2] and self._state[0] >= bump[0] + 0.1:
            bump[2] = True
            incidents += 4
        while self._injected:
            event, value = self._injected.popleft()
            if event == "incidents":
                incidents += int(value)
                self._report = (self._state[0] + 0.2, {1: 0x02, 2: 0x01, 4: 0x08}[value])
            else:
                fuel = value * self.fuel_per_lap
        return incidents, fuel

    def _add_chaser(self, leader: bool) -> None:
        """Neues Auto 3,5 s hinter dir; als Führender eine Runde voraus."""
        if len(self._opponents) >= 25:
            raise ValueError("Schon genug Autos auf der Strecke")
        t, lap, pct = self._state
        lap_time = FAST_CLASS_LAP * self._opponent_scale
        target = lap + pct + (1 if leader else 0) - 3.5 / (SIM_LAP_TIME * self._opponent_scale) - 1 - self._start_pct
        whole, lo, hi = math.floor(target), 0.0, 1.0
        for _ in range(20):  # Zeitanteil zur gesuchten Position
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self._opponent_pct(mid) < target - whole else (lo, mid)
        car = (whole + lo - t / lap_time, FAST_CLASS_LAP, 0.0, 0 if leader else 1, "Test Auto")
        self._opponents = [*self._opponents, car]  # cars() liest in einem anderen Thread

    def connect(self) -> bool:
        return True

    def session_info(self) -> SessionInfo:
        return SessionInfo(
            track="Simulator Ring",
            car="Simulator GT3",
            track_length_m=self.TRACK_LENGTH_M,
            session_type=self._session_type,
        )

    def current_session_type(self) -> str:
        return self._session_type

    def samples(self) -> Iterator[TelemetrySample]:
        dt = self._dt
        t = 0.0
        lap = 1
        pct = self._start_pct
        speed = _target_kmh(pct) / 3.6
        form = self._rng.uniform(0.97, 1.02)  # Tagesform je Runde
        next_wall = time.perf_counter()
        final = False  # nach der letzten Runde noch ein Sample hinter der Linie liefern
        fuel = self._fuel
        incidents = 0
        incident_at = self._next_incident()

        while True:
            target = _target_kmh(pct) / 3.6 * form
            diff = target - speed
            # Begrenzte Beschleunigung / Verzögerung
            accel = max(-14.0, min(7.0, diff * 3.0))
            speed = max(5.0, speed + accel * dt) if self._pit != "stall" else 0.0
            throttle = max(0.0, min(1.0, 0.35 + accel / 7.0)) if accel >= 0 else 0.0
            brake = max(0.0, min(1.0, -accel / 14.0)) if accel < 0 else 0.0
            gear = max(1, min(6, int(speed * 3.6 // 45) + 1))
            rpm = 3500 + (speed * 3.6 % 45) / 45 * 4500
            curvature = abs(math.sin(pct * math.pi * 7)) * (1 - min(1.0, speed / 70))
            steering = curvature * 0.6 * (1 if int(pct * 7) % 2 else -1)

            yield self._bumped(TelemetrySample(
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
                on_pit_road=self._pit in ("in", "stall", "out"),
                fuel_level=round(fuel, 4),
                incidents=incidents,
                session_time_remain=max(0.0, self._race_seconds - t) if self._race_seconds else None,
            ))
            self._state = (t, lap, pct)
            self._fuel_now = fuel
            if final:
                break

            t += dt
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
                final = self._laps is not None and lap > self._laps

            if self._realtime:
                next_wall += dt
                sleep = next_wall - time.perf_counter()
                if sleep > 0:
                    time.sleep(sleep)

    def cars(self) -> tuple[list[CarState], int]:
        """Alle Autos zum Zeitpunkt des letzten Samples; Spieler hat Index 0."""
        t, lap, pct = self._state
        progress, pits = [(0, lap + pct, 0, "Du")], {0} if self._pit in ("in", "stall", "out") else set()
        for i, (start, lap_time, phase, class_id, name) in enumerate(self._opponents, start=1):
            lap_time *= self._opponent_scale
            # Zeitanteil -> Position nach dem Speedprofil; etwas Schwankung, damit Abstände atmen
            driven, in_pit = self._rival_time(i, start, t, lap_time)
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
                                 lap=int(p), pct=p % 1.0, position=pos, class_position=class_pos, class_id=class_id,
                                 on_pit_road=idx in pits,
                                 class_lap_time=(FAST_CLASS_LAP if class_id else SIM_LAP_TIME) * self._opponent_scale))
        return cars + self._bump_car(t, lap, pct), 0

    def _rival_time(self, i: int, start: float, t: float, lap_time: float) -> tuple[float, bool]:
        """Fahrzeit abzüglich des Boxenstopps und ob der Gegner gerade in der Boxengasse ist."""
        if not self._pit_stops or self._start_pct or i not in RIVAL_STOPS:
            return t, False
        begin, normal = (RIVAL_STOPS[i] - 0.04 - start) * lap_time, 0.08 * lap_time
        if t <= begin:
            return t, False
        if t < begin + PIT_STAY_S:
            return begin + (t - begin) * normal / PIT_STAY_S, True
        return t - PIT_STAY_S + normal, False

    def _opponent_pct(self, time_frac: float) -> float:
        return _pct_at(time_frac)

    GRID_SECONDS = 5.0  # so lange gilt der Simulator als "in der Startaufstellung"

    def briefing_info(self) -> dict:
        """Wie IRacingSource.briefing_info; im Rennen steht man die ersten Sekunden in der Startaufstellung."""
        t = self._state[0]
        race = "race" in self._session_type.lower()
        grid = class_grid = None
        if race and self._opponents:
            cars, _ = self.cars() if t > 0 else self._grid_cars()
            grid, class_grid = next((c.position, c.class_position) for c in cars if c.idx == 0)
        return {
            "session_num": 0, "session_type": self._session_type,
            "state": 2 if self._grid and t < self.GRID_SECONDS else 4,
            "grid_position": grid, "grid_class_position": class_grid,
            "field_size": len(self._opponents) + 1, "class_size": sum(o[3] == 0 for o in self._opponents) + 1,
            "fuel_level": round(self._fuel_now, 2),
            "laps_total": self._laps if race and self._race_seconds is None else None,
            "time_total": self._race_seconds,
            "brake_bias": 54.5, "tc": 3.0, "abs": 2.0, "track_temp": 31.4, "air_temp": 19.0,
            "time": t, "weather": self._weather(t),
            # erfunden und niedrig, damit man die Grenze in der Demo auch erlebt
            "incidents": {"team": None, "first": 6, "every": 4, "dq": None} if race and (self._incident_rate or not self._grid) else None,
        }

    # (ab Sekunde, Regen, Streckennässe nach irsdk_TrackWetness)
    RAIN = ((0.0, 0.0, 1), (120.0, 0.3, 1), (150.0, 0.4, 2), (170.0, 0.5, 3), (210.0, 0.5, 4), (260.0, 0.4, 5),
            (330.0, 0.0, 4), (380.0, 0.0, 3), (430.0, 0.0, 2))

    def _weather(self, t: float) -> dict:
        _, rain, wetness = next(x for x in reversed(self.RAIN) if t >= x[0]) if self._rain else self.RAIN[0]
        if self._forced_weather is not None:
            rain, wetness = self._forced_weather
        return {"wetness": wetness, "rain": rain, "declared_wet": wetness >= 3, "tyre": "dry", "wets": True,
                "on_pit_road": self._pit is not None}

    def setup_info(self) -> dict:
        """Festes Beispiel-Setup, aufgebaut wie bei iRacing."""
        return {"name": "simulator.sto", "fixed": False, "modified": False, "tyres": None, "values": {
            "TiresAero.LeftFront.StartingPressure": "159 kPa", "TiresAero.RightFront.StartingPressure": "159 kPa",
            "TiresAero.LeftRear.StartingPressure": "159 kPa", "TiresAero.RightRear.StartingPressure": "159 kPa",
            "Chassis.LeftFront.Camber": "-4.0 deg", "Chassis.RightFront.Camber": "-4.0 deg",
            "Chassis.Rear.RearWingAngle": "8 deg", "Chassis.InCarAdjustments.BrakePressureBias": "54.5%",
        }}

    def _grid_cars(self):
        saved = self._state
        self._state = (0.0, 1, self._start_pct)
        try:
            return self.cars()
        finally:
            self._state = saved

    def _next_incident(self) -> float | None:
        if self._incident_rng.random() < self._incident_rate:
            return self._incident_rng.uniform(0.05, 0.95)
        return None

    def close(self) -> None:
        pass
