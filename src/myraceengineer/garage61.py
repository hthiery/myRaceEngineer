"""Anbindung an Garage 61 (https://garage61.net/developer).

- Zugang über einen persönlichen Token (Header `Authorization: Bearer …`).
- Runden suchen (`GET /laps`) und Telemetrie als CSV laden (`GET /laps/{id}/csv`).
  Beides braucht die Berechtigung `driving_data`; fremde Telemetrie zusätzlich einen Pro-Plan.
- Standardmäßig sieht eine Anwendung nur eigene Runden und die von Teamkollegen.

Die Spalten der Telemetrie-CSV sind nicht dokumentiert. Der Import erkennt daher übliche
Namen (iRacing-Kanalnamen und Varianten) und rechnet Einheiten um, wo das eindeutig ist.
"""

from __future__ import annotations

import csv
import http.client
import io
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from myraceengineer.conditions import Conditions, fairest
from myraceengineer.files import write_text
from myraceengineer.laps import Lap
from myraceengineer.telemetry.models import TelemetrySample

DEFAULT_BASE_URL = "https://garage61.net/api/v1"
USER_AGENT = "myRaceEngineer/0.1 (+https://garage61.net/developer)"
MAX_AUTO_RETRY_WAIT = 10.0  # s; längere Wartezeiten werden als Fehler gemeldet


class Garage61Error(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Garage61Client:
    def __init__(self, token: str, base_url: str = DEFAULT_BASE_URL, timeout: float = 20.0) -> None:
        if not token:
            raise Garage61Error("Kein Garage61-Token eingetragen", code="no_token")
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    # --- HTTP --------------------------------------------------------------------

    def _request(self, path: str, params: dict | None = None, accept: str = "application/json") -> bytes:
        query = ""
        if params:
            clean = {}
            for k, v in params.items():
                if v is None:
                    continue
                if isinstance(v, (list, tuple)):
                    v = ",".join(str(x) for x in v)
                elif isinstance(v, bool):
                    v = "true" if v else "false"
                clean[k] = v
            query = "?" + urllib.parse.urlencode(clean)
        url = f"{self.base_url}{path}{query}"
        for attempt in range(2):
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": accept,
                "User-Agent": USER_AGENT,
            })
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as res:
                    return res.read()
            except urllib.error.HTTPError as exc:
                body = exc.read()
                message, code, retry = _error_details(exc, body)
                if exc.code == 429 and attempt == 0 and retry is not None and retry <= MAX_AUTO_RETRY_WAIT:
                    time.sleep(retry)
                    continue
                raise Garage61Error(_friendly(exc.code, message, retry), status=exc.code, code=code) from None
            except urllib.error.URLError as exc:
                raise Garage61Error(f"Garage61 nicht erreichbar: {exc.reason}", code="network") from None
            except (OSError, http.client.HTTPException):  # Zeit abgelaufen oder mitten in der Antwort abgebrochen
                raise Garage61Error("Garage61 antwortet nicht", code="network") from None
        raise Garage61Error("Garage61: zu viele Anfragen", status=429, code="rate_limited")

    def _json(self, path: str, params: dict | None = None):
        try:
            return json.loads(self._request(path, params).decode("utf-8"))
        except ValueError:  # z. B. die Anmeldeseite eines WLANs
            raise Garage61Error("Unverständliche Antwort von Garage61", code="bad_json") from None

    # --- Endpunkte --------------------------------------------------------------

    def me(self) -> dict:
        return self._json("/me")

    def cars(self) -> list[dict]:
        return self._json("/cars").get("items", [])

    def tracks(self) -> list[dict]:
        return self._json("/tracks").get("items", [])

    def team(self, slug: str) -> dict:
        _check_id(slug)
        return self._json(f"/teams/{slug}")

    def find_laps(self, **params) -> dict:
        return self._json("/laps", params)

    def lap_csv(self, lap_id: str) -> str:
        _check_id(lap_id)
        return self._request(f"/laps/{lap_id}/csv", accept="text/csv").decode("utf-8-sig")


