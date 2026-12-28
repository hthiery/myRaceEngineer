"""Renndaten im Team teilen, über einen eigenen MQTT-Broker (z. B. EMQX Cloud Serverless, HiveMQ Cloud).

Wer fährt, sendet einmal pro Sekunde, was iRacing nur ihm verrät: Tank, Verbrauch, Schäden, Incidents. Wer wartet, sieht es in
der Warteansicht. Nichts davon bleibt auf dem Broker liegen. Alle paar Sekunden meldet sich außerdem jede App mit ihrem Namen,
damit man sieht, wer verbunden ist. Themen: myraceengineer/1/<Team>/car und .../here.

Was ankommt, stammt von anderen Rechnern: clean() lässt nur bekannte Felder mit brauchbaren Werten durch. Fällt die Verbindung
aus, läuft alles andere weiter. Das Paket paho-mqtt (Extra "team") wird erst beim Einschalten geladen.
"""

from __future__ import annotations

import importlib.util
import json
import math
import ssl
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from myraceengineer.settings import SettingsStore

VERSION = 1  # der Nachrichten; steht auch im Thema, damit sich verschiedene Stände nicht missverstehen
SEND_S = 1.0
HERE_S = 15.0  # so oft meldet sich jede App
GONE_S = 40.0  # so lange gilt sie danach als verbunden, falls niemand ihr Ende meldet
DRIVES_S = 5.0  # so lange nach den letzten Renndaten gilt jemand als Fahrer
LOST_S = 120.0  # ältere Renndaten werden nicht mehr gezeigt
MAX_BYTES = 4096
MAX_PEERS = 50
LOCAL = ("localhost", "127.0.0.1", "::1")
DAMAGE = ("repair", "repair_opt", "oil_pressure", "water", "oil", "fuel_pressure")

_FUEL = ("level", "per_lap", "laps_left", "laps_to_go", "to_add")


def _number(value: object, top: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= top:
        return None
    return value


def _text(value: object) -> str:
    return value.strip()[:60] if isinstance(value, str) and value.isprintable() else ""


def _parse(payload: bytes) -> dict:
    if len(payload) > MAX_BYTES:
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

    own() liefert die eigenen Renndaten oder None, wenn du nicht fährst; me() deinen Namen für die anderen."""

    def __init__(self, store: SettingsStore, own: Callable[[], dict | None], me: Callable[[], str]) -> None:
        self._store, self._own, self._me = store, own, me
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
        store.subscribe(self._on_settings)
        self._start()

    # --- Zustand ---

    def status(self) -> dict:
        """state: off, no_package, setup, connecting, ok, denied, no_rights oder error (mit error = dns, tls, refused, network)."""
        now = time.monotonic()
        with self._lock:
            peers = [{"name": name, "driving": now - self._driving.get(k, -math.inf) < DRIVES_S}
                     for k, (name, seen) in self._peers.items() if now - seen < GONE_S]
            peers.sort(key=lambda p: str(p["name"]).casefold())
            return {"state": self._state, "error": self._error, "peers": peers if self._state == "ok" else [],
                    "me": self._me(), "sending": self._state == "ok" and self._sent is not None and now - self._sent < 3 * SEND_S}

    def car(self, driver: str | None, driver_id: int | None, events: list[int]) -> dict | None:
        """Neueste Renndaten dieses Fahrers mit ihrem Alter in s; None ohne passende."""
        with self._lock:
            latest = self._car
        if latest is None or (age := time.monotonic() - latest[1]) > LOST_S or not fits(latest[0], driver, driver_id, events):
            return None
        return {**{k: latest[0][k] for k in ("fuel", "damage", "incidents")}, "age": round(age)}

    # --- Verbindung ---

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["team"] != new["team"]:
            self._halt()
            self._start()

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
            client.subscribe([(f"{base}/car", 0), (f"{base}/here", 0)])

        def on_subscribe(_client: Any, _data: Any, _mid: Any, reasons: Any, _properties: Any) -> None:
            if not current():
                return
            if any(r.is_failure for r in reasons):  # manche Anbieter vergeben Rechte je Zugang, z. B. HiveMQ Cloud
                self._set("no_rights")
                return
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
            data = _parse(message.payload)
            sender = _text(data.get("id"))
            if not sender or sender == self._id:
                return
            if message.topic.endswith("/here"):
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
