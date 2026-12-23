"""Speichert Sessions auf der Festplatte: eine CSV pro Runde plus session.json."""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from pathlib import Path

from myraceengineer.fuel import fuel_used
from myraceengineer.laps import Lap
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower() or "session"


class SessionRecorder:
    def __init__(self, base_dir: Path, info: SessionInfo, started: datetime | None = None) -> None:
        started = started or datetime.now()
        name = f"{started:%Y%m%d_%H%M%S}_{_slug(info.track)}"
        self.path = Path(base_dir) / name
        self.path.mkdir(parents=True, exist_ok=True)
        self.info = info
        self.started = started
        self.laps: list[dict] = []
        self.setups: list[dict] = []
        self.tyres: list[dict] = []
        self._write_meta()

    def save_setups(self, setups: list[dict], tyres: list[dict]) -> None:
        self.setups, self.tyres = setups, tyres
        self._write_meta()

    def save_lap(self, lap: Lap, extra: dict | None = None) -> Path:
        """extra: weitere Angaben zur Runde (Setup, Bremsbalance …)."""
        file = self.path / f"lap_{lap.number:03d}.csv"
        names = TelemetrySample.field_names()
        with file.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(names)
            for s in lap.samples:
                writer.writerow("" if getattr(s, n) is None else getattr(s, n) for n in names)
        self.laps.append(
            {
                "number": lap.number,
                "start_time": lap.start_time,
                "lap_time": lap.lap_time,
                "complete": lap.complete,
                "pit": lap.pit,
                "incidents": lap.incidents,
                "fuel": fuel_used(lap),
                "valid": lap.valid,
                "samples": len(lap.samples),
                "file": file.name,
                **(extra or {}),
            }
        )
        self._write_meta()
        return file

    def _write_meta(self) -> None:
        valid = [l["lap_time"] for l in self.laps if l["valid"]]
        meta = {
            "track": self.info.track,
            "car": self.info.car,
            "track_length_m": self.info.track_length_m,
            "session_type": self.info.session_type,
            "car_id": self.info.car_id,
            "track_id": self.info.track_id,
            "track_config": self.info.track_config,
            "sector_starts": self.info.sector_starts,
            "started": self.started.isoformat(timespec="seconds"),
            "best_lap": min(valid) if valid else None,
            "setups": self.setups,
            "tyres": self.tyres,
            "laps": self.laps,
        }
        (self.path / "session.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


def write_json(path: Path, data: dict) -> None:
    """Erst daneben schreiben, dann ersetzen: ein Abbruch lässt die alte Datei heil."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _opt(value: str | None, kind):
    """Optionale Spalte (fehlt in älteren Aufzeichnungen oder ist leer)."""
    if value in (None, ""):
        return None
    try:
        return kind(float(value)) if kind is int else kind(value)
    except ValueError:
        return None


def load_lap(file: Path) -> Lap:
    """Liest eine gespeicherte Runde wieder ein (Rundenzeit/Status aus session.json)."""
    file = Path(file)
    meta = json.loads((file.parent / "session.json").read_text(encoding="utf-8"))
    entry = next((l for l in meta["laps"] if l["file"] == file.name), None)
    samples: list[TelemetrySample] = []
    with file.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            samples.append(
                TelemetrySample(
                    session_time=float(row["session_time"]),
                    lap=int(row["lap"]),
                    lap_dist_pct=float(row["lap_dist_pct"]),
                    speed=float(row["speed"]),
                    throttle=float(row["throttle"]),
                    brake=float(row["brake"]),
                    clutch=float(row["clutch"]),
                    steering=float(row["steering"]),
                    gear=int(row["gear"]),
                    rpm=float(row["rpm"]),
                    lat_accel=float(row["lat_accel"]),
                    long_accel=float(row["long_accel"]),
                    on_pit_road=row["on_pit_road"] == "True",
                    fuel_level=_opt(row.get("fuel_level"), float),
                    incidents=_opt(row.get("incidents"), int),
                    off_track={"True": True, "False": False}.get(row.get("off_track")),
                    incident_report=_opt(row.get("incident_report"), int),
                    session_time_remain=_opt(row.get("session_time_remain"), float),
                    session_laps_remain=_opt(row.get("session_laps_remain"), int),
                )
            )
    lap = Lap(number=samples[0].lap if samples else 0, samples=samples)
    if entry:
        lap.start_time = entry.get("start_time")
        lap.lap_time = entry["lap_time"]
        lap.complete = entry["complete"]
        lap.pit = entry["pit"]
    return lap
