"""Live-Telemetrie aus iRacing über die Shared-Memory-Schnittstelle (pyirsdk)."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator

from myraceengineer.pitorders import Order
from myraceengineer.briefing import grid_neighbours
from myraceengineer.penalties import parse_limit
from myraceengineer.setups import WHEELS, flatten, garage_tyres
from myraceengineer.telemetry.expected import deviations
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.watchers.gaps import CarState, time_share
from myraceengineer.watchers.rivals import RivalTracker
from myraceengineer.watchers.start import grid_remain, until_race

UNLIMITED_S = 604800.0  # eine Woche: So meldet iRacing Sessions ohne Zeitlimit
CHECKERED = 5  # irsdk_SessionState: die Zeit ist um, gefahren wird nur noch bis ins Ziel


class IRacingSource:
    """Liest den Spieler-Wagen live aus iRacing (nur Windows, iRacing muss laufen)."""

    IDLE_SLEEP = 0.002  # s, wenn noch kein neuer Messpunkt da ist

    def __init__(self) -> None:
        if sys.platform != "win32":  # pyirsdk würde sonst jede Sekunde vergeblich suchen
            raise RuntimeError("iRacing läuft nur unter Windows")
        try:
            import irsdk  # pyirsdk
        except ImportError as exc:  # pragma: no cover - abhängig von Installation
            raise RuntimeError("pyirsdk ist nicht installiert: pip install pyirsdk") from exc
        self._ir = irsdk.IRSDK()
        self._last_tick: int | None = None
        self.stopping = False  # beendet samples(), auch in der Garage, wenn keine Messpunkte kommen
        self.rivals: RivalTracker | None = None  # bekommt auch dann Daten, wenn man selbst in der Garage ist
        self._rivals_due = 0.0
        self.idle = None  # Funktion; einmal pro Sekunde aufgerufen, solange man nicht im Auto sitzt
        self._idle_due = 0.0
        self._limited_by_time: tuple[int | None, bool] = (None, False)  # (SessionNum, ist die Zeit eher um als die Runden?)
        self.last_loop = 0.0  # Lebenszeichen für die Selbstprüfung, auch ohne Messpunkte in der Garage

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
            track_name=weekend.get("TrackName") or None,
            sector_starts=_sector_starts(self._ir["SplitTimeInfo"]),
            build=weekend.get("BuildVersion") or None,
        )

    def _left(self) -> tuple[float | None, int | None]:
        """Restzeit in s und Restrunden; None = unbegrenzt oder ohne Bedeutung.

        Ist die Zeit um, zählt iRacing in SessionTimeRemain etwas anderes herunter: erst die Frist, in der alle ins Ziel kommen
        müssen, danach die Zeit, bis der Server schließt. Dann gibt es nur noch die laufende Runde.
        """
        if (_to_int(self._ir["SessionState"]) or 0) >= CHECKERED:
            return 0.0, None
        num = _to_int(self._ir["SessionNum"])
        if num is not None and num != self._limited_by_time[0]:
            self._limited_by_time = num, self._time_ends_first(num)
        laps = None if self._limited_by_time[1] else _remaining_int(self._ir["SessionLapsRemainEx"], 30000)
        return _remaining(self._ir["SessionTimeRemain"], UNLIMITED_S), laps

    def _time_ends_first(self, num: int) -> bool:
        """Viele Rennen haben beide Grenzen, etwa 30 Minuten und 120 Runden; es endet, was zuerst erreicht ist."""
        sessions = (self._ir["SessionInfo"] or {}).get("Sessions", [])
        session = sessions[num] if 0 <= num < len(sessions) else {}
        seconds, laps = _session_seconds(session.get("SessionTime")), _session_laps(session.get("SessionLaps"))
        lap_time = _opt_float((self._ir["DriverInfo"] or {}).get("DriverCarEstLapTime"))
        return bool(seconds and laps and lap_time and laps * lap_time > seconds)

    def deviations(self) -> list[dict[str, str]]:
        """Was iRacing anders liefert, als die App es erwartet. Die Prüfung selbst darf die Verbindung nie verhindern."""
        try:
            return deviations(self._ir)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            print(f"Daten von iRacing nicht prüfbar: {type(exc).__name__}: {exc}")
            return []

    def current_session_type(self) -> str | None:
        """Art der laufenden Session ("Practice", "Qualify", "Race", …); ändert sich im Rennwochenende."""
        sessions = (self._ir["SessionInfo"] or {}).get("Sessions", [])
        num = self._ir["SessionNum"]
        if num is not None and 0 <= num < len(sessions):
            return sessions[num].get("SessionType")
        return None

    def samples(self) -> Iterator[TelemetrySample]:
        """Jeden Messpunkt liefern, den iRacing schreibt (60 pro Sekunde).

        freeze_var_buffer_latest() wartet selbst auf den nächsten Messpunkt. Danach nicht noch
        schlafen – sonst ist der übernächste schon da und jeder zweite geht verloren.
        """
        ir = self._ir
        while self.connected and not self.stopping:
            self.last_loop = time.monotonic()
            ir.freeze_var_buffer_latest()
            tick = ir["SessionTick"]
            fresh = tick != self._last_tick
            self._last_tick = tick
            if fresh and self.rivals is not None and int(tick) % 2 == 0:  # 30 pro Sekunde reichen
                self._feed_rivals(self.rivals)
            # Der erste Messpunkt nach dem Einsteigen ist leer: Runde 0 auf der Ziellinie. Er sähe wie eine Zielüberfahrt aus
            empty = not ir["Lap"] and not ir["LapDistPct"] and not ir["Speed"]
            if fresh and ir["IsOnTrack"] and not empty:
                seconds_left, laps_left = self._left()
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
                    session_time_remain=seconds_left,
                    session_laps_remain=laps_left,
                    off_track=_off_track(ir["PlayerTrackSurface"]),
                    incident_report=_to_int(ir["PlayerIncidents"]),
                    yaw_rate=_rounded(ir["YawRate"]),
                    velocity_x=_rounded(ir["VelocityX"]),
                    velocity_y=_rounded(ir["VelocityY"]),
                    abs_active=None if (regulating := ir["BrakeABSactive"]) is None else bool(regulating),
                    yaw_north=_rounded(ir["YawNorth"]),
                )
            elif fresh and self.idle is not None and self.last_loop >= self._idle_due:
                self._idle_due = self.last_loop + 1.0
                self.idle()
            ir.unfreeze_var_buffer_latest()
            if not fresh:
                time.sleep(self.IDLE_SLEEP)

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
        surfaces = _safe(lambda: ir["CarIdxTrackSurface"]) or []
        last, best, est = (_safe(lambda k=k: ir[k]) or [] for k in ("CarIdxLastLapTime", "CarIdxBestLapTime", "CarIdxEstTime"))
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
                class_lap_time=_opt_float(drv.get("CarClassEstLapTime")) or 0.0,
                off_track=idx < len(surfaces) and surfaces[idx] == 0,  # irsdk_OffTrack
                user_id=_to_int(drv.get("UserID")) or 0,
                last_lap=_lap_time(last, idx), best_lap=_lap_time(best, idx),
                # geschätzte Zeit bis hierher, nach der typischen Runde der eigenen Klasse; als Anteil sind auch Klassen vergleichbar
                time_pct=time_share(_opt_float(est[idx]) if idx < len(est) else None, _opt_float(drv.get("CarClassEstLapTime")) or 0.0, float(pcts[idx])),
            ))
        return cars, int(player)

    def _feed_rivals(self, rivals: RivalTracker) -> None:
        ir = self._ir
        now = float(ir["SessionTime"])
        if abs(now - self._rivals_due) >= 1.0:  # auch nach einem Sprung der Sitzungszeit
            self._rivals_due = now
            rivals.set_drivers(self.standings())
        pcts, surfaces, last = ir["CarIdxLapDistPct"], ir["CarIdxTrackSurface"], ir["CarIdxLastLapTime"]
        if pcts and surfaces and last:
            rivals.update(now, pcts, surfaces, last)

    def standings(self) -> list[dict]:
        """Alle Fahrer der Session mit Auto, iRating, Bestzeit und letzter Runde."""
        ir = self._ir
        info = ir["DriverInfo"] or {}
        player = info.get("DriverCarIdx")
        drivers = [d for d in info.get("Drivers", []) if not d.get("CarIsPaceCar") and not d.get("IsSpectator")]
        me: dict = next((d for d in drivers if d.get("CarIdx") == player), {})
        num, sessions = ir["SessionNum"], (ir["SessionInfo"] or {}).get("Sessions", [])
        session = sessions[num] if num is not None and 0 <= num < len(sessions) else {}
        results = {r.get("CarIdx"): r for r in session.get("ResultsPositions") or []}
        best, last, surface = ir["CarIdxBestLapTime"] or [], ir["CarIdxLastLapTime"] or [], ir["CarIdxTrackSurface"] or []
        rows = []
        for d in drivers:
            idx = d.get("CarIdx")
            if idx is None:
                continue
            res = results.get(idx, {})  # auch für Fahrer, die gerade nicht im Auto sitzen
            rows.append({
                "idx": idx, "user_id": d.get("UserID"), "name": d.get("UserName", ""), "car": d.get("CarScreenName", ""),
                "irating": _to_int(d.get("IRating")), "me": idx == player,
                "same_car": d.get("CarID") == me.get("CarID"), "same_class": d.get("CarClassID") == me.get("CarClassID"),
                "best": _lap_time(best, idx) or _positive(res.get("FastestTime")),
                "last": _lap_time(last, idx) or _positive(res.get("LastTime")),
                "on_track": idx < len(surface) and surface[idx] == 3,
            })
        return rows

    def _event_ids(self) -> list[int]:
        """Nummern des Events: zuerst die des eigenen Splits (SubSessionID), dann die aller Splits (SessionID)
        und die der Liga (LeagueID). Offline leer."""
        weekend = self._ir["WeekendInfo"] or {}
        return [n for key in ("SubSessionID", "SessionID", "LeagueID") if (n := _to_int(weekend.get(key)))]

    def briefing_info(self) -> dict | None:
        """Rohdaten fürs Start-Briefing: Sessionzustand, Startplatz, Sprit, Fahrhilfen, Wetter.

        Startplatz aus dem Qualifying-Ergebnis (iRacing zählt dort ab 0); fehlt es, die aktuelle
        Position. Fahrhilfen (dc…) gibt es nicht in jedem Auto, dann None.
        """
        ir = self._ir
        if not self.connected:
            return None
        num = ir["SessionNum"]
        sessions = (ir["SessionInfo"] or {}).get("Sessions", [])
        session = sessions[num] if num is not None and 0 <= num < len(sessions) else {}
        seconds_left, laps_left = self._left()
        driver_info = ir["DriverInfo"] or {}
        player = driver_info.get("DriverCarIdx")
        drivers = [d for d in driver_info.get("Drivers", [])
                   if not d.get("CarIsPaceCar") and not d.get("IsSpectator")]
        my_class = next((d.get("CarClassID") for d in drivers if d.get("CarIdx") == player), None)

        grid = grid_class = None
        places: dict[int, int] = {}  # CarIdx -> Startplatz, für Vorder- und Hintermann
        for res in ((ir["QualifyResultsInfo"] or {}).get("Results") or []):
            if (place := _to_int(res.get("Position"))) is not None:
                places[res.get("CarIdx")] = place
        for res in ((ir["QualifyResultsInfo"] or {}).get("Results") or []):
            if res.get("CarIdx") == player:
                grid = _to_int(res.get("Position"))
                grid_class = _to_int(res.get("ClassPosition"))
                grid = grid + 1 if grid is not None else None
                grid_class = grid_class + 1 if grid_class is not None else None
                break
        if grid is None and player is not None:
            pos = _safe(lambda: ir["CarIdxPosition"][player])
            cpos = _safe(lambda: ir["CarIdxClassPosition"][player])
            grid = pos if pos else None
            grid_class = cpos if cpos else None
            places = {idx: p for idx, p in enumerate(_safe(lambda: ir["CarIdxPosition"]) or []) if p}

        return {
            **grid_neighbours(places, drivers, player),
            "session_num": num,
            "session_type": session.get("SessionType"),
            "event_ids": self._event_ids(),
            "user": _user(driver_info),
            "state": _to_int(ir["SessionState"]),
            "speed": _opt_float(_safe(lambda: ir["Speed"])),
            "on_pit_road": bool(_safe(lambda: ir["OnPitRoad"])),
            # Das eigene Auto, auch wenn im Teamrennen gerade ein anderer darin sitzt
            "car_in_pits": self._car_in_pits(player),
            "car_driver": next((d.get("UserName") for d in drivers if d.get("CarIdx") == player), None),
            "car_driver_id": next((_to_int(d.get("UserID")) for d in drivers if d.get("CarIdx") == player), None),
            "grid_position": grid,
            "grid_class_position": grid_class,
            "field_size": len(drivers) or None,
            "class_size": sum(1 for d in drivers if d.get("CarClassID") == my_class) or None,
            "fuel_level": _opt_float(ir["FuelLevel"]),
            "tank": _tank(driver_info),
            "laps_total": None if num is not None and self._time_ends_first(num) else _session_laps(session.get("SessionLaps")),
            "time_total": _session_seconds(session.get("SessionTime")),
            "race_time_total": next((_session_seconds(x.get("SessionTime")) for x in sessions if "race" in str(x.get("SessionType")).lower()), None),
            "until_race": until_race([{"type": x.get("SessionType"), "seconds": _session_seconds(x.get("SessionTime"))} for x in sessions], num, _remaining(ir["SessionTimeRemain"], UNLIMITED_S)),
            "brake_bias": _opt_float(_safe(lambda: ir["dcBrakeBias"])),
            "tc": _opt_float(_safe(lambda: ir["dcTractionControl"])),
            "abs": _opt_float(_safe(lambda: ir["dcABS"])),
            "track_temp": _opt_float(_safe(lambda: ir["TrackTempCrew"])) or _opt_float(_safe(lambda: ir["TrackTemp"])),
            "air_temp": _opt_float(_safe(lambda: ir["AirTemp"])),
            "time": _opt_float(ir["SessionTime"]),
            "time_remain": seconds_left,
            "laps_remain": laps_left,
            "weather": self._weather(driver_info),
            "incidents": self._incident_limits(),
            "grid_remain": grid_remain(_to_int(ir["SessionState"]), _remaining(ir["SessionTimeRemain"], UNLIMITED_S), _opt_float(ir["SessionTime"])),
            "standing_start": self._standing_start(),
            "flags": _to_int(_safe(lambda: ir["SessionFlags"])),
            "pace_car": self._pace_car(driver_info), "pace_pct": self._pace_pct(driver_info),
        }

    def _car_in_pits(self, idx: int | None) -> bool | None:
        """None: Das Auto ist gerade nicht zu sehen, etwa solange beim Fahrerwechsel niemand darin sitzt."""
        if idx is None or _safe(lambda: self._ir["CarIdxTrackSurface"][idx]) == -1:  # irsdk_NotInWorld
            return None
        return bool(_safe(lambda: self._ir["CarIdxOnPitRoad"][idx]))

    def _standing_start(self) -> bool | None:
        value = _to_int(((self._ir["WeekendInfo"] or {}).get("WeekendOptions") or {}).get("StandingStart"))
        return None if value is None else bool(value)

    def _pace_car(self, driver_info: dict) -> str | None:
        """Safety-Car: "track", "pits" (auch auf dem Weg hinein) oder None, wenn keins fährt."""
        idx = _pace_idx(driver_info)
        surface = _safe(lambda: self._ir["CarIdxTrackSurface"][idx]) if idx is not None else None
        if surface in (1, 2) or surface == 3 and _safe(lambda: self._ir["CarIdxOnPitRoad"][idx]):  # irsdk_TrkLoc
            return "pits"
        return "track" if surface == 3 else None

    def _pace_pct(self, driver_info: dict) -> float | None:
        """Position des Safety-Cars auf der Runde; None, solange es nicht zu sehen ist."""
        idx = _pace_idx(driver_info)
        pct = _opt_float(_safe(lambda: self._ir["CarIdxLapDistPct"][idx])) if idx is not None else None
        return pct if pct is not None and pct >= 0 else None

    def track_info(self) -> dict | None:
        """Autos neben dir (irsdk_CarLeftRight), Flaggen, Motorwarnungen und Temperaturen (°C)."""
        ir = self._ir
        if not self.connected:
            return None
        return {
            "side": _to_int(_safe(lambda: ir["CarLeftRight"])),
            "flags": _to_int(_safe(lambda: ir["SessionFlags"])),
            "engine": _to_int(_safe(lambda: ir["EngineWarnings"])),
            "water": _opt_float(_safe(lambda: ir["WaterTemp"])),
            "oil": _opt_float(_safe(lambda: ir["OilTemp"])),
        }

    def pit_info(self) -> dict | None:
        """Boxengasse: Limit (m/s), Limiter, Standplatz, Arbeiten am Auto, Tankgröße (l), Reparaturzeit (s)."""
        ir = self._ir
        if not self.connected:
            return None
        driver_info = ir["DriverInfo"] or {}
        warnings = _to_int(_safe(lambda: ir["EngineWarnings"]))
        kinds, declared = _compounds(driver_info), _safe(lambda: ir["WeatherDeclaredWet"])
        return {
            "limit": _parse_speed((ir["WeekendInfo"] or {}).get("TrackPitSpeedLimit")),
            "limiter": None if warnings is None else bool(warnings & 0x10),
            "approaching": _to_int(ir["PlayerTrackSurface"]) == 2,  # irsdk_TrkLoc: Ein- und Ausfahrt
            "in_stall": bool(_safe(lambda: ir["PlayerCarInPitStall"])),
            "service": bool(_safe(lambda: ir["PitstopActive"])),
            "stall_pct": _opt_float(driver_info.get("DriverPitTrkPct")),
            "tank": _tank(driver_info),
            "work": _to_int(_safe(lambda: ir["PitSvFlags"])),  # irsdk_PitSvFlags: was noch zu tun ist
            "compounds": list(dict.fromkeys(kinds.values())),  # "dry", "wet": was es für das Auto gibt
            "compound": kinds.get(_to_int(_safe(lambda: ir["PitSvTireCompound"]))),  # für den nächsten Stopp
            "wet_allowed": None if declared is None else bool(declared),
            "fuel_add": _opt_float(_safe(lambda: ir["PitSvFuel"])),  # l, die getankt werden sollen
            "fast_repairs": _to_int(_safe(lambda: ir["FastRepairAvailable"])),  # so viele Schnellreparaturen bleiben dir
            "repair": _opt_float(_safe(lambda: ir["PitRepairLeft"])),
            "repair_opt": _opt_float(_safe(lambda: ir["PitOptRepairLeft"])),
        }

    def order_tyres(self, order: Order) -> bool:
        """Im Boxenmenü genau diese Reifen anhaken, mit dem eingestellten Luftdruck. Wirkt nur, wenn du im Auto sitzt."""
        if not self.connected:
            return False
        from irsdk import PitCommandMode as modes

        if order.compound:
            kinds = _compounds(self._ir["DriverInfo"] or {})
            now = [_to_int(_safe(lambda name=name: self._ir[name])) for name in ("PitSvTireCompound", "PlayerTireCompound")]
            index = next((i for i in (*now, *kinds) if kinds.get(i) == order.compound), None)  # bei mehreren trockenen die gewohnte
            if index is None:
                return False
            self._ir.pit_command(modes.tc, index)
        self._ir.pit_command(modes.clear_tires)
        for wheel in ("lf", "rf", "lr", "rr"):
            if wheel in order.wheels:
                self._ir.pit_command(getattr(modes, wheel), 0)
        return True

    def order_fuel(self, litres: int) -> bool:
        """Im Boxenmenü diese Menge zum Tanken einstellen; 0 = Häkchen weg, denn bei iRacing hieße 0 "die Menge von vorher"."""
        if not self.connected:
            return False
        from irsdk import PitCommandMode as modes

        if litres:
            self._ir.pit_command(modes.fuel, litres)
        else:
            self._ir.pit_command(modes.clear_fuel)
        return True

    def order_extra(self, kind: str, on: bool) -> bool:
        """Im Boxenmenü die Scheibe ("tearoff") oder die Schnellreparatur ("fast_repair") an- oder abwählen."""
        if not self.connected:
            return False
        from irsdk import PitCommandMode as modes

        self._ir.pit_command({("tearoff", True): modes.ws, ("tearoff", False): modes.clear_ws, ("fast_repair", True): modes.fr, ("fast_repair", False): modes.clear_fr}[kind, on])
        return True

    def _incident_limits(self) -> dict:
        """Grenzen der Session. Bei Teamrennen zählen die Punkte des ganzen Teams."""
        ir = self._ir
        options = (ir["WeekendInfo"] or {}).get("WeekendOptions") or {}
        return {
            "team": _to_int(_safe(lambda: ir["PlayerCarTeamIncidentCount"])),
            "first": parse_limit(options.get("IncidentWarningInitialLimit")),
            "every": parse_limit(options.get("IncidentWarningSubsequentLimit")),
            "dq": parse_limit(options.get("IncidentLimit")),
        }

    def _weather(self, driver_info: dict) -> dict:
        """Nässe, Regen und Reifen. PlayerTireCompound verweist auf DriverTires ("Hard", "Soft", "Wet" …)."""
        ir = self._ir
        kinds = _compounds(driver_info)
        declared = _safe(lambda: ir["WeatherDeclaredWet"])
        return {
            "wetness": _to_int(_safe(lambda: ir["TrackWetness"])),
            "rain": _opt_float(_safe(lambda: ir["Precipitation"])),
            "declared_wet": None if declared is None else bool(declared),
            "tyre": kinds.get(_to_int(_safe(lambda: ir["PlayerTireCompound"]))),
            "wets": "wet" in kinds.values(),
            "on_pit_road": bool(ir["OnPitRoad"]),
        }

    def setup_info(self) -> dict | None:
        """Geladenes Setup; iRacing aktualisiert es, wenn man in der Garage war."""
        ir = self._ir
        setup = ir["CarSetup"] if self.connected else None
        if not setup:
            return None
        driver_info = ir["DriverInfo"] or {}
        options = (ir["WeekendInfo"] or {}).get("WeekendOptions") or {}
        return {
            "name": driver_info.get("DriverSetupName") or None,
            "fixed": bool(_to_int(options.get("IsFixedSetup"))),
            "modified": bool(_to_int(driver_info.get("DriverSetupIsModified"))),
            "values": flatten(setup),
            "tyres": garage_tyres(setup),
        }

    def tyre_info(self) -> dict | None:
        """Reifentemperatur (°C) und Restprofil (%), jeweils außen/Mitte/innen.

        iRacing aktualisiert diese Werte nur in der Box, nicht während der Fahrt.
        """
        ir = self._ir
        if not self.connected:
            return None
        tyres = {}
        for wheel in WHEELS:
            temps = [t for pos in "LMR" if (t := _opt_float(_safe(lambda: ir[f"{wheel}tempC{pos}"]))) is not None]  # noqa: B023 (sofort aufgerufen)
            tread = [t for pos in "LMR" if (t := _opt_float(_safe(lambda: ir[f"{wheel}wear{pos}"]))) is not None]  # noqa: B023
            if len(temps) != 3 or len(tread) != 3:
                return None
            if wheel[0] == "R":  # links am rechten Reifen ist innen
                temps, tread = temps[::-1], tread[::-1]
            tyres[wheel] = {"temps": [round(t, 1) for t in temps], "tread": [round(t * 100, 1) for t in tread],
                            "hot_pressure": None}
        return tyres

    def close(self) -> None:
        self._ir.shutdown()


def _compounds(driver_info: dict) -> dict[int | None, str]:
    """Reifenmischungen des Autos: Nummer -> "wet" oder "dry"."""
    return {_to_int(t.get("TireIndex")): "wet" if "wet" in str(t.get("TireCompoundType")).lower() else "dry"
            for t in driver_info.get("DriverTires") or [] if t.get("TireCompoundType")}


def _off_track(surface) -> bool | None:
    """irsdk_TrkLoc: 0 = neben der Strecke, -1 = nicht in der Welt."""
    return None if surface is None or surface < 0 else surface == 0


def _positive(value) -> float | None:
    v = _opt_float(value)
    return v if v is not None and v > 0 else None


def _lap_time(values, idx: int) -> float | None:
    return _positive(values[idx]) if idx < len(values) else None


def _rounded(value) -> float | None:
    """Vier Stellen reichen; die Dateien der Runden bleiben so kleiner."""
    return None if value is None else round(float(value), 4)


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


def _user(driver_info: dict) -> dict | None:
    """Das angemeldete Konto, auch wenn im Teamrennen ein anderer im Auto sitzt; dann kennt iRacing den Namen oft nicht."""
    user_id = _to_int(driver_info.get("DriverUserID"))
    if not user_id or user_id < 0:
        return None
    return {"id": user_id, "name": next((d.get("UserName") or "" for d in driver_info.get("Drivers", []) if d.get("UserID") == user_id), "")}


def _pace_idx(driver_info: dict) -> int | None:
    return next((d.get("CarIdx") for d in driver_info.get("Drivers") or [] if d.get("CarIsPaceCar")), None)


def _tank(driver_info: dict) -> float | None:
    """Tankgröße in l, mit der Begrenzung der Serie."""
    tank, share = _positive(driver_info.get("DriverCarFuelMaxLtr")), _positive(driver_info.get("DriverCarMaxFuelPct"))
    return tank * (share or 1.0) if tank else None


def _to_int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _safe(fn):
    """iRacing-Wert lesen, der je nach Auto fehlen kann."""
    try:
        return fn()
    except (KeyError, IndexError, TypeError, AttributeError):
        return None


def _session_laps(value) -> int | None:
    """'20' -> 20, 'unlimited' -> None"""
    try:
        laps = int(str(value).split()[0])
    except (TypeError, ValueError, IndexError):
        return None
    return laps if 0 < laps < 30000 else None


def _session_seconds(value) -> float | None:
    """'1800.0000 sec' -> 1800.0, 'unlimited' -> None"""
    try:
        secs = float(str(value).split()[0])
    except (TypeError, ValueError, IndexError):
        return None
    return secs if 0 < secs < UNLIMITED_S else None


def _sector_starts(split_info) -> tuple[float, ...] | None:
    """Innere Sektorgrenzen aus SplitTimeInfo; None, wenn iRacing keine brauchbaren liefert."""
    try:
        starts = {float(sector["SectorStartPct"]) for sector in split_info["Sectors"]}
    except (TypeError, KeyError, ValueError):
        return None
    return tuple(sorted(p for p in starts if 0 < p < 1)) or None


def _parse_speed(value) -> float | None:
    """'72.42 kph' oder '45.00 mph' -> m/s"""
    try:
        number, unit = str(value).split()[:2]
        speed = float(number) / (2.236936 if unit.lower().startswith("mph") else 3.6)
    except ValueError:
        return None
    return speed if speed > 0 else None


def _parse_km(value: str | None) -> float | None:
    """'5.79 km' -> 5.79"""
    if not value:
        return None
    try:
        return float(str(value).split()[0])
    except ValueError:
        return None
