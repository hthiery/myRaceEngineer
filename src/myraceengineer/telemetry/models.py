"""Datenmodelle für Telemetrie, unabhängig von der Quelle (iRacing, Simulator, Datei)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields


@dataclass(frozen=True, slots=True)
class TelemetrySample:
    """Ein einzelner Messpunkt (iRacing liefert 60 Hz)."""

    session_time: float  # s seit Session-Start
    lap: int  # aktuelle Rundennummer
    lap_dist_pct: float  # 0.0 .. 1.0 Position auf der Runde
    speed: float  # m/s
    throttle: float  # 0..1
    brake: float  # 0..1
    clutch: float  # 0..1 (1 = Kupplung geschlossen bei iRacing)
    steering: float  # rad, positiv = links
    gear: int  # -1 R, 0 N, 1..n
    rpm: float
    lat_accel: float  # m/s²
    long_accel: float  # m/s²
    on_pit_road: bool = False
    fuel_level: float | None = None  # l im Tank
    incidents: int | None = None  # Incident-Punkte des Fahrers in dieser Session
    session_time_remain: float | None = None  # s bis Session-Ende (None = unbegrenzt/unbekannt)
    session_laps_remain: int | None = None  # Runden bis Session-Ende (None = unbegrenzt/unbekannt)
    off_track: bool | None = None  # neben der Strecke (None = unbekannt)
    incident_report: int | None = None  # Meldung nach irsdk_IncidentFlags, 0 = keine (None = unbekannt)
    yaw_rate: float | None = None  # rad/s, positiv = Drehung nach links
    velocity_x: float | None = None  # m/s in Richtung der Fahrzeugnase
    velocity_y: float | None = None  # m/s nach links; viel davon heißt, das Auto rutscht
    abs_active: bool | None = None  # das ABS regelt gerade
    yaw_north: float | None = None  # rad, wohin die Nase zeigt: 0 = Norden, im Uhrzeigersinn

    @classmethod
    def field_names(cls) -> list[str]:
        return [f.name for f in fields(cls)]

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def speed_kmh(self) -> float:
        return self.speed * 3.6


@dataclass(frozen=True, slots=True)
class SessionInfo:
    track: str
    car: str
    track_length_m: float | None = None
    session_type: str | None = None
    car_id: int | None = None  # iRacing CarID
    track_id: int | None = None  # iRacing TrackID
    track_config: str | None = None  # Streckenvariante, z. B. "Road Course"
    track_name: str | None = None  # Kennung der Streckenvariante bei iRacing, z. B. "monza full"
    sector_starts: tuple[float, ...] | None = None  # innere Sektorgrenzen der Strecke, Anteil der Runde
    build: str | None = None  # Version von iRacing, z. B. "2026.12.16.02"
