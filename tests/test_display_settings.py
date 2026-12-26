"""Sprache, Hell/Dunkel, umgedrehte Ansicht und Demo-Strecke stehen in der Einstellungsdatei."""

import json
import urllib.request

import pytest

from myraceengineer.dashboard.server import DashboardServer
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.version import short


@pytest.mark.parametrize("bad", [{"lang": "fr"}, {"theme": "red"}, {"flipped": 1}, {"demo_track": 5}, {"demo_scenario": None}])
def test_checked(bad):
    with pytest.raises(SettingsError):
        validate({"display": bad})


def test_saved_in_file_and_written_into_the_page(tmp_path):
    path = tmp_path / "settings.json"
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(path))
    server.start()
    try:
        display = {"lang": "en", "theme": "dark", "flipped": True, "demo_track": 'a"><b>', "demo_scenario": "pit"}
        request = urllib.request.Request(server.url + "api/settings", json.dumps({"display": display}).encode(),
                                         {"Content-Type": "application/json"}, method="PUT")
        urllib.request.urlopen(request).close()
        with urllib.request.urlopen(server.url) as res:
            page = res.read().decode()
        with urllib.request.urlopen(server.url + "api/settings") as res:
            assert json.load(res)["version"] == server.version  # ausführlich nur in den Einstellungen
    finally:
        server.stop()
    assert json.loads(path.read_text(encoding="utf-8"))["display"] == display
    assert SettingsStore(path).get()["display"] == display
    assert f'id="app-version">{short(server.version)}</small>' in page
    head = page.split("<head>")[0]
    assert 'data-theme="dark"' in head and "&quot;flipped&quot;: true" in head and "<b>" not in head
