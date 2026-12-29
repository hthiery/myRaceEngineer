"""Profilbilder aus Discord."""

import time
import urllib.error
import urllib.request

import pytest

from myraceengineer import avatars, discord
from myraceengineer.dashboard import DashboardServer
from myraceengineer.settings import SettingsStore

OLD, NEW = "a" * 32, "a_" + "b" * 32
PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def fetch(uid, key):
        calls.append((uid, key))
        if uid == "9":
            raise OSError("kein Netz")
        return PNG + key.encode()
    monkeypatch.setattr(avatars, "fetch", fetch)
    return calls


def settle(box):
    end = time.monotonic() + 5
    while box._busy and time.monotonic() < end:
        time.sleep(0.01)
    assert not box._busy


def test_only_friends_are_loaded_kept_and_removed(tmp_path, asked):
    box = avatars.Avatars(tmp_path / "x")
    box.want({"1": OLD})
    assert not asked and box.urls() == {}
    box.keep({"1", "2", "9"})
    for _ in range(3):
        box.want({"1": OLD, "2": "../../boese", "3": OLD, "9": OLD})
        settle(box)
    assert asked == [("1", OLD), ("9", OLD)]  # jedes Bild einmal, auch das fehlgeschlagene
    assert box.url("1") == "/avatars/1?v=aaaaaaaa" and box.image("9") is None
    box.want({"1": NEW})
    settle(box)
    assert [p.name for p in (tmp_path / "x").iterdir()] == [f"1-{NEW}.png"]
    again = avatars.Avatars(tmp_path / "x")  # nach einem Neustart ohne Discord
    assert again.image("1") == PNG + NEW.encode()
    again.keep(set())
    assert again.urls() == {} and not list((tmp_path / "x").iterdir())


def test_removed_picture_disappears(tmp_path, asked):
    box = avatars.Avatars(None)
    box.keep({"1"})
    box.want({"1": OLD})
    settle(box)
    box.want({"1": None})
    assert box.urls() == {}


@pytest.mark.parametrize("body", [b"<html>", PNG + b"x" * avatars.MAX_BYTES])
def test_fetch_accepts_small_png_only(monkeypatch, body):
    import io

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: io.BytesIO(body))
    with pytest.raises(ValueError):
        avatars.fetch("1", OLD)


def test_link_and_server(tmp_path, asked):
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"friends": {"list": [{"iracing_name": "Ana", "discord": "ana"}]}})
    link = discord.DiscordLink(store, tmp_path / "discord.json", lambda e: None)
    client = discord.Client.__new__(discord.Client)
    client.channel, client.user_id = {"id": "1", "name": "Box"}, "0"
    client.members = {uid: discord._member({"user": {"id": uid, "username": name, "avatar": OLD}}) for uid, name in (("5", "ana"), ("6", "fremd"))}
    srv = DashboardServer(tmp_path / "sessions", port=0, settings=store, discord=link)
    srv.start()
    try:
        link._meet(client)
        settle(link.avatars)
        link._set("ok", client=client)
        assert asked == [("5", OLD)]
        assert [m["avatar"] for m in link.status()["members"]] == ["/avatars/5?v=aaaaaaaa", None]
        base = f"http://127.0.0.1:{srv.port}"
        with urllib.request.urlopen(base + "/avatars/5?v=aaaaaaaa", timeout=5) as res:
            assert res.headers["Content-Type"] == "image/png" and res.read().startswith(PNG)
        for path in ("/avatars/6", "/avatars/../settings.json", "/avatars/"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + path, timeout=5)
        plan = {"rows": [{"driver": "Ingo R", "me": True}, {"driver": "ANA", "me": False}, {"driver": "", "me": False}, {"driver": "Tim", "me": False}]}
        assert link.pictures({"stints": plan}) == {"ANA": "/avatars/5?v=aaaaaaaa"} == link.pictures({"waiting": {"driver": "ANA"}, "stints": plan})
        assert link.pictures({"stints": None, "stints_ahead": plan}) == {"ANA": "/avatars/5?v=aaaaaaaa"}  # vor dem Rennen
        assert link.pictures({}) == link.pictures({"stints": None, "waiting": None}) == {}
        store.update({"friends": {"list": []}})
        assert link.avatars.urls() == {}
    finally:
        srv.stop()
        link.close()


def test_own_picture(tmp_path, asked):
    store = SettingsStore(None)
    store.update({"discord": {"client_id": "123456789012345678", "client_secret": "geheim1234"}})
    link = discord.DiscordLink(store, None, lambda e: None)
    client = discord.Client.__new__(discord.Client)
    client.channel, client.user_id = {"id": "1", "name": "Box"}, "5"
    client.members = {uid: discord._member({"user": {"id": uid, "username": name, "avatar": OLD}}) for uid, name in (("5", "ich"), ("6", "fremd"))}
    try:
        for _ in range(3):
            link._meet(client)
            settle(link.avatars)
        link._set("ok", client=client)
        assert asked == [("5", OLD)] and [bool(m["avatar"]) for m in link.status()["members"]] == [True, False]
        assert link.people() == [{"id": "6", "name": "fremd"}]  # man selbst wird nicht als Freund vorgeschlagen
        store.update({"friends": {"list": [{"iracing_name": "Ana"}]}})
        assert link.pictures({"stints": {"rows": [{"driver": "Ingo R", "me": True}]}}) == {"Ingo R": link.own_picture()}
        assert link.avatars.url("5")  # Änderungen an den Freunden lassen es stehen
        store.update({"discord": {"client_id": "", "client_secret": ""}})
        link._meet(client)  # die alte Verbindung läuft noch einen Moment
        assert link.avatars.urls() == {}
    finally:
        link.close()


def test_own_picture_without_a_voice_channel(asked):
    store = SettingsStore(None)
    store.update({"discord": {"client_id": "123456789012345678", "client_secret": "geheim1234"}})
    link = discord.DiscordLink(store, None, lambda e: None)
    client = discord.Client.__new__(discord.Client)
    client.channel, client.members = None, {}
    client._command = lambda command, args: {"user": {"id": "5", "username": "ich", "avatar": OLD}}
    try:
        client.login("token")
        link._meet(client)
        settle(link.avatars)
        assert asked == [("5", OLD)] and link.own_picture() == "/avatars/5?v=aaaaaaaa"
    finally:
        link.close()
