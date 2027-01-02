"""Auswertung gespeicherter Runden: Sektorzeiten, Resampling über die Distanz, Rundenvergleich."""

from __future__ import annotations

import re
import shutil
import threading
from array import array
from bisect import bisect_left
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from myraceengineer.conditions import Conditions, fairest
from myraceengineer.files import write_json
from myraceengineer.laps import Lap, sector_cuts
from myraceengineer.recorder import is_overwritten, lap_entry, load_lap, read_session
from myraceengineer.tracks import official_numbers

DEFAULT_SECTORS = 3

# Kanäle, die für Diagramme über die Distanz gemittelt werden
CHANNELS = ("speed_kmh", "throttle", "brake", "gear", "steering", "rpm")


def _monotonic_samples(lap: Lap) -> list:
    """Samples mit streng steigender Position (Ausreißer/Stillstand entfernt)."""
    out = []
    last = -1.0
    for s in lap.samples:
        if s.lap_dist_pct > last:
            out.append(s)
            last = s.lap_dist_pct
    return out


@dataclass
class LapTrace:
    """Eine Runde als Funktionen der Position (0..1): Zeit und Kanäle."""

    pct: list[float]
    time: list[float]
    channels: dict[str, list[float]]
    lap_time: float
    lat_accel: list[float] = field(default_factory=list)  # m/s², nur für die Kurvenerkennung

    @classmethod
    def from_lap(cls, lap: Lap, allow_incidents: bool = False) -> LapTrace:
        if lap.lap_time is None or not (lap.valid or (allow_incidents and lap.complete and not lap.pit)):
            raise ValueError("Nur vollständige, gültige Runden lassen sich auswerten")
        samples = _monotonic_samples(lap)
        start = lap.start_time if lap.start_time is not None else samples[0].session_time
        channels: dict[str, list[float]] = {name: [] for name in CHANNELS}
        for s in samples:
            channels["speed_kmh"].append(s.speed_kmh)
            channels["throttle"].append(s.throttle * 100)
            channels["brake"].append(s.brake * 100)
            channels["gear"].append(float(s.gear))
            channels["steering"].append(s.steering)
            channels["rpm"].append(s.rpm)
        return cls(
            pct=[s.lap_dist_pct for s in samples],
            time=[s.session_time - start for s in samples],
            channels=channels,
            lap_time=float(lap.lap_time),
            lat_accel=[s.lat_accel for s in samples],
        )

    def times_only(self) -> LapTrace:
        """Nur Position und Zeit, gepackt: gut 80 KB statt 2 MB, für Runden, die die ganze Session über bleiben."""
        def packed(values: Sequence[float]) -> Any:  # verhält sich beim Lesen wie die Liste
            return array("d", values)

        return LapTrace(packed(self.pct), packed(self.time), {}, self.lap_time)

    def time_at(self, pct: float) -> float:
        """Interpolierte Rundenzeit an Position pct; 0 an der Linie, lap_time bei 1."""
        p, t = self.pct, self.time
        if pct <= p[0]:
            return t[0] * (pct / p[0]) if p[0] > 0 else t[0]
        if pct >= p[-1]:
            if p[-1] >= 1:
                return t[-1]
            return t[-1] + (self.lap_time - t[-1]) * (pct - p[-1]) / (1 - p[-1])
        i = bisect_left(p, pct)
        return _lerp(p[i - 1], p[i], t[i - 1], t[i], pct)

    def pct_at(self, seconds: float) -> float:
        """Position zu einer Rundenzeit."""
        return self.pct[min(bisect_left(self.time, seconds), len(self.pct) - 1)]

    def channel_at(self, name: str, pct: float) -> float:
        p, v = self.pct, self.channels[name]
        if pct <= p[0]:
            return v[0]
        if pct >= p[-1]:
            return v[-1]
        i = bisect_left(p, pct)
        return _lerp(p[i - 1], p[i], v[i - 1], v[i], pct)

    def lat_accel_at(self, pcts: list[float]) -> list[float]:
        """Seitenkraft dieser Runde an den Positionen einer anderen."""
        last = len(self.pct) - 1
        return [self.lat_accel[min(bisect_left(self.pct, p), last)] for p in pcts] if self.lat_accel else []

    def sector_times(self, sectors: int | Sequence[float] = DEFAULT_SECTORS) -> list[float]:
        marks = [0.0] + [self.time_at(b) for b in sector_cuts(sectors)] + [self.lap_time]
        return [b - a for a, b in zip(marks, marks[1:])]

    def resample(self, points: int = 500) -> dict[str, list[float]]:
        grid = [i / (points - 1) for i in range(points)]
        out: dict[str, list[float]] = {"pct": grid, "time": [self.time_at(x) for x in grid]}
        for name in CHANNELS:
            out[name] = [self.channel_at(name, x) for x in grid]
        return out


