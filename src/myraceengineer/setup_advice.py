"""Setup-Assistent: Befunde aus den Runden mit einem Setup, passende Vorschläge und der Vergleich mit dem vorigen Setup.

Die Vorschläge folgen allgemeinen Fahrwerksregeln: in langsamen Kurven über Stabilisatoren und Federn, in schnellen über
Fahrhöhe und Flügel. Hat eine Änderung nichts gebracht, kommt der nächste Hebel an die Reihe (persisting). Genannt wird nur, was das Setup-Blatt des Autos enthält, und nur die Richtung: Schrittweite und
Grenzen verrät iRacing nicht. Die Texte dazu hat die Seite.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from statistics import mean, median

from myraceengineer import balance
from myraceengineer.analysis import Corner, SessionStore, _same_combo, detect_corners
from myraceengineer.balance import PHASES, Channels, Fit, Slide
from myraceengineer.recorder import read_session
from myraceengineer.setups import setup_id

MIN_LAPS = 3  # saubere Runden, vorher gibt es kein Urteil
SURE_LAPS = 6
MAX_LAPS = 12  # saubere Runden je Setup, die neuesten
MAX_OTHERS = 12  # dazu unsaubere, nur für Rutscher und Dreher
MAX_TIPS = 3
ABS_MUCH = 0.6  # Anteil des kräftigen Bremsens
NOTICEABLE = 0.1  # Änderung des Verhältnisses im Vergleich
MAX_EARLIER = 4  # so viele frühere Stände desselben Setups zählen für „schon versucht“
TYRE_LAPS = 3  # vorher sind die Reifen nicht gleichmäßig warm
HOT_INSIDE = 18.0  # °C innen über außen, Mittel der Achse; 10 bis 15 sind bei GT3 mit viel Sturz normal
KEEP = 80  # gelesene Runden im Speicher

# Hebel -> (Abschnitt des Setup-Blatts, Name des Werts); Autos nennen ihn verschieden
LEVERS: dict[str, tuple[str, str]] = {
    "front_arb": (r"Front", r"Arb(Blades|Setting|Stiffness)"), "rear_arb": (r"Rear", r"Arb(Blades|Setting|Stiffness)"),
    "wing": (r"", r"(Rear)?Wing(Angle|Position|Setting)"),
    "front_ride": (r"LeftFront", r"RideHeight"), "rear_ride": (r"LeftRear", r"RideHeight"),
    "front_spring": (r"LeftFront", r"SpringRate"), "rear_spring": (r"LeftRear", r"SpringRate"),
    "bias": (r"", r"(BrakePressureBias|BrakeBias|FrontBrakeBias)"), "tc": (r"", r"TcSetting"), "preload": (r"", r"DiffPreload"),
    "front_camber": (r"LeftFront", r"Camber"), "rear_camber": (r"LeftRear", r"Camber"),
}
STEP_ONE = ("front_arb", "rear_arb", "tc")  # verstellen sich in ganzen Stufen, deshalb steht der Zielwert fest
IN_CAR = ("bias", "tc")  # auch bei festem Setup und während der Fahrt verstellbar

_SLOW = {
    ("understeer", "entry"): ("bias-", "front_arb-", "preload-"),
    ("understeer", "mid"): ("front_arb-", "rear_arb+", "front_spring-"),
    ("understeer", "exit"): ("rear_arb+", "rear_spring+", "front_arb-"),
    ("oversteer", "entry"): ("bias+", "rear_arb-", "preload+"),
    ("oversteer", "mid"): ("rear_arb-", "front_arb+", "rear_spring-"),
    ("oversteer", "exit"): ("tc+", "rear_arb-", "rear_spring-"),
}
_FAST = {
    # Vorne tiefer zuletzt: Viele Setups stehen dort schon an der erlaubten Grenze
    ("understeer", "entry"): ("wing-", "rear_ride+", "front_ride-"),
    ("understeer", "mid"): ("wing-", "rear_ride+", "front_ride-"),
    ("understeer", "exit"): ("wing-", "rear_ride+", "front_ride-"),
    ("oversteer", "entry"): ("wing+", "rear_ride-", "bias+"),
    ("oversteer", "mid"): ("wing+", "rear_ride-"),
    ("oversteer", "exit"): ("wing+", "tc+", "rear_ride-"),
}
_WEIGHT = {"high": 3, "medium": 2, "low": 1}

Heights = tuple[float, ...] | None
Entry = tuple[Path, dict]  # Datei und Eintrag in session.json


def lever_values(values: dict[str, str], fixed: bool = False) -> dict[str, str]:
    """Welche Hebel dieses Setup hat und wie sie stehen."""
    found = {}
    for lever, (section, name) in LEVERS.items():
        if fixed and lever not in IN_CAR:
            continue
        for key, value in values.items():
            *path, last = key.split(".")
            if "AeroBalanceCalc" not in path and re.fullmatch(name, last) and re.search(section, path[-1] if path else ""):
                found[lever] = "" if name in ("RideHeight", "Camber") and heights(values) is None else value
                break
    return found


def lever_keys(values: dict[str, str], lever: str) -> list[str]:
    """Die Werte im Setup-Blatt, die zu diesem Hebel gehören; bei Rädern links und rechts."""
    section, name = LEVERS[lever]
    for key in values:
        *path, last = key.split(".")
        if "AeroBalanceCalc" not in path and re.fullmatch(name, last) and re.search(section, path[-1] if path else ""):
            return [k for k in dict.fromkeys((key, key.replace(".Left", ".Right"))) if k in values]
    return []


def with_values(steps: Sequence[dict], values: dict[str, str]) -> list[dict]:
    """Ergänzt je Vorschlag die Werte: Schlüssel im Setup-Blatt, jetziger Wert (None = unbekannt) und, wo er feststeht, der neue."""
    out = []
    for tip in steps:
        parts = []
        for key in lever_keys(values, tip["lever"]):
            old = values[key] if tip["value"] else None
            number = re.match(r"\d+(?![.,\d])", old or "")
            to = str(int(number[0]) + (1 if tip["way"] == "+" else -1)) if number and tip["lever"] in STEP_ONE else None
            parts.append({"key": key, "from": old, "to": to if to is not None and int(to) >= 0 else None})
        out.append({**tip, "parts": parts})
    return out


def heights(values: dict[str, str]) -> Heights:
    """Fahrhöhen in mm, soweit sie eingestellt sind; None = unbekannt.

    Hat das Auto Federteller, ergeben sie sich daraus. In der Box misst iRacing manchmal am aufgebockten Auto, dann sind
    sie viel größer als bei Tempo.
    """
    if any(k.endswith("SpringPerchOffset") for k in values):
        return None
    found = [_mm(v) for k, v in values.items() if k.endswith(".RideHeight")]
    at_speed = [_mm(v) for k, v in values.items() if k.endswith("RhAtSpeed")]
    return None if not found or at_speed and max(found) > 2 * max(at_speed) else tuple(found)


def _mm(text: str) -> float:
    m = re.match(r"[-+]?\d+(?:[.,]\d+)?", text)
    return float(m[0].replace(",", ".")) if m else 0.0


def _same_heights(a: Heights, b: Heights) -> bool:
    """Bis 1 mm Unterschied kommt vom Tankinhalt."""
    return a is None or b is None or len(a) == len(b) and all(abs(x - y) < 1.0 for x, y in zip(a, b))


def findings(corners: Sequence[dict], slides: Sequence[Slide], where: dict[int, dict], laps: int) -> list[dict]:
    """Was sich über mehrere Runden und Kurven wiederholt. Rutscher zählen ab dem zweiten in ähnlicher Lage; einzelne sind Fahrfehler."""
    out = []
    for speed in ("slow", "medium", "fast"):
        same = [c for c in corners if c["speed"] == speed]
        for phase in PHASES:
            for kind in ("understeer", "oversteer"):
                hit = [c for c in same if c["phases"][phase]["state"] == kind]
                if not hit or len(hit) < 2 and len(hit) * 2 < len(same):
                    continue
                style = sum(c["phases"][phase]["style"] for c in hit) * 2 > len(hit)
                sure = "low" if style or laps < 4 else "high" if laps >= SURE_LAPS and len(hit) >= 2 else "medium"
                out.append({"kind": kind, "phase": phase, "speed": speed, "corners": [c["number"] for c in hit], "style": style,
                            "strength": round(mean(abs(c["phases"][phase]["ratio"]) for c in hit), 2), "sure": sure, "slides": 0})
            loose = [s for i, s in enumerate(slides) if s.phase == phase and balance.speed_class(where[i]["kmh"]) == speed]
            if len({s.lap for s in loose}) >= 2:
                numbers = sorted({where[i]["number"] for i, s in enumerate(slides) if s in loose and where[i]["number"]})
                known = next((f for f in out if (f["kind"], f["phase"], f["speed"]) == ("oversteer", phase, speed)), None)
                if known is None:
                    known = {"kind": "oversteer", "phase": phase, "speed": speed, "corners": [], "style": False, "strength": 0.5}
                    out.append(known)
                known.update(corners=sorted({*known["corners"], *numbers}), slides=len(loose), sure="high" if len(loose) >= 4 else "medium")
    return sorted(out, key=lambda f: (-_WEIGHT[f["sure"]], -f["strength"]))


def ladder(finding: dict) -> list[str]:
    """Die Schritte zu einem Befund, der naheliegendste zuerst, ohne die schon versuchten. In mittleren Kurven hilft nach der Mechanik auch die Aerodynamik."""
    key = (finding["kind"], finding["phase"])
    slow, fast = _SLOW.get(key, ()), _FAST.get(key, ())
    steps = {"slow": slow, "medium": (*slow, *fast), "fast": fast}[finding["speed"]]
    return [s for s in dict.fromkeys(steps) if s not in finding.get("tried", ())]


def changed_steps(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Welche Hebel zwischen zwei Setups verstellt wurden und in welche Richtung."""
    out = []
    for lever, new in after.items():
        old = before.get(lever)
        if not old or not new:
            continue
        diff = _mm(new) - _mm(old)
        if abs(diff) >= (1.0 if lever.endswith("_ride") else 0.001):  # Fahrhöhe: bis 1 mm macht der Sprit aus
            out.append(lever + ("+" if diff > 0 else "-"))
    return out


