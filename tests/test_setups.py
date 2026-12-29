import json
from datetime import datetime

import pytest

from myraceengineer.analysis import SessionStore
from myraceengineer.dashboard import DashboardServer
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.setups import LoadedSetup, SetupLog, compare_setups, flatten, garage_tyres, is_setting, overview, setup_id
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.feed import feed


def sheet(camber="-4.0 Grad", fuel="54.0 L", temps="35C, 35C, 35C", tread="100%, 100%, 100%"):
    def wheel(order):
        return {"StartingPressure": "159 kPa", "LastHotPressure": "171 kPa", f"LastTemps{order}": temps,
                "TreadRemaining": tread}
    return {
        "UpdateCount": 2,
        "TiresAero": {"LeftFront": wheel("OMI"), "LeftRear": wheel("OMI"),
                      "RightFront": wheel("IMO"), "RightRear": wheel("IMO"),
                      "AeroBalanceCalc": {"RearWingAngle": "12 Grad"}},
        "Chassis": {"LeftFront": {"CornerWeight": "2996 N", "Camber": camber}, "Rear": {"FuelLevel": fuel}},
    }


def info(**kw):
    s = sheet(**kw)
    return {"name": "x.sto", "fixed": False, "modified": False, "values": flatten(s), "tyres": garage_tyres(s)}


def wheels(tread=95.0):
    return {w: {"temps": [70.0, 80.0, 90.0], "tread": [tread] * 3, "hot_pressure": None}
            for w in ("LF", "RF", "LR", "RR")}


def sample(pit, speed):
    return TelemetrySample(session_time=0, lap=1, lap_dist_pct=0, speed=speed, throttle=0, brake=0, clutch=0,
                           steering=0, gear=1, rpm=0, lat_accel=0, long_accel=0, on_pit_road=pit)


def test_flatten_drops_measurements():
    flat = flatten(sheet())
    assert flat["Chassis.LeftFront.Camber"] == "-4.0 Grad"
    assert not any("Last" in k or "Tread" in k or "Update" in k for k in flat)


def test_same_settings_same_id():
    base = setup_id(flatten(sheet()))
    assert setup_id(flatten(sheet(fuel="80.0 L", temps="90C, 85C, 80C"))) == base
    assert setup_id(flatten(sheet(camber="-3.5 Grad"))) != base
    assert is_setting("Chassis.LeftFront.RideHeight")
    assert not is_setting("TiresAero.AeroBalanceCalc.RearWingAngle")


def test_garage_tyres_outside_first_and_units():
    t = garage_tyres(sheet(temps="70C, 80C, 90C", tread="97%, 96%, 95%"))
    assert t["LF"] == {"temps": [70, 80, 90], "tread": [97, 96, 95], "hot_pressure": 171}
    assert t["RF"]["temps"] == [90, 80, 70]  # rechts nennt iRacing innen zuerst
    assert garage_tyres(sheet(temps="212F, 212F, 212F", tread="97%, 96%, 95%"))["LF"]["temps"] == [100, 100, 100]
    assert garage_tyres(sheet()) is None  # neue Reifen
    assert garage_tyres({"Chassis": {}}) is None


def test_tyres_once_per_stint_only_when_stopped_after_driving():
    log = SetupLog()
    log.on_setup(info())
    log.on_sample(sample(True, 0))
    assert not log.on_tyres(wheels())  # noch nicht gefahren
    log.on_sample(sample(False, 50))
    log.on_lap()
    log.on_sample(sample(True, 15))
    assert not log.on_tyres(wheels())  # rollt noch
    log.on_sample(sample(True, 0))
    assert not log.on_tyres(wheels(100.0))  # neue Reifen
    assert log.on_tyres(wheels())
    assert not log.on_tyres(wheels())
    assert log.tyres[0]["laps"] == 1 and log.tyres[0]["setup"] == 0


