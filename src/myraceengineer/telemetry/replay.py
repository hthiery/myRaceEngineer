"""Demo auf echten Strecken: fährt aufgezeichnete Runden nach, mit erfundenen Gegnern.

Position, Tempo, Gas, Bremse und Lenkung stammen aus deinen gültigen Runden. Jede Runde wird
zeitlich leicht gestreckt oder gestaucht, damit sich Zeiten und Abstände auch bei wenigen
Aufzeichnungen unterscheiden. Gegner, Sprit und Incidents sind simuliert.
"""

from __future__ import annotations

import time
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

from myraceengineer.analysis import SessionStore
from myraceengineer.laps import Lap
from myraceengineer.recorder import read_session
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.telemetry.simulated import LAUNCH_S, RACE_EVENTS, SIM_LAP_TIME, Scenario, SimulatedSource

MAX_LAPS = 8  # so viele der schnellsten Runden wechseln sich ab
MAX_SLOWER = 1.05  # langsamere Runden (Verkehr, Fehler) fahren nicht mit
RACE_SECONDS = 600.0
FUEL_PER_LAP = 2.6  # l, falls nicht aufgezeichnet
FUEL_MISSING_LAPS = 0.4  # der Sprit reicht absichtlich nicht ganz, damit die Warnungen kommen
REPORT_TICKS = 6  # iRacing meldet den Grund kurz vor den Punkten
# (Punkte, Meldung nach irsdk_IncidentFlags, neben der Strecke)
_INCIDENTS = ((1, 0x02, True), (2, 0x01, False), (4, 0x08, False))
_LINEAR = ("speed", "throttle", "brake", "clutch", "steering", "rpm", "lat_accel", "long_accel")


def recorded_tracks(store: SessionStore) -> list[dict]:
    """Strecken (je Auto) mit mindestens einer gültigen Runde, zuletzt gefahrene zuerst."""
    combos: dict[tuple, dict] = {}
    for s in store.list_sessions():  # neueste zuerst
        meta = read_session(store.base_dir / s["id"])
        valid = [(lap["lap_time"], s["id"], lap["number"]) for lap in meta.get("laps", [])
                 if lap.get("valid") and lap.get("lap_time")]
        if not valid or not meta.get("track") or not meta.get("track_length_m"):
            continue
        key = (meta.get("track_id") or meta["track"], meta.get("track_config"), meta.get("car_id") or meta.get("car"))
        combo = combos.setdefault(key, {"id": s["id"], "meta": meta, "laps": []})
        combo["laps"] += valid
    return [{"id": c["id"], "track": c["meta"]["track"], "config": c["meta"].get("track_config"),
             "car": c["meta"].get("car"), "count": len(c["laps"]), "best": min(c["laps"])[0],
             "laps": [x for x in sorted(c["laps"])[:MAX_LAPS] if x[0] <= min(c["laps"])[0] * MAX_SLOWER], "meta": c["meta"]} for c in combos.values()]


class _Trace:
    """Eine Runde als Funktion der Zeit seit der Linie."""

    def __init__(self, lap: Lap) -> None:
        if lap.lap_time is None:
            raise ValueError("Zum Nachfahren braucht die Runde eine Zeit")
        start = lap.start_time if lap.start_time is not None else lap.samples[0].session_time
        self.lap_time = lap.lap_time
        first, last = lap.samples[0], lap.samples[-1]
        inner = [s for s in lap.samples if 0 < s.session_time - start < lap.lap_time]
        self.samples = [replace(first, lap_dist_pct=0.0), *inner, replace(last, lap_dist_pct=1.0)]
        self.times = [0.0, *(s.session_time - start for s in inner), lap.lap_time]

    def at(self, t: float) -> tuple[TelemetrySample, dict]:
        """Nächstliegender Messpunkt davor und die dazwischen interpolierten Werte."""
        i = min(max(bisect_right(self.times, t) - 1, 0), len(self.times) - 2)
        a, b = self.samples[i], self.samples[i + 1]
        span = self.times[i + 1] - self.times[i]
        f = min(1.0, max(0.0, (t - self.times[i]) / span)) if span > 0 else 0.0
        values = {n: getattr(a, n) + (getattr(b, n) - getattr(a, n)) * f for n in (*_LINEAR, "lap_dist_pct")}
        return a, values