def _check_id(lap_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(lap_id)):
        raise Garage61Error("Ungültige Runden-ID", code="bad_id")


def _error_details(exc: urllib.error.HTTPError, body: bytes) -> tuple[str, str | None, float | None]:
    message, code, retry = "", None, None
    try:
        data = json.loads(body.decode("utf-8"))
        message = data.get("message", "")
        code = data.get("code")
        retry = (data.get("details") or {}).get("retryAfterSeconds")
    except (ValueError, AttributeError):
        pass
    header = exc.headers.get("Retry-After") if exc.headers else None
    if retry is None and header:
        try:
            retry = float(header)
        except ValueError:
            pass
    return message, code, float(retry) if retry is not None else None


def _friendly(status: int, message: str, retry: float | None) -> str:
    if status == 401:
        return "Garage61-Token ungültig oder abgelaufen"
    if status == 403:
        return ("Keine Berechtigung bei Garage61 (driving_data freigeschaltet und zugestimmt? "
                "Für fremde Telemetrie ist ein Pro-Plan nötig)")
    if status == 404:
        return "Bei Garage61 nicht gefunden"
    if status == 429:
        return f"Garage61-Anfragelimit erreicht, bitte {int(retry or 60)} s warten"
    return f"Garage61-Fehler {status}: {message or 'unbekannt'}"


# --- Telemetrie-CSV → Lap ------------------------------------------------------------

_COLUMNS = {
    "pct": ["lapdistpct", "lapdistancepct", "distancepct", "distpct", "lappct", "trackpct", "pct"],
    "dist": ["lapdist", "lapdistance", "distance", "dist"],
    "time": ["sessiontime", "time", "laptime", "lapcurrentlaptime", "elapsed", "t"],
    "speed": ["speed", "speedms", "velocity", "vel"],
    "speed_kmh": ["speedkmh", "speedkph"],
    "throttle": ["throttle", "throttleraw"],
    "brake": ["brake", "brakeraw"],
    "clutch": ["clutch"],
    "steering": ["steeringwheelangle", "steering", "steer", "steeringangle"],
    "gear": ["gear"],
    "rpm": ["rpm", "enginerpm"],
    "lat_accel": ["lataccel", "latacc", "lateralacceleration", "glat"],
    "long_accel": ["longaccel", "longacc", "longitudinalacceleration", "glong"],
    "position_type": ["positiontype"],
    "latitude": ["lat", "latitude"],
    "longitude": ["lon", "long", "longitude"],
}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower().split("(")[0])


def _find_columns(header: Sequence[str]) -> dict[str, str]:
    normalized = {_norm(h): h for h in header}
    found = {}
    for key, candidates in _COLUMNS.items():
        for c in candidates:
            if c in normalized:
                found[key] = normalized[c]
                break
    return found