def _lerp(x0: float, x1: float, y0: float, y1: float, x: float) -> float:
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


@dataclass(frozen=True)
class Corner:
    """Eine Kurve: Scheitelpunkt (langsamste Stelle) und ihr Abschnitt auf der Runde."""

    number: int  # 1..n in Fahrtrichtung
    apex_pct: float
    start_pct: float
    end_pct: float
    min_speed_kmh: float
    span: tuple[float, float] | None = None  # nur schnelle Kurven: Anfang und Ende der Seitenkraft


FAST_LAT_ACCEL = 8.0  # m/s², ab hier zählt es als Kurvenfahrt
FAST_MIN_S = 2.5  # so lange muss die Seitenkraft anliegen
FAST_GAP_S = 0.3  # kürzere Lücken gehören zur selben Kurve
FAST_APART_S = 3.0  # näher an einem Scheitel ist es nur dessen Ausgang


def fast_corners(trace: LapTrace, apexes: list[float]) -> list[tuple[float, float]]:
    """Lange Kurven ohne Geschwindigkeitseinbruch (Karussell, Kink), erkannt an der Seitenkraft."""
    spans: list[list[float]] = []  # [Anfang, Ende, Anfangszeit, Endzeit, Richtung]
    for pct, t, a in zip(trace.pct, trace.time, trace.lat_accel):
        if abs(a) < FAST_LAT_ACCEL:
            continue
        side = 1 if a > 0 else -1
        if spans and spans[-1][4] == side and t - spans[-1][3] <= FAST_GAP_S:
            spans[-1][1], spans[-1][3] = pct, t
        else:
            spans.append([pct, pct, t, t, side])
    times = [trace.time_at(a) for a in apexes]
    return [(a, b) for a, b, t0, t1, _ in spans
            if t1 - t0 >= FAST_MIN_S and not any(t0 - 0.5 <= t <= t1 + 0.5 for t in times)
            and all(abs((t0 + t1) / 2 - t) >= FAST_APART_S for t in times)]


