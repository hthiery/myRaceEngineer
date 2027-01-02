"""Fahrzeug-Setups: Werte aus iRacing aufbereiten, pro Session merken und vergleichen.

iRacing liefert das geladene Setup als verschachtelte Liste mit Textwerten ("-4.0 Grad"). Ein Teil
davon ist eingestellt, ein Teil ergibt sich daraus (Radlasten, Aero-Rechner) oder ist gemessen
(Reifen). Nur die eingestellten Werte entscheiden, ob zwei Setups gleich sind.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import time

from myraceengineer.analysis import SessionStore, _same_combo, lap_stats
from myraceengineer.recorder import read_session
from myraceengineer.telemetry.models import TelemetrySample

WHEELS = {"LF": "LeftFront", "RF": "RightFront", "LR": "LeftRear", "RR": "RightRear"}
MIN_LAPS = 3  # so viele gültige Runden je Setup braucht ein belastbarer Vergleich

WET = 3  # irsdk_TrackWetness: ab "sehr leicht nass" fährt sich das Auto anders

_MEASURED = re.compile(r"^(LastHotPressure|LastTemps\w*|TreadRemaining|UpdateCount)$")
# Folge anderer Werte, Sprit oder ohne Einfluss aufs Fahren: kein eigenes Setup
_DERIVED = re.compile(r"^(CornerWeight|FWtdist|CrossWeight|FrontSplitterHeight|FuelLevel|DashDisplayPage|"
                      r"EnduranceLights|DrlColor|\w*LedStripColor)$")


def flatten(setup: dict | None) -> dict[str, str]:
    """Verschachteltes Setup -> {"Chassis.LeftFront.Camber": "-4.0 Grad"}, ohne Messwerte."""
    flat: dict[str, str] = {}

    def walk(node: dict, path: str) -> None:
        for key, value in node.items():
            if _MEASURED.match(str(key)):
                continue
            if isinstance(value, dict):
                walk(value, f"{path}{key}.")
            elif value is not None:
                flat[f"{path}{key}"] = str(value)

    walk(setup or {}, "")
    return flat


def is_setting(key: str) -> bool:
    """True für eingestellte Werte, False für Werte, die sich nur daraus ergeben."""
    return "AeroBalanceCalc" not in key.split(".") and not _DERIVED.match(key.split(".")[-1])


def setup_id(values: dict[str, str]) -> str:
    """Gleiche Einstellungen ergeben dieselbe Kennung, egal wie das Setup heißt."""
    core = sorted((k, v) for k, v in values.items() if is_setting(k))
    return hashlib.sha256(json.dumps(core, ensure_ascii=False).encode()).hexdigest()[:12]


def garage_tyres(setup: dict | None) -> dict | None:
    """Reifenwerte der letzten Fahrt aus dem Setup-Blatt (iRacing trägt sie in der Garage ein)."""
    sheet = _find_wheels(setup or {})
    if sheet is None:
        return None
    tyres = {}
    for short, name in WHEELS.items():
        wheel = sheet[name]
        temps_key = next((k for k in wheel if k.startswith("LastTemps")), None)
        temps = _numbers(wheel.get(temps_key), fahrenheit=True)
        tread = _numbers(wheel.get("TreadRemaining"))
        if len(temps) != 3 or len(tread) != 3:
            return None
        if temps_key is not None and temps_key.endswith("IMO"):  # rechte Räder: innen zuerst
            temps, tread = temps[::-1], tread[::-1]
        tyres[short] = {"temps": temps, "tread": tread, "hot_pressure": _pressure(wheel.get("LastHotPressure"))}
    return tyres if _used(tyres) else None


def _find_wheels(node: dict) -> dict | None:
    if all(isinstance(node.get(w), dict) and "TreadRemaining" in node[w] for w in WHEELS.values()):
        return node
    for value in node.values():
        found = _find_wheels(value) if isinstance(value, dict) else None
        if found is not None:
            return found
    return None


def _numbers(text, fahrenheit: bool = False) -> list[float]:
    text = str(text or "")
    values = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)]
    if fahrenheit and re.search(r"\dF", text):
        values = [round((v - 32) / 1.8, 1) for v in values]
    return values


def _pressure(text) -> float | None:
    values = _numbers(text)
    if not values:
        return None
    return round(values[0] * 6.894757, 1) if "psi" in str(text) else values[0]


def _used(tyres: dict) -> bool:
    """Neue Reifen (überall volles Profil) sagen nichts über die letzte Fahrt."""
    return any(t < 99.95 for w in tyres.values() for t in w["tread"])


class LoadedSetup:
    """Das gerade in iRacing geladene Setup, auch in der Garage, und der Stand, gegen den Änderungen zählen."""

    def __init__(self) -> None:
        self.info: dict | None = None
        self.base: dict | None = None  # zuletzt gefahren, vor der ersten Fahrt der erste gesehene Stand
        self.driven = False
        self.changed_at: float | None = None  # time.time() der letzten Änderung

    def update(self, info: dict | None, on_track: bool = False) -> None:
        if not info or not info.get("values"):  # iRacing lädt noch
            return
        entry = {"name": info.get("name"), "fixed": bool(info.get("fixed")), "modified": bool(info.get("modified")), "values": info["values"]}
        if self.info is not None and self.info["values"] != entry["values"]:
            self.changed_at = time.time()
        self.info = entry
        if on_track or self.base is None:
            self.base = entry
        self.driven = self.driven or on_track

    def view(self) -> dict | None:
        if self.info is None or self.base is None:
            return None
        return {**self.info, "base": self.base["values"], "driven": self.driven, "changed_at": self.changed_at}


class SetupLog:
    """Merkt sich für die Aufzeichnung, mit welchem Setup gefahren wird, und die Reifen nach jedem Stint."""

    def __init__(self) -> None:
        self.setups: list[dict] = []
        self.tyres: list[dict] = []
        self.current: int | None = None
        self.in_car: dict = {}
        self._driven = False  # seit der letzten Reifenmessung auf der Strecke gewesen
        self._laps = 0
        self._stopped = False
        self._sheet: dict | None = None  # Reifenwerte im Setup-Blatt, zuletzt gesehen

    def on_sample(self, s: TelemetrySample) -> None:
        if not s.on_pit_road:
            self._driven = True
        self._stopped = s.on_pit_road and s.speed < 0.5

    def on_lap(self) -> dict:
        """Angaben, die zur gerade beendeten Runde gespeichert werden."""
        self._laps += 1
        return {"setup": self.current, **self.in_car}

    def on_car_state(self, info: dict | None) -> None:
        """Verstellbares im Auto und Streckentemperatur (aus briefing_info)."""
        if info:
            wetness = (info.get("weather") or {}).get("wetness")
            self.in_car = {**{k: info.get(k) for k in ("brake_bias", "tc", "abs", "track_temp")}, "wet": wetness >= WET if wetness else None}

    def on_setup(self, info: dict | None) -> bool:
        """True, wenn sich etwas geändert hat, das gespeichert werden muss."""
        if not info or not info.get("values"):
            return False
        entry = {k: info.get(k) for k in ("name", "fixed", "modified", "values")}
        # Reifen zuerst: sie gehören noch zum bisherigen Setup
        changed = self._garage_reading(info.get("tyres"))
        if self.current is not None and self.setups[self.current] == entry:
            return changed
        if entry not in self.setups:
            self.setups.append(entry)
        self.current = self.setups.index(entry)
        return True

    def on_tyres(self, tyres: dict | None) -> bool:
        """Reifen im Stand in der Box; nur einmal je Stint und nur bei gefahrenen Reifen."""
        if not self._stopped or not self._driven or not tyres or not _used(tyres):
            return False
        self._add(tyres)
        return True

    def _garage_reading(self, tyres: dict | None) -> bool:
        if not tyres or tyres == self._sheet:  # das Blatt behält die alten Werte, während man schon wieder fährt
            return False
        self._sheet = copy.deepcopy(tyres)
        if self.current is None:
            return False  # Werte von vor dieser Session
        last = self.tyres[-1] if self.tyres else None
        if self._driven:
            self._add(tyres)
            return True
        # Stint schon in der Box gemessen: nur den Heißdruck ergänzen
        if last and last["wheels"]["LF"].get("hot_pressure") is None and _same_tread(last["wheels"], tyres):
            for wheel, data in tyres.items():
                last["wheels"][wheel]["hot_pressure"] = data["hot_pressure"]
            return True
        return False

    def _add(self, tyres: dict) -> None:
        if self.current is None:
            return
        self.tyres.append({"setup": self.current, "laps": self._laps,
                           "track_temp": self.in_car.get("track_temp"), "wet": self.in_car.get("wet"), "wheels": tyres})
        self._driven, self._laps = False, 0


def _same_tread(a: dict, b: dict) -> bool:
    return all(abs(x - y) <= 1.0 for w in WHEELS for x, y in zip(a[w]["tread"], b[w]["tread"]))


# --- Auswertung über alle Sessions ------------------------------------------------------------


def overview(store: SessionStore, session_id: str | None = None) -> dict:
    """Alle aufgezeichneten Setups für Auto und Strecke der Session (ohne Angabe: der neuesten)."""
    metas = []
    for s in store.list_sessions():
        meta = read_session(store.base_dir / s["id"])
        if meta.get("setups"):
            metas.append({**meta, "id": s["id"]})
    combos: list[dict] = []
    for meta in metas:
        if not any(_same_combo(meta, c) for c in combos):
            combos.append(meta)
    selected = combos[0] if combos else None
    if session_id is not None:
        path = store.session_dir(session_id) / "session.json"
        wanted = json.loads(path.read_text(encoding="utf-8"))
        selected = next((c for c in combos if _same_combo(wanted, c)), None)
    names = ("id", "car", "track", "track_config")
    return {
        "combos": [{k: c.get(k) for k in names} for c in combos],
        "selected": selected["id"] if selected else None,
        "setups": _group([m for m in metas if _same_combo(m, selected)]) if selected else [],
    }


def newest_session(store: SessionStore, combo: dict) -> str | None:
    """Neueste Session mit Setup für dieses Auto auf dieser Strecke."""
    for s in store.list_sessions():
        meta = read_session(store.base_dir / s["id"])
        if meta.get("setups") and _same_combo(meta, combo):
            return str(s["id"])
    return None


def _group(metas: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for meta in metas:  # neueste zuerst
        ids = [setup_id(s["values"]) for s in meta["setups"]]
        used = {lap.get("setup") for lap in meta.get("laps", [])} | {len(ids) - 1}
        for i, sid in reversed(list(enumerate(ids))):
            if i not in used:
                continue
            setup = meta["setups"][i]
            g = groups.setdefault(sid, {
                "id": sid, "name": setup.get("name"), "fixed": bool(setup.get("fixed")),
                "modified": bool(setup.get("modified")), "last_used": meta.get("started"),
                "values": setup["values"], "sessions": 0, "tyres": None, "_laps": []})
            g["_laps"] += [lap for lap in meta.get("laps", []) if lap.get("setup") == i]
            if g["tyres"] is None:
                g["tyres"] = next((t for t in reversed(meta.get("tyres", [])) if t["setup"] == i), None)
        for sid in set(ids):
            if sid in groups:
                groups[sid]["sessions"] += 1
    return [_summary(g) for g in groups.values()]


def _summary(group: dict) -> dict:
    laps = group.pop("_laps")
    valid = [lap for lap in laps if lap.get("valid") and lap.get("lap_time")]
    temps = [lap["track_temp"] for lap in valid if lap.get("track_temp") is not None]
    in_car: dict[tuple, list[dict]] = {}
    for lap in valid:
        bias = lap.get("brake_bias")
        in_car.setdefault((round(bias, 1) if bias is not None else None, lap.get("abs"), lap.get("tc")), []).append(lap)
    return {
        **group, **_times(valid),
        "track_temp": [min(temps), max(temps)] if temps else None,
        "in_car": [{"brake_bias": k[0], "abs": k[1], "tc": k[2], **_times(v)} for k, v in in_car.items()],
    }


def _times(valid: list[dict]) -> dict:
    stats = lap_stats(valid)
    return {"laps": len(valid), "best": min((lap["lap_time"] for lap in valid), default=None),
            "median": stats["median"], "consistency": stats["consistency"]}


def compare_setups(a: dict, b: dict) -> dict:
    """Unterschiede von Setup b gegenüber a und was sie an Zeit gebracht haben (negativ = b schneller)."""
    keys = list(a["values"]) + [k for k in b["values"] if k not in a["values"]]
    rows = [{"key": k, "a": a["values"].get(k), "b": b["values"].get(k), "setting": is_setting(k),
             "changed": a["values"].get(k) != b["values"].get(k)} for k in keys]
    both = a["median"] is not None and b["median"] is not None
    median = b["median"] - a["median"] if both else None
    if median is None or min(a["laps"], b["laps"]) < MIN_LAPS:
        verdict = "few"
    else:
        spread = 2 * math.sqrt((a["consistency"] or 0) ** 2 / a["laps"] + (b["consistency"] or 0) ** 2 / b["laps"])
        verdict = "same" if abs(median) <= max(spread, 0.05) else ("faster" if median < 0 else "slower")
    return {"a": a["id"], "b": b["id"], "rows": rows, "median_diff": median,
            "best_diff": b["best"] - a["best"] if both else None, "verdict": verdict, "min_laps": MIN_LAPS}
