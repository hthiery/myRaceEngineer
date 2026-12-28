"""Renndaten und Stintplan im Team teilen, über einen eigenen MQTT-Broker (z. B. EMQX Cloud Serverless, HiveMQ Cloud).

Wer fährt, sendet einmal pro Sekunde, was iRacing nur ihm verrät: Tank, Verbrauch, Schäden, Incidents, Boxenstopp. Wer wartet, sieht es in
der Warteansicht. Nichts davon bleibt auf dem Broker liegen. Alle paar Sekunden meldet sich außerdem jede App mit ihrem Namen,
damit man sieht, wer verbunden ist. Themen: myraceengineer/1/<Team>/car und .../here.

Der Stintplan liegt unter .../plan auf dem Broker (retained), damit ihn auch bekommt, wer sich später verbindet. Es gilt die
neueste Änderung. Wer neu ins Team kommt, übernimmt dessen Plan; der eigene wird vorher als Datei gesichert.

Unter .../say kommen Nachrichten an, zum Beispiel aus der Handy-App: an den, der gerade fährt ("driver"), an alle ("all") oder an
einzelne Apps (Liste ihrer Kennungen). Der Fahrer hört sie. .../got sagt dem Absender, bei wem sie angekommen ist.

Was ankommt, stammt von anderen Rechnern: clean() lässt nur bekannte Felder mit brauchbaren Werten durch. Fällt die Verbindung
aus, läuft alles andere weiter. Das Paket paho-mqtt wird erst beim Einschalten geladen.
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import ssl
import sys
import threading
import time
import unicodedata
import uuid
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import Any

from myraceengineer import stintfile
from myraceengineer.files import write_text
from myraceengineer.settings import SettingsStore
from myraceengineer.watchers.pitstop import EXTRAS, STATES, TYRES

VERSION = 1  # der Nachrichten; steht auch im Thema, damit sich verschiedene Stände nicht missverstehen
SEND_S = 1.0
HERE_S = 15.0  # so oft meldet sich jede App
GONE_S = 40.0  # so lange gilt sie danach als verbunden, falls niemand ihr Ende meldet
DRIVES_S = 5.0  # so lange nach den letzten Renndaten gilt jemand als Fahrer
LOST_S = 120.0  # ältere Renndaten werden nicht mehr gezeigt
MAX_BYTES = 4096
MAX_PLAN_BYTES = 65536
PLAN_WAIT_S = 2.0  # so lange nach dem Verbinden auf den Plan des Teams warten, bevor der eigene gesendet wird
KEPT = "stintplan.vorher.json"
MAX_PEERS = 50
MAX_TEXT = 200  # Zeichen einer Nachricht
HINTS = ("box", "stay_out", "save_fuel", "push", "swap")  # feste Nachrichten, angesagt in der Sprache des Empfängers
LOCAL = ("localhost", "127.0.0.1", "::1")
DAMAGE = ("repair", "repair_opt", "oil_pressure", "water", "oil", "fuel_pressure")

_FUEL = ("level", "per_lap", "laps_left", "laps_to_go", "to_add")


def _number(value: object, top: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= top:
        return None
    return value


def _text(value: object) -> str:
    return value.strip()[:60] if isinstance(value, str) and value.isprintable() else ""


def _parse(payload: bytes, top: int = MAX_BYTES) -> dict:
    if len(payload) > top:
        return {}
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def clean(data: dict) -> dict | None:
    """Renndaten eines Teamkollegen, nur mit bekannten Feldern und brauchbaren Werten; None, wenn der Fahrer fehlt."""
    driver, driver_id = _text(data.get("driver")), int(_number(data.get("driver_id"), 10**9) or 0)
    if not driver and not driver_id:
        return None
    fuel, incidents, damage, events = (data.get(k) for k in ("fuel", "incidents", "damage", "events"))
    level = _number(fuel.get("level"), 1000) if isinstance(fuel, dict) else None
    count = _number(incidents.get("count"), 10000) if isinstance(incidents, dict) else None
    return {
        "driver": driver, "driver_id": driver_id,
        "events": [int(e) for e in events[:10] if _number(e, 10**12)] if isinstance(events, list) else [],
        "fuel": {k: _number(fuel.get(k), 10000) for k in _FUEL} if isinstance(fuel, dict) and level is not None else None,
        "damage": [k for k in DAMAGE if k in damage] if isinstance(damage, list) else None,
        "incidents": {"count": int(count), "limit": int(_number(incidents.get("limit"), 10000) or 0) or None}
        if isinstance(incidents, dict) and count is not None else None,
        "stop": _clean_stop(data.get("stop")),
    }


def message_for(data: dict, me: str, driving: bool) -> tuple[str, str, str, str] | None:
    """Nachricht als (Kennung, Absender, Text, Hinweis aus HINTS oder leer); None, wenn sie nicht für diese App (me) oder unbrauchbar ist."""
    to, msg, text, hint = data.get("to"), _text(data.get("msg")), data.get("text"), data.get("hint")
    text = " ".join("".join(c if c.isprintable() else " " for c in text[:MAX_TEXT]).split()) if isinstance(text, str) else ""  # Emojis enthalten Unsichtbares
    hint = hint if isinstance(hint, str) and hint in HINTS else ""
    if not msg or not (text or hint) or not (to == "all" or to == "driver" and driving or isinstance(to, list) and me in to[:MAX_PEERS]):
        return None
    return msg, _text(data.get("name")), text, hint


def _clean_stop(stop: object) -> dict | None:
    """Laufender oder letzter Boxenstopp, siehe PitStop.view; None, wenn er fehlt oder unbrauchbar ist."""
    if not isinstance(stop, dict) or stop.get("state") not in STATES or (lap := _number(stop.get("lap"), 10000)) is None:
        return None
    tyres, fuel, extras = ({} if not isinstance(x, dict) else x for x in (stop.get("tyres"), stop.get("fuel"), stop.get("extras")))
    return {
        "state": stop["state"], "lap": int(lap),
        **{k: _number(stop.get(k), 100000) for k in ("seconds", "remaining")},
        "tyres": {k: tyres[k] is True for k in TYRES if k in tyres},
        "fuel": {"amount": _number(fuel.get("amount"), 1000), "added": _number(fuel.get("added"), 1000) or 0, "done": fuel.get("done") is True} if fuel else None,
        "extras": {k: extras[k] is True for k in EXTRAS if k in extras},
        **{k: _number(stop.get(k), 100000) or 0 for k in ("repair", "repair_opt")},
        "repaired": stop.get("repaired") is True,
    }


def _same(a: str, b: str) -> bool:
    return bool(a and b) and " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def fits(car: dict, driver: str | None, driver_id: int | None, events: list[int]) -> bool:
    """Gehören die Daten zu dem, der laut iRacing gerade in deinem Auto sitzt? Sonst fährt der Kollege woanders."""
    if car["events"] and events and not set(car["events"]) & set(events):
        return False
    if car["driver_id"] and driver_id:
        return car["driver_id"] == driver_id
    return _same(car["driver"], driver or "")


def _utc_offset() -> int:
    """Abstand der Ortszeit zu UTC in Minuten."""
    offset = datetime.now().astimezone().utcoffset()
    return round(offset.total_seconds() / 60) if offset else 0


def _shifted(clock: str, minutes: int) -> str:
    """HH:MM in einer anderen Zeitzone."""
    if not clock:
        return ""
    total = (int(clock[:2]) * 60 + int(clock[3:]) + minutes) % 1440
    return f"{total // 60:02}:{total % 60:02}"


def slug(name: str) -> str:
    """So steht ein Team im Thema auf dem Broker; wie teamSlug() in app.js."""
    name = name.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        name = name.replace(a, b)
    plain = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9_-]+", "-", plain).strip("-")[:40]


def installed() -> bool:
    return importlib.util.find_spec("paho") is not None


def _reason(exc: BaseException | None) -> str:
    """Warum es nicht geklappt hat: "dns", "tls", "refused" oder "network"."""
    if isinstance(exc, ssl.SSLError):
        return "tls"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    return "dns" if isinstance(exc, OSError) and type(exc).__name__ in ("gaierror", "herror") else "network"


class TeamLink:
    """Eine Verbindung zum Broker, solange es eingeschaltet ist; paho verbindet nach einem Ausfall selbst neu.

    own() liefert die eigenen Renndaten oder None, wenn du nicht fährst; me() deinen Namen für die anderen.
    hear(Absender, Text, Hinweis, fährt selbst) gibt eine Nachricht weiter und liefert "spoken", "shown" oder None (niemand da)."""

    def __init__(self, store: SettingsStore, own: Callable[[], dict | None], me: Callable[[], str],
                 hear: Callable[[str, str, str, bool], str | None] = lambda *_: None) -> None:
        self._store, self._own, self._me, self._hear = store, own, me, hear
        self._id = uuid.uuid4().hex[:12]  # neu bei jedem Start: zwei Rechner mit derselben Kennung würfen sich gegenseitig hinaus
        self._lock = threading.Lock()
        self._client: Any = None
        self._stop: threading.Event | None = None
        self._state, self._error = "off", ""
        self._peers: dict[str, tuple[str, float]] = {}  # Kennung -> Name, zuletzt gehört (monotonic)
        self._driving: dict[str, float] = {}  # Kennung -> letzte Renndaten (monotonic)
        self._car: tuple[dict, float] | None = None
        self._sent: float | None = None
        self._bye: tuple[str, str] | None = None  # Thema und Abmeldung; reißt die Verbindung ab, sendet sie der Broker
        self._plan_seen = 0  # neuester Plan des Teams seit dem Verbinden, wie "changed"
        self._plan_due: float | None = None  # dann den eigenen senden, falls er neuer ist (monotonic)
        self._heard: deque[str] = deque(maxlen=50)  # Nachrichten, die schon da waren
        self._kept = ""  # Datei mit dem ersetzten eigenen Plan
        store.subscribe(self._on_settings)
        self._start()

    # --- Zustand ---

    def status(self) -> dict:
        """state: off, no_package, setup, connecting, ok, denied, no_rights oder error (mit error = dns, tls, refused, network)."""
        now, cfg = time.monotonic(), self._store.get()
        plan, name = cfg["stints"], cfg["team"]["name"]
        team = next((x for x in cfg["friends"]["teams"] if slug(x) == name), name)  # so, wie er in der Freundesliste steht
        with self._lock:
            peers = [{"name": name, "driving": now - self._driving.get(k, -math.inf) < DRIVES_S}
                     for k, (name, seen) in self._peers.items() if now - seen < GONE_S]
            peers.sort(key=lambda p: str(p["name"]).casefold())
            return {"team": team, "state": self._state, "error": self._error, "peers": peers if self._state == "ok" else [],
                    "me": self._me(), "sending": self._state == "ok" and self._sent is not None and now - self._sent < 3 * SEND_S,
                    "plan": {"changed": plan["changed"], "by": plan["changed_by"], "kept": self._kept}}

    def car(self, driver: str | None, driver_id: int | None, events: list[int]) -> dict | None:
        """Neueste Renndaten dieses Fahrers mit ihrem Alter in s; None ohne passende."""
        with self._lock:
            latest = self._car
        if latest is None or (age := time.monotonic() - latest[1]) > LOST_S or not fits(latest[0], driver, driver_id, events):
            return None
        return {**{k: latest[0][k] for k in ("fuel", "damage", "incidents", "stop")}, "age": round(age)}

    # --- Verbindung ---

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["team"] != new["team"]:
            self._halt()
            self._start()
        elif old["stints"]["changed"] != new["stints"]["changed"]:
            with self._lock:
                self._plan_due = max(self._plan_due or 0.0, time.monotonic())

    # --- Stintplan ---

    def _plan_message(self) -> dict | None:
        """Der eigene Plan, falls das Team ihn noch nicht hat."""
        cfg = self._store.get()
        mine, team = cfg["stints"], cfg["team"]["name"]
        if not stintfile.has_plan(mine) or self._plan_seen and (mine["team"] != team or mine["changed"] <= self._plan_seen):  # ohne Plan im Team gilt deiner
            return None
        changed = mine["changed"] or stintfile.stamp(mine)
        if (changed, team) != (mine["changed"], mine["team"]):
            self._store.update({"stints": {"changed": changed, "team": team}})
        self._plan_seen = changed
        return {"changed": changed, "by": mine["changed_by"] or self._me(), "utc_offset": _utc_offset(), "plan": stintfile.pack(mine)}

    def _take_plan(self, data: dict) -> None:
        """Plan aus dem Team übernehmen, wenn er neuer ist oder der eigene nicht aus diesem Team stammt."""
        changed, cfg = int(_number(data.get("changed"), 10**14) or 0), self._store.get()
        if not changed:
            return
        self._plan_seen = max(self._plan_seen, changed)
        mine, team = cfg["stints"], cfg["team"]["name"]
        if mine["team"] == team and changed <= mine["changed"]:
            return
        new = stintfile.unpack(json.dumps(data.get("plan")), cfg)
        offset = data.get("utc_offset")
        if isinstance(offset, int) and abs(offset) <= 14 * 60:
            new["start_time"] = _shifted(new["start_time"], _utc_offset() - offset)
        had = stintfile.has_plan(mine)
        if had and mine["team"] != team and stintfile.differs(mine, new) and self._store.path is not None:
            write_text(self._store.path.with_name(KEPT), json.dumps(stintfile.pack(mine), ensure_ascii=False, indent=2) + "\n")
            self._kept = KEPT
        by = "" if data.get("id") == self._id else _text(data.get("by")) or "?"
        # Wer den Plan ausgeschaltet hat, behält das; beim ersten Plan ist er an
        self._store.update({"stints": {**new, "enabled": mine["enabled"] if had else True, "changed": changed, "changed_by": by, "team": team}})
        print("Team-Verbindung: neuer Stintplan übernommen")

    def _receive(self, data: dict) -> str | None:
        """Nachricht weitergeben, falls sie für diese App ist und noch nicht da war."""
        driving = self._own() is not None
        found = message_for(data, self._id, driving)
        if found is None or found[0] in self._heard:
            return None
        self._heard.append(found[0])
        return self._hear(*found[1:], driving)

    def close(self) -> None:
        self._store.unsubscribe(self._on_settings)
        self._halt()

    def _set(self, state: str, error: str = "") -> None:
        with self._lock:
            if state != self._state or error != self._error:
                if state in ("ok", "denied", "no_rights", "error"):
                    print(f"Team-Verbindung: {state} {error}".rstrip())
                self._state, self._error = state, error

    def _halt(self) -> None:
        with self._lock:
            client, self._client = self._client, None
            stop, self._stop = self._stop, None
            self._peers, self._driving, self._car, self._sent = {}, {}, None, None
            bye, self._bye = self._bye, None
            self._state, self._error = "off", ""
        if stop is not None:
            stop.set()
        if client is not None and bye is not None:
            if client.is_connected():
                client.publish(*bye)
            client.disconnect()
            threading.Thread(target=client.loop_stop, name="team-stop", daemon=True).start()  # wartet einen laufenden Versuch ab

    def _start(self) -> None:
        cfg = self._store.get()["team"]
        if not cfg["enabled"]:
            return
        if not installed():
            self._set("no_package")
            return
        if not (cfg["host"] and cfg["name"]):
            self._set("setup")
            return
        import paho.mqtt.client as mqtt

        base, here = f"myraceengineer/{VERSION}/{cfg['name']}", {"id": self._id}
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"mre-{self._id}")
        if cfg["user"]:
            client.username_pw_set(cfg["user"], cfg["password"])
        if cfg["host"] not in LOCAL:  # über das Netz nur verschlüsselt, sonst ginge auch das Passwort offen hinaus
            client.tls_set_context(ssl.create_default_context())
        client.reconnect_delay_set(1, 30)
        bye = f"{base}/here", json.dumps({**here, "gone": True})
        client.will_set(*bye)

        def current() -> bool:
            return self._client is client

        def greet() -> None:
            client.publish(f"{base}/here", json.dumps({**here, "name": self._me()}))

        def on_connect(_client: Any, _data: Any, _flags: Any, reason: Any, _properties: Any) -> None:
            if not current():
                return
            if reason.is_failure:
                self._set("denied")
                return
            with self._lock:
                self._plan_seen, self._plan_due = 0, None
            client.subscribe([(f"{base}/{topic}", 0) for topic in ("car", "here", "plan", "say")])

        def on_subscribe(_client: Any, _data: Any, _mid: Any, reasons: Any, _properties: Any) -> None:
            if not current():
                return
            if any(r.is_failure for r in reasons):  # manche Anbieter vergeben Rechte je Zugang, z. B. HiveMQ Cloud
                self._set("no_rights")
                return
            with self._lock:
                self._plan_due = time.monotonic() + PLAN_WAIT_S
            self._set("ok")
            greet()

        def on_disconnect(_client: Any, _data: Any, _flags: Any, _reason: Any, _properties: Any) -> None:
            if current() and self._state == "ok":  # eine Ablehnung bleibt als Grund stehen
                self._set("connecting")

        def on_connect_fail(_client: Any, _data: Any) -> None:
            if current():
                self._set("error", _reason(sys.exc_info()[1]))

        def on_message(_client: Any, _data: Any, message: Any) -> None:
            if not current():
                return
            is_plan = message.topic.endswith("/plan")
            data = _parse(message.payload, MAX_PLAN_BYTES if is_plan else MAX_BYTES)
            sender = _text(data.get("id"))
            if not sender or sender == self._id and not is_plan:  # der eigene Plan zählt: Er kann von vor einem Teamwechsel sein
                return
            if is_plan:
                try:
                    self._take_plan(data)
                except (ValueError, OSError) as exc:  # auch SettingsError: unbrauchbar oder aus einer neueren Version
                    print(f"Team-Verbindung: Stintplan nicht übernommen ({exc})")
            elif message.topic.endswith("/here"):
                if data.get("gone") is True:
                    with self._lock:
                        self._peers.pop(sender, None)
                        self._driving.pop(sender, None)
                    return
                with self._lock:
                    fresh = sender not in self._peers
                    self._peers = {k: p for k, p in self._peers.items() if time.monotonic() - p[1] < GONE_S}
                    if fresh and len(self._peers) >= MAX_PEERS:
                        return
                    self._peers[sender] = (_text(data.get("name")) or "?", time.monotonic())
                if fresh:  # gerade gekommen: soll uns nicht erst mit der nächsten Meldung sehen
                    greet()
            elif message.topic.endswith("/say"):
                try:
                    if (result := self._receive(data)) is not None:
                        client.publish(f"{base}/got", json.dumps({**here, "msg": _text(data["msg"]), "name": self._me(), "result": result}))
                except Exception as exc:  # darf die Verbindung nicht beenden
                    print(f"Team-Verbindung: Nachricht nicht angesagt ({type(exc).__name__}: {exc})")
            elif (car := clean(data)) is not None:
                with self._lock:
                    self._car = car, time.monotonic()
                    if sender in self._peers:
                        self._driving[sender] = time.monotonic()

        client.on_connect, client.on_disconnect, client.on_subscribe = on_connect, on_disconnect, on_subscribe
        client.on_connect_fail, client.on_message = on_connect_fail, on_message
        stop = threading.Event()

        def send() -> None:
            greeted = time.monotonic()
            while not stop.wait(SEND_S):
                if not client.is_connected():
                    continue
                try:
                    if (own := self._own()) is not None:
                        client.publish(f"{base}/car", json.dumps({**here, **own}))
                        self._sent = time.monotonic()
                    with self._lock:
                        due = self._plan_due is not None and time.monotonic() >= self._plan_due
                        if due:
                            self._plan_due = None
                    if due and (plan := self._plan_message()) is not None:
                        client.publish(f"{base}/plan", json.dumps({**here, **plan}, ensure_ascii=False), retain=True)
                    if time.monotonic() - greeted >= HERE_S:
                        greeted = time.monotonic()
                        greet()
                except Exception as exc:  # darf die Fahrt nicht stören
                    print(f"Team-Verbindung: nicht gesendet ({type(exc).__name__}: {exc})")

        with self._lock:
            self._client, self._stop, self._bye = client, stop, bye
        self._set("connecting")
        client.connect_async(cfg["host"], cfg["port"], keepalive=30)
        client.loop_start()
        threading.Thread(target=send, name="team-send", daemon=True).start()
