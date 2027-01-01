import json
import math

import pytest

from myraceengineer.analysis import LapTrace, brake_point
from myraceengineer.garage61 import Garage61Service
from myraceengineer.imports import ImportStore
from myraceengineer.watchers.rivals import OFF_TRACK, ON_TRACK, RivalLap, RivalTracker, lap_table, to_lap

LENGTH = 4000.0
META = {"car": "GT3", "car_id": 1, "track": "Test", "track_id": 2, "track_config": None, "track_length_m": LENGTH}


def speed_at(p):
    """60 m/s, von 40 % an mit 10 m/s² auf 30 m/s, danach wieder beschleunigen."""
    d = (p - 0.4) * LENGTH
    if d < 0:
        return 60.0
    v2 = 3600 - 20 * d
    return math.sqrt(v2) if v2 > 900 else min(60.0, math.sqrt(900 + 10 * (d - 135)))


def drive(tracker, laps=2, hz=30, surface=lambda lap, p: ON_TRACK, official=lambda lap, t: t, idx=1, start=0.0):
    """Fährt Runden ab 90 % der Vorrunde; die offizielle Zeit erscheint 1 s nach der Linie."""
    t, p, lap, line, last, due = start, 0.9, 0, None, -1.0, None
    sub = 20
    while lap <= laps + 1 and not (lap == laps + 1 and p > 0.05):
        for _ in range(sub):
            t += 1 / hz / sub
            p += speed_at(p) / LENGTH / hz / sub
            if p >= 1:
                p -= 1
                if line is not None:
                    due = (t + 1.0, official(lap, t - line))
                line, lap = t, lap + 1
        if due and t >= due[0]:
            last, due = due[1], None
        pcts, surfaces, times = [0.5, -1.0, -1.0], [ON_TRACK] * 3, [-1.0] * 3
        pcts[idx], surfaces[idx], times[idx] = p, surface(lap, p), last
        tracker.update(t, pcts, surfaces, times)
    return last


def tracker(user=11):
    tr = RivalTracker()
    tr.set_drivers([{"idx": 0, "user_id": 1, "name": "Ich", "car": "GT3", "best": 90.0, "me": True},
                    {"idx": 1, "user_id": user, "name": "Ana", "car": "GT3", "best": 80.0, "me": False}])
    return tr


def test_records_confirmed_lap_with_speed_and_brake_point():
    tr = tracker()
    official = drive(tr)
    driver, lap = tr.lap(1)
    assert driver["name"] == "Ana" and lap.lap_time == pytest.approx(official, abs=0.01)
    ref = to_lap(lap, LENGTH)
    assert ref.valid
    trace = LapTrace.from_lap(ref)
    for s in ref.samples[10:-10]:
        if not 0.39 < s.lap_dist_pct < 0.45:  # an den Knicken glättet das Fenster
            assert s.speed == pytest.approx(speed_at(s.lap_dist_pct), abs=0.6)
    found = brake_point(trace.pct, trace.channels["brake"], 0.3, 0.44)
    assert abs(found - 0.4) * LENGTH < 15


def test_own_car_is_not_recorded():
    tr = tracker()
    drive(tr)
    with pytest.raises(KeyError):
        tr.lap(0)


@pytest.mark.parametrize("kwargs", [
    {"surface": lambda lap, p: OFF_TRACK if 0.5 < p < 0.51 else ON_TRACK},
    {"official": lambda lap, t: t + 1.0},
    {"official": lambda lap, t: -1.0},
])
def test_rejects_unclean_or_unconfirmed_laps(kwargs):
    tr = tracker()
    drive(tr, **kwargs)
    assert tr.rows()[0]["recorded"] is None


def test_keeps_fastest_and_forgets_replaced_driver():
    tr = tracker()
    drive(tr)
    best = tr.lap(1)[1]
    drive(tr, hz=30, start=1000.0)
    assert tr.lap(1)[1].lap_time <= best.lap_time
    tr.set_drivers([{"idx": 1, "user_id": 99, "name": "Neu", "car": "GT3", "best": None, "me": False}])
    assert tr.rows()[0]["recorded"] is None


def test_rows_hide_user_id_and_sort_by_best():
    rows = tracker().rows()
    assert [r["name"] for r in rows] == ["Ana", "Ich"] and "user_id" not in rows[0]


def test_nothing_on_disk_until_saved(tmp_path):
    tr = tracker()
    drive(tr)
    store = ImportStore(tmp_path / "imports")
    assert list(tmp_path.iterdir()) == []
    driver, lap = tr.lap(1)
    entry = store.add_recorded(lap, META, driver)
    tr.mark_saved(1, lap, entry["id"])
    assert tr.rows()[0]["saved_id"] == entry["id"]
    assert [e["driver"] for e in store.list(META)] == ["Ana"] and entry["estimated"]
    assert store.load(entry["id"]).lap_time == pytest.approx(lap.lap_time, abs=0.001)


def test_table_survives_stuttering_positions():
    lap = RivalLap(10.0, [1.0, 1.0, 2.0, 3.0], [0.1, 0.1, 0.1, 0.3])
    rows = lap_table(lap, 1000.0)
    assert [r[0] for r in rows] == [0.0, 1.0, 3.0, 10.0] and json.dumps(rows)


# --- Referenz, API und iRacing -----------------------------------------------------------