def detect_corners(
    trace: LapTrace, min_drop_kmh: float = 15.0, points: int = 1000,
    track: str | None = None, track_length_m: float | None = None,
) -> list[Corner]:
    """Findet Kurven als Geschwindigkeitsminima mit mindestens `min_drop_kmh` Einbruch.

    Hysterese: Ein Minimum zählt erst, wenn danach wieder um `min_drop_kmh` beschleunigt
    wird, und davor muss die Geschwindigkeit ebenso hoch gewesen sein. Rauschen und kleine
    Lupfer werden so ignoriert. Jede Kurve bekommt den Abschnitt bis zur Mitte zwischen
    den Nachbarkurven; die erste beginnt bei 0, die letzte endet bei 1.

    Dazu kommen schnelle Kurven ohne solchen Einbruch (`fast_corners`). Gezählt wird in Fahrtrichtung;
    für bekannte Strecken gelten die offiziellen Nummern.
    """
    grid = [i / (points - 1) for i in range(points)]
    speed = [trace.channel_at("speed_kmh", x) for x in grid]
    apexes: list[int] = []
    seeking_min = False
    peak = speed[0]
    low_idx = 0
    for i, v in enumerate(speed):
        if seeking_min:
            if v < speed[low_idx]:
                low_idx = i
            elif v > speed[low_idx] + min_drop_kmh:
                apexes.append(low_idx)
                seeking_min = False
                peak = v
        else:
            if v > peak:
                peak = v
            elif v < peak - min_drop_kmh:
                seeking_min = True
                low_idx = i
    found: list[tuple[float, float, tuple[float, float] | None]] = [(grid[i], speed[i], None) for i in apexes]
    for a, b in fast_corners(trace, [grid[i] for i in apexes]):
        found.append(((a + b) / 2, _min_speed(trace, a, b), (a, b)))
    if not found:
        return []
    found.sort(key=lambda f: f[0])
    apex_pcts = [f[0] for f in found]
    numbers = official_numbers(track, track_length_m, apex_pcts) or range(1, len(found) + 1)
    bounds = [0.0] + [(a + b) / 2 for a, b in zip(apex_pcts, apex_pcts[1:])] + [1.0]
    return [
        Corner(
            number=numbers[n],
            apex_pct=apex_pcts[n],
            start_pct=bounds[n],
            end_pct=bounds[n + 1],
            min_speed_kmh=found[n][1],
            span=found[n][2],
        )
        for n in range(len(found))
    ]


@dataclass(frozen=True)
class CornerComparison:
    corner: Corner
    time_loss: float  # s, positiv = Runde langsamer als Referenz in diesem Abschnitt
    min_speed_diff: float  # km/h, Runde − Referenz; in schnellen Kurven das mittlere Tempo
    brake_diff_m: float | None  # m, positiv = später gebremst; None = in einer Runde nicht gebremst
    throttle_diff_m: float | None = None  # m, positiv = später wieder voll aufs Gas
    ref_brake_pct: float | None = None  # Bremspunkt der Referenz (Rundenanteil), für Ansagen davor
    exit_speed_diff: float | None = None  # km/h dort, wo die Referenz wieder geradeaus fährt
    lifted: bool = False  # nach dem Scheitel schon auf dem Gas und noch einmal gelupft, die Referenz nicht


def _min_speed(trace: LapTrace, start: float, end: float, steps: int = 60) -> float:
    return min(trace.channel_at("speed_kmh", start + (end - start) * i / steps) for i in range(steps + 1))


def _corner_speed(trace: LapTrace, c: Corner) -> float:
    """Tempo am Scheitel; in schnellen Kurven das mittlere Tempo durch die Kurve."""
    if c.span is None:
        return _min_speed(trace, c.start_pct, c.end_pct)
    a, b = c.span
    return sum(trace.channel_at("speed_kmh", a + (b - a) * i / 40) for i in range(41)) / 41


BRAKE_HELD = 2.0  # %, darunter ist die Bremse gelöst; beim Einlenken bleibt oft nur ein Rest Druck


def brake_point(
    pct: list[float], brake: list[float], start: float, apex: float, threshold: float = 10.0
) -> float | None:
    """Beginn der Bremszone vor dem Scheitel (brake in Prozent).

    Vom Scheitel rückwärts bis zum letzten Bremsdruck ≥ threshold %, dann weiter zurück,
    solange der Fuß auf der Bremse bleibt, auch über den Anfang des Abschnitts hinaus. So zählt
    nur die Bremszone dieser Kurve, nicht ein früheres Bremsen im selben Abschnitt.
    """
    i = bisect_left(pct, apex)
    i = min(i, len(pct) - 1)
    while i >= 0 and pct[i] >= start and brake[i] < threshold:
        i -= 1
    if i < 0 or pct[i] < start:
        return None
    first = i
    while i > 0 and brake[i - 1] >= BRAKE_HELD:
        i -= 1
        if brake[i] >= threshold / 2:
            first = i
    return pct[first]


