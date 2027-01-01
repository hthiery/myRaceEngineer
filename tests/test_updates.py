"""Versionsprüfung auf GitHub, ohne Netz."""

import threading
import time
import urllib.error
from email.message import Message

import pytest

from myraceengineer.dashboard import DashboardServer
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.updates import Updates, check
from myraceengineer.voice.speaker import NullSpeaker

DEV = "0.3.1-dev.170+ec94329"


DATE = "2026-12-27T08:00:00Z"
COMMIT = {"sha": "abcdef0123456", "commit": {"message": "Neu\n\nmehr", "committer": {"date": DATE}}}


def release(tag, **kw):
    return {"tag_name": tag, "draft": False, "prerelease": False, "assets": [], **kw}


def github(ahead=0, behind=0, tags=("0.3.0",), since_tag=170, code=None, releases=None):
    """GitHub-Antworten; ahead und behind = main gegenüber der laufenden Version."""
    def ask(path):
        if path.startswith("/tags"):
            return [{"name": n} for n in tags]
        if path.startswith("/releases"):
            return [release(n) for n in tags] if releases is None else releases
        if path.startswith("/commits"):
            return [COMMIT]
        if path.startswith("/compare/ec94329...main?"):
            if code:
                raise urllib.error.HTTPError(path, code, "", None, None)
            assert path.endswith(("&page=2", f"&page={ahead}"))
            return {"ahead_by": ahead, "behind_by": behind, "base_commit": COMMIT, "merge_base_commit": COMMIT, "commits": [COMMIT]}
        assert path == f"/compare/{tags[-1]}...abcdef0123456?per_page=1&page=2"
        return {"ahead_by": since_tag, "behind_by": 0}
    return ask


def offline(path):
    raise OSError("kein Netz")


@pytest.mark.parametrize("version, ask, state", [
    ("0.3.0", github(), "current"), ("0.3.0", github(tags=("unsinn", "0.9.0", "0.10.0")), "outdated"),
    ("0.4.0", github(), "current"), ("0.3.0", github(tags=()), "current"),
    (DEV, github(), "current"), (DEV, github(3), "outdated"), (DEV, github(3, 2), "outdated"),
    (DEV, github(0, 2), "unpublished"), (DEV + ".dirty", github(), "unpublished"), (DEV + ".dirty", github(1), "outdated"),
    (DEV, github(code=404), "unpublished"), ("0.3.1-dev.3", github(), "unknown"), ("0.0.0-unknown", github(), "unknown")])
def test_check(version, ask, state):
    assert check(version, ask)["state"] == state


def test_says_what_is_new():
    found = check("0.3.0", github(tags=("0.9.0", "v0.10.0"), since_tag=2))
    assert (found["latest"], found["release"]) == ("0.10.0", "0.10.0")
    assert found["url"] == "https://github.com/hthiery/myRaceEngineer/releases/tag/v0.10.0"
    assert found["main"] == {"version": "0.10.1-dev.2+abcdef0", "date": DATE, "title": "Neu"}
    found = check(DEV, github(30))
    assert found["commits"] == 30 and found["date"] == DATE and found["release"] == "0.3.0"
    assert found["url"] == "https://github.com/hthiery/myRaceEngineer/compare/ec94329...main"
    assert check(DEV, github(since_tag=0))["main"]["version"] == "0.3.0"  # main steht genau auf dem Tag
    assert check(DEV, github(tags=()))["main"]["version"] == "abcdef0"


def test_only_published_releases_count():
    drafts = [release("0.5.0", draft=True), release("0.4.0", prerelease=True), release("0.3.0")]
    found = check("0.3.0", github(tags=("0.3.0", "0.5.0"), releases=drafts))
    assert (found["state"], found["release"]) == ("current", "0.3.0")
    assert check("0.3.0", github(tags=("0.3.0", "0.5.0"), releases=[]))["release"] is None


def test_setup_file_is_offered_only_with_a_checksum():
    asset = {"name": "myRaceEngineer-Setup-0.4.0.exe", "size": 25, "digest": "sha256:" + "a" * 64, "browser_download_url": "https://example.com/x.exe"}

    def offered(**kw):
        assets = [{"name": "notes.txt", "size": 1, "digest": None}, {**asset, **kw}]
        return check("0.3.0", github(tags=("0.3.0", "0.4.0"), releases=[release("0.4.0", assets=assets)]))["setup"]
    assert offered() == {"name": asset["name"], "size": 25, "sha256": "a" * 64,
                         "url": "https://github.com/hthiery/myRaceEngineer/releases/download/0.4.0/myRaceEngineer-Setup-0.4.0.exe"}
    assert offered(digest=None) is offered(name="../boese.exe") is offered(size=0) is None


@pytest.mark.parametrize("ahead", [0, 3])
def test_latest_comes_from_the_same_answer(ahead):
    """Kurz nach einem Merge kennt GitHub unter /commits noch den vorigen Stand."""
    def ask(path):
        assert not path.startswith("/commits")
        return github(ahead)(path)
    assert check(DEV, ask)["main"]["version"] == "0.3.1-dev.170+abcdef0"


