from myraceengineer.demo import demo_stints
from myraceengineer.feed import feed, make_engineer
from myraceengineer.laplog import LapLog
from myraceengineer.live import LiveSession
from myraceengineer.controller import LiveController
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import FUEL_PER_LAP, SCENARIOS, SIM_LAP_TIME, SimulatedSource
from myraceengineer.voice.speaker import NullSpeaker
from myraceengineer.watchers.carlaps import CarLaps
from myraceengineer.watchers.gaps import CarState
from myraceengineer.watchers.teammate import TeammateWatcher, mate_driving

ME = {"id": 7, "name": "Heiko T"}
INGO = {"car_driver": "Ingo R", "car_driver_id": 8, "user": ME, "session_num": 2, "field_size": 20, "class_size": 12}


def cars(lap=5, last=None, pct=0.5):
    return [CarState(0, "7", "Ingo R", lap, pct, position=6, class_position=4, last_lap=last, class_lap_time=100.0),
            CarState(1, "8", "Vorn", lap, pct + 0.02, position=5, class_position=3),
            CarState(2, "9", "Hinten", lap, pct - 0.03, position=7, class_position=5)]


def test_who_is_driving():
    assert mate_driving(INGO)
    assert not mate_driving({**INGO, "car_driver_id": 7}) and not mate_driving({**INGO, "car_driver": None})
    assert mate_driving({**INGO, "user": {"id": 7, "name": ""}})  # deinen Namen kennt iRacing dann oft nicht
    assert not mate_driving({"car_driver": "Heiko T", "user": ME})


def test_position_and_gaps_of_the_mate():
    w = TeammateWatcher()
    w.update({**INGO, "time": 10.0}, cars(last=99.0), 0, False)
    assert w.view["driver"] == "Ingo R" and (w.view["position"], w.view["field"]) == (4, 12)
    assert round(w.view["ahead"]["gap"], 1) == 2.0 and round(w.view["behind"]["gap"], 1) == 3.0
    w.update({**INGO, "car_driver": "Max", "car_driver_id": 9, "time": 200.0}, [], 0, False)
    assert w.view["driver"] == "Max" and w.view["ahead"] is None and not w.view["on_track"]


def lap(n, time, driver, me=False):
    return {"lap": n, "time": time, "driver": driver, "me": me}


def test_every_lap_of_the_car_with_its_driver():
    laps = CarLaps()
    assert not laps.update(2, 1.0, 5, 99.0, "Heiko T", True)  # von wem die ist, weiß hier niemand
    assert laps.best is None
    assert laps.update(2, 100.0, 6, 101.0, "Heiko T", True) and not laps.update(2, 101.0, 6, 101.0, "Heiko T", True)
    assert not laps.update(2, 150.0, 7, 101.0, "Ingo R", False)
    assert laps.update(2, 210.0, 7, 140.0, "Ingo R", False)
    assert laps.laps == [lap(6, 140.0, "Ingo R"), lap(5, 101.0, "Heiko T", True)] and laps.best == 101.0
    assert laps.update(2, 310.0, 8, 102.0, "Heiko T", True)  # erst nach dem Wechsel gemeldet: noch vom Vorgänger
    assert laps.laps[0] == lap(7, 102.0, "Ingo R")
    assert not laps.update(3, 5.0, 1, None, "Heiko T", True) and laps.laps == []  # nächste Session


def test_unscored_laps_show_up_with_a_rough_time():
    """Wie am 28.12.2026: Für die Runde mit dem Fahrerwechsel meldet iRacing keine Zeit."""
    laps, added = CarLaps(), []
    for now, n, last, me in ((0, 28, 99.0, True), (100, 29, 100.5, True), (201, 30, 101.0, True), (260, 30, 101.0, True),
                             (330, 30, 101.0, False), (340, 31, 101.0, False), (345, 31, 101.0, False), (351, 31, 101.0, False),
                             (480, 32, 158.6, False), (580, 33, 100.0, False), (595, 33, 100.0, False)):
        added.append(laps.update(2, float(now), n, last, "Heiko T" if me else "Ingo R", me))
    assert [(x["lap"], x["time"], x["me"], x.get("approx")) for x in laps.laps] == [
        (32, 100.0, False, None), (31, 158.6, False, None), (30, 139.0, True, True), (29, 101.0, True, None), (28, 100.5, True, None)]
    assert laps.best == 100.0 and added.count(True) == 5
    again = CarLaps()
    again.recall(laps.memory())
    assert again.laps == laps.laps and not again.update(2, 600.0, 33, 100.0, "Ingo R", False)