EXIT_LAT_ACCEL = 4.0  # m/s², darunter ist das Auto praktisch wieder geradeaus
EXIT_FALLBACK_S = 3.0  # s nach dem Scheitel, wenn sich das Kurvenende nicht bestimmen lässt


def corner_exit(trace: LapTrace, c: Corner) -> float:
    """Ende der Kurve: wieder fast geradeaus; ohne Seitenkraft in den Daten zählt volles Gas."""
    pct = trace.pct
    i = bisect_left(pct, max(c.apex_pct, c.span[1] if c.span is not None else 0.0))
    last = min(bisect_left(pct, c.end_pct), len(pct) - 1)
    if any(trace.lat_accel):
        while i < last and abs(trace.lat_accel[i]) >= EXIT_LAT_ACCEL:
            i += 1
        return pct[min(i, last)]
    point = _throttle_point(trace, c.apex_pct, c.end_pct, 95.0)
    return point if point is not None else min(trace.pct_at(trace.time_at(c.apex_pct) + EXIT_FALLBACK_S), pct[last])


LIFTED = 30.0  # %, so weit muss das Gas wieder zurückgehen
LIFT_ALLOWED = 15.0  # %, so viel Spielen mit dem Gas ist in der Referenz noch kein Lupfen


def _throttle_drop(trace: LapTrace, start: float, end: float) -> float:
    """Wie weit das Gas nach dem ersten Anlegen wieder zurückgenommen wird, in Prozent."""
    top = drop = 0.0
    for value in trace.channels["throttle"][bisect_left(trace.pct, start):bisect_left(trace.pct, end) + 1]:
        top = max(top, value)
        drop = max(drop, top - value)
    return drop


MIN_BRAKE_DROP = 10.0  # km/h, schwächeres Anbremsen bekommt kein Signal
BRAKE_POINTS_APART_S = 1.5  # dichter aufeinander folgende Bremspunkte zählen als einer


def brake_zones(trace: LapTrace, corners: list[Corner]) -> list[tuple[float, Corner]]:
    """Bremspunkte einer Runde mit ihrer Kurve, für Signal und Urteil im Coaching."""
    pct, brake = trace.pct, trace.channels["brake"]
    zones: list[tuple[float, Corner]] = []
    for c in corners:
        p = brake_point(pct, brake, c.start_pct, c.apex_pct)
        if p is None or trace.channel_at("speed_kmh", p) - c.min_speed_kmh < MIN_BRAKE_DROP:
            continue
        i = bisect_left(pct, p)
        while i > 0 and brake[i - 1] >= 5.0:  # Bremszone beginnt vor dem Abschnitt der Kurve
            i -= 1
        if i == 0 and brake[0] >= 5.0:  # sogar vor der Linie: Anfang am Ende der Runde suchen
            i = len(pct)
            while i > 1 and brake[i - 1] >= 5.0:
                i -= 1
            i = min(i, len(pct) - 1)
        p = pct[i]
        if zones and p < c.apex_pct and trace.time_at(p) - trace.time_at(zones[-1][0]) < BRAKE_POINTS_APART_S and zones[-1][0] < c.apex_pct:
            continue  # gehört noch zur vorigen Bremszone
        zones.append((p, c))
    return zones


def _throttle_point(trace: LapTrace, apex: float, end: float, threshold: float = 80.0) -> float | None:
    """Erster Punkt nach dem Scheitel, ab dem wieder mindestens threshold % Gas anliegt."""
    pct, throttle = trace.pct, trace.channels["throttle"]
    i = bisect_left(pct, apex)
    while i < len(pct) and pct[i] <= end:
        if throttle[i] >= threshold:
            return pct[i]
        i += 1
    return None