def persisting(rows: Sequence[dict], before: Sequence[dict], now: Sequence[dict], moved: Sequence[str], laps: int) -> list[dict]:
    """Befunde mit den Schritten, die dagegen schon versucht wurden, ohne dass es besser geworden ist.

    Ein Befund von vorher bleibt auch dann stehen, wenn er jetzt knapp unter der Meldeschwelle liegt.
    """
    out = [dict(f) for f in now]
    for row in rows:
        key = tuple(row[k] for k in ("kind", "phase", "speed"))
        old = next(f for f in before if tuple(f[k] for k in ("kind", "phase", "speed")) == key)
        tried = [s for s in ladder(old) if s in moved]
        if row["state"] == "better" or not tried or old["style"]:
            continue
        known = next((f for f in out if tuple(f[k] for k in ("kind", "phase", "speed")) == key), None)
        if known is None:
            limit = balance.UNDER if row["kind"] == "understeer" else -balance.OVER
            if row["after"] is None or row["after"] < limit:
                continue
            known = {**{k: row[k] for k in ("kind", "phase", "speed", "corners")}, "style": False, "strength": round(row["after"], 2),
                     "sure": "medium" if laps >= SURE_LAPS else "low", "slides": 0}
            out.append(known)
        known["tried"] = tried
    return sorted(out, key=lambda f: (-_WEIGHT[f["sure"]], -f["strength"]))


