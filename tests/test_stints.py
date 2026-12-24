import pytest

from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore, validate
from myraceengineer.stints import StintWatcher, plan
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker

CFG = {"drivers": ["Ingo R", "Heiko T"], "me": "Ingo R", "stint_minutes": 45, "change_minutes": [],
       "window_laps": 2, "mandatory_stops": 0}


@pytest.fixture
def waiting_live():
    said, store = [], SettingsStore(None)
    info = SimulatedSource(laps=1, realtime=False).session_info()
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)))
    session = LiveSession(info=info, engineer=engineer)
    LiveController(store, session, engineer, info, lambda v: engineer.speaker).start()
    return session, store, said


def test_plan():
    assert [(s["driver"], s["start"]) for s in plan(CFG, 7200)] == [("Ingo R", 0), ("Heiko T", 2700), ("Ingo R", 5400)]
    assert [s["start"] for s in plan({**CFG, "change_minutes": [60]}, 7200)] == [0, 3600]
    assert [s["start"] for s in plan({**CFG, "drivers": [], "mandatory_stops": 1}, 3600)] == [0, 1800]
    assert plan(CFG, 1800) == [] and plan(CFG, 0) == [] and plan(CFG, None) == []


def _run(cfg, pit_at=None, until=2900):
    watcher, said = StintWatcher(), []
    for t in range(0, until, 10):
        said += [(t, x) for x in watcher.update(cfg, t, 7200, 100.0, pit_at is not None and pit_at <= t < pit_at + 30)]
    return watcher, said


def test_reminders_for_the_driver():
    watcher, said = _run(CFG)
    assert [t for t, _ in said] == [0, 2400, 2600]
    assert "Fahrerwechsel auf Heiko" in said[1][1] and "3 Runden" in said[1][1] and said[2][1].startswith("Diese Runde")
    watcher, said = _run(CFG, until=3000)
    assert said[-1][1].startswith("Der Boxenstopp ist überfällig")


def test_stop_ends_reminders_and_waiting_driver_is_warned():
    watcher, said = _run(CFG, pit_at=2500, until=3200)
    assert not any("überfällig" in x for _, x in said)
    assert [r["status"] for r in watcher.view["rows"]] == ["done", "current", "next"]
    _, said = _run({**CFG, "me": "Heiko T"})
    assert [x.split(",")[0] for _, x in said[1:]] == ["Du bist in etwa 10 Minuten dran.", "Mach dich bereit"]


def test_setting():
    st = validate({"stints": {"drivers": [" Ingo  R ", ""]}})["stints"]
    assert st["drivers"] == ["Ingo R"] and st["stint_minutes"] == 45


def test_switched_off_there_is_no_plan_even_in_the_demo():
    watcher = StintWatcher()
    watcher.override = CFG
    assert watcher.update(CFG, 0, 7200, 100.0) and watcher.view
    assert watcher.update(None, 10, 7200, 100.0) == [] and watcher.view is None


@pytest.mark.parametrize("on", [True, False])
def test_waiting_driver_is_reminded_without_sitting_in_the_car(waiting_live, on):
    session, store, said = waiting_live
    store.update({"features": {"stints": on}, "stints": {**CFG, "me": "Heiko T"}})
    session.race = True
    for t in (0, 2200):
        session.idle_tick({"session_time": t, "remain": 7200 - t, "time_total": 7200, "laps_total": None,
                           "race_time_total": 7200, "on_pit_road": False})
    assert ("Du bist in etwa 8 Minuten dran." in said) == on and session.race_length == 7200