def compare_corners(
    reference: LapTrace, lap: LapTrace, corners: list[Corner], track_length_m: float | None, slower: float = 0.0
) -> list[CornerComparison]:
    """Vergleicht eine Runde Kurve für Kurve mit der Referenz.

    slower: um diesen Anteil ist die Strecke langsamer als bei der Referenz; so viel Rückstand zählt nicht.
    """
    result = []
    for c in corners:
        ref_t = reference.time_at(c.end_pct) - reference.time_at(c.start_pct)
        lap_t = lap.time_at(c.end_pct) - lap.time_at(c.start_pct)
        ref_speed = _corner_speed(reference, c)
        speed_diff = _corner_speed(lap, c) - ref_speed
        if speed_diff < 0:
            speed_diff = min(0.0, speed_diff + slower * ref_speed)
        out = corner_exit(reference, c)
        ref_exit = reference.channel_at("speed_kmh", out)
        exit_diff = lap.channel_at("speed_kmh", out) - ref_exit
        if exit_diff < 0:
            exit_diff = min(0.0, exit_diff + slower * ref_exit)
        # in schnellen Kurven gehört Lupfen dazu, dort geht es ums Tempo
        lifted = c.span is None and _throttle_drop(lap, c.apex_pct, out) >= LIFTED and _throttle_drop(reference, c.apex_pct, out) < LIFT_ALLOWED
        brake_diff = throttle_diff = None
        bp_ref = brake_point(reference.pct, reference.channels["brake"], c.start_pct, c.apex_pct)
        if track_length_m:
            bp_lap = brake_point(lap.pct, lap.channels["brake"], c.start_pct, c.apex_pct)
            if bp_ref is not None and bp_lap is not None:
                brake_diff = (bp_lap - bp_ref) * track_length_m
            tp_ref = _throttle_point(reference, c.apex_pct, c.end_pct)
            tp_lap = _throttle_point(lap, c.apex_pct, c.end_pct)
            if tp_ref is not None and tp_lap is not None:
                throttle_diff = (tp_lap - tp_ref) * track_length_m
        result.append(
            CornerComparison(
                corner=c,
                time_loss=lap_t - ref_t * (1 + slower),
                min_speed_diff=speed_diff,
                brake_diff_m=brake_diff,
                throttle_diff_m=throttle_diff,
                ref_brake_pct=bp_ref,
                exit_speed_diff=exit_diff,
                lifted=lifted,
            )
        )
    return result


def compare(a: LapTrace, b: LapTrace, points: int = 500) -> dict[str, list[float]]:
    """Delta von b gegenüber a über die Runde (positiv = b langsamer)."""
    grid = [i / (points - 1) for i in range(points)]
    return {"pct": grid, "delta": [b.time_at(x) - a.time_at(x) for x in grid]}


ALLTIME_DIR = "_alltime"  # ohne session.json direkt darin, zählt also nicht als Session


KEEP_TRACES = 8  # ganze Runden, je etwa 2 MB
KEEP_SECTORS = 5000  # Runden, von denen nur die Sektorzeiten bleiben


class _Recent:
    """Die zuletzt benutzten Ergebnisse, höchstens `size` Stück; aus mehreren Threads benutzbar."""

    def __init__(self, size: int) -> None:
        self._size, self._lock = size, threading.Lock()
        self._items: OrderedDict[tuple, Any] = OrderedDict()

    def get(self, key: tuple, make: Callable[[], object]):
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        value = make()  # ohne Sperre: andere Anfragen warten nicht auf die Festplatte
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)
        return value


def _conditions(entry: dict) -> Conditions:
    """Laut session.json; der Sprit steht erst in der Runde selbst."""
    return Conditions(temp=entry.get("track_temp"), wet=entry.get("wet"))


