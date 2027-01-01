"""Discord-Anbindung gegen einen nachgebauten Client auf einem Unix-Socket."""

import io
import json
import os
import socket
import stat
import struct
import threading
import time
import urllib.error

import pytest

from myraceengineer import discord
from myraceengineer.events import DiscordEvent
from myraceengineer.settings import SettingsError, SettingsStore, public_view


def state(uid, name, **voice):
    return {"user": {"id": uid, "username": name.lower()}, "nick": name, "voice_state": voice}


class FakeDiscord:
    def __init__(self, path):
        self.channel = {"id": "10", "name": "Boxenfunk", "voice_states": [state("1", "Ich"), state("2", "Max")]}
        self.tokens, self.refuse, self.seen, self.subs, self.conn = {"gut"}, None, [], set(), None
        self.during_get = None
        self.voice = {"mute": False, "deaf": False}
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen()
        threading.Thread(target=self._run, daemon=True).start()

    def send(self, payload, op=1, split=False):
        body = json.dumps(payload).encode()
        frame = struct.pack("<II", op, len(body)) + body
        for part in ([frame[:5], frame[5:20], frame[20:]] if split else [frame]):
            self.conn.sendall(part)
            if split:
                time.sleep(0.01)

    def event(self, evt, data, **kw):
        self.send({"cmd": "DISPATCH", "evt": evt, "data": data}, **kw)

    def _run(self):
        while True:
            try:
                self.conn = self.server.accept()[0]
            except OSError:
                return
            f = self.conn.makefile("rb")
            while head := f.read(8):
                op, size = struct.unpack("<II", head)
                msg = json.loads(f.read(size))
                self.seen.append((op, msg))
                if op == 0:
                    self.send({"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}}, split=True)
                elif op == 1:
                    self._answer(msg)

    def _answer(self, msg):
        cmd, args, data, evt = msg["cmd"], msg["args"], None, None
        if cmd == "AUTHORIZE":
            data = {"code": "abc"}
            if self.refuse:
                evt, data = "ERROR", self.refuse
        elif cmd == "AUTHENTICATE":
            data = {"user": {"id": "1"}}
            if args["access_token"] not in self.tokens:
                evt, data = "ERROR", {"code": 4009, "message": "Invalid token"}
        elif cmd == "GET_SELECTED_VOICE_CHANNEL":
            if self.during_get:
                self.during_get()
            data = self.channel
        elif cmd == "GET_VOICE_SETTINGS":
            data = self.voice
        elif cmd == "SET_VOICE_SETTINGS":
            self.voice.update(args)
            data = self.voice
        elif cmd == "SUBSCRIBE":
            self.subs.add((msg["evt"], args.get("channel_id")))
        elif cmd == "UNSUBSCRIBE":
            self.subs.discard((msg["evt"], args.get("channel_id")))
        self.send({"cmd": cmd, "nonce": msg["nonce"], "evt": evt, "data": data})


@pytest.fixture
def fake(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("Unix-Socket")
    for key in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    server = FakeDiscord(tmp_path / "discord-ipc-1")  # 0 fehlt: es wird weitergesucht
    yield server
    server.server.close()


@pytest.fixture
def access(tmp_path):
    return tmp_path / "data" / "discord.json"


def connect(path, **kw):
    return discord.connect("123", "geheim", path, **kw)


def grants(monkeypatch, *results):
    calls, results = [], list(results)

    def request(client_id, secret, **grant):
        calls.append(grant)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return {"access_token": result, "refresh_token": "r", "expires_at": time.time() + 7 * 86400}

    monkeypatch.setattr(discord, "request_token", request)
    return calls


def event(kind, uid, name):
    return DiscordEvent(kind, name, uid, (name, name.lower()))


def collect(client, count, seconds=3):
    events, end = [], time.monotonic() + seconds
    while len(events) < count and time.monotonic() < end:
        events += client.poll(0.05)
    return events


def test_login_once_then_follow_the_channel(fake, access, monkeypatch):
    calls, asked = grants(monkeypatch, "gut"), []
    client = connect(access, ask=lambda: asked.append(1) or True)
    client.watch()
    assert calls == [{"grant_type": "authorization_code", "code": "abc"}] and asked == [1]
    assert client.channel == {"id": "10", "name": "Boxenfunk"}
    assert [m["name"] for m in client.members.values()] == ["Ich", "Max"]
    assert ("SPEAKING_START", "10") in fake.subs
    assert stat.S_IMODE(access.stat().st_mode) == 0o600

    fake.event("VOICE_STATE_CREATE", state("3", "Änne"), split=True)
    fake.event("SPEAKING_START", {"user_id": "3"})
    fake.event("VOICE_STATE_UPDATE", state("3", "Änne", self_mute=True))
    fake.event("SPEAKING_STOP", {"user_id": "3"})
    fake.event("VOICE_STATE_DELETE", state("2", "Max"))
    assert collect(client, 4) == [event("joined", "3", "Änne"), DiscordEvent("speaking", "Änne"),
                                  DiscordEvent("silent", "Änne"), event("left", "2", "Max")]
    assert client.members["3"]["muted"] and "2" not in client.members

    fake.channel = {"id": "11", "name": "Team", "voice_states": [state("1", "Ich")]}
    fake.event("VOICE_CHANNEL_SELECT", {"channel_id": "11"})
    assert collect(client, 1) == [DiscordEvent("channel")]
    assert client.channel["name"] == "Team" and len(client.members) == 1
    assert {c for _, c in fake.subs if c} == {"11"}
    fake.channel = None
    fake.event("VOICE_CHANNEL_SELECT", {"channel_id": None})
    assert collect(client, 1) == [DiscordEvent("channel")] and client.channel is None and client.members == {}
    client.close()

    client = connect(access, ask=lambda: asked.append(2) or True)  # zweites Mal ohne Rückfrage
    client.close()
    assert asked == [1] and len(calls) == 1


def test_who_is_already_in_the_snapshot_does_not_join_again(fake, access, monkeypatch):
    grants(monkeypatch, "gut")
    client = connect(access)
    fake.during_get = lambda: fake.event("VOICE_STATE_CREATE", state("2", "Max"))
    client.watch()
    assert client.poll(0.1) == [] and len(client.members) == 2
    client.close()


def test_expired_or_revoked_token(fake, access, monkeypatch):
    base = {"refresh_token": "alt"}
    discord.save_token(access, "123", {**base, "access_token": "alt", "expires_at": 0})
    calls = grants(monkeypatch, "gut")
    connect(access).close()
    assert calls == [{"grant_type": "refresh_token", "refresh_token": "alt"}]

    discord.save_token(access, "123", {**base, "access_token": "alt", "expires_at": 0})
    calls = grants(monkeypatch, discord.DiscordError("weg", "invalid_grant"), "gut")
    connect(access).close()
    assert [c["grant_type"] for c in calls] == ["refresh_token", "authorization_code"]

    discord.save_token(access, "123", {**base, "access_token": "widerrufen", "expires_at": time.time() + 1e6})
    calls = grants(monkeypatch, "gut")
    connect(access).close()
    assert [c["grant_type"] for c in calls] == ["authorization_code"]


@pytest.mark.parametrize("status,code", [(503, None), (429, None), (400, "invalid_grant")])
def test_only_a_refusal_is_final(monkeypatch, status, code):
    """Ohne Fehlercode versucht DiscordLink es später noch einmal."""
    def answer(*args, **kwargs):
        raise urllib.error.HTTPError(discord.TOKEN_URL, status, "", None, io.BytesIO(b'{"error": "invalid_grant"}'))
    monkeypatch.setattr(discord.urllib.request, "urlopen", answer)
    with pytest.raises(discord.DiscordError) as err:
        discord.request_token("123", "geheim", grant_type="refresh_token", refresh_token="alt")
    assert err.value.code == code


def test_refusal_ping_close_and_missing_client(fake, access, monkeypatch, tmp_path):
    fake.refuse = {"code": 4006, "message": "Not authenticated or invalid scope"}
    with pytest.raises(discord.DiscordError, match="invalid scope") as err:
        connect(access)
    assert err.value.code == 4006

    fake.refuse = None
    grants(monkeypatch, "gut")
    client = connect(access)
    fake.send({"x": 1}, op=discord.PING)
    assert client.poll(0.2) == []
    end = time.monotonic() + 2
    while fake.seen[-1] != (discord.PONG, {"x": 1}) and time.monotonic() < end:
        time.sleep(0.01)
    assert fake.seen[-1] == (discord.PONG, {"x": 1})
    client.close()
    with pytest.raises(discord.LoginNeeded):
        connect(tmp_path / "leer.json", ask=lambda: False)
    client = connect(access)
    fake.send({"code": 4000, "message": "Invalid Client ID"}, op=discord.CLOSE)
    with pytest.raises(discord.DiscordError, match="Invalid Client ID"):
        client.poll(1)
    client.close()

    monkeypatch.setattr(discord, "pipe_paths", lambda: [str(tmp_path / "nichts")])
    with pytest.raises(discord.NotRunning, match="Kein laufendes Discord"):
        connect(access)


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    assert condition()


CONFIG = {"enabled": True, "client_id": "1" * 18, "client_secret": "geheim-1234"}


def test_link_follows_the_settings(fake, tmp_path, monkeypatch):
    calls = grants(monkeypatch, "gut", "gut")
    monkeypatch.setattr(discord.DiscordLink, "RETRY", 0.05)
    store, said = SettingsStore(tmp_path / "data" / "settings.json"), []
    token = tmp_path / "data" / "discord.json"
    link = discord.DiscordLink(store, token, said.append)
    try:
        assert link.status() == {"state": "off"} and link._thread is None
        store.update({"discord": {"enabled": True}})
        wait_for(lambda: link.status()["state"] == "setup")
        store.update({"discord": CONFIG})
        link.reconnect()  # "Speichern und verbinden" ruft beides auf, gefragt wird trotzdem nur einmal
        wait_for(lambda: link.status()["state"] == "ok")
        assert len(calls) == 1 and sum(m.get("cmd") == "AUTHORIZE" for _, m in fake.seen) == 1
        assert link.status()["channel"] == "Boxenfunk" and [m["me"] for m in link.status()["members"]] == [True, False]
        fake.event("VOICE_STATE_CREATE", state("3", "Eva"))
        wait_for(lambda: said)
        assert said == [[event("joined", "3", "Eva")]]
        assert link.people() == [{"id": "3", "name": "Eva"}, {"id": "2", "name": "Max"}]
        fake.conn.shutdown(socket.SHUT_RDWR)  # Discord wird beendet und wieder gestartet
        wait_for(lambda: link.status()["state"] != "ok")
        wait_for(lambda: link.status()["state"] == "ok")
        assert len(calls) == 1 and token.exists()
        store.update({"discord": {"enabled": False}})
        wait_for(lambda: link.status()["state"] == "off")
        store.update({"discord": {"client_id": "", "client_secret": ""}})
        assert not token.exists()
    finally:
        link.close()
    assert not link._thread.is_alive()


def test_link_does_not_ask_on_its_own_and_stops_after_a_refusal(fake, tmp_path, monkeypatch):
    calls = grants(monkeypatch, "gut")
    store = SettingsStore(None)
    store.update({"discord": CONFIG})
    link = discord.DiscordLink(store, None, lambda e: None)  # beim Start der Anwendung
    try:
        wait_for(lambda: link.status()["state"] == "login")
        assert not calls
        fake.refuse = {"code": 5000, "message": "invalid_scope"}
        link.reconnect()
        wait_for(lambda: link.status()["state"] == "error")
        assert "invalid_scope" in link.status()["message"]
        fake.refuse = None
        link.reconnect()
        wait_for(lambda: link.status()["state"] == "ok")
    finally:
        link.close()


def test_muted_in_discord_while_talking(fake, tmp_path, monkeypatch):
    calls, path = grants(monkeypatch, "gut", "gut"), tmp_path / "data" / "discord.json"
    monkeypatch.setattr(discord.DiscordLink, "RETRY", 0.05)
    store = SettingsStore(None)
    link = discord.DiscordLink(store, path, lambda e: None)
    scopes = lambda: [m["args"]["scopes"][-1] for _, m in fake.seen if m.get("cmd") == "AUTHORIZE"]  # noqa: E731
    try:
        store.update({"discord": CONFIG})
        wait_for(lambda: link.status()["state"] == "ok")
        link.talk(True)
        time.sleep(0.1)
        assert not fake.voice["mute"] and link.mute_state() == "off" and scopes() == ["rpc.voice.read"]
        link.talk(False)

        store.update({"listen": {"mute_discord": True}})  # Discord fragt nur nach diesem Klick
        wait_for(lambda: link.mute_state() == "ok")
        assert scopes() == ["rpc.voice.read", "rpc.voice.write"] and len(calls) == 2
        link.talk(True)
        wait_for(lambda: fake.voice["mute"])
        link.talk(False)
        wait_for(lambda: not fake.voice["mute"])

        for already in ("mute", "deaf"):  # wer schon stumm war, bleibt es
            fake.voice[already] = True
            link.talk(True)
            time.sleep(0.1)
            link.talk(False)
            time.sleep(0.1)
            assert fake.voice[already]
            fake.voice[already] = False

        link.talk(True)
        wait_for(lambda: fake.voice["mute"])
        fake.conn.shutdown(socket.SHUT_RDWR)  # Verbindung weg, Discord bleibt stumm
        link.talk(False)
        wait_for(lambda: not fake.voice["mute"])
        link.talk(True)
        wait_for(lambda: fake.voice["mute"])
    finally:
        link.close()
    assert not fake.voice["mute"] and not path.with_name("discord-stumm").exists()  # auch beim Beenden wieder offen


def test_microphone_opens_again_after_a_crash(fake, tmp_path):
    path = tmp_path / "data" / "discord.json"
    discord.save_token(path, "1" * 18, {"access_token": "gut", "refresh_token": "", "expires_at": time.time() + 1e6, "mute": True})
    path.with_name("discord-stumm").touch()
    fake.voice["mute"] = True
    store = SettingsStore(None)
    store.update({"discord": CONFIG})
    link = discord.DiscordLink(store, path, lambda e: None)
    try:
        wait_for(lambda: not fake.voice["mute"])
        wait_for(lambda: not path.with_name("discord-stumm").exists())
    finally:
        link.close()


def test_without_permission_to_mute_the_rest_goes_on(fake, tmp_path, monkeypatch, capsys):
    grants(monkeypatch, "gut")
    printed = []
    store = SettingsStore(None)
    link = discord.DiscordLink(store, tmp_path / "data" / "discord.json", lambda e: None)
    try:
        store.update({"discord": CONFIG})
        wait_for(lambda: link.status()["state"] == "ok")
        fake.refuse = {"code": 5000, "message": "invalid_scope"}
        store.update({"listen": {"mute_discord": True}})
        wait_for(lambda: printed.append(capsys.readouterr().out) or "Stummschalten nicht" in "".join(printed))
        wait_for(lambda: link.mute_state() == "consent")
        assert link.status()["channel"] == "Boxenfunk"
        link.talk(True)
        time.sleep(0.1)
        assert not fake.voice["mute"]
    finally:
        link.close()


def test_settings_names_and_api(tmp_path):
    from myraceengineer.garage61 import Garage61Service
    from myraceengineer.runtime import Runtime
    from myraceengineer.voice.speaker import CallbackSpeaker

    store = SettingsStore(tmp_path / "settings.json")
    store.update({"discord": {**CONFIG, "enabled": False}})
    view = public_view(store.get())["discord"]
    assert view["client_secret"] == "" and view["client_secret_set"] and view["client_secret_hint"] == "…1234"
    for bad in ({"client_id": "abc"}, {"client_secret": "a b"}, {"enabled": 1}):
        with pytest.raises(SettingsError):
            store.update({"discord": bad})
    (tmp_path / "old.json").write_text(json.dumps({"voice": {"callouts": ["laps"]}, "mode": {
        "coaching_callouts": [], "race_callouts": ["laps"], "callouts_version": 5}}))
    old = SettingsStore(tmp_path / "old.json").get()
    assert old["callouts"]["training"] == ["laps", "discord", "friends", "rejoin", "asetek", "session", "team", "setup"]
    assert old["callouts"]["race"] == ["laps", "friends", "rejoin", "asetek", "session", "start", "stints", "team"]
    assert [discord.sayable_name(n) for n in ("[TSR] Max Muster | 44", "xX_Eva_Xx", "🏁🏁", "O'Neil (Tim)")] == [
        "Max Muster", "xX Eva Xx", "", "O'Neil"]

    said = []
    rt = Runtime(store, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)), Garage61Service(lambda: ""),
                 tmp_path / "sessions", tmp_path / "voices")
    try:
        server = rt.open_dashboard("127.0.0.1", 0)
        assert server.handle_api("GET", "/api/discord", {}) == {"state": "off", "people": [], "avatars": {}, "own_picture": None}
        assert rt.snapshot()["discord"] == {"state": "off"}
        store.update({"discord": {"display": False}})
        assert rt.snapshot()["discord"] is None
        rt._on_discord([DiscordEvent("joined", "Max")])  # ohne Session: keine Ansage, kein Fehler
        store.update({"callouts": {"race": ["discord"]}})  # die Demo ist ein Rennen
        rt.demo.start(None)
        wait_for(lambda: rt.controller is not None and isinstance(rt.controller.speaker, CallbackSpeaker))
        rt._on_discord([DiscordEvent("joined", "Max"), DiscordEvent("joined", "🏁"), DiscordEvent("left", "Eva")])
        wait_for(lambda: "Max und Jemand sind im Sprachkanal." in said and "Eva hat den Sprachkanal verlassen." in said)
        store.update({"callouts": {"race": ["laps"]}})
        said.clear()
        rt._on_discord([DiscordEvent("left", "Max")])
        assert not any("Max" in text for text in said)
    finally:
        rt.close()
