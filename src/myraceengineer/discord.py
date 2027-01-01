"""Sprachkanal aus dem lokal laufenden Discord-Client lesen: Kanal, Personen, wer spricht.

Der Client bietet dafür eine Named Pipe (Windows) bzw. einen Unix-Socket an. Ins Internet geht nur der Tausch
des Zugangscodes gegen ein Token (discord.com), danach läuft alles lokal. Gelesen werden nur Sprachkanäle,
keine Nachrichten; Namen werden nicht gespeichert. Auf Wunsch schaltet die App das eigene Mikrofon in Discord
stumm, solange die Sprechtaste gehalten wird; nur dafür fragt sie nach MUTE_SCOPE.
"""

from __future__ import annotations

import json
import os
import re
import select
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path

from myraceengineer.avatars import Avatars
from myraceengineer.events import DiscordEvent, DiscordKind
from myraceengineer.files import write_json
from myraceengineer.friends import find, learn_discord

TOKEN_URL = "https://discord.com/api/oauth2/token"
SCOPES = ("rpc", "rpc.voice.read")
MUTE_SCOPE = "rpc.voice.write"
HANDSHAKE, FRAME, CLOSE, PING, PONG = range(5)
MAX_FRAME = 16 * 1024 * 1024
ANSWER_TIMEOUT = 10.0
CONSENT_TIMEOUT = 120.0  # so lange darf die Zustimmung in Discord dauern
_CHANNEL_EVENTS = ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP")


class DiscordError(Exception):
    """Für Menschen lesbare Meldung; code ist der Fehlercode von Discord, falls es einen gibt."""

    def __init__(self, message: str, code: object = None) -> None:
        super().__init__(message)
        self.code = code


class NotRunning(DiscordError):
    """Kein Discord da (oder es wurde beendet): später wieder versuchen."""


class Denied(NotRunning):
    pass


class LoginNeeded(DiscordError):
    """Ohne Zustimmung in Discord geht es nicht weiter."""


class Cancelled(DiscordError):
    pass


# --- Verbindung ----------------------------------------------------------------------


class _UnixPipe:
    def __init__(self, path: str) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)  # type: ignore[attr-defined]  # fehlt unter Windows
        try:
            self._sock.settimeout(ANSWER_TIMEOUT)
            self._sock.connect(path)
        except OSError:
            self._sock.close()
            raise

    def read(self, timeout: float) -> bytes:
        """Vorhandene Daten, b"" nach Ablauf der Zeit."""
        if not select.select([self._sock], [], [], max(0.0, timeout))[0]:
            return b""
        data = self._sock.recv(65536)
        if not data:
            raise ConnectionError("Verbindung geschlossen")
        return data

    def write(self, data: bytes) -> None:
        self._sock.sendall(data)

    def close(self) -> None:
        self._sock.close()


class _WindowsPipe:
    """Fragt erst nach, ob Daten da sind: ein wartendes Lesen würde auch das Schreiben blockieren."""

    def __init__(self, path: str) -> None:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        self._file = open(path, "r+b", buffering=0)  # noqa: SIM115
        self._handle = wintypes.HANDLE(msvcrt.get_osfhandle(self._file.fileno()))
        self._available = wintypes.DWORD()
        self._ref = ctypes.byref(self._available)
        self._peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
        self._peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID,
                               wintypes.LPVOID]
        self._peek.restype = wintypes.BOOL

    def read(self, timeout: float) -> bytes:
        end = time.monotonic() + timeout
        while True:
            if not self._peek(self._handle, None, 0, None, self._ref, None):
                raise ConnectionError("Verbindung geschlossen")
            if self._available.value:
                return self._file.read(min(self._available.value, 65536))
            if time.monotonic() >= end:
                return b""
            time.sleep(0.03)

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            view = view[self._file.write(view):]

    def close(self) -> None:
        self._file.close()