def test_garage_reading_belongs_to_previous_setup_and_adds_hot_pressure():
    log = SetupLog()
    log.on_setup(info())
    log.on_sample(sample(False, 50))
    log.on_sample(sample(True, 0))
    log.on_tyres(wheels())
    used = dict(temps="70C, 80C, 90C", tread="95%, 95%, 95%")
    assert log.on_setup(info(camber="-3.5 Grad", **used))
    assert len(log.tyres) == 1 and log.tyres[0]["wheels"]["LF"]["hot_pressure"] == 171
    assert log.current == 1 and log.tyres[0]["setup"] == 0
    assert not log.on_setup(info(camber="-3.5 Grad", **used))
    log.on_sample(sample(False, 50))  # zurück in die Garage ohne Halt in der Box
    assert log.on_setup(info(**used | {"tread": "93%, 93%, 93%"}))
    assert log.current == 0 and log.tyres[1]["setup"] == 1


def test_old_values_in_the_setup_sheet_are_no_new_stint():
    log, used = SetupLog(), dict(temps="70C, 80C, 90C", tread="95%, 95%, 95%")
    for _ in range(3):  # App unterwegs gestartet: im Blatt stehen noch die Reifen von früher
        log.on_sample(sample(False, 50))
        log.on_setup(info(**used))
    assert log.tyres == []
    assert log.on_setup(info(**used | {"tread": "90%, 90%, 90%"})) and len(log.tyres) == 1
    for _ in range(3):  # wieder auf der Strecke
        log.on_sample(sample(False, 50))
        assert not log.on_setup(info(**used | {"tread": "90%, 90%, 90%"}))
    assert len(log.tyres) == 1


INFO = SessionInfo(track="Monza", car="GT3", track_length_m=5000, session_type="Practice")


def write_session(base, day, setups, laps, tyres=()):
    rec = SessionRecorder(base, INFO, started=datetime(2026, 12, day))
    rec.laps = [{"number": i, "valid": True, "lap_time": t, "setup": s, "brake_bias": b, "abs": 4, "tc": 4,
                 "track_temp": 30.0} for i, (t, s, b) in enumerate(laps)]
    rec.save_setups([{k: v for k, v in s.items() if k != "tyres"} for s in setups], list(tyres))
    return rec.path.name


@pytest.fixture
def two_setups(tmp_path):
    write_session(tmp_path, 1, [info()], [(110.0, 0, 58.0), (110.2, 0, 58.0), (110.1, 0, 57.0)])
    sid = write_session(tmp_path, 2, [info(fuel="80.0 L"), info(camber="-3.5 Grad")],
                        [(110.1, 0, 58.0), (109.0, 1, 58.0), (109.1, 1, 58.0), (109.2, 1, 58.0)],
                        [{"setup": 1, "laps": 3, "track_temp": 30.0, "wheels": wheels()}])
    return tmp_path, sid


def test_overview_groups_across_sessions(two_setups):
    base, _ = two_setups
    data = overview(SessionStore(base))
    assert len(data["combos"]) == 1
    new, old = data["setups"]
    assert (new["laps"], old["laps"], old["sessions"]) == (3, 4, 2)
    assert new["best"] == 109.0 and new["median"] == pytest.approx(109.1)
    assert new["tyres"]["laps"] == 3 and old["tyres"] is None
    assert {(c["brake_bias"], c["laps"]) for c in old["in_car"]} == {(58.0, 3), (57.0, 1)}


def test_compare_shows_changes_and_effect(two_setups):
    new, old = overview(SessionStore(two_setups[0]))["setups"]
    result = compare_setups(old, new)
    changed = [r for r in result["rows"] if r["changed"] and r["setting"]]
    assert [(r["key"], r["a"], r["b"]) for r in changed] == [("Chassis.LeftFront.Camber", "-4.0 Grad", "-3.5 Grad")]
    assert result["verdict"] == "faster" and result["median_diff"] == pytest.approx(-1.0)
    assert compare_setups(new, old)["verdict"] == "slower"
    assert compare_setups(old, old)["verdict"] == "same"
    assert compare_setups({**old, "laps": 2}, new)["verdict"] == "few"
    assert compare_setups({**old, "median": None, "best": None, "laps": 0}, new)["best_diff"] is None


