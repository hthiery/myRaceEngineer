"""Tray-Anwendung: mehrere Sessions nacheinander, Menü und Einstellungen."""

import json
import socket
import struct
import sys
import time
import urllib.request
import zlib
from types import SimpleNamespace

import pytest

from myraceengineer import app as app_module
from myraceengineer.app import App
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.tray import COLORS, Item, icon_png
from myraceengineer.voice.speaker import CallbackSpeaker


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Waiting(SimulatedSource):
    """iRacing läuft (noch) nicht."""

    def connect(self):
        return False


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    apps, opened = [], []
    monkeypatch.setattr(app_module.webbrowser, "open", opened.append)
    monkeypatch.setattr(app_module, "list_voices", lambda d: [
        {"name": "thorsten", "label": "Thorsten (Piper)", "culture": "de-DE"}, {"name": "Zira", "culture": "en-US"}])
    monkeypatch.setattr(app_module, "RETRY_S", 0.02)

    def make(source=Waiting):
        store = SettingsStore(tmp_path / "settings.json")
        runtime = Runtime(store, lambda v: CallbackSpeaker(lambda text, prio: None),
                          Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices")
        app = App(runtime, source, 0)
        apps.append(app)
        app.opened = opened
        app.start()
        return app

    yield make
    for app in apps:
        app.close()


def find(items, *path):
    for text in path:
        item = next(i for i in items if i.text == text)
        items = item.children
    return item


def test_follows_one_session_after_another(make_app, tmp_path):
    sources = []

    def source():
        n = len(sources)
        sources.append(SimulatedSource(laps=1, realtime=False, seed=n) if n < 2 else Waiting())
        return sources[-1]

    app = make_app(source)
    assert wait_for(lambda: len(sources) == 3 and app.runtime.info is None)
    assert len(list((tmp_path / "sessions").iterdir())) >= 1  # aufgezeichnet
    assert app.status() == ("waiting", "myRaceEngineer – Wartet auf iRacing")
    assert app.runtime.demo.status()["available"]  # nach der Session wieder möglich
    assert not app.runtime.snapshot()["connected"]


def test_failing_session_does_not_end_the_app(make_app):
    calls = []

    class Broken(SimulatedSource):
        def session_info(self):
            calls.append(1)
            raise RuntimeError("kaputt")

    app = make_app(Broken)
    assert wait_for(lambda: len(calls) >= 3)
    assert app._thread.is_alive()


def test_missing_source_is_reported_and_the_app_keeps_running(make_app, capsys):
    def missing():
        raise RuntimeError("pyirsdk ist nicht installiert: pip install pyirsdk")

    app = make_app(missing)
    app._thread.join(5)
    assert not app._thread.is_alive()
    assert "iRacing-Anbindung nicht verfügbar: pyirsdk ist nicht installiert" in capsys.readouterr().out
    assert app.status() == ("waiting", "myRaceEngineer – iRacing-Anbindung nicht verfügbar")
    find(app.menu(), "Demo starten", "Erfundene Strecke").action()  # Demo geht trotzdem
    assert app.status()[0] == "demo"


def test_menu_changes_settings(make_app):
    app = make_app()
    assert wait_for(lambda: app._voices)
    menu = app.menu()
    assert not menu[0].enabled and menu[0].text == "Wartet auf iRacing"
    find(menu, "Modus", "Coaching").action()
    find(menu, "Lautstärke", "60 %").action()
    find(menu, "Stimme", "Thorsten (Piper)").action()
    find(menu, "Sprachansagen").action()
    st = app.store.get()
    assert st["mode"]["active"] == "coaching"
    assert (st["voice"]["volume"], st["voice"]["name"], st["voice"]["enabled"]) == (60, "thorsten", False)
    menu = app.menu()
    assert find(menu, "Modus", "Coaching").checked and not find(menu, "Modus", "Auto").checked
    assert "Zira" not in [i.text for i in find(menu, "Stimme").children]  # nur Stimmen zur Sprache
    find(menu, "Alle Einstellungen …").action()
    assert app.opened[-1].endswith("/#settings")
    find(menu, "Sprache der Ansagen", "English").action()
    assert app.menu()[0].text == "Waiting for iRacing"


def test_demo_from_the_menu(make_app):
    app = make_app()
    find(app.menu(), "Demo starten", "Erfundene Strecke").action()
    assert app.status()[0] == "demo"
    assert wait_for(lambda: app.runtime.snapshot()["connected"])
    find(app.menu(), "Demo stoppen").action()
    assert app.status()[0] == "waiting"


def test_sharing_on_the_network_rebinds_the_dashboard(make_app):
    app = make_app()
    port = app.port
    assert app.runtime.server.host == "127.0.0.1"
    for lan, host in ((True, "0.0.0.0"), (False, "127.0.0.1")):
        app.store.update({"app": {"lan": lan}})
        assert wait_for(lambda: app.runtime.server is not None and app.runtime.server.host == host)
        assert app.runtime.server.port == port
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/live", timeout=5) as res:
            assert json.load(res)["available"]
    assert app_module._already_running(port)
    with pytest.raises(SettingsError):
        validate({"app": {"lan": "ja"}})


def test_rebinding_works_while_a_live_view_is_open(make_app):
    app = make_app()
    port = app.port
    for lan, host in ((True, "0.0.0.0"), (False, "127.0.0.1")):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/live/stream", timeout=5) as stream:
            assert stream.readline()
            app.store.update({"app": {"lan": lan}})
            assert wait_for(lambda: app.runtime.server is not None and app.runtime.server.host == host)
        assert app.runtime.server.port == port


def test_second_start_only_opens_the_dashboard(make_app, tmp_path):
    app = make_app()
    args = SimpleNamespace(port=app.port, config=str(tmp_path / "x.json"), data_dir=str(tmp_path), no_browser=False)
    assert app_module.run(args) == 0
    assert app.opened == [f"http://127.0.0.1:{app.port}/#live"]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        assert not app_module._already_running(s.getsockname()[1])


def test_icon_is_a_png():
    png = icon_png(16, "live")
    assert png.startswith(b"\x89PNG") and struct.unpack(">II", png[16:24]) == (16, 16)


def test_icon_shows_the_logo_and_the_state():
    def pixels(png):
        at = png.index(b"IDAT")
        raw = zlib.decompress(png[at + 4:at + 4 + struct.unpack(">I", png[at - 4:at])[0]])
        return [[tuple(raw[y * 129 + 1 + x * 4:y * 129 + 5 + x * 4]) for x in range(32)] for y in range(32)]

    plain, live = pixels(icon_png(32)), pixels(icon_png(32, "live"))
    assert plain[0][0][3] == 0 and plain[4][16][3] == plain[28][16][3] == 255  # runde Ecke, dunkle Fläche
    assert max(min(p[:3]) for row in plain for p in row) > 200  # weiße Schrift
    assert live[25][25] == (*COLORS["live"], 255) != plain[25][25] and live[8][8] == plain[8][8]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-Tray")
def test_windows_menu_matches_the_items():
    from myraceengineer.tray import WindowsTray

    tray = WindowsTray(lambda: ("waiting", "Test"), list, lambda: None)
    try:
        assert all(tray._icons.values())
        done, actions = [], []
        menu = tray.build_menu([Item("Titel", enabled=False), Item(), Item("Mehr", children=[Item("A", lambda: done.append("A"))]),
                                Item("B", lambda: done.append("B"), checked=True)], actions)
        assert tray._user.GetMenuItemCount(menu) == 4
        assert tray._user.GetMenuItemID(menu, 3) == 3 and tray._user.GetMenuState(menu, 3, 0) & 0x8
        actions[1]()
        actions[2]()
        assert done == ["A", "B"]
        tray._user.DestroyMenu(menu)
    finally:
        tray.stop()
        tray.run()  # arbeitet das Schließen ab und kehrt zurück
