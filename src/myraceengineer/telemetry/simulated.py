"""Simulierte Telemetrie: zum Entwickeln und Testen ohne laufendes iRacing."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterator

from myraceengineer.telemetry.models import SessionInfo, TelemetrySample

# Geschwindigkeitsprofil einer fiktiven Strecke: (Rundenanteil, Zielgeschwindigkeit km/h)
_PROFILE: list[tuple[float, float]] = [
    (0.00, 240), (0.12, 260), (0.18, 95),   # Start/Ziel-Gerade, Kurve 1
    (0.25, 180), (0.33, 120), (0.42, 210),  # Kurve 2, Gerade
    (0.50, 70), (0.58, 190), (0.66, 150),   # Haarnadel, Schikane-Anfahrt
    (0.72, 110), (0.85, 250), (0.93, 200),  # Schikane, Gegengerade
    (1.00, 240),
]


def _target_kmh(pct: float) -> float:
    for (p0, v0), (p1, v1) in zip(_PROFILE, _PROFILE[1:]):
        if p0 <= pct <= p1:
            t = (pct - p0) / (p1 - p0)
            return v0 + (v1 - v0) * t
    return _PROFILE[-1][1]


class SimulatedSource:
    """Fährt Runden auf einer fiktiven 4-km-Strecke mit leichter Streuung pro Runde."""

    TRACK_LENGTH_M = 4000.0

    def __init__(
        self,
        laps: int | None = None,
        hz: float = 60.0,
        realtime: bool = True,
        seed: int | None = None,
        start_pct: float = 0.0,
    ) -> None:
        self._laps = laps
        self._dt = 1.0 / hz
        self._realtime = realtime
        self._rng = random.Random(seed)
        self._start_pct = start_pct

    def connect(self) -> bool:
        return True

    def session_info(self) -> SessionInfo:
        return SessionInfo(
            track="Simulator Ring",
            car="Simulator GT3",
            track_length_m=self.TRACK_LENGTH_M,
            session_type="Practice",
        )

    def samples(self) -> Iterator[TelemetrySample]:
        dt = self._dt
        t = 0.0
        lap = 1
        pct = self._start_pct
        speed = _target_kmh(pct) / 3.6
        form = self._rng.uniform(0.97, 1.02)  # Tagesform je Runde
        next_wall = time.perf_counter()
        final = False  # nach der letzten Runde noch ein Sample hinter der Linie liefern

        while True:
            target = _target_kmh(pct) / 3.6 * form
            diff = target - speed
            # Begrenzte Beschleunigung / Verzögerung
            accel = max(-14.0, min(7.0, diff * 3.0))
            speed = max(5.0, speed + accel * dt)
            throttle = max(0.0, min(1.0, 0.35 + accel / 7.0)) if accel >= 0 else 0.0
            brake = max(0.0, min(1.0, -accel / 14.0)) if accel < 0 else 0.0
            gear = max(1, min(6, int(speed * 3.6 // 45) + 1))
            rpm = 3500 + (speed * 3.6 % 45) / 45 * 4500
            curvature = abs(math.sin(pct * math.pi * 7)) * (1 - min(1.0, speed / 70))
            steering = curvature * 0.6 * (1 if int(pct * 7) % 2 else -1)

            yield TelemetrySample(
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
                lat_accel=speed * speed * curvature / 80.0,
                long_accel=accel,
            )
            if final:
                break

            t += dt
            pct += speed * dt / self.TRACK_LENGTH_M
            if pct >= 1.0:
                pct -= 1.0
                lap += 1
                form = self._rng.uniform(0.97, 1.02)
                final = self._laps is not None and lap > self._laps

            if self._realtime:
                next_wall += dt
                sleep = next_wall - time.perf_counter()
                if sleep > 0:
                    time.sleep(sleep)

    def close(self) -> None:
        pass