def settled(updates, **kw):
    updates.status(**kw)
    for _ in range(200):
        if not (st := updates.status())["busy"]:
            return st
        time.sleep(0.01)
    raise AssertionError("wird nicht fertig")


def test_asks_rarely_and_only_when_wanted(monkeypatch):
    asked, on, answer = [], [False], [github(0)]
    up = Updates(DEV, lambda: on[0], lambda path: asked.append(path) or answer[0](path))
    assert up.status()["state"] == "off" and not asked
    on[0] = True
    assert settled(up)["state"] == "current" and asked
    once = len(asked)
    assert settled(up, now=True)["state"] == "current" and len(asked) == once  # gerade erst gefragt
    monkeypatch.setattr("myraceengineer.updates.ASK_AGAIN_S", 0.0)
    answer[0] = github(2)
    assert settled(up, now=True)["commits"] == 2 and len(asked) > once
    twice = len(asked)
    answer[0] = offline
    assert settled(up, now=True)["commits"] == 2 and len(asked) == twice + 1  # bleibt bekannt


def test_button_works_while_switched_off():
    up = Updates(DEV, lambda: False, github(4))
    assert up.status()["state"] == "off"
    assert settled(up, now=True)["commits"] == 4
    on = [True]
    up = Updates(DEV, lambda: on[0], github(4))
    assert settled(up, now=True)["commits"] == 4
    on[0] = False
    assert up.status()["state"] == "off"  # ausgeschaltet verschwindet der Hinweis


def test_error_without_an_earlier_answer():
    found = settled(Updates(DEV, lambda: True, offline))
    assert found["state"] == "error" and found["failed"] == {"reason": "offline", "until": None}


@pytest.mark.parametrize(("code", "headers", "failed"), [
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1798806659"}, {"reason": "limit", "until": 1798806659}),
    (429, {"X-RateLimit-Remaining": "0"}, {"reason": "limit", "until": None}),
    (403, {"X-RateLimit-Remaining": "12"}, {"reason": "offline", "until": None}),
    (500, {}, {"reason": "offline", "until": None}),
])
def test_tells_the_hourly_limit_from_no_connection(monkeypatch, code, headers, failed):
    monkeypatch.setattr("myraceengineer.updates.ASK_AGAIN_S", 0.0)
    answer = [github(2)]
    up = Updates(DEV, lambda: True, lambda path: answer[0](path))
    assert settled(up)["failed"] is None
    fields = Message()
    for name, value in headers.items():
        fields[name] = value

    def refused(path):
        raise urllib.error.HTTPError(path, code, "nein", fields, None)

    answer[0] = refused
    found = settled(up, now=True)
    assert found["state"] == "outdated" and found["failed"] == failed  # was schon bekannt war, gilt weiter
    answer[0] = github(0)
    assert settled(up, now=True)["failed"] is None


def test_api(tmp_path):
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), updates=Updates(DEV, lambda: True, github(1)))
    try:
        assert server.version == DEV
        settled(server.updates)
        assert server.handle_api("GET", "/api/update", {}, None)["state"] == "outdated"
        asked = server.handle_api("POST", "/api/update", {}, {})
        assert asked["version"] == DEV and asked["installed"] is False
    finally:
        server.httpd.server_close()
    server = DashboardServer(tmp_path, port=0)
    try:
        assert server.handle_api("GET", "/api/update", {}, None) == {"state": "off", "busy": False, "installed": False}
    finally:
        server.httpd.server_close()


@pytest.mark.parametrize("on", [True, False])
def test_asks_when_the_app_starts(tmp_path, monkeypatch, on):
    asked = threading.Event()
    monkeypatch.setattr("myraceengineer.updates.fetch", lambda path: asked.set() or [])
    store = SettingsStore(None)
    store.update({"app": {"update_check": on}})
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: "", cache_dir=tmp_path / "g"), tmp_path / "s", tmp_path / "v", record=False)
    try:
        rt.open_dashboard("127.0.0.1", 0)
        assert asked.wait(5 if on else 0.2) is on
    finally:
        rt.close()


@pytest.mark.parametrize("change, session, restarted, spoken", [
    ({}, False, None, 1), ({"app": {"update_voice": False}}, False, None, 0), ({"voice": {"enabled": False}}, False, None, 0),
    ({}, True, None, 0), ({}, False, "crash", 0)])
def test_new_version_is_announced_once(tmp_path, monkeypatch, change, session, restarted, spoken):
    store = SettingsStore(None)
    store.update({"voice": {"lang": "de"}})
    store.update(change)
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: "", cache_dir=tmp_path / "g"), tmp_path / "s", tmp_path / "v", record=False)
    said = []
    rt.voice_test = said.append
    monkeypatch.setattr(Runtime, "current", property(lambda self: object() if session else None))
    rt.restarted = restarted
    try:
        rt._announce_update()
        rt._announce_update()
        assert said == ["Es gibt eine neue Version."] * spoken
    finally:
        rt.close()


def test_only_the_check_itself_reports_a_new_version():
    found = []
    for by_button in (False, True):
        settled(Updates(DEV, lambda: True, github(1), on_new=lambda: found.append(by_button)), now=by_button)
        time.sleep(0.05)
    settled(Updates(DEV, lambda: True, github(), on_new=lambda: found.append("aktuell")))
    assert found == [False]