def test_old_sessions_without_setups(recorded_session):
    base, sid, _ = recorded_session
    meta = json.loads((base / sid / "session.json").read_text(encoding="utf-8"))
    del meta["setups"]
    (base / sid / "session.json").write_text(json.dumps(meta), encoding="utf-8")
    assert overview(SessionStore(base)) == {"combos": [], "selected": None, "setups": []}
    assert overview(SessionStore(base), sid)["setups"] == []


def test_recorded_through_feed(tmp_path):
    src = SimulatedSource(laps=3, realtime=False, seed=1)
    rec = SessionRecorder(tmp_path, src.session_info())
    session = LiveSession(rec, info=src.session_info())

    class Controller:
        def on_enter_car(self):
            pass

        def on_briefing_info(self, info): pass
        def set_session_type(self, kind): pass
        def learn_friends(self): pass

    for _ in feed(src, session, Controller()):
        pass
    setup = overview(SessionStore(tmp_path))["setups"][0]
    assert setup["name"] == "simulator.sto" and setup["laps"] == 3
    assert setup["in_car"][0]["brake_bias"] == 54.5


def test_api(two_setups):
    base, sid = two_setups
    srv = DashboardServer(base, port=0)
    try:
        data = srv.handle_api("GET", "/api/setups", {})
        a, b = (s["id"] for s in data["setups"])
        result = srv.handle_api("GET", "/api/setups/compare", {"session": [sid], "a": [b], "b": [a]})
        assert result["verdict"] == "faster"
        with pytest.raises(Exception) as exc:
            srv.handle_api("GET", "/api/setups/compare", {"session": [sid], "a": ["x"], "b": [a]})
        assert exc.value.status == 404
        with pytest.raises(Exception) as exc:
            srv.handle_api("GET", "/api/setups", {"session": ["../x"]})
        assert exc.value.status == 404
    finally:
        srv.httpd.server_close()


def test_loaded_setup_shows_garage_changes_against_the_last_run():
    loaded = LoadedSetup()
    assert loaded.view() is None
    loaded.update(info())
    loaded.update(None)  # iRacing liefert kurz nichts: der letzte Stand bleibt
    loaded.update(info(camber="-3.5 Grad"))
    view = loaded.view()
    key = "Chassis.LeftFront.Camber"
    assert (view["base"][key], view["values"][key], view["driven"]) == ("-4.0 Grad", "-3.5 Grad", False)
    assert view["changed_at"] is not None
    loaded.update(info(camber="-3.5 Grad"), on_track=True)
    loaded.update(info(camber="-3.0 Grad"))
    view = loaded.view()
    assert (view["base"][key], view["values"][key], view["driven"]) == ("-3.5 Grad", "-3.0 Grad", True)


def test_loaded_setup_is_shown_without_driving_but_not_recorded(two_setups):
    base, sid = two_setups
    meta = json.loads((base / sid / "session.json").read_text(encoding="utf-8"))
    session = LiveSession(info=SessionInfo(track=meta["track"], car=meta["car"], track_config=meta.get("track_config")))
    access = [None]
    srv = DashboardServer(base, port=0, live_access=lambda: access[0])
    try:
        assert srv.handle_api("GET", "/api/setups/current", {}) == {"setup": None}
        access[0] = (session, None)
        assert srv.handle_api("GET", "/api/setups/current", {}) == {"setup": None}
        session.see_setup(info())
        now = srv.handle_api("GET", "/api/setups/current", {"find": ["1"]})
        assert now["setup"]["name"] == "x.sto" and now["track"] == meta["track"]
        assert now["session"] == overview(SessionStore(base))["selected"]
        assert session.setups.setups == []
        session.info = SessionInfo(track="Neu", car=meta["car"])
        assert srv.handle_api("GET", "/api/setups/current", {"find": ["1"]})["session"] is None
    finally:
        srv.httpd.server_close()


def test_garage_setup_reaches_the_session_while_nobody_drives():
    class Garage:
        idle = None

        def briefing_info(self): return {}
        def setup_info(self): return info()

        def samples(self):
            self.idle()
            return iter(())

    class Controller:
        def on_garage(self, raw, cars): pass

    session = LiveSession()
    assert list(feed(Garage(), session, Controller())) == []
    assert session.current_setup()["name"] == "x.sto"