def tyre_tips(readings: Sequence[dict], values: dict[str, str]) -> list[dict]:
    """Sturz, wenn eine Achse innen viel heißer ist als außen oder außen heißer als innen. Gemessen wird erst in der Box, deshalb nur klare Fälle."""
    out: list[dict] = []
    used = [r["wheels"] for r in readings if r.get("laps", 0) >= TYRE_LAPS][-3:]
    for axle, wheels in (("front", ("LF", "RF")), ("rear", ("LR", "RR"))):
        lever = f"{axle}_camber"
        spread = [w[k]["temps"][2] - w[k]["temps"][0] for w in used for k in wheels if k in w]
        if not spread or lever not in values:
            continue
        inside = mean(spread)
        if inside > HOT_INSIDE or inside < 0:
            out.append({"lever": lever, "way": "+" if inside > 0 else "-", "value": values[lever], "findings": [], "tyres": {"axle": axle, "inside": round(inside)}})
    return out


def tips(found: Sequence[dict], values: dict[str, str]) -> list[dict]:
    """Höchstens MAX_TIPS Schritte, die wichtigsten Befunde zuerst; nie derselbe Hebel in zwei Richtungen.

    Was eher am Fahren liegt, bekommt keinen Vorschlag.
    """
    out: list[dict] = []
    for rank in range(MAX_TIPS):
        for n, f in enumerate(found):
            if f["style"]:
                continue
            usable = [s for s in ladder(f) if s[:-1] in values]
            if rank >= len(usable):
                continue
            lever, way = usable[rank][:-1], usable[rank][-1]
            known = next((t for t in out if t["lever"] == lever), None)
            if known is not None:
                if known["way"] == way and n not in known["findings"]:
                    known["findings"].append(n)
            elif len(out) < MAX_TIPS:
                out.append({"lever": lever, "way": way, "value": values[lever], "findings": [n]})
    return out


