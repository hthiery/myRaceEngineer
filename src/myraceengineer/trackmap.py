"""Streckenkarte: die letzte eigene Runde und die Referenz übereinander, dazu der Vergleich je Kurve.

Woher die Linien kommen: Runden aus Garage61 enthalten die GPS-Position. Live liefert iRacing sie nicht, schreibt sie aber
in seine Telemetrie-Dateien (Documents/iRacing/telemetry/*.ibt). Dort wird die aufgezeichnete Runde an ihrer Startzeit gefunden
und am Tempo geprüft. Die Dateien werden nur gelesen. Die Fahrbahn schätzt tracksurface.py aus denselben Dateien.
"""

from __future__ import annotations

import json
import math
import re
import struct
import threading
import time
from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, BinaryIO

from myraceengineer import cornernames
from myraceengineer.analysis import LapTrace, SessionStore, compare_corners, corner_exit, detect_corners
from myraceengineer.files import write_json
from myraceengineer.garage61 import Garage61Error
from myraceengineer.laps import Lap
from myraceengineer.recorder import lap_entry, read_session
from myraceengineer.setupsync import documents
from myraceengineer.tracksurface import LEFT, RIGHT, STEP_M, Kerb, Rumble, Surface, estimate, pit_lane
from myraceengineer.watchers.position import PIT_GAP_M, Route

Fix = tuple[float, float, float]  # Rundenanteil, Breite und Länge in Grad
Point = tuple[float, float, float]  # Rundenanteil, Meter nach Osten und nach Norden

METRES_PER_DEGREE = 111195.0
MAX_POINTS = 2500  # je Linie, auf langen Strecken mehr
POINT_M = 3.0  # so dicht liegen die Punkte auch dann
BRAKING = 5.0  # %, ab hier wird die Linie als gebremst gezeichnet
TURNING = 4.0  # m/s² Seitenkraft, ab hier zählt es als eingelenkt
SEARCH = 0.01  # Rundenanteil, in dem die nächste Stelle der anderen Linie gesucht wird

_STAMP = re.compile(r"(\d{4}-\d\d-\d\d \d\d-\d\d-\d\d)\.ibt$")
_TYPES = {0: "c", 1: "?", 2: "i", 3: "I", 4: "f", 5: "d"}
KERB_NEAR_M = 100.0  # so weit vor dem Einlenken und nach dem Ausgang gehört ein äußerer Randstein noch zur Kurve
_ON_TRACK = 3  # irsdk_TrkLoc
_RUMBLE = {"TireLF_RumblePitch": LEFT, "TireLR_RumblePitch": LEFT, "TireRF_RumblePitch": RIGHT, "TireRR_RumblePitch": RIGHT}
SURFACE_FILES, SURFACE_LAPS = 15, 80  # so viele Fahrten höchstens und so viele Runden reichen für die Fahrbahn
FEW_LAPS = 20  # bis dahin wird sie mit jeder neuen Runde besser und deshalb neu geschätzt
MORE_FILES = 50  # so viele Fahrten höchstens, solange es noch so wenige Runden sind, etwa auf der Nordschleife
_BEFORE, _AFTER = timedelta(hours=12), timedelta(hours=24)  # so weit kann eine Datei vor oder nach dem Start der Aufzeichnung beginnen
_MAX_SPEED_DIFF = 3.0  # km/h im Mittel, sonst ist es eine andere Runde


@dataclass(frozen=True)
class Driven:
    """Gefahrene Linie einer Runde und wo ein Reifen dabei über einen Rüttelstreifen gerollt ist."""
    line: list[Fix]
    rumbles: list[Rumble]


