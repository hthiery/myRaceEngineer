"""Import heruntergeladener Runden (Garage61-Telemetrie als CSV oder JSON), ohne API-Token.

Jede Runde wird dem Auto und der Strecke der Session zugeordnet, bei der sie importiert wird,
und als `<id>.csv` + `<id>.json` gespeichert. Mit Streckenlänge lässt sich die Rundenzeit aus
Geschwindigkeit und Position grob nachrechnen; passt sie nicht, gehört die Datei zu einer anderen
Strecke. Fehlt die Rundenzeit, ergibt sie sich genau aus Anzahl und fester Rate der Messpunkte.

Garage61 schreibt Auto und Strecke in den Dateinamen. Damit findet `find_session` die passende
Session. Gibt es noch keine, wird die Runde nur mit der Strecke gespeichert (`track_only`) und gilt
dort später für jedes Auto.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from myraceengineer.analysis import LapTrace, _same_combo
from myraceengineer.garage61 import parse_lap_csv, sample_rate
from myraceengineer.laps import Lap
from myraceengineer.watchers.rivals import RivalLap, lap_table

PREFIX = "import-"
MAX_TIME_MISMATCH = 0.03  # Anteil, um den gerechnete und angegebene Rundenzeit abweichen dürfen
_COMBO_KEYS = ("car", "car_id", "track", "track_id", "track_config", "track_length_m")
_NESTED = ("telemetry", "data", "channels", "samples", "lap", "rows", "items")


class ImportFailed(ValueError):
    """Datei nicht verwendbar; der Text ist für den Nutzer gedacht."""


def is_import(lap_id: str) -> bool:
    return str(lap_id).startswith(PREFIX)


class ImportStore:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def add(self, filename: str, text: str, meta: dict, driver: str = "") -> dict:
        """Datei prüfen und speichern. meta: Auto/Strecke der Session (session.json)."""
        table, info = _to_csv(text)
        name = _from_filename(filename)
        length = meta.get("track_length_m")
        try:
            lap = parse_lap_csv(table, lap_time=100.0, track_length_m=length)  # Zeit folgt gleich
        except ValueError as exc:
            raise ImportFailed(str(exc)) from None
        except Exception as exc:  # Garage61Error: unbekanntes Format
            raise ImportFailed(str(exc)) from None
        first, last = lap.samples[0].lap_dist_pct, lap.samples[-1].lap_dist_pct
        if first > 0.03 or last < 0.97:
            raise ImportFailed("Die Datei enthält keine vollständige Runde")
        stated = info.get("lap_time") or name.get("lap_time")
        computed = _driven_time(lap, length)
        if stated and computed and abs(stated - computed) > MAX_TIME_MISMATCH * computed:
            raise ImportFailed(
                f"Passt nicht zu {meta.get('track') or 'dieser Strecke'}: laut Datei {stated:.1f} s, "
                f"mit dieser Streckenlänge wären es {computed:.1f} s"
            )
        lap_time = stated or _sampled_time(lap, computed, length)
        if not lap_time:
            raise ImportFailed(
                f"Rundenzeit nicht erkennbar. Gehört die Datei zu {meta.get('track') or 'dieser Strecke'}? "
                "Wenn ja, die Zeit in den Dateinamen schreiben, z. B. 01.22.489"
            )
        lap = parse_lap_csv(table, lap_time=lap_time, track_length_m=length)
        LapTrace.from_lap(lap)
        fields = {
            "lap_time": round(lap_time, 3),
            "lap_time_source": "file" if stated else "computed",
            "driver": (driver.strip() or info.get("driver") or name.get("driver") or "Import")[:80],
            "filename": filename[:200],
            "file_car": name.get("car"),
        }
        if meta.get("track_only"):
            fields |= {"track_only": True, "distance_m": round(_distance(lap), 1)}
        return self._store(table, meta, fields)

    def add_recorded(self, lap: RivalLap, meta: dict, driver: dict) -> dict:
        """Mitgeschriebene Runde eines anderen Fahrers der Session auf Wunsch des Nutzers speichern."""
        length = meta.get("track_length_m")
        if not length:
            raise ImportFailed("Streckenlänge unbekannt")
        rows = [(f"{t:.4f}", f"{p:.6f}", f"{v:.3f}", f"{b:.0f}") for t, p, v, b in lap_table(lap, length)]
        table = _write((["Time", "LapDistPct", "Speed", "Brake"], rows))
        LapTrace.from_lap(parse_lap_csv(table, lap_time=lap.lap_time, track_length_m=length))
        return self._store(table, meta, {
            "lap_time": round(lap.lap_time, 3), "lap_time_source": "iracing", "driver": driver["name"][:80],
            "filename": "", "file_car": driver.get("car"), "estimated": True,
        })

    def _store(self, table: str, meta: dict, fields: dict) -> dict:
        lap_id = PREFIX + hashlib.sha256((table + repr(_combo(meta))).encode("utf-8")).hexdigest()[:16]
        entry = {"id": lap_id, "date": datetime.now().isoformat(timespec="seconds"), "telemetry": True,
                 **fields, **_combo(meta)}
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / f"{lap_id}.csv").write_text(table, encoding="utf-8", newline="")
        (self.directory / f"{lap_id}.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
        return entry

    def list(self, meta: dict | None = None) -> list[dict]:
        """Importierte Runden (für Auto/Strecke aus meta), schnellste zuerst."""
        found = []
        for path in self.directory.glob(f"{PREFIX}*.json"):
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            entry.setdefault("file_car", _from_filename(entry.get("filename") or "").get("car"))
            if meta is None or _applies(entry, meta):
                found.append(entry)
        return sorted(found, key=lambda e: e["lap_time"])

    def get(self, lap_id: str) -> dict:
        path = self._path(lap_id, "json")
        if not path.is_file():
            raise KeyError(lap_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def load(self, lap_id: str) -> Lap:
        entry = self.get(lap_id)
        text = self._path(lap_id, "csv").read_text(encoding="utf-8")
        return parse_lap_csv(text, lap_time=entry["lap_time"], track_length_m=entry.get("track_length_m"))

    def delete(self, lap_id: str) -> None:
        self.get(lap_id)
        for ext in ("csv", "json"):
            self._path(lap_id, ext).unlink(missing_ok=True)

    def _path(self, lap_id: str, ext: str) -> Path:
        if not re.fullmatch(PREFIX + r"[0-9a-f]{16}", str(lap_id)):
            raise KeyError(lap_id)
        return self.directory / f"{lap_id}.{ext}"


def find_session(filename: str, selected: dict | None, others: Iterable[dict]) -> dict:
    """Session-Daten, zu denen die Datei gehört: laut Dateiname, sonst die gewählte Session."""
    name = _from_filename(filename)
    if not name.get("track"):
        if selected is None:
            raise ImportFailed(
                "Strecke nicht erkennbar. Bitte den Dateinamen von Garage61 beibehalten "
                "oder zuerst eine Runde auf der Strecke fahren"
            )
        return selected
    for meta in ([selected] if selected else []):
        if _same_track(name, meta):
            return meta
    for meta in others:
        if _same_track(name, meta):
            return meta
    return {"car": name.get("car"), "track": name["track"], "track_config": name.get("track_config"),
            "track_only": True}


def other_car(entry: dict, meta: dict) -> bool:
    """True, wenn die Runde laut Dateiname mit einem anderen Auto gefahren wurde."""
    return bool(entry.get("file_car") and meta.get("car") and _words(entry["file_car"]) != _words(meta["car"]))


def _applies(entry: dict, meta: dict) -> bool:
    if not entry.get("track_only"):
        return _same_combo(entry, meta)
    length, driven = meta.get("track_length_m"), entry.get("distance_m")
    if length and driven and abs(driven - length) > MAX_TIME_MISMATCH * length:
        return False  # gleiche Strecke, anderes Layout
    return _same_track(entry, meta)


def _same_track(a: dict, b: dict) -> bool:
    if not a.get("track") or not b.get("track") or _words(a["track"]) != _words(b["track"]):
        return False
    # iRacing nennt nicht immer ein Layout, Garage61 schon (Monza: keins / "Grand Prix")
    ca, cb = a.get("track_config"), b.get("track_config")
    return not ca or not cb or _words(ca) == _words(cb)


def _words(text: str) -> list[str]:
    """Für den Namensvergleich: ohne Akzente, Satzzeichen und Groß-/Kleinschreibung."""
    plain = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", plain.casefold())


def _distance(lap: Lap) -> float:
    return sum((a.speed + b.speed) / 2 * (b.session_time - a.session_time)
               for a, b in zip(lap.samples, lap.samples[1:]))


def _combo(meta: dict) -> dict:
    return {k: meta.get(k) for k in _COMBO_KEYS}


def _driven_time(lap: Lap, length: float | None) -> float | None:
    """Rundenzeit aus Streckenlänge, Position und Geschwindigkeit."""
    if not length:
        return None
    total = covered = 0.0
    for a, b in zip(lap.samples, lap.samples[1:]):
        step = b.lap_dist_pct - a.lap_dist_pct
        if step > 0:
            total += step * length / max(1.0, (a.speed + b.speed) / 2)
            covered += step
    return total / covered if covered > 0.9 else None


def _sampled_time(lap: Lap, computed: float | None, length: float | None) -> float | None:
    """Rundenzeit aus der Anzahl der Messpunkte, wenn eine übliche feste Rate zur Strecke passt."""
    if not computed:
        return None
    n = len(lap.samples)
    rate = sample_rate(n, computed, MAX_TIME_MISMATCH)
    if rate is None or length is None:
        return None
    a, b = lap.samples[0], lap.samples[-1]
    ends = a.lap_dist_pct * length / max(1.0, a.speed) + (1 - b.lap_dist_pct) * length / max(1.0, b.speed)
    return (n - 1) / rate + ends


def _from_filename(filename: str) -> dict:
    """Rundenzeit (01.22.489 / 1:22.489), Fahrer, Auto und Strecke aus dem Dateinamen.

    Garage61: "Garage 61 - Fahrer - Auto - Strecke (Layout) - 01.22.489 - ID.csv"
    """
    stem = re.sub(r"\.(csv|json|txt)$", "", filename, flags=re.I)
    out: dict = {}
    m = re.search(r"(?<!\d)(\d{1,2})[.:_](\d{2})[.,_](\d{3})(?!\d)", stem)
    if m and int(m[2]) < 60:
        out["lap_time"] = int(m[1]) * 60 + int(m[2]) + int(m[3]) / 1000
    parts = [p.strip() for p in stem.split(" - ")]
    if len(parts) >= 3 and re.fullmatch(r"garage ?61", parts[0], re.I):
        out["driver"] = parts[1]
        end = next((i for i, p in enumerate(parts) if re.fullmatch(r"\d{1,2}[.:_]\d{2}[.,_]\d{3}", p)), 0)
        if end >= 4:
            out["car"] = parts[2]
            track = " - ".join(parts[3:end])
            layout = re.fullmatch(r"(.+?) \((.+)\)", track)
            out["track"] = layout[1] if layout else track
            if layout:
                out["track_config"] = layout[2]
    return out


# --- CSV/JSON -> einheitliche CSV ------------------------------------------------------

def _to_csv(text: str) -> tuple[str, dict]:
    text = text.lstrip("\ufeff").strip()
    if not text:
        raise ImportFailed("Die Datei ist leer")
    if text[0] in "[{":
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            raise ImportFailed("Kein gültiges JSON") from None
        columns = _json_columns(data)
        if columns is None:
            raise ImportFailed("Im JSON sind keine Telemetriedaten (nur Rundenliste?)")
        return _write(columns), _json_info(data)
    header = text.splitlines()[0]
    delimiter = max(",;\t", key=header.count)
    try:
        rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if r]
    except csv.Error:
        raise ImportFailed("Keine lesbare CSV-Datei") from None
    if delimiter != ",":  # deutsche Schreibweise: Semikolon und Dezimalkomma
        rows = rows[:1] + [[v.replace(",", ".") for v in r] for r in rows[1:]]
    width = len(rows[0])
    return _write((rows[0], [r for r in rows[1:] if len(r) == width])), {}


def _write(table: tuple[list, list]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(table[0])
    writer.writerows(table[1])
    return out.getvalue()


def _json_columns(data: object, depth: int = 0) -> tuple[list, list] | None:
    """Erkennt Liste von Objekten, {Kanal: [Werte]} und {columns: […], rows: [[…]]}, auch verschachtelt."""
    if depth > 4:
        return None
    if isinstance(data, list):
        if len(data) >= 10 and all(isinstance(r, dict) for r in data):
            header = list(data[0])
            if any("speed" in str(h).lower() or "velocity" in str(h).lower() for h in header):
                return header, [[r.get(h, "") for h in header] for r in data]
        return None
    if not isinstance(data, dict):
        return None
    for head_key in ("columns", "headers", "header", "fields"):
        names = data.get(head_key)
        if isinstance(names, list) and all(isinstance(h, str) for h in names):
            for row_key in ("rows", "data", "values"):
                rows = data.get(row_key)
                if isinstance(rows, list) and rows and all(isinstance(r, list) and len(r) == len(names) for r in rows):
                    return names, rows
    series = {k: v for k, v in data.items()
              if isinstance(v, list) and len(v) >= 10 and all(isinstance(x, (int, float)) or x is None for x in v)}
    if len(series) >= 2:
        n = max(len(v) for v in series.values())
        series = {k: v for k, v in series.items() if len(v) == n}
        return list(series), [["" if x is None else x for x in row] for row in zip(*series.values())]
    for key in _NESTED:
        if key in data:
            found = _json_columns(data[key], depth + 1)
            if found:
                return found
    return None


def _json_info(data: object) -> dict:
    """Rundenzeit und Fahrer, wenn sie im JSON neben den Kanälen stehen."""
    out: dict = {}
    if not isinstance(data, dict):
        return out
    for level in (data, data.get("lap"), data.get("meta"), data.get("metadata")):
        if not isinstance(level, dict):
            continue
        for key in ("lapTime", "lap_time", "laptime"):
            v = level.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 5 < v < 3600:
                out.setdefault("lap_time", float(v))
        d = level.get("driver")
        if isinstance(d, dict):
            d = d.get("nickName") or " ".join(str(p) for p in (d.get("firstName"), d.get("lastName")) if p)
        if isinstance(d, str) and d:
            out.setdefault("driver", d)
    return out
