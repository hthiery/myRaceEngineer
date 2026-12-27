"""Versionsprüfung auf GitHub, ohne Netz."""

import time
import urllib.error

import pytest

from myraceengineer.dashboard import DashboardServer
from myraceengineer.settings import SettingsStore
from myraceengineer.updates import Updates, check

DEV = "0.3.1-dev.170+ec94329"


def tags(*names):
    return lambda path: [{"name": n} for n in names]


def compared(ahead, behind):
    return lambda path: {"ahead_by": ahead, "behind_by": behind}


def fails(code):
    def ask(path):
        raise urllib.error.HTTPError(path, code, "", None, None)
    return ask


@pytest.mark.parametrize("version, ask, state", [
    ("0.3.0", tags("0.3.0", "0.2.0"), "current"), ("0.3.0", tags("0.9.0", "0.10.0", "unsinn"), "outdated"),
    ("0.4.0", tags("0.3.0"), "current"), ("0.3.0", tags(), "current"),
    (DEV, compared(0, 0), "current"), (DEV, compared(3, 0), "outdated"), (DEV, compared(3, 2), "outdated"),
    (DEV, compared(0, 2), "unpublished"), (DEV + ".dirty", compared(0, 0), "unpublished"), (DEV + ".dirty", compared(1, 0), "outdated"),
    (DEV, fails(404), "unpublished"), ("0.3.1-dev.3", fails(500), "unknown"), ("0.0.0-unknown", fails(500), "unknown")])
def test_check(version, ask, state):
    assert check(version, ask)["state"] == state


def test_outdated_says_what_is_new():
    assert check("0.3.0", tags("0.9.0", "v0.10.0")) == {
        "state": "outdated", "latest": "0.10.0", "url": "https://github.com/hthiery/myRaceEngineer/releases/tag/v0.10.0"}
    paths = []
    found = check(DEV, lambda path: paths.append(path) or {"ahead_by": 30, "behind_by": 0})
    assert found == {"state": "outdated", "commits": 30, "url": "https://github.com/hthiery/myRaceEngineer/compare/ec94329...main"}
    assert paths == ["/compare/ec94329...main?per_page=1&page=2"]


def settled(updates, **kw):
    updates.status(**kw)
    for _ in range(200):
        if not (st := updates.status())["busy"]:
            return st
        time.sleep(0.01)
    raise AssertionError("wird nicht fertig")


def test_asks_rarely_and_only_when_wanted(monkeypatch):
    asked, on, answer = [], [False], [compared(0, 0)]
    up = Updates(DEV, lambda: on[0], lambda path: asked.append(path) or answer[0](path))
    assert up.status()["state"] == "off" and not asked
    on[0] = True
    assert settled(up)["state"] == "current" and len(asked) == 1
    assert settled(up, now=True)["state"] == "current" and len(asked) == 1  # gerade erst gefragt
    monkeypatch.setattr("myraceengineer.updates.ASK_AGAIN_S", 0.0)
    answer[0] = compared(2, 0)
    assert settled(up, now=True)["commits"] == 2 and len(asked) == 2
    answer[0] = fails(403)
    assert settled(up, now=True)["commits"] == 2 and len(asked) == 3  # bleibt bekannt


def test_button_works_while_switched_off():
    up = Updates(DEV, lambda: False, compared(4, 0))
    assert up.status()["state"] == "off"
    assert settled(up, now=True)["commits"] == 4
    on = [True]
    up = Updates(DEV, lambda: on[0], compared(4, 0))
    assert settled(up, now=True)["commits"] == 4
    on[0] = False
    assert up.status()["state"] == "off"  # ausgeschaltet verschwindet der Hinweis


def test_error_without_an_earlier_answer():
    assert settled(Updates(DEV, lambda: True, fails(403)))["state"] == "error"


def test_api(tmp_path):
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), updates=Updates(DEV, lambda: True, compared(1, 0)))
    try:
        assert server.version == DEV
        settled(server.updates)
        assert server.handle_api("GET", "/api/update", {}, None)["state"] == "outdated"
        assert server.handle_api("POST", "/api/update", {}, {})["version"] == DEV
    finally:
        server.httpd.server_close()
    server = DashboardServer(tmp_path, port=0)
    try:
        assert server.handle_api("GET", "/api/update", {}, None) == {"state": "off", "busy": False}
    finally:
        server.httpd.server_close()
