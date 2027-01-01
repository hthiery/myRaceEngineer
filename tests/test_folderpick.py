import json
import sys
import threading

import pytest

from myraceengineer import folderpick
from myraceengineer.dashboard.api import ApiError
from myraceengineer.dashboard.server import DashboardServer
from test_devtools import call, wait_for


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(folderpick, "available", lambda: True)
    srv = DashboardServer(tmp_path, port=0)
    srv.start()
    yield srv
    srv.stop()


def test_picked_folder_comes_back(server, monkeypatch):
    asked = []
    monkeypatch.setattr(folderpick, "_show", lambda title, start: asked.append((title, start)) or "G:\\Meine Ablage\\Setups")
    status, body = call(server.url + "api/pick-folder", {"title": "T" * 500, "folder": "C:\\x"})
    assert (status, json.loads(body)) == (200, {"folder": "G:\\Meine Ablage\\Setups"})
    assert asked == [("T" * folderpick.MAX_TITLE, "C:\\x")]
    monkeypatch.setattr(folderpick, "_show", lambda title, start: None)
    assert json.loads(call(server.url + "api/pick-folder", {"title": "", "folder": ""})[1]) == {"folder": None}
    assert call(server.url + "api/pick-folder", {"title": 1, "folder": ""})[0] == 400


def test_only_one_window_at_a_time(server, monkeypatch):
    opened, close = threading.Event(), threading.Event()
    monkeypatch.setattr(folderpick, "_show", lambda title, start: opened.set() or close.wait(10) and None)
    first = threading.Thread(target=call, args=(server.url + "api/pick-folder", {"title": "", "folder": ""}))
    first.start()
    try:
        assert opened.wait(5)
        assert call(server.url + "api/pick-folder", {"title": "", "folder": ""})[0] == 409
    finally:
        close.set()
        first.join()
    wait_for(lambda: not folderpick._open.locked())


def test_other_devices_cannot_open_the_window(server, monkeypatch):
    monkeypatch.setattr(folderpick, "_show", lambda title, start: pytest.fail("Fenster geöffnet"))
    with pytest.raises(ApiError) as exc:
        server.handle_api("POST", "/api/pick-folder", {}, {"title": "", "folder": ""}, local=False)
    assert exc.value.status == 403


@pytest.mark.skipif(sys.platform == "win32", reason="dort ginge ein echtes Fenster auf")
def test_without_windows_there_is_no_window():
    assert not folderpick.available()
    with pytest.raises(OSError):
        folderpick.pick()
