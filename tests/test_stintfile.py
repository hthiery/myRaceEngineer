import json
import urllib.error
import urllib.request

import pytest

from myraceengineer.dashboard import DashboardServer
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.stintfile import SHARED, pack, unpack

PLAN = {"enabled": True, "name": "24 h Spa", "for_team": "GT3", "drivers": ["Ana Beispiel", "Tim Muster"], "rows": [{"driver": "Ana Beispiel", "minutes": 0}, {"driver": "Tim Muster", "minutes": 50}],
        "stint_by": "fuel", "stint_minutes": 55, "change_minutes": [60], "stops": 3, "window_laps": 4, "event_id": 33, "start_time": "19:00", "race_minutes": 240}
MINE = validate({"profile": {"name": "Tim Muster"}, "stints": {"window_laps": 7, "drivers": ["Alt"], "change_minutes": [10], "event_id": 5}})


def text(**changes):
    return json.dumps({**pack(PLAN), **changes})


def test_everything_the_team_shares_arrives():
    got = unpack(json.dumps(pack(validate({"stints": PLAN})["stints"])), MINE)
    assert got == {**PLAN, "window_laps": 7, "changed": 0, "changed_by": "", "team": ""}  # die Vorwarnung bleibt die eigene
    assert set(DEFAULTS["stints"]) == {*SHARED, "enabled", "window_laps", "changed", "changed_by", "team"}  # ein neues Feld: gehört es zum Plan?


def test_missing_fields_do_not_mix_two_plans():
    got = unpack(text(stints={"drivers": ["Ana Beispiel", "Tim Muster"], "farbe": "rot"}), MINE)
    assert got["drivers"] == PLAN["drivers"] and got["change_minutes"] == [] and got["event_id"] == 0 and "farbe" not in got
    assert unpack("\ufeff" + text(), MINE)["enabled"]


@pytest.mark.parametrize("bad", ["", "kein json", "[]", "{}", "[" * 100000, text(format="x"), text(version=2), text(version=0), text(version=True), text(version="1"),
                                 text(stints=[]), text(stints={}), text(stints={**PLAN, "stops": -1}), text(stints={**PLAN, "drivers": "Ana"}),
                                 text(stints={**PLAN, "drivers": [{}]}), text(stints={**PLAN, "rows": [{"driver": "A"}]}), text(stints={**PLAN, "start_time": "25:00"}),
                                 text(stints={**PLAN, "drivers": ["x" * 61]}), text(stints={**PLAN, "name": "x" * 61}), text(stints={**PLAN, "name": 5}), text(stints={**PLAN, "race_minutes": float("nan")}), text(stints={**PLAN, "stops": float("inf")})])
def test_other_files_are_refused(bad):
    with pytest.raises(SettingsError):
        unpack(bad, MINE)


def test_exchange_between_two_apps(tmp_path):
    ana, tim = SettingsStore(None), SettingsStore(None)
    ana.update({"garage61": {"token": "geheim-123"}, "friends": {"list": []}})
    tim.update({"profile": {"name": "Tim Muster"}})
    servers = [DashboardServer(tmp_path, port=0, settings=s) for s in (ana, tim)]

    def post(server, path, body):
        request = urllib.request.Request(server.url + path, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
        return json.load(urllib.request.urlopen(request, timeout=5))
    for server in servers:
        server.start()
    try:
        file = json.dumps(post(servers[0], "api/stints/export", PLAN))
        assert "geheim" not in file and set(json.loads(file)) == {"format", "version", "stints"}
        got = post(servers[1], "api/stints/import", {"text": file})
        assert got["me"] == "Tim Muster" and got["stints"]["rows"] == PLAN["rows"]
        assert tim.get()["stints"] == DEFAULTS["stints"]  # erst „Speichern“ übernimmt ihn
        for body in ({"text": "x"}, {"text": 5}, {}):
            with pytest.raises(urllib.error.HTTPError) as err:
                post(servers[1], "api/stints/import", body)
            assert err.value.code == 400
    finally:
        for server in servers:
            server.stop()