def live_setup(tmp_path):
    from myraceengineer.controller import LiveController
    from myraceengineer.engineer import RaceEngineer
    from myraceengineer.live import LiveSession
    from myraceengineer.settings import SettingsStore
    from myraceengineer.telemetry.models import SessionInfo
    from myraceengineer.voice.speaker import NullSpeaker

    info = SessionInfo(track="Test", car="GT3", track_length_m=LENGTH, car_id=1, track_id=2)
    engineer = RaceEngineer(NullSpeaker())
    session = LiveSession(info=info, engineer=engineer)
    session.rivals = tracker()
    drive(session.rivals)
    ctl = LiveController(SettingsStore(tmp_path / "settings.json"), session, engineer, info, lambda v: NullSpeaker())
    ctl.start()
    return session, ctl


def test_rival_as_reference_is_not_stored(tmp_path):
    session, ctl = live_setup(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    ctl.use_rival(1)
    ref = session.snapshot()["reference"]
    assert ref["source"] == "rival" and ref["driver"] == "Ana" and ref["lap_time"] == session.external.lap_time
    ctl.set_session_type("Race")  # im Rennen zählt die eigene Bestzeit
    assert session.external is None
    ctl.store.update({"mode": {"coaching": True}})
    assert session.external is None  # wirkt im Rennen nicht
    ctl.set_session_type("Practice")
    assert session.external is not None
    assert "Ana" not in "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    assert [p for p in tmp_path.rglob("*") if p not in before and p.name != "settings.json"] == []
    ctl.use_rival(None)
    assert session.external is None and ctl.reference_status == {"state": "off"}


def call(srv, path, payload=None):
    import urllib.error
    import urllib.request

    req = urllib.request.Request(srv.url.rstrip("/") + path, headers={"Content-Type": "application/json"},
                                 data=None if payload is None else json.dumps(payload).encode())
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, json.loads(res.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_api_lists_uses_and_saves(tmp_path):
    from myraceengineer.dashboard import DashboardServer

    session, ctl = live_setup(tmp_path)
    service = Garage61Service(lambda: "", imports=ImportStore(tmp_path / "imports"))
    srv = DashboardServer(tmp_path / "sessions", port=0, settings=ctl.store, garage61=service,
                          live_access=lambda: (session, ctl))
    srv.start()
    try:
        status, body = call(srv, "/api/rivals")
        assert status == 200 and body["drivers"][0]["recorded"]
        assert call(srv, "/api/rivals/reference", {"idx": 1})[0] == 200
        assert session.external is not None
        assert not list(tmp_path.rglob("import-*"))
        status, entry = call(srv, "/api/rivals/save", {"idx": 1})
        assert status == 200 and len(list(tmp_path.rglob(entry["id"] + ".*"))) == 2
        assert call(srv, "/api/rivals")[1]["drivers"][0]["saved_id"] == entry["id"]
        assert call(srv, "/api/imports/delete", {"id": entry["id"]})[0] == 200
        assert call(srv, "/api/rivals")[1]["drivers"][0]["saved_id"] is None  # wieder speicherbar
        assert not list(tmp_path.rglob("import-*"))
        assert call(srv, "/api/rivals/save", {"idx": 0})[0] == 404
        assert call(srv, "/api/rivals/save", {"idx": None})[0] == 400
        assert call(srv, "/api/rivals/reference", {"idx": True})[0] == 400
        assert call(srv, "/api/rivals/reference", {"idx": None})[0] == 200 and session.external is None
    finally:
        srv.stop()


def test_api_without_live_session(tmp_path):
    from myraceengineer.dashboard import DashboardServer

    srv = DashboardServer(tmp_path, port=0)
    srv.start()
    try:
        assert call(srv, "/api/rivals") == (200, {"drivers": []})
        assert call(srv, "/api/rivals/save", {"idx": 1})[0] == 409
    finally:
        srv.stop()


def test_standings_from_iracing():
    from myraceengineer.telemetry.iracing import IRacingSource

    def driver(idx, name, car=1, **kw):
        return {"CarIdx": idx, "UserID": idx, "UserName": name, "CarScreenName": f"Auto {car}", "CarID": car,
                "CarClassID": 7, "IRating": 2000, "CarIsPaceCar": 0, "IsSpectator": 0, **kw}

    source = IRacingSource.__new__(IRacingSource)
    source._ir = {
        "DriverInfo": {"DriverCarIdx": 0, "Drivers": [driver(0, "Ich"), driver(1, "Ana"), driver(2, "Ben", car=2),
                                                      driver(3, "Pace", CarIsPaceCar=1), driver(4, "Zu", IsSpectator=1)]},
        "SessionNum": 0, "SessionInfo": {"Sessions": [{"ResultsPositions": [{"CarIdx": 2, "FastestTime": 99.5, "LastTime": -1}]}]},
        "CarIdxBestLapTime": [100.0, 98.0, -1.0, -1.0, -1.0], "CarIdxLastLapTime": [101.0, -1.0, -1.0, -1.0, -1.0],
        "CarIdxTrackSurface": [3, 3, -1, -1, -1],
    }
    rows = {r["name"]: r for r in source.standings()}
    assert set(rows) == {"Ich", "Ana", "Ben"}
    assert rows["Ich"]["me"] and rows["Ana"]["same_car"] and not rows["Ben"]["same_car"] and rows["Ben"]["same_class"]
    assert rows["Ana"]["best"] == 98.0 and rows["Ana"]["last"] is None and rows["Ana"]["on_track"]
    assert rows["Ben"]["best"] == 99.5 and not rows["Ben"]["on_track"]