class ReplaySource(SimulatedSource):
    def __init__(self, laps: list[Lap], info: SessionInfo, fuel_per_lap: float | None = None,
                 realtime: bool = True, seed: int | None = None, race: bool = True, max_laps: int | None = None,
                 scenario: Scenario | None = None) -> None:
        """laps: gültige Runden, die schnellste zuerst. race=False: ohne Gegner und unverändert nachgefahren."""
        self._recorded = laps
        self._traces = [_Trace(lap) for lap in laps]
        self._info = replace(info, session_type="Race" if race else "Practice")
        self._per_lap = fuel_per_lap or FUEL_PER_LAP
        typical = sorted(t.lap_time for t in self._traces)[len(self._traces) // 2]
        race_laps = RACE_SECONDS / typical
        args: dict[str, Any] = dict(
            laps=max_laps or int(race_laps) + 1,
            fuel=self._per_lap * (max(1.0, race_laps - FUEL_MISSING_LAPS) if race else (max_laps or 1) + 2),
            race_seconds=RACE_SECONDS if race else None, incident_rate=0.3 if race else 0.0,
            session_type=self._info.session_type, opponents=9 if race else 0,
            rain=race, traffic=race, pit_stops=race, events=RACE_EVENTS if race else ())
        if scenario is not None:
            args = scenario.source_args(typical, self._per_lap)
        super().__init__(realtime=realtime, seed=seed, **args)
        self._opponent_scale = typical / SIM_LAP_TIME
        self.fuel_per_lap = self._per_lap

    @classmethod
    def from_store(cls, store: SessionStore, track_id: str, **kwargs) -> ReplaySource:
        track = next((t for t in recorded_tracks(store) if t["id"] == track_id), None)
        if track is None:
            raise KeyError(track_id)
        meta = track["meta"]
        info = SessionInfo(track=meta["track"], car=meta.get("car") or "", track_length_m=meta["track_length_m"],
                           car_id=meta.get("car_id"), track_id=meta.get("track_id"), track_config=meta.get("track_config"),
                           track_name=meta.get("track_name"),
                           sector_starts=meta.get("sector_starts"))
        laps = [lap for _, session, number in track["laps"] if (lap := store.load_lap(session, number)).samples]
        if not laps:
            raise ValueError("Zu dieser Strecke gibt es keine lesbare Runde")
        return cls(laps, info, store.fuel_per_lap(meta), **kwargs)

    def practice(self) -> ReplaySource:
        """Kurzes Training mit der schnellsten Runde: liefert Bestzeit und Verbrauch fürs Briefing."""
        return ReplaySource(self._recorded[:1], self._info, self._per_lap, realtime=False, race=False, max_laps=1)

    def session_info(self) -> SessionInfo:
        return self._info

    def setup_info(self) -> None:
        return None

    def _opponent_pct(self, time_frac: float) -> float:
        best = self._traces[0]
        return min(best.at(time_frac % 1.0 * best.lap_time)[1]["lap_dist_pct"], 0.999999)

    def _next_trace(self, before: _Trace | None) -> tuple[_Trace, float]:
        if "race" not in self._session_type.lower():
            return self._traces[0], 1.0
        others = [t for t in self._traces if t is not before] or self._traces
        return self._rng.choice(others), self._rng.uniform(0.996, 1.008)

    def samples(self) -> Iterator[TelemetrySample]:
        dt = self._dt
        elapsed, incidents, fuel = 0.0, 0, self._fuel
        t, lap, start = self._first
        trace, stretch = self._next_trace(None)
        if start:
            i = next(i for i, s in enumerate(trace.samples) if s.lap_dist_pct >= start)
            elapsed = trace.times[i] * stretch
            self._first = self._state = (t, lap, trace.samples[i].lap_dist_pct)  # genau auf dem Messpunkt
        incident_at = None if self._start_at else self._next_incident()  # nicht schon im Grid
        pending: list | None = None  # [Ticks bis zu den Punkten, (Punkte, Meldung, neben der Strecke)]
        next_wall = time.perf_counter()
        end: float | None = None
        while not self.stopping:
            a, v = trace.at(elapsed / stretch)
            pct = min(v["lap_dist_pct"], 0.999999)
            report, off = 0, False
            if incident_at is not None and pct >= incident_at:
                incident_at, pending = None, [REPORT_TICKS, self._incident_rng.choice(_INCIDENTS)]
                report = pending[1][1]
            if pending is not None:
                off = pending[1][2]
                pending[0] -= 1
                if pending[0] < 0:
                    incidents += pending[1][0]
                    pending = None
            free = max(1.0, v["speed"] / stretch)
            standing, launch = t < self._start_at, self._launch(t)
            speed = free
            if not standing:
                speed, fuel = self._pit_step(t, pct, free, fuel, dt)
            speed *= launch
            if launch < 1.0:  # aus dem Stand: Vollgas, vorher auf der Bremse
                v.update(throttle=0.0 if standing else 1.0, brake=1.0 if standing else 0.0, lat_accel=0.0,
                         long_accel=0.0 if standing else free / LAUNCH_S)
            shown = speed if speed < free else v["speed"] / stretch
            slower = shown / v["speed"] if v["speed"] else 1.0  # in der Boxengasse und beim Start, auch in beiden Richtungen
            yield from self._seat(self._bumped(TelemetrySample(
                session_time=t, lap=lap, lap_dist_pct=pct, speed=shown,
                on_pit_road=self._pit in ("in", "stall", "out"),
                **{n: v[n] for n in _LINEAR if n != "speed"}, gear=a.gear, fuel_level=round(fuel, 4),
                incidents=incidents, incident_report=report, off_track=off,
                yaw_rate=a.yaw_rate, velocity_x=None if a.velocity_x is None else a.velocity_x * slower,
                velocity_y=None if a.velocity_y is None else a.velocity_y * slower, abs_active=a.abs_active, yaw_north=a.yaw_north,
                session_time_remain=max(0.0, self._race_seconds - self._race_time(t)) if self._race_seconds else None,
            )))
            self._state, self._fuel_now, self._speed = (t, lap, pct), fuel, speed
            if self._over(t, end):
                break
            t += dt
            elapsed += dt * speed / free  # in der Boxengasse langsamer als aufgezeichnet
            lap_time = trace.lap_time * stretch
            if not standing:
                fuel = max(0.0, fuel - self._per_lap * dt / lap_time)
            incidents, fuel = self._apply_injected(incidents, fuel)
            if elapsed >= lap_time:
                elapsed -= lap_time
                lap += 1
                trace, stretch = self._next_trace(trace)
                incident_at = self._next_incident()
                end = self._end(t, lap)
            if self._realtime:
                next_wall = self._pace(next_wall + dt)
