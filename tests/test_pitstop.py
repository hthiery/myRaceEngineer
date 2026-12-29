"""Boxenstopp fürs Dashboard, nach einem echten Stopp aus einem Teamrennen (28.12.2026)."""

from myraceengineer.watchers.pitstop import PitStop
from myraceengineer.watchers.teammate import TeammateWatcher


def step(stop, t, work=0, repair=0.0, optional=0.0, fuel=60.0, here=True, service=True, road=True, lap=9, add=21.0):
    stop.update(t, lap, road, fuel, {"in_stall": here, "service": service, "work": work, "fuel_add": add, "repair": repair, "repair_opt": optional}, None)
    return stop.view


def test_real_stop_with_tyres_ordered_during_the_repair():
    stop = PitStop()
    assert step(stop, 0, here=False, service=False, road=False) is None
    assert step(stop, 5, here=False, service=False)["state"] == "coming"
    view = step(stop, 10, repair=142.6, optional=129.7)
    assert (view["state"], view["seconds"], view["repair"], view["repair_opt"], view["tyres"]) == ("now", 0, 143, 130, {})
    assert view["fuel"] is None  # iRacing meldet 21 l, getankt wird aber nur mit Häkchen
    assert step(stop, 13, work=12, repair=140, optional=129.7)["tyres"] == {"lr": False, "rr": False}
    assert step(stop, 155, work=4, optional=127.7)["tyres"] == {"lr": False, "rr": True}
    view = step(stop, 157, optional=127.3)
    assert view["tyres"] == {"lr": True, "rr": True} and view["repaired"] and view["repair"] == 0
    view = step(stop, 166, here=False, service=False)  # nach der Abfahrt meldet iRacing 0
    assert (view["state"], view["seconds"], view["repair_opt"]) == ("done", 147, 128)
    assert step(stop, 170, here=False, service=False) == view  # noch bis zur Ausfahrt
    assert step(stop, 400, here=False, service=False, road=False, lap=12) == view  # bleibt bis zum nächsten stehen
    assert step(stop, 900, work=0x10, here=False, service=False, lap=30)["state"] == "coming"


def test_fuel_counts_from_the_arrival():
    stop = PitStop()
    step(stop, 0, work=0x30, here=False, service=False)
    assert step(stop, 5, work=0x30)["fuel"] == {"amount": 21.0, "added": 0.0, "done": False}
    assert step(stop, 9, work=0x10, fuel=70.4)["fuel"]["added"] == 10.4 and stop.view["extras"] == {"tearoff": True}
    view = step(stop, 14, fuel=81.0)
    assert view["fuel"] == {"amount": 21.0, "added": 21.0, "done": True}


def test_deselected_before_the_stop_and_drive_through():
    stop = PitStop()
    assert step(stop, 0, work=0x0F, here=False, service=False)["tyres"]
    assert step(stop, 2, here=False, service=False)["tyres"] == {}
    assert step(stop, 20, here=False, service=False, road=False) is None


def test_time_in_the_pit_lane_without_team_data():
    watch = TeammateWatcher()

    def at(t, pits):
        watch.update({"car_driver": "Tim", "user": {"name": "Ana"}, "time": t, "session_num": 0, "car_in_pits": pits}, [], None, False)
        return watch.view["pit_seconds"], watch.view["last_pit"]

    assert at(10, False) == (None, None)
    assert at(20, True) == (0, None) and at(40, None) == (20, None)  # beim Fahrerwechsel ist das Auto nicht zu sehen
    assert at(65, False) == (None, {"seconds": 45, "lap": None})
