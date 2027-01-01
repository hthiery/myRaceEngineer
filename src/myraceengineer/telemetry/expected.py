"""Liefert iRacing noch, was die App liest? Ein Update kann Werte umbenennen, weglassen oder in anderer Einheit liefern.

Die Versionsnummer der Schnittstelle hilft dabei nicht: Sie ist seit Jahren 2. iRacing beschreibt aber jeden Wert mit Typ und
Einheit. Die Angaben hier stammen aus Aufzeichnungen von November 2025 bis Dezember 2026; dort waren sie in jedem Auto gleich.
"""

from __future__ import annotations

from typing import Any

TYPES = "c?iIfd"  # irsdk_VarType: Zeichen, ja/nein, ganze Zahl, Bitfeld, Kommazahl, doppelt genaue Kommazahl
WHOLE, DECIMAL = "?iI", "fd"  # innerhalb einer Gruppe rechnet die App mit jedem Typ gleich

_WHEELS = ("LF", "RF", "LR", "RR")

# Wert -> (Typ, Einheit)
VALUES: dict[str, tuple[str, str]] = {
    "AirTemp": (DECIMAL, "C"), "Brake": (DECIMAL, "%"), "BrakeABSactive": (WHOLE, ""), "Clutch": (DECIMAL, "%"),
    "EngineWarnings": (WHOLE, "irsdk_EngineWarnings"), "FastRepairAvailable": (WHOLE, ""), "FuelLevel": (DECIMAL, "l"), "Gear": (WHOLE, ""),
    "IsOnTrack": (WHOLE, ""), "Lap": (WHOLE, ""), "LapDistPct": (DECIMAL, "%"), "LatAccel": (DECIMAL, "m/s^2"), "LongAccel": (DECIMAL, "m/s^2"),
    "OilTemp": (DECIMAL, "C"), "OnPitRoad": (WHOLE, ""), "PitOptRepairLeft": (DECIMAL, "s"), "PitRepairLeft": (DECIMAL, "s"),
    "PitSvFlags": (WHOLE, "irsdk_PitSvFlags"), "PitSvFuel": (DECIMAL, "l or kWh"), "PitSvTireCompound": (WHOLE, ""), "PitstopActive": (WHOLE, ""),
    "PlayerCarInPitStall": (WHOLE, ""), "PlayerCarMyIncidentCount": (WHOLE, ""), "PlayerCarTeamIncidentCount": (WHOLE, ""),
    "PlayerIncidents": (WHOLE, "irsdk_IncidentFlags"), "PlayerTireCompound": (WHOLE, ""), "PlayerTrackSurface": (WHOLE, "irsdk_TrkLoc"),
    "Precipitation": (DECIMAL, "%"), "RPM": (DECIMAL, "revs/min"), "SessionFlags": (WHOLE, "irsdk_Flags"), "SessionLapsRemainEx": (WHOLE, ""),
    "SessionNum": (WHOLE, ""), "SessionState": (WHOLE, "irsdk_SessionState"), "SessionTick": (WHOLE, ""), "SessionTime": (DECIMAL, "s"),
    "SessionTimeRemain": (DECIMAL, "s"), "Speed": (DECIMAL, "m/s"), "SteeringWheelAngle": (DECIMAL, "rad"), "Throttle": (DECIMAL, "%"),
    "TrackTemp": (DECIMAL, "C"), "TrackTempCrew": (DECIMAL, "C"), "TrackWetness": (WHOLE, "irsdk_TrackWetness"), "VelocityX": (DECIMAL, "m/s"),
    "VelocityY": (DECIMAL, "m/s"), "WaterTemp": (DECIMAL, "C"), "WeatherDeclaredWet": (WHOLE, ""), "YawNorth": (DECIMAL, "rad"),
    "YawRate": (DECIMAL, "rad/s"),
    **{f"{wheel}tempC{pos}": (DECIMAL, "C") for wheel in _WHEELS for pos in "LMR"},
    **{f"{wheel}wear{pos}": (DECIMAL, "%") for wheel in _WHEELS for pos in "LMR"},
}

# Stehen nicht in den Aufzeichnungsdateien von iRacing, deshalb ohne gesicherte Einheit: nur ob es sie gibt
PRESENT = ("CarIdxBestLapTime", "CarIdxClass", "CarIdxClassPosition", "CarIdxEstTime", "CarIdxLap", "CarIdxLapDistPct", "CarIdxLastLapTime", "CarIdxOnPitRoad",
           "CarIdxPosition", "CarIdxTrackSurface", "CarLeftRight")

OPTIONAL = ("dcABS", "dcBrakeBias", "dcTractionControl")  # hat nicht jedes Auto

# Angaben zur Sitzung: Abschnitt -> was die App daraus unbedingt braucht
SECTIONS = {
    "WeekendInfo": ("TrackDisplayName", "TrackID", "TrackLength", "TrackName", "TrackPitSpeedLimit", "WeekendOptions"),
    "DriverInfo": ("DriverCarFuelMaxLtr", "DriverCarIdx", "DriverCarMaxFuelPct", "DriverPitTrkPct", "DriverTires", "Drivers"),
    "SessionInfo": ("Sessions",),
}
DRIVER = ("CarClassEstLapTime", "CarClassID", "CarID", "CarIdx", "CarIsPaceCar", "CarNumber", "CarScreenName", "IRating", "IsSpectator", "UserID", "UserName")
SESSION = ("SessionLaps", "SessionTime", "SessionType")


def deviations(ir: Any) -> list[dict[str, str]]:
    """Was anders ist als erwartet: {"name", "problem": "missing", "type" oder "unit" [, "unit", "expected"]}; leer = alles in Ordnung."""
    return _values(ir._var_headers_dict) + _sections(ir)


def _values(headers: dict[str, Any]) -> list[dict[str, str]]:
    found = []
    for name in (*VALUES, *PRESENT):
        header = headers.get(name)
        if header is None:
            found.append({"name": name, "problem": "missing"})
        elif name in VALUES:
            types, unit = VALUES[name]
            if header.count != 1 or not 0 <= header.type < len(TYPES) or TYPES[header.type] not in types:
                found.append({"name": name, "problem": "type"})
            elif header.unit != unit:
                found.append({"name": name, "problem": "unit", "unit": header.unit, "expected": unit})
    return found


def _sections(ir: Any) -> list[dict[str, str]]:
    found = []

    def check(node: object, keys: tuple[str, ...], path: str) -> None:
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                found.append({"name": f"{path}.{key}", "problem": "missing"})

    for section, keys in SECTIONS.items():
        check(ir[section], keys, section)
    for section, key, wanted in (("DriverInfo", "Drivers", DRIVER), ("SessionInfo", "Sessions", SESSION)):
        entries = ir[section].get(key) if isinstance(ir[section], dict) else None
        if entries:  # sonst ist der Abschnitt schon gemeldet oder noch leer
            check(entries[0], wanted, f"{section}.{key}")
    return found


def describe(found: list[dict[str, str]]) -> str:
    """Fürs Protokoll."""
    texts = {"missing": "{name} fehlt", "type": "{name} hat einen anderen Typ", "unit": "{name} in „{unit}“ statt „{expected}“"}
    return ", ".join(texts[d["problem"]].format(**d) for d in found)