class SessionStore:
    """Zugriff auf alle Sessions in einem Datenordner.

    Gelesene Runden und ihre Sektorzeiten bleiben im Speicher, bis sich die Datei oder ihr Eintrag in session.json ändert.
    """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self._traces = _Recent(KEEP_TRACES)
        self._sectors = _Recent(KEEP_SECTORS)

    def list_sessions(self) -> list[dict]:
        if not self.base_dir.is_dir():
            return []
        sessions = []
        for d in sorted(self.base_dir.iterdir(), reverse=True):
            meta_file = d / "session.json"
            if not meta_file.is_file():
                continue
            meta = read_session(d)
            sessions.append(
                {
                    "id": d.name,
                    "track": meta.get("track"),
                    "car": meta.get("car"),
                    "started": meta.get("started"),
                    "session_type": meta.get("session_type"),
                    "best_lap": meta.get("best_lap"),
                    "laps": len(meta.get("laps", [])),
                }
            )
        return sessions

    def session_dir(self, session_id: str) -> Path:
        """Nur echte Unterordner zulassen (kein Pfad-Trick über die URL)."""
        found = next((d for d in self.base_dir.iterdir() if d.name == session_id), None) if self.base_dir.is_dir() else None
        if found is None or not (found / "session.json").is_file():
            raise KeyError(session_id)
        return found

    def personal_best(self, meta: dict, exclude: str | None = None) -> dict | None:
        """Schnellste gültige Runde aller gespeicherten Sessions mit demselben Auto auf derselben Strecke.

        Zuordnung über die iRacing-IDs, wenn beide Seiten sie haben, sonst über die Namen
        (und die Streckenvariante).
        """
        best: dict | None = None
        lap: dict
        for s in self.list_sessions():
            if s["id"] == exclude:
                continue
            other = read_session(self.base_dir / s["id"])
            if not _same_combo(meta, other):
                continue
            for lap in other.get("laps", []):
                if (lap.get("valid") and (best is None or lap["lap_time"] < best["lap_time"])
                        and not is_overwritten(other, lap)):
                    best = {"session": s["id"], "number": lap["number"], "lap_time": lap["lap_time"],
                            "started": other.get("started")}
        saved = self._saved_best(meta)
        if saved is not None and saved["source"] != exclude and (best is None or saved["lap_time"] < best["lap_time"]):
            best = {k: saved[k] for k in ("session", "number", "lap_time", "started")}  # Session gibt es nicht mehr
        return best

    def fair_best(self, meta: dict, now: Conditions, exclude: str | None = None) -> dict | None:
        """Wie personal_best(), aber die Runde, die zu den Bedingungen von jetzt am besten passt, siehe conditions.fairest()."""
        laps = [{"session": s["id"], "number": lap["number"], "lap_time": lap["lap_time"], "started": other.get("started"), "conditions": _conditions(lap)}
                for s in self.list_sessions() if s["id"] != exclude
                for other in [read_session(self.base_dir / s["id"])] if _same_combo(meta, other)
                for lap in other.get("laps", []) if lap.get("valid") and not is_overwritten(other, lap)]
        saved = self._saved_best(meta)
        if saved is not None and saved["source"] != exclude:  # vielleicht gibt es ihre Session nicht mehr
            laps.append({k: saved[k] for k in ("session", "number", "lap_time", "started", "conditions")})
        return fairest(laps, now, lambda x: (x["lap_time"], x["conditions"]))

    def _saved_best(self, meta: dict) -> dict | None:
        """Dauerhaft gespeicherte Allzeit-Bestzeit; unlesbare Einträge zählen als nicht vorhanden."""
        base = self.base_dir / ALLTIME_DIR
        for file in sorted(base.glob("*/session.json")) if base.is_dir() else []:
            try:
                other = read_session(file.parent)
                lap = other["laps"][0]
                if lap.get("valid") and _same_combo(meta, other) and (file.parent / lap["file"]).is_file():
                    return {"session": f"{ALLTIME_DIR}/{file.parent.name}", "number": lap["number"],
                            "lap_time": lap["lap_time"], "started": other.get("started"),
                            "conditions": _conditions(lap), "source": other.get("source"), "dir": file.parent}
            except (OSError, ValueError, KeyError, IndexError):
                continue
        return None

    def alltime(self, meta: dict) -> dict | None:
        """Allzeit-Bestzeit; ist eine Session schneller als der gespeicherte Stand, wird deren Runde kopiert.

        Die Kopie bleibt auch dann, wenn der Ordner der Session gelöscht wird.
        """
        best = self.personal_best(meta)
        saved = self._saved_best(meta)
        if best is not None and (saved is None or best["lap_time"] < saved["lap_time"]):
            self._save_alltime(meta, best, saved["dir"] if saved else None)
        return {"lap_time": best["lap_time"], "started": best["started"]} if best else None

    def _save_alltime(self, meta: dict, best: dict, folder: Path | None) -> None:
        source = self.base_dir / best["session"]
        other = read_session(source)
        entry = next(l for l in other["laps"] if l["number"] == best["number"] and l["lap_time"] == best["lap_time"])
        if folder is None:
            ids = f"{meta.get('track_id') or 0}_{meta.get('car_id') or 0}"
            names = "_".join(str(meta.get(k) or "") for k in ("track", "track_config", "car"))
            folder = self.base_dir / ALLTIME_DIR / f"{ids}_{re.sub(r'[^A-Za-z0-9]+', '_', names).strip('_').lower()[:80]}"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{best['session']}_{entry['file']}"
        shutil.copyfile(source / entry["file"], folder / name)
        write_json(folder / "session.json", {**other, "source": best["session"], "best_lap": entry["lap_time"],
                                             "laps": [{**entry, "file": name}]})
        for old in folder.glob("*.csv"):
            if old.name != name:
                old.unlink()

    def fuel_per_lap(self, meta: dict, exclude: str | None = None, last: int = 20) -> float | None:
        """Ø Verbrauch der letzten gemessenen Runden mit demselben Auto auf derselben Strecke."""
        usage: list[tuple[str, int, float]] = []
        for s in self.list_sessions():
            if s["id"] == exclude:
                continue
            other = read_session(self.base_dir / s["id"])
            if not _same_combo(meta, other):
                continue
            usage += [(other.get("started") or s["id"], lap["number"], lap["fuel"])
                      for lap in other.get("laps", []) if lap.get("fuel")]
        if not usage:
            return None
        recent = [u[2] for u in sorted(usage)[-last:]]
        return sum(recent) / len(recent)

    def load_lap(self, session_id: str, number: int) -> Lap:
        if session_id.startswith(f"{ALLTIME_DIR}/"):
            name = session_id.split("/", 1)[1]
            folder = next((d for d in (self.base_dir / ALLTIME_DIR).iterdir() if d.name == name), None)
            if folder is None:
                raise KeyError(session_id)
            return load_lap(folder / read_session(folder)["laps"][0]["file"])
        return load_lap(_lap_file(self.session_dir(session_id), number))

    def trace(self, session_id: str, number: int) -> LapTrace:
        """Nicht verändern: dieselbe LapTrace bekommen auch andere."""
        if session_id.startswith(f"{ALLTIME_DIR}/"):
            return LapTrace.from_lap(self.load_lap(session_id, number))
        file = _lap_file(self.session_dir(session_id), number)
        meta = read_session(file.parent)
        entry = lap_entry(meta, file.name) or {}
        return self._trace(file, _lap_state(file, entry))

    def _trace(self, file: Path, state: tuple) -> LapTrace:
        return self._traces.get(state, lambda: LapTrace.from_lap(load_lap(file)))

    def _sector_times(self, file: Path, state: tuple, cuts: tuple[float, ...]) -> Sequence[float]:
        return self._trace(file, state).sector_times(cuts)

    def session_detail(self, session_id: str, sectors: int | None = None) -> dict:
        """sectors: Anzahl gleich langer Abschnitte; None = Sektoren der Strecke, soweit aufgezeichnet.

        Runden, deren Datei eine spätere überschrieben hat, bekommen "overwritten" und keine Sektorzeiten.
        """
        d = self.session_dir(session_id)
        meta = read_session(d)
        cuts = sector_cuts(sectors or meta.get("sector_starts") or DEFAULT_SECTORS)
        laps = []
        for entry in meta.get("laps", []):
            row = dict(entry)
            row["sectors"] = None
            if is_overwritten(meta, entry):
                row["overwritten"] = True
            elif entry.get("valid"):
                file = _lap_file(d, entry["number"])
                state = _lap_state(file, entry)
                row["sectors"] = list(self._sectors.get((state, tuple(cuts)), partial(self._sector_times, file, state, cuts)))
            laps.append(row)
        return {"id": session_id, **{k: v for k, v in meta.items() if k != "laps"}, **sector_summary(laps, cuts)}