class _Telemetry:
    """Eine .ibt-Datei von iRacing. Die Anzahl der Messpunkte kommt aus der Dateigröße: Im Kopf steht sie erst nach dem Schließen."""

    def __init__(self, fh: BinaryIO) -> None:
        self._fh = fh
        head = fh.read(56)
        self.rate, count, at, self._size = (struct.unpack_from("<i", head, o)[0] for o in (8, 24, 28, 36))
        self._start = struct.unpack_from("<i", head, 52)[0]
        if not (0 < self.rate <= 1000 and 0 < count < 5000 and self._size > 0 and self._start > 0):
            raise ValueError("Keine Telemetrie von iRacing")
        fh.seek(at)
        names = fh.read(144 * count)
        self._vars: dict[str, tuple[str, int]] = {}
        for i in range(count):
            kind, offset = struct.unpack_from("<ii", names, 144 * i)
            name = names[144 * i + 16:144 * i + 48].split(b"\0", 1)[0].decode("latin-1")
            self._vars[name] = ("<" + _TYPES[kind], offset)
        fh.seek(0, 2)
        self.count = max(0, (fh.tell() - self._start) // self._size)
        self.tyres = [name for name in _RUMBLE if name in self._vars]

    def rows(self, first: int, last: int, *names: str) -> list[tuple]:
        """Diese Werte der Messpunkte first bis last (ohne last)."""
        self._fh.seek(self._start + first * self._size)
        data = self._fh.read((last - first) * self._size)
        wanted = [self._vars[n] for n in names]
        return [tuple(struct.unpack_from(fmt, data, at + offset)[0] for fmt, offset in wanted)
                for at in range(0, len(data) - self._size + 1, self._size)]

    def rumbling(self, pitches: Sequence[float]) -> int:
        """LEFT, RIGHT, beides oder 0; pitches: die Werte zu self.tyres."""
        wheels = 0
        for name, pitch in zip(self.tyres, pitches):
            wheels |= _RUMBLE[name] if pitch > 0 else 0
        return wheels

    def whole_laps(self, lane: list[Fix]) -> list[Driven]:
        """Ganze Runden ohne Boxengasse, zehnmal pro Sekunde und nur, wo das Auto auf der Strecke war.

        Runden mit Ausritt gehören dazu: Sie zeigen am besten, wo die Strecke aufhört. lane bekommt die Messpunkte aus der Boxengasse.
        """
        laps: list[Driven] = []
        lap: list[Fix] = []
        rumbles: list[Rumble] = []
        good, last = False, 1.0
        for i in range(0, self.count, max(1, self.rate // 10)):
            if i % 6000 == 0:
                time.sleep(0.001)  # beim Fahren gehen die Live-Daten vor
            (pct, lat, lon, place, pit, speed, *pitches), = self.rows(
                i, i + 1, "LapDistPct", "Lat", "Lon", "PlayerTrackSurface", "OnPitRoad", "Speed", *self.tyres)
            if pct < last - 0.5:
                if good and lap and lap[-1][0] > 0.98 and lap[0][0] < 0.02:
                    laps.append(Driven(lap, rumbles))
                lap, rumbles, good = [], [], True
            last = pct
            if pit:
                good = False
                if lat or lon:
                    lane.append((pct, lat, lon))
            if good and place == _ON_TRACK and speed > 8 and (lat or lon):
                lap.append((pct, lat, lon))
                if wheels := self.rumbling(pitches):
                    rumbles.append((pct, lat, lon, wheels))
        return laps


def _lap_in(file: BinaryIO, start: float, lap_time: float, speed_at: Callable[[float], float]) -> Driven | None:
    data = _Telemetry(file)
    for first in range(0, data.count - data.rate, data.rate):
        (t,), = data.rows(first, first + 1, "SessionTime")
        if not 0 <= start - t < 1.5:
            continue
        rows = data.rows(first, min(data.count, first + round((lap_time + 3) * data.rate)), "SessionTime", "LapDistPct", "Lat", "Lon", "Speed", *data.tyres)
        inside, rumbles, last = [], [], -1.0
        for t, pct, lat, lon, speed, *pitches in rows:
            if start <= t <= start + lap_time and pct > last:
                inside.append((pct, lat, lon, speed))
                if wheels := data.rumbling(pitches):
                    rumbles.append((pct, lat, lon, wheels))
                last = pct
        # steht das Rundenende noch nicht in der Datei oder ist es eine andere Runde, passt es nicht
        if len(inside) < 100 or inside[0][0] > 0.02 or inside[-1][0] < 0.98 or not any(lat or lon for _, lat, lon, _ in inside):
            continue
        if median(abs(speed * 3.6 - speed_at(pct)) for pct, _, _, speed in inside[::20]) <= _MAX_SPEED_DIFF:
            return Driven([(pct, lat, lon) for pct, lat, lon, _ in inside], rumbles)
    return None


class TelemetryFiles:
    """Findet zu einer aufgezeichneten Runde die gefahrene Linie in den Telemetrie-Dateien von iRacing."""

    def __init__(self, folder: Path | None = None) -> None:
        self._folder = folder

    def line(self, lap: Lap, started: str | None) -> Driven | None:
        """started: Beginn der Aufzeichnung (session.json). None, wenn es keine passende Datei gibt."""
        if lap.start_time is None or not lap.lap_time or not started:
            return None
        begin = datetime.fromisoformat(started)
        folder = self._folder or documents() / "iRacing" / "telemetry"
        found = []
        try:
            for file in folder.iterdir():
                stamp = _STAMP.search(file.name)
                if stamp and -_BEFORE <= (at := datetime.strptime(stamp[1], "%Y-%m-%d %H-%M-%S") - begin) <= _AFTER:
                    found.append((abs(at), file))
        except OSError:
            return None
        trace = LapTrace.from_lap(lap, allow_incidents=True)
        for _, file in sorted(found):
            try:
                with file.open("rb") as fh:
                    line = _lap_in(fh, lap.start_time, lap.lap_time, lambda pct: trace.channel_at("speed_kmh", pct))
            except (OSError, ValueError, KeyError, struct.error):
                continue  # gesperrt, unfertig oder ohne Position
            if line:
                return line
        return None

    def surface(self, track_name: str, length_m: float) -> Surface | None:
        """Fahrbahn aus den neuesten Fahrten auf dieser Strecke; dauert einige Sekunden."""
        folder = self._folder or documents() / "iRacing" / "telemetry"
        end = re.compile(rf"_{re.escape(track_name)} {_STAMP.pattern}", re.IGNORECASE)
        try:
            files = sorted(((m[1], f) for f in folder.iterdir() if (m := end.search(f.name))), reverse=True)
        except OSError:
            return None
        laps: list[Driven] = []
        lanes: list[list[Fix]] = []
        for n, (_, file) in enumerate(files[:MORE_FILES]):
            if n >= SURFACE_FILES and len(laps) >= FEW_LAPS:
                break
            try:
                with file.open("rb") as fh:
                    lanes.append([])
                    laps += _Telemetry(fh).whole_laps(lanes[-1])
            except (OSError, ValueError, KeyError, struct.error):
                continue
            if len(laps) >= SURFACE_LAPS:
                break
        road = estimate(((n, *fix) for n, lap in enumerate(laps) for fix in lap.line), length_m,
                        ((n, rumble) for n, lap in enumerate(laps) for rumble in lap.rumbles))
        return replace(road, pit=pit_lane(lanes, length_m)) if road else None


def project(line: Sequence[Fix], origin: Fix) -> list[Point]:
    """Auf wenige Kilometer ist die Erde flach genug."""
    _, lat0, lon0 = origin
    east = METRES_PER_DEGREE * math.cos(math.radians(lat0))
    return [(pct, (lon - lon0) * east, (lat - lat0) * METRES_PER_DEGREE) for pct, lat, lon in line]


def _at(line: Sequence[Point], pct: float) -> tuple[float, float]:
    i = min(max(bisect_left(line, (pct,)), 1), len(line) - 1)
    (p0, x0, y0), (p1, x1, y1) = line[i - 1], line[i]
    k = min(max((pct - p0) / (p1 - p0), 0.0), 1.0) if p1 > p0 else 0.0
    return x0 + k * (x1 - x0), y0 + k * (y1 - y0)


def left_of(reference: Sequence[Point], line: Sequence[Point], pct: float) -> float | None:
    """Wie viele Meter line an dieser Stelle der Referenz links von ihr liegt, quer zur Fahrtrichtung."""
    x, y = _at(reference, pct)
    (ax, ay), (bx, by) = _at(reference, max(0.0, pct - 0.0005)), _at(reference, min(1.0, pct + 0.0005))
    length = math.hypot(bx - ax, by - ay)
    if not length:
        return None
    dx, dy = (bx - ax) / length, (by - ay) / length
    before: tuple[float, float] | None = None  # (längs, links) des vorigen Punkts
    for _, px, py in line[bisect_left(line, (pct - SEARCH,)):bisect_left(line, (pct + SEARCH,))]:
        along, left = (px - x) * dx + (py - y) * dy, (py - y) * dx - (px - x) * dy
        if before is not None and before[0] <= 0 <= along:
            k = -before[0] / (along - before[0]) if along > before[0] else 0.0
            return before[1] + k * (left - before[1])
        before = (along, left)
    return None


def _turn_in(trace: LapTrace, apex: float, start: float) -> float:
    i = bisect_left(trace.pct, apex)
    while i > 0 and trace.pct[i - 1] >= start and abs(trace.lat_accel[i - 1]) >= TURNING:
        i -= 1
    return trace.pct[min(i, len(trace.pct) - 1)]


def _drawn(line: Sequence[Point], trace: LapTrace, length_m: float | None) -> dict:
    step = max(1, math.ceil(len(line) / max(MAX_POINTS, (length_m or 0) / POINT_M)))
    shown = line[::step]
    return {"pct": [round(p, 5) for p, _, _ in shown], "x": [round(x, 2) for _, x, _ in shown], "y": [round(y, 2) for _, _, y in shown],
            "brake": [int(trace.channel_at("brake", p) >= BRAKING) for p, _, _ in shown]}


SURFACE_VERSION = 3  # höher, wenn sich die Schätzung ändert: Gespeicherte gelten dann nicht mehr


def _load_surface(file: Path) -> Surface | None:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if data.pop("version") != SURFACE_VERSION:
            return None
        return Surface(**{**data, "left": [tuple(p) for p in data["left"]], "right": [tuple(p) for p in data["right"]],
                          "kerbs": tuple(Kerb(**k) for k in data["kerbs"]), "pit": tuple(tuple(p) for p in data["pit"])})
    except (OSError, ValueError, KeyError, TypeError):
        return None


@dataclass(frozen=True)
class Reference:
    lap: Lap
    info: dict  # source ("garage61", "alltime", "rival", "own"), driver, number
    started: str | None = None  # nur eigene Runden: Beginn ihrer Aufzeichnung


def _has_file(folder: Path, meta: dict, entry: dict) -> bool:
    """In älteren Aufzeichnungen kann eine spätere Runde die Datei überschrieben haben."""
    return lap_entry(meta, entry["file"]) is entry and (folder / entry["file"]).is_file()


class TrackMap:
    def __init__(self, store: SessionStore, files: TelemetryFiles | None = None, cache_dir: Path | None = None) -> None:
        self._store = store
        self._files = files or TelemetryFiles()
        self._lock = threading.Lock()
        self._lines: dict[tuple, Driven] = {}  # gefundene Linien eigener Runden
        self._reference: tuple[tuple, Reference | None, str | None] | None = None
        self._cache_dir = cache_dir
        self._places: dict[str, tuple] = {}  # je Aufzeichnung: Strecke, Variante, Auto
        self._surfaces: dict[str, Surface | None] = {}  # je Strecke; None = zu wenige Runden
        self._estimated_at: dict[str, tuple] = {}  # letzte Runde, als sie geschätzt wurde
        self._estimating: threading.Thread | None = None
        self._route: Route | None = None  # Linie der letzten Karte, für die Lage des Autos

    def report(self, garage61: Any = None, settings: dict | None = None, live: Any = None, known: str = "",
               where: tuple | None = None, on_route: Callable[[Route], None] | None = None) -> dict:
        """Karte der letzten Runde; live: laufende LiveSession. known: "key" der letzten Antwort, dann kommt nur {"same": True}.

        where: Strecke, Variante und Auto, die gerade gefahren werden. Vor der ersten Runde zeigt die Karte dann eine frühere von dort.
        on_route bekommt dann die Linie, an der die laufende Session die Lage des Autos misst.
        """
        with self._lock:
            recorder = live.recorder if live is not None else None
            found = self._last_lap(recorder.path.name if recorder is not None else None, where)
            if found is None:
                return {"state": "empty"}
            sid, meta, entry = found
            lap = self._store.load_lap(sid, entry["number"])
            driven = self._line(sid, lap, meta.get("started"))
            external, info = (live.external, live.external_info) if recorder is not None and recorder.path.name == sid else (None, None)
            wanted = (sid, *((settings or {}).get(k) for k in ("reference", "lap_id", "drivers", "team")), (info or {}).get("lap_id"), (info or {}).get("session"), (info or {}).get("lap_number"))
            running = Reference(external.lap, {"source": "garage61", **(info or {})}) if external is not None and (info or {}).get("source") != "alltime" else None
            chosen = {**info, "lap_time": external.lap_time} if external is not None and info and info.get("source") == "alltime" else None
            ref, error = self._find_reference(wanted, meta, garage61, settings or {}, running, chosen)
            if ref is None or (ref.info.get("session"), ref.info.get("number")) == (sid, entry["number"]):
                ref = self._own_best(sid, meta, entry)
            surface, waiting = self._surface(meta, (sid, entry["number"], bool(driven)))
            here = where is not None and self._place(sid, meta)[:2] == where[:2]
            key = "/".join(str(x) for x in (*wanted, here, entry["number"], entry["lap_time"], bool(driven), ref and ref.lap.lap_time, surface is not None, waiting))
            line = (ref.lap.line if ref else None) or (driven.line if driven else None)
            if here and on_route is not None and line:
                pit = surface.pit if surface else ()
                if self._route is None or self._route.source is not line or self._route.lane_source is not pit:
                    self._route = Route(line, pit)
                on_route(self._route)
            if known == key:
                return {"same": True}
            return {"state": "ok", "key": key, "live": here, "reference_error": error, "surface_loading": waiting, **self._compare(sid, meta, entry, lap, driven, ref, surface)}

    def _surface(self, meta: dict, last_lap: tuple) -> tuple[Surface | None, bool]:
        """Fahrbahn, soweit schon bekannt, und ob sie gerade noch geschätzt wird.

        Auf einer neuen Strecke gibt es anfangs zu wenige Runden: Dann wird sie nach jeder weiteren neu geschätzt.
        """
        name, length = meta.get("track_name"), meta.get("track_length_m")
        if not name or not length:
            return None, False
        if name in self._surfaces:
            now = self._surfaces[name]
            if self._estimated_at.get(name) == last_lap or (now is not None and now.laps >= FEW_LAPS):
                return now, False
        saved = self._cache_dir / f"fahrbahn-{re.sub(r'[^a-z0-9]+', '_', name.lower())}.json" if self._cache_dir else None
        old = self._surfaces.get(name) or (_load_surface(saved) if saved else None)
        if old is not None and old.laps >= SURFACE_LAPS:
            self._surfaces[name] = old
            return old, False
        if self._estimating is None or not self._estimating.is_alive():
            self._estimated_at[name] = last_lap

            def work() -> None:
                found = None
                try:
                    found = self._files.surface(name, length)
                    if found is not None and old is not None and found.laps < old.laps:
                        found = old  # alte Fahrten sind inzwischen gelöscht
                    if found is not None and found is not old and saved is not None:
                        saved.parent.mkdir(parents=True, exist_ok=True)
                        write_json(saved, {"version": SURFACE_VERSION, **asdict(found)})
                except Exception as exc:  # die Karte geht auch ohne
                    print(f"Fahrbahn nicht geschätzt: {exc}")
                self._surfaces[name] = found or old
            self._estimating = threading.Thread(target=work, name="track-surface", daemon=True)
            self._estimating.start()
        return old, True

    def wait_surface(self, timeout: float = 60.0) -> None:
        if self._estimating is not None:
            self._estimating.join(timeout)

    def _place(self, sid: str, meta: dict | None = None) -> tuple:
        if sid not in self._places:
            meta = meta or read_session(self._store.base_dir / sid)
            self._places[sid] = (meta.get("track"), meta.get("track_config"), meta.get("car"))
        return self._places[sid]

    def _last_lap(self, running: str | None, where: tuple | None = None) -> tuple[str, dict, dict] | None:
        """Letzte ganze Runde ohne Box: der laufenden Aufzeichnung, sonst der neuesten, in der es eine gibt, wenn möglich von where."""
        def rank(sid: str) -> int:
            if sid == running or where is None:
                return 0 if sid == running else 1
            place = self._place(sid)
            return 1 if place == where else 2 if place[:2] == where[:2] else 3

        base = self._store.base_dir
        names = sorted((d.name for d in base.iterdir() if (d / "session.json").is_file()), reverse=True) if base.is_dir() else []
        for sid in sorted(names, key=rank):
            meta = read_session(base / sid)
            for entry in reversed(meta.get("laps") or []):
                if (entry.get("complete") and not entry.get("pit") and entry.get("lap_time") and _has_file(base / sid, meta, entry)):
                    return sid, meta, entry
        return None

    def _line(self, sid: str, lap: Lap, started: str | None) -> Driven | None:
        key = (sid, lap.start_time, lap.lap_time)
        if key not in self._lines and (line := self._files.line(lap, started)):
            if len(self._lines) >= 20:
                self._lines.clear()
            self._lines[key] = line
        return self._lines.get(key)

    def _find_reference(self, wanted: tuple, meta: dict, garage61: Any, settings: dict, running: Reference | None, chosen: dict | None = None) -> tuple[Reference | None, str | None]:
        """Referenz nach den Einstellungen; gemerkt, damit Garage61 nicht nach jeder Runde gefragt wird.

        chosen: die eigene Runde, mit der beim Fahren gerade verglichen wird. Sie ist nicht immer die schnellste, siehe conditions.fairest().
        """
        if self._reference is not None and self._reference[0] == wanted:
            return self._reference[1:]
        ref, error = running, None
        if ref is None and settings.get("reference") == "garage61" and garage61 is not None:
            try:
                found = garage61.chosen_reference(meta, settings)
                ref = Reference(found[1], {"source": "garage61", "driver": found[0].get("driver")}) if found else None
            except Garage61Error as exc:
                error = str(exc)
        if ref is None and chosen is not None:
            ref = self._own(chosen["session"], chosen["lap_number"], chosen.get("started"), chosen["lap_time"], "alltime")
        if ref is None and settings.get("reference") != "own" and (best := self._store.personal_best(meta)):
            ref = self._own(best["session"], best["number"], best["started"], best["lap_time"], "alltime")
        self._reference = (wanted, ref, error)
        return ref, error

    def _own_best(self, sid: str, meta: dict, shown: dict) -> Reference | None:
        """Schnellste andere gültige Runde derselben Aufzeichnung."""
        laps = [l for l in meta["laps"] if l.get("valid") and l is not shown and _has_file(self._store.base_dir / sid, meta, l)]
        best = min(laps, key=lambda l: l["lap_time"], default=None)
        return self._own(sid, best["number"], meta.get("started"), best["lap_time"], "own") if best else None

    def _own(self, sid: str, number: int, started: str | None, lap_time: float, source: str) -> Reference:
        lap = replace(self._store.load_lap(sid, number), lap_time=lap_time, complete=True)
        driven = self._line(sid, lap, started)
        return Reference(replace(lap, line=driven.line if driven else None), {"source": source, "session": sid, "number": number}, started)

    def _compare(self, sid: str, meta: dict, entry: dict, lap: Lap, driven: Driven | None, ref: Reference | None, surface: Surface | None) -> dict:
        line = driven.line if driven else None
        own = LapTrace.from_lap(lap, allow_incidents=True)
        result: dict[str, Any] = {
            "session": sid, "track": meta.get("track"), "car": meta.get("car"), "started": meta.get("started"),
            "lap": {"number": entry["number"], "lap_time": entry["lap_time"], "valid": bool(entry.get("valid")), "incidents": entry.get("incidents") or 0, "line": None},
            "reference": None, "corners": [], "surface": None, "pit": []}
        ref_line = ref.lap.line if ref else None
        origin = ref_line[0] if ref_line else line[0] if line else None
        drawn = project(line, origin) if line and origin else None
        if drawn:
            result["lap"]["line"] = _drawn(drawn, own, meta.get("track_length_m"))
        if surface is not None and origin:
            sides = {side: project(edge, origin) for side, edge in (("left", surface.left), ("right", surface.right))}
            result["pit"] = _pieces(project(surface.pit, origin))
            result["surface"] = {"width": round(surface.width, 1), "laps": surface.laps, "pct": [round(p, 5) for p, _, _ in sides["left"]],
                                 "kerbs": [asdict(k) for k in surface.kerbs],
                                 **{side: {"x": [round(x, 2) for _, x, _ in e], "y": [round(y, 2) for _, _, y in e]} for side, e in sides.items()}}
        if ref is None:
            return result
        trace = LapTrace.from_lap(ref.lap)
        ref_drawn = project(ref_line, origin) if ref_line and origin else None
        result["reference"] = {**ref.info, "lap_time": ref.lap.lap_time, "line": _drawn(ref_drawn, trace, meta.get("track_length_m")) if ref_drawn else None}
        length = meta.get("track_length_m")
        corners = detect_corners(trace, track=meta.get("track"), track_length_m=length)
        names = cornernames.corners(meta.get("track_name"))
        for c in compare_corners(trace, own, corners, length):
            corner = c.corner
            enter, leave = _turn_in(trace, corner.span[0] if corner.span else corner.apex_pct, corner.start_pct), corner_exit(trace, corner)
            named = cornernames.corner_at(names, corner.apex_pct)
            row = {"number": corner.number, "name": named.name if named else "", "apex": corner.apex_pct, "from": enter, "to": leave,
                   "time": c.time_loss, "brake_m": c.brake_diff_m, "speed": c.min_speed_diff, "outside": None}
            if ref_drawn and drawn:
                row["outside"] = _outside(ref_drawn, drawn, (enter, corner.apex_pct, leave))
            result["corners"].append(row)
        if surface is not None:
            _add_kerbs(result["corners"], surface, driven)
        return result


def _pieces(lane: Sequence[Point]) -> list[dict]:
    """Boxengasse zum Zeichnen: zusammenhängende Stücke, auch über Start und Ziel hinweg."""
    pieces: list[list[Point]] = []
    for point in lane:
        if pieces and math.dist(point[1:], pieces[-1][-1][1:]) <= PIT_GAP_M:
            pieces[-1].append(point)
        else:
            pieces.append([point])
    if len(pieces) > 1 and math.dist(pieces[0][0][1:], pieces[-1][-1][1:]) <= PIT_GAP_M:
        pieces[0] = pieces.pop() + pieces[0]
    return [{"x": [round(x, 2) for _, x, _ in p], "y": [round(y, 2) for _, _, y in p]} for p in pieces if len(p) > 1]


def _add_kerbs(corners: list[dict], surface: Surface, driven: Driven | None) -> None:
    """Randsteine je Kurve: wo ("inside", "entry", "exit"), wie oft du sie mitnimmst und ob in dieser Runde."""
    n = len(surface.left)
    near = KERB_NEAR_M / STEP_M / n
    edge = project(surface.left, surface.left[0])
    hit = surface.touched(driven.rumbles) if driven else None
    for i, c in enumerate(corners):
        before = corners[i - 1]["to"] if i else 0.0
        after = corners[i + 1]["from"] if i + 1 < len(corners) else 1.0
        wide = range(int(min(c["from"], max(before, c["from"] - near)) * n), int(max(c["to"], min(after, c["to"] + near)) * n) + 1)
        inner = "left" if _turns_left(edge, (c["from"], c["apex"], c["to"])) else "right"
        found: dict[str, dict] = {}
        for kerb in surface.kerbs:
            length = (kerb.last - kerb.first) % n
            places = range(int(c["from"] * n), int(c["to"] * n) + 1) if kerb.side == inner else wide
            if not any((p - kerb.first) % n <= length for p in places):
                continue
            ahead = (kerb.first + length / 2 - c["apex"] * n + n / 2) % n - n / 2
            place = "inside" if kerb.side == inner else "entry" if ahead < 0 else "exit"
            old = found.get(place, {"share": 0.0, "hit": False})
            found[place] = {"place": place, "share": max(old["share"], kerb.share), "hit": None if hit is None else old["hit"] or kerb in hit}
        c["kerbs"] = [found[place] for place in ("entry", "inside", "exit") if place in found]


def _turns_left(line: Sequence[Point], places: tuple[float, float, float]) -> bool:
    enter, apex, leave = places
    (ax, ay), (bx, by), (cx, cy) = (_at(line, p) for p in (min(enter, apex - 0.005), apex, max(leave, apex + 0.005)))
    return (bx - ax) * (cy - by) - (by - ay) * (cx - bx) > 0


def _outside(reference: Sequence[Point], line: Sequence[Point], places: tuple[float, float, float]) -> list[float | None]:
    """Meter weiter außen als die Referenz (negativ = weiter innen) beim Einlenken, am Scheitel und am Ausgang."""
    left_turn = _turns_left(reference, places)
    return [None if (left := left_of(reference, line, p)) is None else round(-left if left_turn else left, 2) for p in places]
