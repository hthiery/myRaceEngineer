"""Overlay unter /overlay.html, unter "Funktionen" abschaltbar."""

import urllib.error
import urllib.request

import pytest

from myraceengineer.dashboard.server import DashboardServer
from myraceengineer.settings import SettingsStore


def test_overlay_can_be_switched_off(tmp_path):
    store = SettingsStore(None)
    server = DashboardServer(tmp_path, port=0, settings=store)
    server.start()
    try:
        page = urllib.request.urlopen(server.url + "overlay.html").read().decode()
        assert 'src="/overlay.js"' in page
        assert urllib.request.urlopen(server.url + "overlay.js").status == 200
        store.update({"features": {"overlay": False}})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(server.url + "overlay.html")
        assert error.value.code == 404
    finally:
        server.stop()
