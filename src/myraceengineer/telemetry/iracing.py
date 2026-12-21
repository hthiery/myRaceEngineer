"""Live-Telemetrie aus iRacing über die Shared-Memory-Schnittstelle (pyirsdk)."""

from __future__ import annotations

import time
from collections.abc import Iterator

from myraceengineer.gaps import CarState
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample


class IRacingSource:
    """Liest den Spieler-Wagen live aus iRacing (nur Windows, iRacing muss laufen)."""

    def __init__(self, poll_hz: float = 60.0) -> None:
        try:
            import irsdk  # pyirsdk
        except ImportError as exc:  # pragma: no cover - abhängig von Installation
            raise RuntimeError("pyirsdk ist nicht installiert: pip install pyirsdk") from exc
        self._ir = irsdk.IRSDK()
        self._interval = 1.0 / poll_hz
        self._last_tick: int | None = None

    def connect(self) -> bool:
        if self._ir.is_initialized and self._ir.is_connected:
            return True
        self._ir.shutdown()
        return bool(self._ir.startup() and self._ir.is_initialized and self._ir.is_connected)

    @property
    def connected(self) -> bool:
        return bool(self._ir.is_initialized and self._ir.is_connected)

    def session_info(self) -> SessionInfo:
        weekend = self._ir["WeekendInfo"] or {}
        driver_info = self._ir["DriverInfo"] or {}
        car = "unbekannt"
        car_id = None
        idx = driver_info.get("DriverCarIdx")
        for drv in driver_info.get("Drivers", []):
            if drv.get("CarIdx") == idx:
                car = drv.get("CarScreenName", car)
                car_id = drv.get("CarID")
                break
        length = _parse_km(weekend.get("TrackLength"))
        session_type = self.current_session_type()
        return SessionInfo(
            track=weekend.get("TrackDisplayName", "unbekannt"),
            car=car,
            track_length_m=length * 1000 if length else None,
            session_type=session_type,
            car_id=_to_int(car_id),
            track_id=_to_int(weekend.get("TrackID")),
            track_config=weekend.get("TrackConfigName") or None,
        )

    def current_session_type(self) -> str | None:
        """Art der laufenden Session ("Practice", "Qualify", "Race", …); ändert sich im Rennwochenende."""
        sessions = (self._ir["SessionInfo"] or {}).get("Sessions", [])
        num = self._ir["SessionNum"]
        if num is not None and 0 <= num < len(sessions):
            return sessions[num].get("SessionType")
        return None

    def samples(self) -> Iterator[TelemetrySample]:
        ir = self._ir
        while self.connected:
            ir.freeze_var_buffer_latest()
            tick = ir["SessionTick"]
            if tick != self._last_tick and ir["IsOnTrack"]:
                self._last_tick = tick
                yield TelemetrySample(
                    session_time=float(ir["SessionTime"]),
                    lap=int(ir["Lap"]),
                    lap_dist_pct=float(ir["LapDistPct"]),
                    speed=float(ir["Speed"]),
                    throttle=float(ir["Throttle"]),
                    brake=float(ir["Brake"]),
                    clutch=float(ir["Clutch"]),
                    steering=float(ir["SteeringWheelAngle"]),
                    gear=int(ir["Gear"]),
                    rpm=float(ir["RPM"]),
                    lat_accel=float(ir["LatAccel"]),
                    long_accel=float(ir["LongAccel"]),
                    on_pit_road=bool(ir["OnPitRoad"]),
                    fuel_level=_opt_float(ir["FuelLevel"]),
                    incidents=_to_int(ir["PlayerCarMyIncidentCount"]),
                    session_time_remain=_remaining(ir["SessionTimeRemain"], 1e6),
                    session_laps_remain=_remaining_int(ir["SessionLapsRemainEx"], 30000),
                )
            ir.unfreeze_var_buffer_latest()
            time.sleep(self._interval)

    def cars(self) -> tuple[list[CarState], int] | None:
        """Alle Autos im Feld (ohne Pace-Car und Zuschauer) und der Index des Spielers.

        Rennpositionen nur in Rennsessions – im Training sortiert iRacing nach Bestzeit,
        dort zählt die Reihenfolge auf der Strecke.
        """
        ir = self._ir
        if not self.connected:
            return None
        driver_info = ir["DriverInfo"] or {}
        player = driver_info.get("DriverCarIdx")
        laps, pcts = ir["CarIdxLap"], ir["CarIdxLapDistPct"]
        if player is None or not laps or not pcts:
            return None
        race = "race" in (self.current_session_type() or "").lower()
        positions = ir["CarIdxPosition"] or []
        class_positions = ir["CarIdxClassPosition"] or []
        classes = ir["CarIdxClass"] or []
        pit = ir["CarIdxOnPitRoad"] or []
        cars = []
        for drv in driver_info.get("Drivers", []):
            idx = drv.get("CarIdx")
            if idx is None or idx >= len(laps) or drv.get("CarIsPaceCar") or drv.get("IsSpectator"):
                continue
            if pcts[idx] < 0:  # nicht auf der Strecke
                continue
            cars.append(CarState(
                idx=idx,
                number=str(drv.get("CarNumber", "")),
                name=drv.get("UserName", ""),
                lap=int(laps[idx]),
                pct=float(pcts[idx]),
                position=int(positions[idx]) if race and idx < len(positions) else 0,
                class_position=int(class_positions[idx]) if race and idx < len(class_positions) else 0,
                class_id=int(classes[idx]) if idx < len(classes) else 0,
                on_pit_road=bool(pit[idx]) if idx < len(pit) else False,
            ))
        return cars, int(player)

    def close(self) -> None:
        self._ir.shutdown()


def _opt_float(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _remaining(value, unlimited: float) -> float | None:
    """iRacing meldet unbegrenzte Sessions mit sehr großen Werten (z. B. 604800 s, 32767 Runden)."""
    v = _opt_float(value)
    return v if v is not None and 0 <= v < unlimited else None


def _remaining_int(value, unlimited: int) -> int | None:
    v = _remaining(value, unlimited)
    return int(v) if v is not None else None


def _to_int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _parse_km(value: str | None) -> float | None:
    """'5.79 km' -> 5.79"""
    if not value:
        return None
    try:
        return float(str(value).split()[0])
    except ValueError:
        return None