def pipe_paths() -> list[str]:
    if os.name == "nt":
        return [rf"\\.\pipe\discord-ipc-{i}" for i in range(10)]
    bases = [os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")] + ["/tmp"]
    subs = ("", "app/com.discordapp.Discord", "snap.discord")  # auch Flatpak und Snap
    return [str(Path(b, s, f"discord-ipc-{i}")) for b in dict.fromkeys(filter(None, bases)) for s in subs for i in range(10)]


def open_pipe():
    denied = False
    for path in pipe_paths():
        try:
            return _WindowsPipe(path) if os.name == "nt" else _UnixPipe(path)
        except PermissionError:
            denied = True
        except OSError:
            continue
    if denied:
        raise Denied("Discord verweigert die Verbindung")
    raise NotRunning("Kein laufendes Discord gefunden")


# --- Anmeldung -----------------------------------------------------------------------


def request_token(client_id: str, secret: str, **grant: str) -> dict:
    """Code oder Refresh-Token gegen ein Zugangstoken tauschen; expires_at ist die Uhrzeit des Ablaufs."""
    body = urllib.parse.urlencode({"client_id": client_id, "client_secret": secret, **grant}).encode()
    # Ohne eigenen User-Agent weist Discord die Anfrage ab
    req = urllib.request.Request(TOKEN_URL, body, {"User-Agent": "DiscordRpcClient/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.loads(res.read())
        return {"access_token": data["access_token"], "refresh_token": data.get("refresh_token", ""),
                "expires_at": time.time() + float(data.get("expires_in", 0))}
    except urllib.error.HTTPError as exc:
        try:
            info = json.loads(exc.read())
            code, text = info.get("error"), info.get("error_description") or info.get("error")
        except (ValueError, AttributeError):
            code = text = None
        if exc.code == 429 or exc.code >= 500:  # vorübergehend: ohne Fehlercode wird es später noch einmal versucht
            raise DiscordError(f"discord.com ist gerade gestört (HTTP {exc.code})") from exc
        raise DiscordError(f"Discord lehnt die Anmeldung ab: {text or f'HTTP {exc.code}'}", code or exc.code) from exc
    except (OSError, ValueError, KeyError) as exc:
        raise DiscordError(f"Anmeldung bei discord.com nicht möglich: {exc}") from exc


class Client:
    """Eine Verbindung zum Client. Nur aus einem Thread benutzen: poll() regelmäßig aufrufen."""

    avatar: str | None = None  # Kennung des eigenen Profilbilds, bekannt ab der Anmeldung
    may_mute = False  # Discord hat das Stummschalten erlaubt

    def __init__(self, client_id: str, cancelled: Callable[[], bool] = lambda: False) -> None:
        self.client_id = client_id
        self.channel: dict | None = None  # {"id", "name"}
        self.members: dict[str, dict] = {}  # Benutzer-ID -> {"name", "names", "avatar" (Kennung oder None), "speaking", "muted"}
        self.user_id: str | None = None
        self._cancelled = cancelled
        self._pipe = open_pipe()
        self._buffer = bytearray()
        self._events: deque[dict] = deque()  # Ereignisse, die beim Warten auf eine Antwort kamen
        try:
            self._send(HANDSHAKE, {"v": 1, "client_id": client_id})
            self._wait(lambda m: m.get("evt") == "READY", ANSWER_TIMEOUT)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._pipe.close()

    def authorize(self, mute: bool = False) -> str:
        """Discord fragt den Benutzer um Erlaubnis; Ergebnis ist ein Code für request_token()."""
        scopes = [*SCOPES, *([MUTE_SCOPE] if mute else [])]
        return self._command("AUTHORIZE", {"client_id": self.client_id, "scopes": scopes}, CONSENT_TIMEOUT)["code"]

    def login(self, access_token: str) -> None:
        user = self._command("AUTHENTICATE", {"access_token": access_token})["user"]
        self.user_id, self.avatar = user["id"], user.get("avatar")

    def watch(self) -> None:
        """Ab jetzt dem Sprachkanal folgen, in dem der Benutzer ist."""
        self._command("SUBSCRIBE", {}, evt="VOICE_CHANNEL_SELECT")
        self._enter()

    def release(self, last: Callable[[Client], None]) -> None:
        """Vor dem Schließen noch etwas erledigen, auch wenn schon abgebrochen wurde."""
        self._cancelled = lambda: False
        try:
            last(self)
        except (DiscordError, OSError):
            pass  # Discord ist weg

    def silent(self) -> bool:
        """Mikrofon stumm? Wer nichts hört, sendet auch nichts."""
        now = self._command("GET_VOICE_SETTINGS")
        return bool(now["mute"] or now["deaf"])

    def mute(self, on: bool) -> None:
        self._command("SET_VOICE_SETTINGS", {"mute": on})

    def poll(self, timeout: float = 0.0) -> list[DiscordEvent]:
        """Was seit dem letzten Aufruf geschah: channel, joined, left, speaking, silent."""
        if not self._events:
            message = self._read(timeout)
            if message is not None:
                self._events.append(message)
        result = []
        while self._events:
            result += self._handle(self._events.popleft())
        return result

    # --- Zustand ---

    def _enter(self) -> None:
        # Erst abonnieren, dann den Stand holen: so geht niemand verloren, der dazwischen kommt
        for _ in range(3):
            channel = self._command("GET_SELECTED_VOICE_CHANNEL")
            new = channel["id"] if channel else None
            if new == (self.channel or {}).get("id"):
                break
            if self.channel:
                self._subscribe("UNSUBSCRIBE", self.channel["id"])
            self.channel, self.members = None, {}
            if new:
                self._subscribe("SUBSCRIBE", new)
                self.channel = {"id": new, "name": channel.get("name") or ""}
        if channel and self.channel:
            self.members = {s["user"]["id"]: _member(s) for s in channel.get("voice_states") or []}
        # Was bis hierher über Personen kam, steckt schon im Stand
        self._events = deque(e for e in self._events if e.get("evt") not in _CHANNEL_EVENTS)

    def _subscribe(self, command: str, channel_id: str) -> None:
        for event in _CHANNEL_EVENTS:
            try:
                self._command(command, {"channel_id": channel_id}, evt=event)
            except DiscordError:
                if command == "SUBSCRIBE":  # den alten Kanal gibt es vielleicht nicht mehr
                    raise

    def _handle(self, message: dict) -> list[DiscordEvent]:
        event, data = message.get("evt"), message.get("data") or {}
        if event == "VOICE_CHANNEL_SELECT":
            before = self.channel
            self._enter()
            return [DiscordEvent("channel")] if self.channel != before else []
        if event in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE"):
            user, known = data["user"]["id"], self.members.get(data["user"]["id"])
            self.members[user] = {**_member(data), "speaking": bool(known and known["speaking"])}
            return [] if known or user == self.user_id else [_event("joined", user, self.members[user])]
        if event == "VOICE_STATE_DELETE":
            user = data["user"]["id"]
            gone = self.members.pop(user, None)
            return [_event("left", user, gone)] if gone and user != self.user_id else []
        if event in ("SPEAKING_START", "SPEAKING_STOP"):
            member, speaking = self.members.get(data["user_id"]), event == "SPEAKING_START"
            if member and member["speaking"] != speaking:
                member["speaking"] = speaking
                return [DiscordEvent("speaking" if speaking else "silent", member["name"])]
        return []

    # --- Protokoll ---

    def _command(self, command: str, args: dict | None = None, timeout: float = ANSWER_TIMEOUT, evt: str | None = None):
        nonce = str(uuid.uuid4())
        self._send(FRAME, {"cmd": command, "args": args or {}, "nonce": nonce, **({"evt": evt} if evt else {})})
        answer = self._wait(lambda m: m.get("nonce") == nonce, timeout)
        data = answer.get("data")
        if answer.get("evt") == "ERROR":
            raise DiscordError(f"{command}: {(data or {}).get('message', 'Fehler')}", (data or {}).get("code"))
        return data

    def _wait(self, wanted: Callable[[dict], bool], timeout: float) -> dict:
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            if self._cancelled():
                raise Cancelled("Abgebrochen")
            message = self._read(min(left, 0.25))
            if message is None:
                continue
            if wanted(message):
                return message
            self._events.append(message)
        raise DiscordError("Discord antwortet nicht")

    def _send(self, op: int, payload: dict) -> None:
        self._write(op, json.dumps(payload).encode("utf-8"))

    def _write(self, op: int, body: bytes) -> None:
        try:
            self._pipe.write(struct.pack("<II", op, len(body)) + body)
        except OSError as exc:
            raise NotRunning("Verbindung zu Discord verloren") from exc

    def _read(self, timeout: float) -> dict | None:
        """Nächste Nachricht oder None nach Ablauf der Zeit."""
        end = time.monotonic() + timeout
        while True:
            while len(self._buffer) >= 8:
                op, size = struct.unpack_from("<II", self._buffer)
                if size > MAX_FRAME:
                    raise NotRunning("Unverständliche Antwort von Discord")
                if len(self._buffer) < 8 + size:
                    break
                body = bytes(self._buffer[8:8 + size])
                del self._buffer[:8 + size]
                if op == PING:
                    self._write(PONG, body)
                elif op == CLOSE:
                    info = json.loads(body or b"{}")
                    code = info.get("code")
                    if isinstance(code, int) and code >= 4000:  # z. B. unbekannte Client-ID
                        raise DiscordError(str(info.get("message") or "Verbindung abgelehnt"), code)
                    raise NotRunning("Discord hat die Verbindung beendet")
                elif op == FRAME:
                    return json.loads(body)
            try:
                data = self._pipe.read(max(0.0, end - time.monotonic()))
            except OSError as exc:
                raise NotRunning("Verbindung zu Discord verloren") from exc
            if not data:
                return None
            self._buffer += data


def _member(state: dict) -> dict:
    user, voice = state["user"], state.get("voice_state") or {}
    names = [n for n in (state.get("nick"), user.get("global_name"), user.get("username")) if n]
    return {"name": names[0] if names else "?", "names": names, "avatar": user.get("avatar"), "speaking": False,
            "muted": any(voice.get(k) for k in ("mute", "self_mute", "deaf", "self_deaf"))}


def _event(kind: DiscordKind, uid: str, member: dict) -> DiscordEvent:
    return DiscordEvent(kind, member["name"], uid, tuple(member["names"]))


# --- Zugang --------------------------------------------------------------------------


def load_token(path: Path | None, client_id: str) -> dict:
    """Gespeichertes Token, aber nur, wenn es zu dieser Anwendung gehört."""
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("client_id") == client_id else {}


def save_token(path: Path | None, client_id: str, token: dict) -> None:
    """Nur für den eigenen Benutzer lesbar (unter Windows gelten die Rechte des Ordners)."""
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"client_id": client_id, **token}, private=True)


def connect(client_id: str, secret: str, path: Path | None, ask: Callable[[], bool] = lambda: True,
            cancelled: Callable[[], bool] = lambda: False, mute: bool = False) -> Client:
    """Verbinden und anmelden. ask() wird vor der Rückfrage in Discord gerufen und kann sie ablehnen.

    mute: auch das Stummschalten erlauben lassen. Ohne die Erlaubnis dafür geht alles andere weiter wie bisher."""
    client = Client(client_id, cancelled)
    try:
        token = load_token(path, client_id)
        if token.get("refresh_token") and token.get("expires_at", 0) < time.time() + 3600:
            try:
                token = {**request_token(client_id, secret, grant_type="refresh_token", refresh_token=token["refresh_token"]), "mute": token.get("mute", False)}
                save_token(path, client_id, token)
            except DiscordError as exc:
                if exc.code != "invalid_grant":  # sonst neu um Erlaubnis fragen
                    raise
                token = {}
        more = bool(token.get("access_token")) and mute and not token.get("mute")
        if more and ask():
            try:
                token = {**request_token(client_id, secret, grant_type="authorization_code", code=client.authorize(True)), "mute": True}
                save_token(path, client_id, token)
            except DiscordError as exc:
                if exc.code is None:
                    raise
                print(f"Discord erlaubt das Stummschalten nicht: {exc}")
        if token.get("access_token"):
            try:
                client.login(token["access_token"])
                client.may_mute = bool(token.get("mute"))
                return client
            except DiscordError as exc:
                if exc.code is None:  # keine Antwort oder Verbindung weg: das Token ist nicht schuld
                    raise
        if not ask():
            raise LoginNeeded("Zustimmung in Discord nötig")
        token = {**request_token(client_id, secret, grant_type="authorization_code", code=client.authorize(mute)), "mute": mute}
        save_token(path, client_id, token)
        client.login(token["access_token"])
        client.may_mute = mute
        return client
    except BaseException:
        client.close()
        raise


# --- Dienst --------------------------------------------------------------------------


class DiscordLink:
    """Hält die Verbindung im Hintergrund, solange sie eingeschaltet ist.

    state: off, setup (Zugangsdaten fehlen), connecting, consent (Zustimmung in Discord offen), ok,
    waiting (kein Discord), denied (Discord läuft mit anderen Rechten), login (Zustimmung fehlt), error.
    """

    RETRY = 10.0  # s, bis wieder nach Discord gesucht wird
    RETRY_ERROR = 60.0
    REACT = 0.02  # s, so schnell folgt das Mikrofon der Sprechtaste

    def __init__(self, store, path: Path | None, announce: Callable[[list[DiscordEvent]], None]) -> None:
        self._store, self._path, self._announce = store, path, announce
        self._changed, self._closed = threading.Event(), False
        self._may_ask = False  # Discord drängt sich nur nach einem Klick in den Vordergrund, nicht beim Start
        self._status: dict = {"state": "off"}
        self._talking = self._following = False  # Sprechtaste gehalten; das Mikrofon in Discord ist ihr gefolgt
        self._muted_by_us = False
        self._mark = path.with_name("discord-stumm") if path else None  # überlebt einen Absturz: Discord bleibt danach stumm
        self._people: dict[str, dict] = {}  # wer seit dem Start im Sprachkanal war: ID -> Person, nur im Speicher
        self.avatars = Avatars(path.parent / "discord-avatars" if path else None)
        self._own: str | None = None  # eigene ID, bekannt sobald angemeldet
        self.avatars.keep(self._pictured(store.get()))
        self._thread: threading.Thread | None = None
        store.subscribe(self._on_settings)
        if store.get()["discord"]["enabled"]:
            self._start()

    def status(self) -> dict:
        return self._status

    def people(self) -> list[dict]:
        """Vorschläge für die Freundesliste."""
        return sorted(({"id": uid, "name": m["name"]} for uid, m in list(self._people.items())), key=lambda p: p["name"].casefold())

    def _meet(self, client: Client) -> None:
        """Personen im Kanal merken und in der Freundesliste fehlende IDs nachtragen."""
        others = {uid: m for uid, m in client.members.items() if uid != client.user_id}
        self._people.update(others)
        known = self._store.get()["friends"]["list"]
        new = learn_discord(known, {uid: m["names"] for uid, m in others.items()})
        if new != known:
            try:
                self._store.update({"friends": {"list": new}})
            except (OSError, ValueError) as exc:
                print(f"Freundesliste nicht ergänzt: {exc}")
        settings = self._store.get()
        own = client.user_id if settings["discord"]["client_id"] else None  # Zugang gerade entfernt
        new_user, self._own = own != self._own, own
        ids = self._pictured(settings)
        if new_user:
            self.avatars.keep(ids)
        if me := client.members.get(client.user_id or ""):
            client.avatar = me["avatar"]  # vielleicht seit der Anmeldung geändert
        keys = {uid: m["avatar"] for uid, m in {**self._people, **client.members}.items() if uid in ids}
        self.avatars.want(keys | ({own: client.avatar} if own else {}))  # das eigene auch ohne Sprachkanal

    def own_picture(self) -> str | None:
        return self.avatars.url(self._own) if self._own else None

    def pictures(self, state: dict) -> dict[str, str]:
        """Profilbilder zu den Fahrern im Stintplan und in der Warteansicht, auch in der Rundenliste: Name -> Adresse; ohne Bild fehlt der Name."""
        known = self._store.get()["friends"]["list"]
        rows = (state.get("stints") or state.get("stints_ahead") or {}).get("rows", [])
        drivers = {r["driver"]: r["me"] for r in rows if r["driver"]}
        if mate := (state.get("waiting") or {}).get("driver"):
            drivers.setdefault(mate, False)
        for lap in (state.get("waiting") or {}).get("laps", []):
            if lap.get("driver"):
                drivers.setdefault(lap["driver"], lap["me"])
        urls = {}
        for name, me in drivers.items():
            friend = None if me else find(known, {"name": name})
            urls[name] = self.own_picture() if me else self.avatars.url(friend["discord_id"]) if friend else None
        return {name: url for name, url in urls.items() if url}

    def _pictured(self, settings: dict) -> set[str]:
        """Wessen Profilbild gezeigt wird: zugeordnete Freunde und der Fahrer selbst."""
        return {f["discord_id"] for f in settings["friends"]["list"] if f["discord_id"]} | ({self._own} if self._own else set())

    def reconnect(self) -> None:
        """Von Hand neu verbinden; Discord darf dabei um Zustimmung fragen."""
        if self._status["state"] not in ("connecting", "consent", "ok") or self.mute_state() == "consent":  # sonst fragte Discord zweimal
            self._may_ask = True
            self._start()

    def talk(self, on: bool) -> None:
        """Sprechtaste gedrückt oder losgelassen; kehrt sofort zurück."""
        self._talking = on

    def mute_state(self) -> str:
        """Kann die App stummschalten? "off", "no_discord", "consent" (Zustimmung fehlt) oder "ok"."""
        if not self._store.get()["listen"]["mute_discord"]:
            return "off"
        if self._status["state"] != "ok":
            return "no_discord"
        return "ok" if self._status["may_mute"] else "consent"

    def _follow_button(self, client: Client) -> None:
        """Mikrofon in Discord zur Sprechtaste passend schalten; wer schon stumm war, bleibt es."""
        wanted = self._talking and client.may_mute and client.channel is not None and self._store.get()["listen"]["mute_discord"]
        if wanted == self._following:
            return
        self._following = wanted
        if wanted and not client.silent():
            self._remember(True)
            client.mute(True)
        elif not wanted:
            self._open_again(client)

    def _open_again(self, client: Client) -> None:
        if self._muted_by_us:
            client.mute(False)
            self._remember(False)

    def _remember(self, muted: bool) -> None:
        self._muted_by_us = muted
        if self._mark is None:
            return
        try:
            if muted:
                self._mark.touch()
            else:
                self._mark.unlink(missing_ok=True)
        except OSError as exc:
            print(f"Discord: Stummschaltung nicht gemerkt: {exc}")

    def close(self) -> None:
        self._store.unsubscribe(self._on_settings)
        self._closed = True
        self._changed.set()
        if self._thread is not None:
            self._thread.join(3)

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["friends"] != new["friends"]:
            self.avatars.keep(self._pictured(new))
        keys = ("enabled", "client_id", "client_secret")
        before, after = old["discord"], new["discord"]
        if new["listen"]["mute_discord"] and not old["listen"]["mute_discord"] and self.mute_state() == "consent":
            self._may_ask = True
            self._start()
        if any(before[k] != after[k] for k in keys):
            if not (after["client_id"] and after["client_secret"]):
                if self._path:
                    self._path.unlink(missing_ok=True)
                self._own = None
                self.avatars.keep(self._pictured(new))
            self._set("connecting" if after["enabled"] else "off")
            self._may_ask = True
            self._start()

    def _start(self) -> None:
        self._changed.set()
        if self._thread is None and not self._closed:
            self._thread = threading.Thread(target=self._run, name="discord", daemon=True)
            self._thread.start()

    def _set(self, state: str, message: str = "", client: Client | None = None) -> None:
        channel = client.channel if client else None
        self._status = {
            "state": state, "message": message, "channel": channel["name"] if channel else None, "in_channel": channel is not None,
            "may_mute": client is not None and client.may_mute,
            "members": [{**{k: v for k, v in m.items() if k != "names"}, "avatar": self.avatars.url(uid), "me": uid == client.user_id}
                        for uid, m in client.members.items()] if client else []}

    def _ask(self) -> bool:
        allowed, self._may_ask = self._may_ask, False
        if allowed:
            self._set("consent")
        return allowed

    def _run(self) -> None:
        while not self._closed:
            self._changed.clear()
            cfg, retry = self._store.get()["discord"], None
            if self._closed:
                return
            if not cfg["enabled"]:
                self._set("off")
            elif not (cfg["client_id"] and cfg["client_secret"]):
                self._set("setup")
            else:
                try:
                    self._follow(cfg)
                except Cancelled:
                    continue
                except Denied as exc:
                    self._set("denied", str(exc))
                    retry = self.RETRY
                except NotRunning as exc:
                    self._set("waiting", str(exc))
                    retry = self.RETRY
                except LoginNeeded:
                    self._set("login")
                except DiscordError as exc:
                    self._set("error", str(exc))
                    print(f"Discord: {exc}")
                    retry = self.RETRY_ERROR if exc.code is None else None  # eine Ablehnung bleibt eine
                except Exception as exc:  # die Anzeige darf den Rest nie stören
                    self._set("error", "Unerwartete Antwort von Discord")
                    print(f"Discord: {type(exc).__name__}: {exc}")
                    retry = self.RETRY_ERROR
            self._changed.wait(retry)

    def _follow(self, cfg: dict) -> None:
        if self._status["state"] not in ("waiting", "denied"):  # beim Suchen nicht hin und her springen
            self._set("connecting")
        client = connect(cfg["client_id"], cfg["client_secret"], self._path, self._ask, self._changed.is_set, self._store.get()["listen"]["mute_discord"])
        self._following, self._muted_by_us = False, client.may_mute and self._mark is not None and self._mark.exists()
        try:
            self._open_again(client)  # nach einem Absturz oder Neustart
            client.watch()
            while not self._changed.is_set():
                self._set("ok", client=client)
                self._meet(client)
                events: list[DiscordEvent] = []
                end = time.monotonic() + 0.25
                while not events and not self._changed.is_set() and time.monotonic() < end:
                    self._follow_button(client)
                    events = client.poll(self.REACT)
                events = [e for e in events if e.kind in ("joined", "left")]
                if events:
                    self._set("ok", client=client)
                    self._announce(events)
        finally:
            client.release(self._open_again)
            client.close()
        raise Cancelled("Abgebrochen")


def sayable_name(name: str) -> str:
    """Anzeigenamen sprechbar machen: ohne Team-Kürzel in Klammern, Zusätze hinter | und Sonderzeichen."""
    plain = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", name).split("|")[0]
    plain = " ".join("".join(c if c.isalnum() or c in "-'’." else " " for c in plain).split())
    return plain[:30].strip(" -.'’")