def test_laps_survive_a_restart(tmp_path):
    def session():
        live = LiveSession(info=SimulatedSource(laps=1, realtime=False).session_info())
        live.lap_log = LapLog(tmp_path / "neu")
        return live
    info = {**INGO, "event_ids": [77, 5]}
    live = session()
    live.update_cars(cars(lap=1), 0)
    live.update_car_state({**info, "car_driver": "Heiko T", "car_driver_id": 7, "time": 1.0})
    live.update_cars(cars(lap=2, last=101.0), 0)
    live.update_car_state({**info, "car_driver": "Heiko T", "car_driver_id": 7, "time": 102.0})
    live.update_waiting({**info, "time": 110.0}, (cars(lap=2, last=101.0), 0))
    again = session()
    again.nicknames = {}
    again.update_waiting({**info, "time": 220.0}, (cars(lap=3, last=103.0), 0))  # die Runde endete während des Neustarts
    view = again.snapshot()["waiting"]
    assert [(x["lap"], x["time"], x["me"]) for x in view["laps"]] == [(2, 103.0, True), (1, 101.0, True)] and view["best"] == 101.0
    log = LapLog(tmp_path / "neu")
    assert log.get(77)["laps"][1] == lap(1, 101.0, "Heiko T", True) and log.get(78) is None
    log.put(77, {"session": 2, "time": 1.0, "laps": [{**lap(1, 200.0, "Heiko T", True), "approx": True}]})
    assert log.get(77)["laps"][0]["approx"]
    for broken in ("", "[]", "{}", '{"event": 77, "state": {"session": 2, "time": 1, "laps": [{"lap": 1}]}}'):
        log.path.write_text(broken, encoding="utf-8")
        assert log.get(77) is None


def test_no_waiting_view_without_a_team():
    w, alone = TeammateWatcher(), {**INGO, "car_driver": "Heiko T", "car_driver_id": 7, "time": 1.0}
    w.update(alone, cars(), 0, False)
    assert w.view is None
    w.update(alone, cars(), 0, True)  # ausgestiegen, der Kollege sitzt noch nicht drin
    assert w.view is not None and w.view["driver"] is None


def test_mate_takes_over_in_the_demo_and_nothing_is_recorded_as_your_lap():
    scenario, store = SCENARIOS["stints"], SettingsStore(None)
    source = SimulatedSource(**scenario.source_args(SIM_LAP_TIME, FUEL_PER_LAP), realtime=False, seed=1)
    info = source.session_info()
    engineer = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=engineer)
    live.stints.override = demo_stints(source, live, store.get(), scenario.stint_change)
    ctl = LiveController(store, live, engineer, info, lambda v: NullSpeaker())
    ctl.start()
    for _ in feed(source, live, ctl):
        assert live.snapshot()["waiting"] is None
    view = live.snapshot()["waiting"]
    assert view["driver"] == "Tim Keller" and view["position"] and len(view["laps"]) >= 2
    assert all(60 < x["time"] < 130 for x in view["laps"] if not x["me"])
    drivers = [x["me"] for x in view["laps"]]
    assert drivers == sorted(drivers) and drivers[0] is False and drivers[-1] is True  # oben der Kollege, darunter du
    assert live.snapshot()["stints"]["rows"][2]["me"]
    live.process(next(SimulatedSource(realtime=False, seed=1).samples()))  # du sitzt wieder im Auto
    assert live.snapshot()["waiting"] is None
    ctl.close()


def test_demo_stops_while_the_mate_drives():
    source = SimulatedSource(laps=50, realtime=False, seed=1)
    source._mate_lap = (1, None)
    calls = []

    def idle():
        calls.append(1)
        source.stopping = len(calls) >= 5
    source.idle = idle
    assert list(source.samples()) == [] and len(calls) == 5