def _lap_file(folder: Path, number: int) -> Path:
    path = folder / f"lap_{int(number):03d}.csv"
    if not path.is_file():
        raise KeyError(f"{folder.name}/{number}")
    return path


def _lap_state(file: Path, entry: dict) -> tuple:
    """Woran eine geänderte Runde zu erkennen ist: die Datei und was load_lap() aus session.json übernimmt."""
    stat = file.stat()
    return (str(file), stat.st_mtime_ns, stat.st_size, *(entry.get(k) for k in ("start_time", "lap_time", "complete", "pit")))


def _same_combo(a: dict, b: dict) -> bool:
    if a.get("car_id") and b.get("car_id") and a.get("track_id") and b.get("track_id"):
        return a["car_id"] == b["car_id"] and a["track_id"] == b["track_id"]
    return (a.get("car") == b.get("car") and a.get("track") == b.get("track")
            and (a.get("track_config") or None) == (b.get("track_config") or None))


def lap_stats(laps: list[dict], theoretical_best: float | None = None) -> dict:
    """Kennzahlen einer Session aus den gültigen Runden.

    consistency: Standardabweichung der Rundenzeiten ohne Ausreißer (Runden mehr als 5 %
    über der Bestzeit, z. B. Verkehr), in Sekunden – je kleiner, desto gleichmäßiger.
    """
    times = [l["lap_time"] for l in laps if l.get("valid") and (l.get("lap_time") or 0) > 0]
    fuel = [l["fuel"] for l in laps if l.get("fuel")]
    result = {"valid_laps": len(times), "average": None, "median": None, "consistency": None,
              "potential": None, "fuel_per_lap": sum(fuel) / len(fuel) if fuel else None,
              "incidents": sum(l.get("incidents") or 0 for l in laps)}
    if not times:
        return result
    best = min(times)
    core = [t for t in times if t <= best * 1.05]
    result["average"] = sum(core) / len(core)
    srt = sorted(core)
    mid = len(srt) // 2
    result["median"] = srt[mid] if len(srt) % 2 else (srt[mid - 1] + srt[mid]) / 2
    if len(core) >= 2:
        mean = result["average"]
        result["consistency"] = (sum((t - mean) ** 2 for t in core) / (len(core) - 1)) ** 0.5
    if theoretical_best is not None:
        result["potential"] = max(0.0, best - theoretical_best)
    return result


def sector_summary(laps: list[dict], sectors: int | Sequence[float] = DEFAULT_SECTORS) -> dict:
    """Beste Sektoren und theoretische Bestzeit aus einer Liste von Runden mit 'sectors'."""
    cuts = sector_cuts(sectors)
    best: list[float | None] = [None] * (len(cuts) + 1)
    for lap in laps:
        for i, t in enumerate(lap.get("sectors") or []):
            if best[i] is None or t < best[i]:
                best[i] = t
    known = [b for b in best if b is not None]
    theoretical = sum(known) if laps and len(known) == len(best) else None
    lost = [l["lap_time"] for l in laps if l.get("overwritten") and l.get("valid")]
    if theoretical is not None and lost and min(lost) < theoretical:
        theoretical = None  # von der schnellsten Runde fehlen die Sektorzeiten
    return {"sector_count": len(best), "sector_cuts": list(cuts), "laps": laps, "best_sectors": best, "theoretical_best": theoretical,
            "stats": lap_stats(laps, theoretical)}