def _num(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


SAMPLE_RATES = (60, 30, 20, 15, 10)  # Hz; iRacing liefert 60


def sample_rate(count: int, lap_time: float, tolerance: float) -> int | None:
    """Übliche feste Abtastrate, bei der `count` Messpunkte diese Rundenzeit ergeben."""
    return next((r for r in SAMPLE_RATES if abs(count / r - lap_time) <= tolerance * lap_time), None)


def _trim_wrap(rows: list[dict], pct_name: str) -> list[dict]:
    """Einzelne Samples vor bzw. nach der Ziellinie abschneiden, die noch zur Nachbarrunde gehören."""
    pct = [_num(r.get(pct_name)) for r in rows]
    half = max(pct) / 2
    wraps = [i for i in range(1, len(pct)) if pct[i - 1] - pct[i] > half]
    start = max((i for i in wraps if i <= len(rows) * 0.1), default=0)
    end = min((i for i in wraps if i >= len(rows) * 0.9), default=len(rows))
    return rows[start:end]


def parse_lap_csv(text: str, lap_time: float, lap_number: int = 0, track_length_m: float | None = None) -> Lap:
    """Wandelt eine Garage61-Telemetrie-CSV in eine gültige Lap um.

    Fehlt eine Zeitspalte, wird die Zeit aus Geschwindigkeit und Distanz integriert und auf
    die bekannte Rundenzeit skaliert.
    """
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise Garage61Error("Leere Telemetrie-CSV", code="bad_csv")
    cols = _find_columns(reader.fieldnames)
    if not {"speed", "speed_kmh"} & cols.keys() or ("pct" not in cols and "dist" not in cols):
        raise Garage61Error(
            "Unbekanntes CSV-Format (Spalten: " + ", ".join(reader.fieldnames[:20]) + ")", code="bad_csv"
        )
    rows = list(reader)
    if len(rows) < 10:
        raise Garage61Error("Zu wenig Telemetrie-Daten", code="bad_csv")

    def col(key: str, default: float = 0.0) -> list[float]:
        name = cols.get(key)
        return [_num(r.get(name), default) if name else default for r in rows]

    if "pct" in cols:
        rows = _trim_wrap(rows, cols["pct"])
    speed = col("speed") if "speed" in cols else [v / 3.6 for v in col("speed_kmh")]
    if max(speed) > 120:  # offenbar km/h statt m/s
        speed = [v / 3.6 for v in speed]

    if "pct" in cols:
        pct = col("pct")
        if max(pct) > 1.5:  # Prozent statt Anteil
            pct = [p / 100 for p in pct]
    else:
        dist = col("dist")
        total = track_length_m or max(dist)
        if total <= 0:
            raise Garage61Error("Die Telemetrie enthält keine gefahrene Strecke", code="bad_csv")
        pct = [d / total for d in dist]

    throttle = col("throttle")
    brake = col("brake")
    clutch = col("clutch", 1.0)
    for series in (throttle, brake, clutch):
        if max(series) > 1.5:
            series[:] = [v / 100 for v in series]
    steering = col("steering")
    if max(abs(v) for v in steering) > 12:  # Grad statt rad
        steering = [v * 3.141592653589793 / 180 for v in steering]
    gear = col("gear")
    rpm = col("rpm")
    lat = col("lat_accel")
    lon = col("long_accel")
    pos_type = col("position_type", 3.0)

    times = None
    if "time" in cols:
        t = col("time")
        # Nur eine echte, laufende Zeitspalte verwenden (nicht z. B. eine konstante Rundenzeit)
        if all(b >= a for a, b in zip(t, t[1:])) and abs((t[-1] - t[0]) - lap_time) <= 0.05 * lap_time:
            times = [x - t[0] for x in t]
    rate = sample_rate(len(rows), lap_time, 0.004) if times is None else None
    if rate is not None:
        # Gleichmäßig abgetastet: genauer als aus der Geschwindigkeit, weil die Ideallinie
        # nicht so lang ist wie die Strecke
        rest = max(0.0, lap_time - (len(rows) - 1) / rate)
        gap = pct[0] + max(0.0, 1.0 - pct[-1])
        first = rest * pct[0] / gap if gap > 0 else 0.0
        times = [first + i / rate for i in range(len(rows))]
    elif times is None:
        times = [0.0]
        for i in range(1, len(rows)):
            dp = max(0.0, pct[i] - pct[i - 1])
            v = max(1.0, (speed[i] + speed[i - 1]) / 2)
            times.append(times[-1] + dp / v)
        scale = lap_time / times[-1] if times[-1] > 0 else 1.0
        times = [x * scale for x in times]

    samples = [
        TelemetrySample(
            session_time=times[i],
            lap=lap_number,
            lap_dist_pct=min(max(pct[i], 0.0), 1.0),
            speed=speed[i],
            throttle=throttle[i],
            brake=brake[i],
            clutch=clutch[i],
            steering=steering[i],
            gear=int(gear[i]),
            rpm=rpm[i],
            lat_accel=lat[i],
            long_accel=lon[i],
            on_pit_road=pos_type[i] in (1.0, 2.0),
        )
        for i in range(len(rows))
    ]
    lap = Lap(number=lap_number, samples=samples, start_time=0.0, lap_time=lap_time, complete=True)
    if {"latitude", "longitude"} <= cols.keys():
        line = [fix for fix in zip(pct, col("latitude"), col("longitude")) if fix[1] or fix[2]]
        lap.line = [fix for i, fix in enumerate(line) if i == 0 or fix[0] > line[i - 1][0]] or None
    return lap


# --- Hilfen für Zuordnung und Anzeige ------------------------------------------------

def lap_conditions(entry: dict) -> Conditions:
    """Aus einem Eintrag von reference_laps(). Trockene Runden haben dort die Nässe 0."""
    wetness = entry.get("wetness")
    return Conditions(entry.get("track_temp"), entry.get("fuel_level"), None if wetness is None else wetness > 0)


def driver_name(item: dict) -> str:
    d = item.get("driver") or {}
    if not isinstance(d, dict):
        return ""
    name = " ".join(p for p in (d.get("firstName"), d.get("lastName")) if p)
    return d.get("nickName") or name or d.get("slug") or ""


def _same(a: str | None, b: str | None) -> bool:
    return bool(a and b and re.sub(r"\W", "", a.lower()) == re.sub(r"\W", "", b.lower()))


def match_id(items: list[dict], platform_id: int | None, name: str | None, variant: str | None = None) -> int | None:
    """Garage61-ID zu einem iRacing-Auto oder einer iRacing-Strecke finden."""
    iracing = [i for i in items if str(i.get("platform", "")).lower() == "iracing"] or items
    if platform_id is not None:
        for i in iracing:
            if str(i.get("platform_id")) == str(platform_id):
                return i.get("id")
    if name:
        candidates = [i for i in iracing if _same(i.get("name"), name)]
        if variant:
            exact = [i for i in candidates if _same(i.get("variant"), variant)]
            candidates = exact or candidates
        if candidates:
            return candidates[0].get("id")
    return None


class Garage61Service:
    """Komfortschicht: Zuordnung, Caching und Laden von Referenzrunden."""

    CONTENT_TTL = 24 * 3600

    def __init__(self, token_getter, cache_dir: Path | None = None, base_url: str = DEFAULT_BASE_URL,
                 imports=None) -> None:
        self._token_getter = token_getter
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.base_url = base_url
        self.imports = imports  # ImportStore mit heruntergeladenen Runden (ohne Token nutzbar)
        self._content: dict[str, tuple[float, list[dict]]] = {}
        self._status: tuple[float, str, dict] | None = None
        self._drivers: tuple[float, str, dict] | None = None

    def client(self) -> Garage61Client:
        return Garage61Client(self._token_getter(), base_url=self.base_url)

    @property
    def configured(self) -> bool:
        return bool(self._token_getter())

    @property
    def has_imports(self) -> bool:
        return self.imports is not None and bool(self.imports.list())

    def status(self, force: bool = False) -> dict:
        token = self._token_getter()
        if not token:
            return {"configured": False}
        if not force and self._status and self._status[1] == token and time.time() - self._status[0] < 300:
            return self._status[2]
        try:
            me = self.client().me()
            perms = me.get("apiPermissions", [])
            result = {
                "configured": True,
                "ok": True,
                "user": " ".join(p for p in (me.get("firstName"), me.get("lastName")) if p) or me.get("slug"),
                "plan": me.get("subscriptionPlan"),
                "permissions": perms,
                "driving_data": "driving_data" in perms,
                "teams": [
                    {"slug": t.get("slug"), "name": t.get("name") or t.get("slug")}
                    for t in me.get("teams") or [] if isinstance(t, dict) and t.get("slug")
                ],
            }
        except Garage61Error as exc:
            result = {"configured": True, "ok": False, "error": str(exc)}
        self._status = (time.time(), token, result)
        return result

    def team_drivers(self) -> dict:
        """Die anderen Fahrer aus allen eigenen Teams mit ihren iRacing-Konten, für die Freundesliste."""
        token = self._token_getter()
        if self._drivers and self._drivers[1] == token and time.time() - self._drivers[0] < 300:
            return self._drivers[2]
        client = self.client()
        me = client.me()
        drivers: dict = {}
        hidden: list[str] = []
        for t in me.get("teams") or []:
            if not isinstance(t, dict) or not t.get("slug"):
                continue
            name, members = t.get("name") or t["slug"], client.team(t["slug"]).get("members")
            if members is None:  # das Team zeigt seine Mitglieder nur den Besitzern
                hidden.append(name)
                continue
            for m in members:
                if not isinstance(m, dict) or not m.get("slug") or m["slug"] == me.get("slug"):
                    continue
                entry = drivers.setdefault(m["slug"], {
                    "slug": m["slug"], "name": driver_name({"driver": m}), "teams": [],
                    "accounts": [{"id": int(a["id"]), "name": a.get("name") or ""} for a in m.get("accounts") or []
                                 if a.get("platform") == "iracing" and str(a.get("id")).isdecimal()]})
                entry["teams"].append(name)
        result = {"drivers": sorted(drivers.values(), key=lambda d: d["name"].casefold()), "hidden_teams": hidden}
        self._drivers = (time.time(), token, result)
        return result

    def _cached_content(self, kind: str) -> list[dict]:
        hit = self._content.get(kind)
        if hit and time.time() - hit[0] < self.CONTENT_TTL:
            return hit[1]
        client = self.client()
        items = client.cars() if kind == "cars" else client.tracks()
        self._content[kind] = (time.time(), items)
        return items

    def resolve(self, meta: dict) -> tuple[int | None, int | None]:
        car = match_id(self._cached_content("cars"), meta.get("car_id"), meta.get("car"))
        track = match_id(
            self._cached_content("tracks"), meta.get("track_id"), meta.get("track"), meta.get("track_config")
        )
        return car, track

    def reference_laps(self, meta: dict, drivers: str = "visible", limit: int = 25, team: str = "") -> dict:
        """Schnellste Runden für Auto/Strecke aus `meta` (session.json oder SessionInfo-Felder).

        drivers: "me" = nur eigene, "team" = Teamkollegen aus `team` (Slug), "visible" = alles Sichtbare.
        """
        car, track = self.resolve(meta)
        if car is None or track is None:
            missing = [n for n, v in (("Auto", car), ("Strecke", track)) if v is None]
            raise Garage61Error(f"{' und '.join(missing)} bei Garage61 nicht gefunden", code="no_match")
        params = {"cars": [car], "tracks": [track], "group": "driver", "limit": 200}
        if drivers == "me":
            params["drivers"] = ["me"]
        elif drivers == "team" and team:
            params["teams"] = [team]
        data = self.client().find_laps(**params)
        items = [i for i in data.get("items", []) if i.get("lapTime") and not i.get("incomplete")]
        items.sort(key=lambda i: i["lapTime"])
        laps = [
            {
                "id": i.get("id"),
                "lap_time": i.get("lapTime"),
                "driver": driver_name(i),
                "slug": (i.get("driver") or {}).get("slug"),
                "date": i.get("startTime"),
                "telemetry": bool(i.get("canViewTelemetry")),
                "clean": bool(i.get("clean")),
                "driver_rating": i.get("driverRating"),
                "track_temp": i.get("trackTemp"), "fuel_level": i.get("fuelLevel"), "wetness": i.get("trackWetness"),
            }
            for i in items[:limit]
        ]
        return {"car_id": car, "track_id": track, "total": data.get("total", len(items)), "laps": laps}

    def best_times(self, meta: dict, slugs: list[str]) -> dict[str, float]:
        """Bestzeiten dieser Fahrer (Garage61-Kennung) mit Auto/Strecke aus `meta`, die schnellste zuerst.

        Garage61 lehnt Kennungen als Fahrerfilter ab, liefert aber je Fahrer die schnellste Runde.
        """
        best: dict[str, float] = {}
        for lap in self.reference_laps(meta, limit=200)["laps"]:
            if lap["slug"] in slugs:
                best.setdefault(lap["slug"], lap["lap_time"])
        return best

    def conditions(self, entry: dict, meta: dict) -> Conditions:
        """Bedingungen einer gewählten oder importierten Runde: Garage61 nennt sie in der Liste, nicht in der Datei. Unbekannt ist kein Fehler."""
        if "track_temp" not in entry and self.configured:
            named = re.search(r"(?<![0-9A-Z])[0-9A-HJKMNP-TV-Z]{26}(?![0-9A-Z])", f"{entry.get('filename') or ''} {entry['id']}")
            try:
                entry = next((x for x in self.reference_laps(meta, limit=200)["laps"] if named and x["id"] == named[0]), entry)
            except Garage61Error:
                pass
        return lap_conditions(entry)

    def chosen_reference(self, meta: dict, g61: dict, now: Conditions | None = None) -> tuple[dict, Lap] | None:
        """Referenz nach Einstellungen: fest gewählte Runde (wenn Auto/Strecke passen), sonst die schnellste.

        now: Bedingungen von jetzt; dann statt der schnellsten die, die dazu am besten passt.
        """
        if self.imports is not None:
            from myraceengineer.imports import other_car  # imports.py braucht selbst dieses Modul

            matching = self.imports.list(meta)
            chosen = next((e for e in matching if e["id"] == g61.get("lap_id")), None)
            if chosen is None and matching and not self.configured:
                # ohne Token: schnellste importierte Runde, solche mit dem eigenen Auto zuerst
                chosen = min(matching, key=lambda e: (other_car(e, meta), e["lap_time"]))
            if chosen is not None:
                return chosen, self.imports.load(chosen["id"])
            if not self.configured:
                return None
        if g61.get("lap_id") and not str(g61["lap_id"]).startswith("import-"):
            car, track = self.resolve(meta)
            if (car, track) == (g61.get("lap_car"), g61.get("lap_track")):
                entry = {"id": g61["lap_id"], "lap_time": g61["lap_time"], "driver": g61.get("lap_driver", "")}
                return entry, self.load_lap(g61["lap_id"], g61["lap_time"], meta.get("track_length_m"))
        return self.fastest_reference(meta, drivers=g61.get("drivers", "visible"), team=g61.get("team", ""), now=now)

    def load_lap(self, lap_id: str, lap_time: float, track_length_m: float | None = None) -> Lap:
        """Telemetrie einer Garage61-Runde laden (mit Festplatten-Cache) oder eine importierte Runde."""
        if self.imports is not None and str(lap_id).startswith("import-"):
            return self.imports.load(lap_id)
        _check_id(lap_id)
        cache = self.cache_dir / f"{lap_id}.csv" if self.cache_dir else None
        if cache and cache.is_file():
            try:
                return parse_lap_csv(cache.read_text(encoding="utf-8"), lap_time=lap_time, track_length_m=track_length_m)
            except (Garage61Error, OSError, ValueError):
                pass  # unvollständig gespeichert: neu laden
        text = self.client().lap_csv(lap_id)
        lap = parse_lap_csv(text, lap_time=lap_time, track_length_m=track_length_m)
        if cache:  # erst jetzt: eine unbrauchbare Antwort bliebe sonst für immer
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                write_text(cache, text)
            except OSError as exc:
                print(f"Garage61-Runde nicht zwischengespeichert: {exc}")
        return lap

    def fastest_reference(self, meta: dict, drivers: str = "visible", team: str = "", now: Conditions | None = None) -> tuple[dict, Lap] | None:
        """Schnellste Runde mit sichtbarer Telemetrie laden, oder None; mit now die fairste, siehe conditions.fairest()."""
        result = self.reference_laps(meta, drivers=drivers, limit=50, team=team)
        visible = [e for e in result["laps"] if e["telemetry"]]
        entry = fairest(visible, now, lambda e: (e["lap_time"], lap_conditions(e))) if now is not None else next(iter(visible), None)
        return (entry, self.load_lap(entry["id"], entry["lap_time"], meta.get("track_length_m"))) if entry is not None else None