def compare(before: dict, after: dict) -> list[dict]:
    """Je Befund von vorher: ist er kleiner geworden? Nur Kurven, die in beiden Auswertungen vorkommen."""
    old, new = ({c["number"]: c for c in r["corners"]} for r in (before, after))
    out = []
    for f in before["findings"]:
        shared = [n for n in f["corners"] if n in old and n in new]
        slid = [sum(1 for s in r["slides"] if s["phase"] == f["phase"] and s["speed"] == f["speed"]) / max(1, r["driven"]) for r in (before, after)]
        if not shared and not f["slides"]:
            continue
        a, b = (mean(abs(side[n]["phases"][f["phase"]]["ratio"]) for n in shared) if shared else None for side in (old, new))
        change = b - a if a is not None and b is not None else 0.0
        if f["slides"] and slid[0] != slid[1]:
            state = "better" if slid[1] < slid[0] * 0.7 else "worse" if slid[1] > slid[0] * 1.3 else "same"
        else:
            state = "better" if change < -NOTICEABLE else "worse" if change > NOTICEABLE else "same"
        out.append({**{k: f[k] for k in ("kind", "phase", "speed", "corners")}, "before": a, "after": b, "state": state})
    return out


class SetupAdvisor:
    """Wertet die Aufzeichnungen aus; gelesene Runden bleiben im Speicher, bis sich ihre Datei ändert."""

    def __init__(self, store: SessionStore) -> None:
        self._store = store
        self._read: OrderedDict[tuple, Channels] = OrderedDict()

    def report(self, session_id: str | None = None, setup: str | None = None, against: str | None = None) -> dict:
        """Ohne Angaben: das zuletzt gefahrene Setup der neuesten Session, verglichen mit dem davor auf dieser Strecke.

        against="none": ohne Vergleich.
        """
        metas = self._combo(session_id)
        if not metas:
            return {"state": "empty", "setups": []}
        combo = {k: metas[0].get(k) for k in ("id", "car", "track", "track_config")}
        groups = self._groups(metas)
        listed = [{"id": sid, "name": g["name"], "laps": len(g["clean"]), "last_used": g["last_used"]} for sid, g in groups.items()]
        chosen = setup if setup in groups else next(iter(groups))
        order = list(groups)
        earlier = [sid for sid in order[order.index(chosen) + 1:] if len(groups[sid]["clean"]) >= MIN_LAPS]
        other = against if against in groups and against != chosen else earlier[0] if against is None and earlier else None
        group = groups[chosen]
        base = {**combo, "setups": listed, "setup": chosen, "against": other, "fixed": group["fixed"], "laps": len(group["clean"]), "min_laps": MIN_LAPS,
                "values": group["values"]}
        if len(group["clean"]) < MIN_LAPS:
            # Gerade erst umgestellt: Bis genug Runden da sind, gelten die Vorschläge zum Setup davor
            before = self.report(session_id, earlier[0]) if setup is None and earlier else {}
            return {**base, "state": "few", **{k: before[k] for k in ("tips", "findings") if k in before}}
        used = [groups[sid] for sid in (chosen, other) if sid is not None and len(groups[sid]["clean"]) >= MIN_LAPS]
        clean = [self._channels(g["clean"][-MAX_LAPS:]) for g in used]
        model = balance.fit([c for part in clean for c in part])  # für beide dasselbe Maß
        best = min((e for g in used for e in g["clean"]), key=lambda e: e[1]["lap_time"])
        corners = detect_corners(self._store.trace(best[0].parent.name, best[1]["number"]), track=metas[0]["track"],
                                 track_length_m=metas[0].get("track_length_m"))
        if model is None or not corners:
            return {**base, "state": "unclear"}
        now = self._judge(group, clean[0], corners, model)
        levers = lever_values(group["values"], group["fixed"])
        out = {**base, "state": "ok", **now, "compare": None}
        if len(used) == 2:
            before = self._judge(used[1], clean[1], corners, model)
            times = [median(e[1]["lap_time"] for e in g["clean"][-MAX_LAPS:]) for g in (used[1], group)]
            out["compare"] = {"rows": compare(before, now), "median_diff": round(times[1] - times[0], 3),
                              "temps": [_temp(used[1]["clean"][-MAX_LAPS:]), _temp(group["clean"][-MAX_LAPS:])]}
            if other in earlier:  # sonst ist das andere Setup das neuere
                same = [sid for sid in earlier if sid == other or groups[sid]["name"] == group["name"]][:MAX_EARLIER]
                moved = [s for sid in same for s in changed_steps(lever_values(groups[sid]["values"], group["fixed"]), levers)]
                out["findings"] = persisting(out["compare"]["rows"], before["findings"], now["findings"], moved, len(clean[0]))
        out["tips"] = with_values([*tips(out["findings"], levers), *tyre_tips(group["tyres"], levers)], group["values"])
        return out

    def _combo(self, session_id: str | None) -> list[dict]:
        """Alle Sessions mit demselben Auto auf derselben Strecke, neueste zuerst."""
        metas = [{**read_session(self._store.base_dir / s["id"]), "id": s["id"]} for s in self._store.list_sessions()]
        driven = [m for m in metas if m.get("setups") and m.get("laps")]
        # Die laufende Session hat anfangs noch keine Runde, Auto und Strecke stehen aber schon fest
        wanted = next((m for m in metas if m["id"] == session_id), None) if session_id else next(iter(driven), None)
        return [m for m in driven if _same_combo(m, wanted)] if wanted else []

    def _groups(self, metas: list[dict]) -> dict[str, dict]:
        """Runden je Setup, die neuesten zuletzt; die Setups selbst in der Reihenfolge der letzten Benutzung."""
        groups: dict[str, dict] = {}
        known: dict[str, list[tuple[Heights, str]]] = {}  # übrige Einstellungen -> Fahrhöhen und Kennung

        def key(values: dict[str, str]) -> str:
            rest, high = setup_id({k: v for k, v in values.items() if not k.endswith(".RideHeight")}), heights(values)
            same = next((sid for other, sid in known.get(rest, []) if _same_heights(high, other)), None)
            if same is None:
                same = setup_id(values)
                known.setdefault(rest, []).append((high, same))
            return same

        for meta in metas:
            folder = self._store.base_dir / meta["id"]
            ids = [key(s["values"]) for s in reversed(meta["setups"])][::-1]
            for lap in reversed(meta["laps"]):
                index = lap.get("setup")
                if index is None or not 0 <= index < len(meta["setups"]) or not (folder / lap["file"]).is_file():
                    continue
                found = meta["setups"][index]
                g = groups.setdefault(ids[index], {
                    "name": found.get("name"), "fixed": bool(found.get("fixed")), "values": found["values"], "last_used": meta.get("started"),
                    "clean": [], "others": [], "tyres": []})
                g["clean" if lap.get("valid") and lap.get("lap_time") else "others"].insert(0, (folder / lap["file"], lap))
            for reading in reversed(meta.get("tyres") or []):
                index = reading.get("setup")
                if index is not None and 0 <= index < len(ids) and ids[index] in groups:
                    groups[ids[index]]["tyres"].insert(0, reading)
        return groups

    def _judge(self, group: dict, clean: list[Channels], corners: list[Corner], model: Fit) -> dict:
        rows = [row for c in corners if (row := balance.corner_view(clean, c, model)) is not None]
        others = group["others"][-MAX_OTHERS:]
        slid = [s for (_, lap), c in zip([*group["clean"][-MAX_LAPS:], *others], [*clean, *self._channels(others)])
                for s in balance.slides(c, lap["number"])]
        where = {}
        for i, s in enumerate(slid):
            corner = next((c for c in corners if c.start_pct <= s.pct < c.end_pct), None)
            known = next((r for r in rows if corner is not None and r["number"] == corner.number), None)
            where[i] = {"number": corner.number if corner else None, "kmh": known["kmh"] if known else s.kmh}
        share = balance.abs_share(clean)
        return {
            "corners": rows, "driven": len(clean) + len(others), "yaw": all(c.slip is not None for c in clean),
            "findings": findings(rows, slid, where, len(clean)), "abs": round(share, 2) if share is not None else None,
            "abs_much": share is not None and share > ABS_MUCH,
            "slides": [{"lap": s.lap, "corner": where[i]["number"], "kmh": round(s.kmh), "angle": round(s.angle), "spin": s.spin, "phase": s.phase,
                        "speed": balance.speed_class(float(where[i]["kmh"] or 0)), "throttle": round(s.throttle, 2), "brake": round(s.brake, 2)} for i, s in enumerate(slid)],
        }

    def _channels(self, entries: Sequence[Entry]) -> list[Channels]:
        out = []
        for file, _ in entries:
            stat = file.stat()
            key = (str(file), stat.st_mtime_ns, stat.st_size)
            if key not in self._read:
                self._read[key] = balance.read(file)
            self._read.move_to_end(key)
            out.append(self._read[key])
        while len(self._read) > KEEP:
            self._read.popitem(last=False)
        return out


def _temp(entries: Sequence[Entry]) -> float | None:
    temps = [lap["track_temp"] for _, lap in entries if lap.get("track_temp") is not None]
    return round(median(temps), 1) if temps else None
