from myraceengineer.settings import validate
from myraceengineer.stints import StintWatcher, plan

CFG = {"enabled": True, "drivers": ["Ingo R", "Heiko T"], "me": "Ingo R", "stint_minutes": 45, "change_minutes": [],
       "window_laps": 2, "mandatory_stops": 0}


def test_plan():
    assert [(s["driver"], s["start"]) for s in plan(CFG, 7200)] == [("Ingo R", 0), ("Heiko T", 2700), ("Ingo R", 5400)]
    assert [s["start"] for s in plan({**CFG, "change_minutes": [60]}, 7200)] == [0, 3600]
    assert [s["start"] for s in plan({**CFG, "drivers": [], "mandatory_stops": 1}, 3600)] == [0, 1800]
    assert plan(CFG, 1800) == [] and plan({**CFG, "enabled": False}, 7200) == [] and plan(CFG, None) == []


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
    st = validate({"stints": {"enabled": True, "drivers": [" Ingo  R ", ""]}})["stints"]
    assert st["drivers"] == ["Ingo R"] and st["stint_minutes"] == 45
