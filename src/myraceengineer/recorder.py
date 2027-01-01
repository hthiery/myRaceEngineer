"""Speichert Sessions auf der Festplatte: eine CSV pro Runde plus session.json.

Training, Qualifying und Rennen bekommen je einen eigenen Ordner: iRacing zählt die Runden jedes Mal neu.
"""

from __future__ import annotations

import copy
import csv
import json
import queue
import re
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from myraceengineer.files import write_json
from myraceengineer.laps import Lap
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.watchers.fuel import fuel_used


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower() or "session"


class SessionRecorder:
    def __init__(self, base_dir: Path, info: SessionInfo, started: datetime | None = None) -> None:
        self.base_dir = Path(base_dir)
        self.info = info
        self.setups: list[dict] = []
        self.tyres: list[dict] = []
        self._open(started or datetime.now())
        self._write_meta()

    def _open(self, started: datetime) -> None:
        self.started = started
        self.path = self.base_dir / f"{started:%Y%m%d_%H%M%S}_{_slug(self.info.track)}"
        self.path.mkdir(parents=True, exist_ok=True)
        self.laps: list[dict] = []
        self._time = 0.0  # Sitzungszeit am Ende der letzten Runde

    def _next_session(self, lap: Lap, session_type: str | None) -> None:
        """Gehört die Runde zu einer neuen Session, beginnt ein neuer Ordner; sonst überschriebe sie eine frühere."""
        kind = session_type or self.info.session_type
        first = lap.samples[0].session_time if lap.samples else self._time
        if self.laps and (kind != self.info.session_type or lap.number <= self.laps[-1]["number"] or first < self._time - 1.0):
            started = datetime.now()
            while (self.base_dir / f"{started:%Y%m%d_%H%M%S}_{_slug(self.info.track)}").exists():
                started += timedelta(seconds=1)
            self._open(started)
        self.info = replace(self.info, session_type=kind)

    def save_setups(self, setups: list[dict], tyres: list[dict]) -> None:
        self.setups, self.tyres = setups, tyres
        self._write_meta()

    def save_lap(self, lap: Lap, extra: dict | None = None, saved: Callable[[], None] | None = None, session_type: str | None = None) -> None:
        """extra: weitere Angaben zur Runde (Setup, Bremsbalance …); saved wird aufgerufen, wenn sie gespeichert ist."""
        self._next_session(lap, session_type)
        if not self.path.is_dir():  # unterwegs gelöscht: mit dieser Runde neu anfangen
            self.path.mkdir(parents=True)
            self.laps = []
        self._time = lap.samples[-1].session_time if lap.samples else self._time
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
        if saved is not None:
            saved()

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
            "track_name": self.info.track_name,
            "sector_starts": self.info.sector_starts,
            "build": self.info.build,
            "started": self.started.isoformat(timespec="seconds"),
            "best_lap": min(valid) if valid else None,
            "setups": self.setups,
            "tyres": self.tyres,
            "laps": self.laps,
        }
        write_json(self.path / "session.json", meta)


class BackgroundRecorder:
    """Speichert in einem eigenen Thread, damit ein langsames Laufwerk die Telemetrie nicht aufhält.

    Die Aufträge laufen der Reihe nach. Scheitert einer, steht das im Protokoll, und die Aufzeichnung geht weiter.
    """

    def __init__(self, recorder: SessionRecorder) -> None:
        self._recorder = recorder
        self._jobs: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._thread.start()

    @property
    def path(self) -> Path:
        return self._recorder.path

    def save_setups(self, setups: list[dict], tyres: list[dict]) -> None:
        setups, tyres = copy.deepcopy((setups, tyres))  # die Session ändert ihre Listen weiter
        self._jobs.put(lambda: self._recorder.save_setups(setups, tyres))

    def save_lap(self, lap: Lap, extra: dict | None = None, saved: Callable[[], None] | None = None, session_type: str | None = None) -> None:
        """Wie SessionRecorder.save_lap; saved läuft im Thread der Aufzeichnung."""
        self._jobs.put(lambda: self._recorder.save_lap(lap, extra, saved, session_type))

    def close(self, timeout: float = 10.0) -> bool:
        """Alles Ausstehende noch speichern; False, wenn das in der Zeit nicht gelungen ist."""
        if not self._closed:
            self._closed = True
            self._jobs.put(None)
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception as exc:  # die nächste Runde soll trotzdem gespeichert werden
                print(f"\nAufzeichnung: nicht gespeichert: {type(exc).__name__}: {exc}")


def _opt(value: str | None, kind):
    """Optionale Spalte (fehlt in älteren Aufzeichnungen oder ist leer)."""
    if value in (None, ""):
        return None
    try:
        return kind(float(value)) if kind is int else kind(value)
    except ValueError:
        return None


def read_session(folder: Path) -> dict:
    """Liest session.json. Ältere Aufzeichnungen können Runden mit negativer Zeit enthalten; die gelten als unvollständig."""
    meta = json.loads((Path(folder) / "session.json").read_text(encoding="utf-8"))
    laps = meta.get("laps") or []
    if any((l.get("lap_time") or 0) < 0 for l in laps):
        meta["laps"] = laps = [{**l, "lap_time": None, "complete": False, "valid": False} if (l.get("lap_time") or 0) < 0 else l
                               for l in laps]
        meta["best_lap"] = min((l["lap_time"] for l in laps if l.get("valid") and l.get("lap_time")), default=None)
    return meta


def lap_entry(meta: dict, file: str | None) -> dict | None:
    """Eintrag zu einer Datei. In älteren Aufzeichnungen kann eine spätere Runde eine frühere mit gleicher Nummer überschrieben haben."""
    return next((l for l in reversed(meta.get("laps", [])) if l.get("file") == file), None)


def is_overwritten(meta: dict, lap: dict) -> bool:
    """Ob die Datei dieses Eintrags inzwischen eine andere Runde enthält; dann sind von ihm nur Zeit und Status bekannt."""
    return lap.get("file") is not None and lap_entry(meta, lap["file"]) is not lap


def load_lap(file: Path) -> Lap:
    """Liest eine gespeicherte Runde wieder ein (Rundenzeit/Status aus session.json)."""
    file = Path(file)
    entry = lap_entry(read_session(file.parent), file.name)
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
                    off_track={"True": True, "False": False}.get(row.get("off_track") or ""),
                    incident_report=_opt(row.get("incident_report"), int),
                    yaw_rate=_opt(row.get("yaw_rate"), float),
                    velocity_x=_opt(row.get("velocity_x"), float),
                    velocity_y=_opt(row.get("velocity_y"), float),
                    abs_active={"True": True, "False": False}.get(row.get("abs_active") or ""),
                    yaw_north=_opt(row.get("yaw_north"), float),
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
