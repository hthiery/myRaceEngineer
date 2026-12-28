import json
import math
import urllib.request
from datetime import datetime

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.dashboard import DashboardServer
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import StintEvent
from myraceengineer.live import LiveSession
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.stintlog import StintLog
from myraceengineer.telemetry.iracing import IRacingSource
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker
from myraceengineer.watchers.fuel import tank_time, time_to_empty
from myraceengineer.watchers.stints import StintWatcher, ahead, plan, starts_at

CFG = {**DEFAULTS["stints"], "enabled": True, "drivers": ["Ingo R", "Heiko T"], "me": "Ingo R", "stint_minutes": 45}
SAVED = {k: v for k, v in CFG.items() if k != "me"}  # wer du bist, steht im Profil
STOPS = {**CFG, "drivers": [], "stops": 1}


def times(cfg, total):
    return [(s.driver, round(s.start / 60)) for s in plan(cfg, total)]


def test_plan():
    assert times(CFG, 7200) == [("Ingo R", 0), ("Heiko T", 45), ("Ingo R", 90)]
    assert times({**CFG, "drivers": ["A", "A", "B"]}, 10800) == [("A", 0), ("A", 45), ("B", 90), ("A", 135)]
    assert times({**CFG, "change_minutes": [60]}, 7200) == [("Ingo R", 0), ("Heiko T", 60)]
    assert times(STOPS, 3600) == [("", 0), ("", 30)] and times({**STOPS, "stops": 3}, 7200) == [("", 0), ("", 30), ("", 60), ("", 90)]
    assert times(CFG, 1800) == times(CFG, 46 * 60) == [] and plan(CFG, None) == [] and plan({**STOPS, "stops": 0}, 7200) == []


def test_missing_stops_are_added_without_moving_the_changes():
    assert times({**CFG, "change_minutes": [40], "stops": 2}, 7200) == [("Ingo R", 0), ("Heiko T", 40), ("Heiko T", 80)]
    assert len(plan({**CFG, "stops": 2}, 7200)) == 3  # die beiden Wechsel genügen


def run(cfg, pit_at=None, until=2900, driving=True, who=lambda t: ""):
    watcher, said = StintWatcher(), []
    for t in range(0, until, 10):
        in_pits = pit_at is not None and pit_at <= t < pit_at + 30
        said += [(t, e) for e in watcher.update(cfg, t, 7200, 100.0, in_pits, driving, who(t))]
    return watcher, said


def kinds(said):
    return [(t, e.kind) for t, e in said]


def test_driver_is_called_in():
    _, said = run(CFG, until=3000)
    assert kinds(said) == [(0, "plan"), (2400, "soon"), (2600, "box"), (2950, "late")]
    assert said[0][1] == StintEvent("plan", "Heiko T", minutes=45, count=2) and said[1][1] == StintEvent("soon", "Heiko T", minutes=5, laps=3)


def test_waiting_driver_is_told_and_others_are_not():
    cfg = {**CFG, "drivers": ["Ingo R", "Heiko T", "Max M"]}
    assert kinds(run({**cfg, "me": "Heiko T"}, driving=False)[1]) == [(0, "plan"), (2100, "heads_up"), (2300, "ready")]
    assert kinds(run({**cfg, "me": "Max M"}, driving=False)[1]) == [(0, "plan")]
    assert kinds(run({**cfg, "me": "Max M"}, driving=False, pit_at=2700, until=5400)[1])[1:] == [(4800, "heads_up"), (5000, "ready")]


def test_stop_ends_the_reminders():
    watcher, said = run(CFG, pit_at=2650, until=3200)
    assert "late" not in [e.kind for _, e in said]
    assert [r["state"] for r in watcher.view["rows"]] == ["done", "now", "next"]
    assert len(run(CFG, pit_at=1500)[1]) == 1  # ab der Hälfte zählt er als Wechsel
    assert [e.kind for _, e in run(CFG, pit_at=300)[1]] == ["plan", "soon", "box"]  # so früh war es eine Reparatur


def test_change_seen_by_the_name_in_the_car():
    watcher, _ = run(CFG, who=lambda t: "Ingo R" if t < 2750 else "heiko  t")
    assert [r["state"] for r in watcher.view["rows"]] == ["done", "now", "next"]
    watcher, _ = run(CFG, who=lambda t: "Heiko T", until=600)  # der andere ist gestartet
    assert watcher.view["rows"][0]["state"] == "now"


def test_plain_stops_count_whenever_they_happen():
    watcher, said = run(STOPS, pit_at=600, until=4500)
    assert len(said) == 1 and said[0][1] == StintEvent("plan", minutes=60, count=1) and watcher.view["next_in"] is None
    watcher, _ = run({**STOPS, "stops": 3}, pit_at=600, until=700)
    assert [r["state"] for r in watcher.view["rows"]] == ["done", "now", "next", "later"]


def test_joining_late_and_new_race():
    watcher = StintWatcher()
    assert watcher.update(CFG, 3000, 7200, 100.0, False, True) == [] and watcher.view["rows"][1]["state"] == "now"
    assert [e.kind for e in watcher.update(CFG, 0, 7200, 100.0, False, True)] == ["plan"] and watcher.view["rows"][0]["state"] == "now"
    assert watcher.update({**CFG, "enabled": False}, 10, 7200, 100.0, False, True) == [] and watcher.view is None


def test_plan_is_told_once_in_a_race_by_laps():
    watcher, said = StintWatcher(), []
    for t in range(0, 1500, 10):
        lap = 100 - t // 100 % 7 * 0.3
        said += watcher.update(STOPS, t, 72 * lap, lap, False, True)
    assert [e.kind for e in said] == ["plan"]


FUEL = {**CFG, "stint_by": "fuel", "change_minutes": [10]}  # feste Wechsel zählen dann nicht


def test_plan_by_tank():
    assert times(FUEL, 7200) == [("Ingo R", 0), ("Heiko T", 45), ("Ingo R", 90)]  # Verbrauch unbekannt: die Schätzung
    assert [(s.driver, s.start) for s in plan(FUEL, 7200, 3000)] == [("Ingo R", 0), ("Heiko T", 3000), ("Ingo R", 6000)]
    assert [s.start for s in plan({**FUEL, "drivers": []}, 7200, 3000)] == [0, 3000, 6000]
    assert [s.start for s in plan(FUEL, 6050, 3000)] == [0, 3000, 6000]  # leer ist leer, auch kurz vor dem Ziel
    assert [(s.driver, s.start) for s in plan({**FUEL, "stops": 3}, 7200, 3000)] == [("Ingo R", 0), ("Heiko T", 1800), ("Ingo R", 3600), ("Heiko T", 5400)]


def test_time_to_empty():
    fuel = {"laps_left": 5.5, "to_add": None}
    assert time_to_empty(fuel, 0.5, 100.0) == 450 and time_to_empty({**fuel, "laps_left": 1.1}, 0.0, 100.0) == 100
    assert time_to_empty({**fuel, "to_add": 0.0}, 0.5, 100.0) == math.inf and time_to_empty({**fuel, "laps_left": None}, 0.5, 100.0) is None
    assert tank_time(60.0, 2.5, 100.0) == 2300 and tank_time(None, 2.5, 100.0) is None


def drive(cfg, tank=3000, saved=0, pit_at=(), until=7200, driving=True):
    """Rennen, in dem der Fahrer mit jeder Tankfüllung saved s weiter kommt als gedacht."""
    watcher, said, full_at = StintWatcher(), [], 0
    for t in range(0, until, 10):
        in_pits = any(p <= t < p + 30 for p in pit_at)
        full_at = t if in_pits else full_at
        left = max(0, full_at + tank + saved - t) if driving else None
        said += [(t, e) for e in watcher.update(cfg, t, 7200, 100.0, in_pits, driving, tank_s=tank, left_s=left)]
    return watcher, said


def test_change_moves_with_the_fuel_left():
    assert kinds(drive(FUEL, until=2990)[1]) == [(0, "plan"), (2700, "soon"), (2900, "box")]
    assert kinds(drive(FUEL, saved=200, until=3190)[1]) == [(0, "plan"), (2900, "soon"), (3100, "box")]
    assert kinds(drive({**FUEL, "me": "Heiko T"}, driving=False, until=3000)[1]) == [(0, "plan"), (2400, "heads_up"), (2600, "ready")]
    watcher, said = drive(FUEL, saved=200, pit_at=[3150], until=6200)
    assert [(r["driver"], r["start"], r["state"]) for r in watcher.view["rows"]] == [("Ingo R", 0, "done"), ("Heiko T", 3150, "now"), ("Ingo R", 6370, "next")]
    assert kinds(said)[3:] == [(6070, "soon")]  # nichts direkt nach dem Stopp


def test_early_repair_is_no_change_and_refuelling_moves_it():
    watcher, said = drive(FUEL, pit_at=[600], until=3500)
    assert [r["state"] for r in watcher.view["rows"]] == ["now", "next", "later"] and kinds(said) == [(0, "plan"), (3320, "soon")]


def test_stops_for_fuel_only_are_left_to_the_pit_callouts():
    assert drive({**FUEL, "drivers": []}, pit_at=[2950, 5900])[1] == []
    double = {**FUEL, "drivers": ["Ingo R", "Ingo R", "Heiko T"]}
    watcher, said = drive(double, pit_at=[2950], until=5000)
    assert kinds(said) == [(0, "plan")] and [r["driver"] for r in watcher.view["rows"]] == ["Ingo R", "Ingo R", "Heiko T"]
    assert kinds(drive({**FUEL, "drivers": [], "stops": 3}, until=1790)[1])[1:] == [(1500, "soon"), (1700, "box")]  # der zusätzliche Pflichtstopp schon


def test_more_stops_than_tanks_share_the_race_evenly():
    watcher, _ = drive({**FUEL, "stops": 3}, pit_at=[1750], until=1900)
    assert [(r["driver"], round(r["start"])) for r in watcher.view["rows"]] == [("Ingo R", 0), ("Heiko T", 1750), ("Ingo R", 3567), ("Heiko T", 5383)]


def test_joining_late_by_tank():
    watcher = StintWatcher()
    assert watcher.update(FUEL, 4000, 7200, 100.0, False, True, tank_s=3000, left_s=1500) == []
    assert [(r["start"], r["state"]) for r in watcher.view["rows"]] == [(0, "done"), (3000, "now"), (5500, "next")]


ROWS = {**CFG, "stops": 5, "rows": [{"driver": "Ingo R", "minutes": 30}, {"driver": "Ingo R", "minutes": 0}, {"driver": "Heiko T", "minutes": 20}]}


def test_plan_from_own_rows():
    assert times(ROWS, 7200) == [("Ingo R", 0), ("Ingo R", 30), ("Heiko T", 75)]  # Tank unbekannt: 45 min; Pflichtstopps zählen hier nicht
    stints = plan(ROWS, 7200, 3000)
    assert [(s.start, s.end, s.tank) for s in stints] == [(0, 1800, False), (1800, 4800, True), (4800, 7200, False)]  # der Letzte bis ins Ziel
    assert times(ROWS, 1900) == [("Ingo R", 0), ("Ingo R", 30)] and plan(ROWS, 1700) == []


def test_own_rows_move_with_the_stops():
    watcher, said = drive({**ROWS, "rows": [ROWS["rows"][0], ROWS["rows"][2], ROWS["rows"][0]]}, pit_at=[300, 1900], until=2600)
    assert kinds(said) == [(0, "plan"), (1500, "soon"), (1700, "box")]  # der frühe Stopp war eine Reparatur
    assert [(r["driver"], r["start"], r["state"]) for r in watcher.view["rows"]] == [("Ingo R", 0, "done"), ("Heiko T", 1900, "now"), ("Ingo R", 3100, "next")]


def follow(cfg, who, pit_at=(), until=7200, tank=3000):
    """who: ab wann laut iRacing wer im Auto sitzt."""
    watcher, said = StintWatcher(), []
    for t in range(0, until, 10):
        name = [n for at, n in who if at <= t][-1]
        in_pits = any(p <= t < p + 60 for p in pit_at)
        said += [(t, e) for e in watcher.update(cfg, t, 7200, 100.0, in_pits, True, name, tank_s=tank)]
    return watcher, said


def stints_of(watcher):
    return [(r["driver"][0], r["start"], r["state"]) for r in watcher.view["rows"]]


TANKS = {**CFG, "rows": [{"driver": "Ingo R", "minutes": 0}, {"driver": "Heiko T", "minutes": 0}]}
I, H = "Ingo R", "Heiko T"


def test_tank_rows_go_on_until_the_finish():
    assert [(s.driver, s.start) for s in plan(TANKS, 7200, 3000)] == [(I, 0), (H, 3000), (I, 6000)]  # Tank kürzer als gedacht: ein Stint mehr
    assert len(plan(TANKS, 7200, 4000)) == 2


@pytest.mark.parametrize("cfg", [TANKS, FUEL])
def test_early_change_after_damage_moves_the_rest(cfg):
    watcher, _ = follow(cfg, [(0, I), (630, H)], pit_at=[600], until=1000)
    assert stints_of(watcher) == [("I", 0, "done"), ("H", 600, "now"), ("I", 3600, "next"), ("H", 6600, "later")]


def test_early_change_with_equal_stints():
    watcher, _ = follow(CFG, [(0, I), (630, H)], pit_at=[600], until=1000)
    assert stints_of(watcher) == [("I", 0, "done"), ("H", 600, "now"), ("I", 3300, "next"), ("H", 6000, "later")]


def test_repair_without_change_keeps_the_plan():
    watcher, said = follow(TANKS, [(0, I)], pit_at=[600], until=2000)
    assert stints_of(watcher) == [("I", 0, "now"), ("H", 3000, "next"), ("I", 6000, "later")] and kinds(said) == [(0, "plan")]


def test_same_driver_goes_on_after_the_planned_change():
    watcher, _ = follow({**TANKS, "rows": TANKS["rows"] * 2}, [(0, I)], pit_at=[2900], until=3100)
    assert stints_of(watcher) == [("I", 0, "done"), ("I", 2900, "now"), ("H", 5900, "next")]


def test_somebody_else_takes_over():
    rows = [{"driver": n, "minutes": 30} for n in (I, H, "Max M", I)]
    watcher, _ = follow({**TANKS, "rows": rows}, [(0, I), (1830, "Max M")], pit_at=[1800], until=2000)
    assert stints_of(watcher) == [("I", 0, "done"), ("M", 1800, "now"), ("H", 3600, "next"), ("I", 5400, "later")]
    watcher, _ = follow({**TANKS, "rows": rows}, [(0, H)], until=100)  # Startfahrer getauscht
    assert stints_of(watcher)[:2] == [("H", 0, "now"), ("I", 1800, "next")]
    watcher, _ = follow({**TANKS, "rows": rows}, [(0, "Unbekannt")], pit_at=[1800], until=2000)  # anders geschrieben: der Boxenbesuch zählt
    assert stints_of(watcher)[:2] == [("I", 0, "done"), ("H", 1800, "now")]


def test_unplanned_change_after_a_late_one_leaves_no_gap():
    watcher, _ = follow(CFG, [(0, I), (2830, H), (3630, I)], pit_at=[2800, 3600], until=4000)
    rows = watcher.view["rows"]
    assert stints_of(watcher)[:3] == [("I", 0, "done"), ("H", 2800, "done"), ("I", 3600, "now")]
    assert all(a["end"] == b["start"] for a, b in zip(rows, rows[1:]))


def test_change_is_counted_once():
    watcher, said = follow(TANKS, [(0, I), (2930, H)], pit_at=[2900], until=3300)
    assert stints_of(watcher) == [("I", 0, "done"), ("H", 2900, "now"), ("I", 5900, "next")]
    assert kinds(said) == [(0, "plan"), (2700, "soon")]


HOURS = {**CFG, "rows": [{"driver": n, "minutes": 60} for n in (H, I, H, I)]}


def swap(cfg, pits, name, until=4600, watcher=None, start=0):
    """pits: ob das Auto in der Box ist, name: wer laut iRacing darin sitzt, beides je Rennzeit."""
    watcher = watcher or StintWatcher()
    for t in range(start, until):
        watcher.update(cfg, t, 14400, 125.0, pits(t), False, name(t))
    return watcher


SWAPPED = [("H", 0, "done"), ("I", 4050, "now"), ("H", 7650, "next"), ("I", 11250, "later")]


@pytest.mark.parametrize("pits", [
    lambda t: 4050 <= t < 4068,  # verschwindet, sobald keiner mehr im Auto sitzt
    lambda t: 4050 <= t < 4068 or 4071 <= t < 4130,  # und ist dann wieder da
    lambda t: None if 4068 <= t < 4071 else 4050 <= t < 4130,  # als unbekannt gemeldet
    lambda t: 4050 <= t < 4130,
])
def test_one_change_is_one_stint_even_if_the_car_vanishes(pits):
    watcher = swap(HOURS, pits, lambda t: H if t < 4075 else I)
    assert stints_of(watcher) == SWAPPED
    assert watcher.view["rows"][0]["end"] == 4050


def test_change_right_after_a_counted_stop_is_the_same_stop():
    rows = [{"driver": n, "minutes": 60} for n in (H, H, I)]  # erst nur Stopp geplant, dann doch gewechselt
    watcher = swap({**CFG, "rows": rows}, lambda t: 3600 <= t < 3700, lambda t: H if t < 3650 else I)
    assert stints_of(watcher)[:3] == [("H", 0, "done"), ("I", 3600, "now"), ("H", 7200, "next")]


def test_change_after_driving_on_is_a_stint_of_its_own():
    watcher = swap(HOURS, lambda t: 3600 <= t < 3660 or 4200 <= t < 4300, lambda t: H if t < 4250 else I)
    assert stints_of(watcher)[:3] == [("H", 0, "done"), ("H", 3600, "done"), ("I", 4200, "now")]


def test_driven_stints_survive_a_restart(tmp_path):
    before = swap(HOURS, lambda t: 4050 <= t < 4130, lambda t: H if t < 4075 else I)
    StintLog(tmp_path / "neu").put(77, before.memory())
    log = StintLog(tmp_path / "neu")
    assert log.get(78) is None  # ein anderes Rennen
    again = StintWatcher()
    again.recall(log.get(77), 5000)
    assert stints_of(swap(HOURS, lambda t: False, lambda t: I, 5100, again, 5000)) == SWAPPED
    late = StintWatcher()
    late.recall(log.get(77), 8000)  # inzwischen hat wieder der andere übernommen: dann gilt die geplante Zeit
    assert stints_of(swap(HOURS, lambda t: False, lambda t: H, 8100, late, 8000)) == [("H", 0, "done"), ("I", 4050, "done"), ("H", 7650, "now"), ("I", 11250, "next")]
    early = StintWatcher()
    early.recall(log.get(77), 100)  # Rennen neu gestartet
    assert early.memory() is None
    for broken in ("", "[]", "{}", '{"event": 77, "state": {"past": [{"driver": 1}]}}'):
        log.path.write_text(broken, encoding="utf-8")
        assert log.get(77) is None


def test_session_remembers_driven_stints(tmp_path):
    def race(times, name):
        session = LiveSession(info=SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Race"))
        session.race, session.stint_log = True, StintLog(tmp_path)
        session.watch_cfg["stints"] = HOURS
        for t in times:
            session.update_stints({"state": 4, "time": 500.0 + t, "time_total": 14400.0, "time_remain": 14400.0 - t, "event_ids": [77, 5],
                                   "car_in_pits": 4050 <= t < 4130, "car_driver": name(t)}, driving=False)
        return stints_of(session.stints)
    assert race(range(0, 4600, 2), lambda t: H if t < 4075 else I) == SWAPPED
    assert race(range(4700, 4710), lambda t: I) == SWAPPED


def test_car_out_of_the_world_is_neither_in_nor_out_of_the_pits():
    source = IRacingSource.__new__(IRacingSource)
    source._ir = {"CarIdxTrackSurface": [3, 1, -1], "CarIdxOnPitRoad": [False, True, False]}
    assert [source._car_in_pits(i) for i in (0, 1, 2, None)] == [False, True, None, None]


def test_tank_row_follows_the_fuel_left():
    rows = [{"driver": "Ingo R", "minutes": 0}, {"driver": "Heiko T", "minutes": 20}]
    assert kinds(drive({**ROWS, "rows": rows}, saved=200, until=3190)[1]) == [(0, "plan"), (2900, "soon"), (3100, "box")]


def test_replanning_keeps_the_stints_already_driven():
    watcher, _ = drive({**ROWS, "rows": [ROWS["rows"][0], ROWS["rows"][2]]}, pit_at=[1900], until=2500)
    changed = {**ROWS, "rows": [{"driver": "Max M", "minutes": 5}, {"driver": "Heiko T", "minutes": 40}, {"driver": "Max M", "minutes": 60}]}
    watcher.update(changed, 2500, 7200, 100.0, False, True)
    assert [(r["driver"], r["start"], r["state"]) for r in watcher.view["rows"]] == [("Ingo R", 0, "done"), ("Heiko T", 1900, "now"), ("Max M", 4300, "next")]
    watcher.update({**changed, "rows": changed["rows"][:1]}, 2510, 7200, 100.0, False, True)  # die laufende Zeile gelöscht
    assert [r["state"] for r in watcher.view["rows"]] == ["done", "now"]


@pytest.mark.parametrize("before", [CFG, FUEL, TANKS])
@pytest.mark.parametrize("after", [
    {"stint_minutes": 30}, {"drivers": [H, "Max M", I]}, {"change_minutes": [20, 80, 100]}, {"rows": [{"driver": "Max M", "minutes": 20}] * 5},
    {"rows": [], "stint_by": "fuel"}, {"rows": [], "stint_by": "time", "stops": 5}])
def test_driven_stints_never_change(before, after):
    """Egal wie der Plan im Rennen geändert wird, auch von einem Teamkollegen oder durch Aus- und Einschalten."""
    watcher, _ = follow(before, [(0, I), (2630, H), (5130, I)], pit_at=[2600, 5100], until=5300)
    past = [(I, 0, 2600, "done"), (H, 2600, 5100, "done")]

    def shown():
        return [(r["driver"], r["start"], r["end"], r["state"]) for r in watcher.view["rows"]]
    assert shown()[:2] == past and shown()[2][3] == "now"
    changed = {**before, **after}
    for t in range(5300, 5400, 10):
        watcher.update(changed, t, 7200, 100.0, False, True, I, tank_s=3000)
    rows = shown()
    assert rows[:2] == past and rows[2][:2] == (I, 5100) and rows[2][3] == "now" and rows[-1][2] == 7200
    assert all(a[2] == b[1] for a, b in zip(rows, rows[1:]))
    watcher.update({**changed, "enabled": False}, 5400, 7200, 100.0, False, True, I, tank_s=3000)
    assert watcher.view is None
    watcher.update(before, 5410, 7200, 100.0, False, True, I, tank_s=3000)
    assert shown()[:2] == past


def test_replanning_goes_on_with_the_one_in_the_car():
    """Nach dem neuen Plan wäre gerade der andere dran; niemand bekommt deshalb einen doppelt langen Stint."""
    watcher, _ = follow(TANKS, [(0, I), (2630, H)], pit_at=[2600], until=4000)
    for t in range(4000, 4050, 10):
        watcher.update({**CFG, "drivers": [H, I], "stint_minutes": 30}, t, 7200, 100.0, False, True, H, tank_s=3000)
    assert stints_of(watcher) == [("I", 0, "done"), ("H", 2600, "now"), ("I", 4400, "next"), ("H", 6200, "later")]


def test_preview_keeps_driven_stints(tmp_path):
    live, store = {"race_length": 7200.0, "tank_time": 3000.0}, SettingsStore(None)
    server = DashboardServer(tmp_path, port=0, settings=store, live_snapshot=lambda: live)
    server.start()
    try:
        def ask(cfg):
            body = {k: v for k, v in cfg.items() if k != "me"}
            request = urllib.request.Request(server.url + "api/stints/preview", json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
            answer = json.load(urllib.request.urlopen(request, timeout=5))
            return answer["driven"], answer["race_time"], [(r["driver"], r["start"]) for r in answer["stints"]]
        assert ask(CFG)[:2] == (0, None)
        watcher, _ = follow(CFG, [(0, I), (2630, H)], pit_at=[2600], until=3010)
        live["stints"] = watcher.view
        assert ask(CFG) == (1, 3000, [(I, 0), (H, 2600), (I, 5300)])
        assert ask({**CFG, "stint_minutes": 40}) == (1, 3000, [(I, 0), (H, 2600), (I, 5000)])  # ab dem wirklichen Wechsel gezählt
        assert ask({**CFG, "change_minutes": [45, 100]}) == (1, 3000, [(I, 0), (H, 2600), (I, 6000)])
        assert ask(TANKS) == (1, 3000, [(I, 0), (H, 2600)])
        assert ask({**CFG, "stint_by": "fuel"})[2] == [(I, 0), (H, 2600), (I, 5600)]
        store.update({"stints": SAVED})
        assert ask(CFG) == (1, 3000, [(I, 0), (H, 2600), (I, 5400)])  # unverändert: wie in der Live-Ansicht
        live["demo"] = {"running": True}  # der Plan der Demo ist nicht deiner
        assert ask(CFG)[:2] == (0, None)
    finally:
        server.stop()


def test_preview_of_own_rows(tmp_path):
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), live_snapshot=lambda: {"tank_time": 3000.0})
    server.start()
    try:
        def ask(**changes):
            request = urllib.request.Request(server.url + "api/stints/preview", json.dumps({**{k: v for k, v in ROWS.items() if k != "me"}, **changes}).encode(), {"Content-Type": "application/json"}, method="POST")
            return json.load(urllib.request.urlopen(request, timeout=5))
        assert [(r["start"], r["end"]) for r in ask()["stints"]] == [(0, 1800), (1800, 4800), (4800, 6000)]  # auch ohne Rennlänge
        short = ask(race_minutes=25)
        assert short["total"] == 1500 and len(short["stints"]) == 3  # alle Zeilen, damit man sie bearbeiten kann
    finally:
        server.stop()


def test_settings():
    assert validate({"stints": {"start_time": "19:45"}})["stints"]["start_time"] == "19:45" and DEFAULTS["stints"]["start_time"] == ""
    st = validate({"stints": {"drivers": [" Ingo  R ", "", "Heiko T"], "change_minutes": [90, 45, 45]}})["stints"]
    assert st["drivers"] == ["Ingo R", "Heiko T"] and st["change_minutes"] == [45, 90] and not st["enabled"]
    for bad in ({"drivers": "A"}, {"drivers": [1]}, {"change_minutes": [0]}, {"stint_minutes": 0}, {"stops": -1}, {"event_id": -1}, {"stint_by": "x"}, {"start_time": "24:00"}, {"start_time": "9:5"}, {"start_time": None}, {"rows": [{"driver": "A"}]}, {"rows": [{"driver": "A", "minutes": 601}]}, {"rows": [{"driver": 1, "minutes": 5}]}, {"enabled": 1}):
        with pytest.raises(SettingsError):
            validate({"stints": bad})


@pytest.mark.parametrize("lang,expected", [
    ("de", ["Stintplan: 2 Fahrerwechsel, der erste nach 45 Minuten auf Heiko.", "Nächste Runde an die Box, Pflichtstopp.",
            "Boxenstopp überfällig, Fahrerwechsel auf Heiko.", "In 10 Minuten bist du dran."]),
    ("en", ["Stint plan: 2 driver changes, the first after 45 minutes to Heiko.", "Box next lap, mandatory stop.",
            "Pit stop overdue, driver change to Heiko.", "You are up in 10 minutes."])])
def test_texts(lang, expected):
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)), lang=lang, callouts=ALL_CALLOUTS)
    events = [StintEvent("plan", "Heiko T", minutes=45, count=2), StintEvent("soon", laps=1), StintEvent("late", "Heiko T"), StintEvent("heads_up", "Heiko T", minutes=10)]
    engineer.on_stints(events)
    assert said == expected
    engineer.configure(callouts=["pit"])
    engineer.on_stints(events)
    assert len(said) == 4


def test_waiting_driver_hears_it_outside_the_car():
    """Du bist nur im Training gefahren; das Rennen beginnt, während der Teamkollege im Auto sitzt."""
    said = []
    store = SettingsStore(None)
    store.update({"stints": SAVED, "profile": {"name": "Heiko T"}, "voice": {"varied": False}})
    engineer = RaceEngineer(NullSpeaker())
    info = SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Practice")
    session = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, session, engineer, info, lambda voice: CallbackSpeaker(lambda text, _: said.append(text)))
    ctl.start()
    raw = {"session_type": "Race", "session_num": 1, "time_total": 7200.0, "race_time_total": 7200.0, "laps_total": None}
    ctl.on_garage({**raw, "state": 1, "time": 5.0, "time_remain": 100.0})
    assert session.snapshot()["stints"]["at"] == 0 and not any("Stintplan" in x for x in said)  # Startaufstellung: nur anzeigen
    for t in range(0, 2800, 10):
        ctl.on_garage({**raw, "state": 4, "time": 60.0 + t, "time_remain": 7200.0 - t, "car_in_pits": 2700 <= t < 2730})
    plan_said = [x for x in said if "Stintplan" in x or "dran" in x or "übernimmst" in x]
    assert plan_said == ["Stintplan: 2 Fahrerwechsel, der erste nach 45 Minuten auf Heiko.", "In 10 Minuten bist du dran.", "Mach dich bereit, gleich übernimmst du."]
    assert session.snapshot()["stints"]["rows"][1] == {"driver": "Heiko T", "nickname": "", "start": 2700.0, "end": 5400.0, "me": True, "swap": True, "state": "now"}
    assert ctl.status()["race_length"] == 7200.0
    ctl.on_garage({**raw, "state": 5, "time": 9000.0, "time_remain": 0.0})
    assert session.snapshot()["stints"] is None
    ctl.close()


def test_plan_for_one_event_only():
    store = SettingsStore(None)
    info = SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Practice")
    session = LiveSession(info=info, engineer=RaceEngineer(NullSpeaker()))
    ctl = LiveController(store, session, session.engineer, info, lambda voice: NullSpeaker())
    ctl.start()
    raw = {"session_type": "Race", "session_num": 1, "time_total": 7200.0, "race_time_total": 7200.0, "laps_total": None, "state": 4, "time_remain": 4200.0}

    def rows(event_id, ids, t):
        store.update({"stints": {**SAVED, "event_id": event_id}})
        ctl.on_garage({**raw, "event_ids": ids, "time": t})
        view = session.snapshot()["stints"]
        return view and [r["state"] for r in view["rows"]]
    try:
        assert rows(99, [11, 22], 100.0) is None and rows(99, [], 101.0) is None
        for i, (event_id, ids) in enumerate([(11, [11, 22]), (22, [11, 22]), (0, [11, 22]), (0, [])]):
            assert rows(event_id, ids, 102.0 + i) == ["done", "now", "next"]  # auch mitten im Rennen nachgetragen
            assert ctl.status()["event_ids"] == ids
        assert ctl.status()["event_ids"] == []
    finally:
        ctl.close()


def test_plan_is_shown_before_the_race():
    store = SettingsStore(None)
    store.update({"stints": {**SAVED, "event_id": 22, "start_time": "19:00"}, "profile": {"name": SAVED["drivers"][1]}, "voice": {"driver": "Chef"}})
    info = SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Practice")
    session = LiveSession(info=info, engineer=RaceEngineer(NullSpeaker()))
    ctl = LiveController(store, session, session.engineer, info, lambda voice: NullSpeaker())
    ctl.start()
    raw = {"session_type": "Practice", "session_num": 0, "time": 5.0, "state": 4, "time_remain": 3000.0, "race_time_total": 7200.0,
           "event_ids": [22], "user": {"id": 1, "name": ""}, "car_driver": SAVED["drivers"][0], "car_driver_id": 2}
    try:
        ctl.on_garage(raw)
        found = ctl.status()["stints_ahead"]
        first, mine = found["rows"][:2]
        assert not first["me"] and first["start"] == 0 and mine["me"] and mine["nickname"] == "Chef" and mine["start"] == first["end"]
        assert found["rows"][-1]["end"] == 7200.0 and datetime.fromtimestamp(found["starts"]).strftime("%H:%M") == "19:00"
        assert session.snapshot()["stints"] is None  # im Training wird nichts verfolgt und nichts angesagt
        ctl.on_garage({**raw, "event_ids": [33]})
        assert ctl.status()["stints_ahead"] is None  # anderes Event
        ctl.on_garage({**raw, "car_driver": None})
        assert ctl.status()["stints_ahead"] is None  # keiner fährt: keine Warteansicht
        ctl.on_garage({**raw, "session_type": "Race", "session_num": 1, "time_total": 7200.0, "time_remain": 7200.0})
        assert ctl.status()["stints_ahead"] is None and session.snapshot()["stints"]["rows"]
    finally:
        ctl.close()


def test_own_rows_are_shown_without_a_race_length():
    cfg, now = {**CFG, "rows": [{"driver": "A", "minutes": 30}, {"driver": "B", "minutes": 40}]}, datetime(2026, 12, 28, 17, 0)
    assert [(r["driver"], r["end"]) for r in ahead(cfg, None, None, now)["rows"]] == [("A", 1800.0), ("B", 4200.0)]
    assert ahead(cfg, None, None, now)["starts"] is None
    assert ahead({**CFG, "rows": []}, None, None, now) is None and ahead({**cfg, "enabled": False}, None, None, now) is None


@pytest.mark.parametrize("now, day", [((28, 17, 0), 28), ((28, 20, 30), 28), ((28, 21, 30), 29), ((29, 0, 10), 29)])
def test_race_start_is_the_next_one_or_a_late_one(now, day):
    assert datetime.fromtimestamp(starts_at("19:00", datetime(2026, 12, *now))) == datetime(2026, 12, day, 19, 0)


def test_late_start_across_midnight():
    assert datetime.fromtimestamp(starts_at("23:50", datetime(2026, 12, 29, 0, 10))) == datetime(2026, 12, 28, 23, 50)


def test_event_session_is_shown_before_the_race():
    store = SettingsStore(None)
    info = SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Practice")
    session = LiveSession(info=info, engineer=RaceEngineer(NullSpeaker()))
    ctl = LiveController(store, session, session.engineer, info, lambda voice: NullSpeaker())
    ctl.start()
    raw = {"session_type": "Practice", "session_num": 0, "time": 5.0, "state": 4, "time_remain": 3000.0}

    def event(ids, **stints):
        store.update({"stints": {**SAVED, "name": "24 h Spa", "event_id": 22, **stints}})
        ctl.on_garage({**raw, "event_ids": ids})
        return ctl.status()["event"]
    try:
        assert event([11, 22]) == {"id": 22, "name": "24 h Spa"}
        assert event([11, 33]) is None and event([]) is None
        assert event([11, 22], event_id=0) is None and event([11, 22], enabled=False) is None  # gilt überall oder gar nicht
        ctl.on_briefing_info({**raw, "event_ids": [22]})  # auch im Auto
        assert event([22])["id"] == 22
    finally:
        ctl.close()


def test_event_ids_from_iracing():
    source = IRacingSource.__new__(IRacingSource)
    for weekend, expected in (({"SubSessionID": 11, "SessionID": 22}, [11, 22]), ({"SubSessionID": 11, "SessionID": 22, "LeagueID": 33}, [11, 22, 33]), ({"SubSessionID": 0, "SessionID": 0, "LeagueID": 0}, []), (None, [])):
        source._ir = {"WeekendInfo": weekend}
        assert source._event_ids() == expected


def test_preview_knows_the_event(tmp_path):
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), live_snapshot=lambda: {"race_length": 7200.0, "event_ids": [11, 22]})
    server.start()
    try:
        for event_id, fits, length in ((0, True, 7200.0), (22, True, 7200.0), (99, False, None)):
            request = urllib.request.Request(server.url + "api/stints/preview", json.dumps({**SAVED, "event_id": event_id}).encode(), {"Content-Type": "application/json"}, method="POST")
            answer = json.load(urllib.request.urlopen(request, timeout=5))
            assert (answer["event_id"], answer["event_fits"], answer["race_length"]) == (11, fits, length)
    finally:
        server.stop()


def test_preview(tmp_path):
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), live_snapshot=lambda: {"race_length": 7200.0})
    server.start()
    try:
        def ask(body):
            request = urllib.request.Request(server.url + "api/stints/preview", json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
            return json.load(urllib.request.urlopen(request, timeout=5))
        assert ask(SAVED)["stints"][1] == {"driver": "Heiko T", "start": 2700.0, "end": 5400.0, "me": False} and ask(SAVED)["race_length"] == 7200.0
        assert len(ask({**SAVED, "race_minutes": 360})["stints"]) == 8
        with pytest.raises(urllib.error.HTTPError) as err:
            ask({**SAVED, "stops": -1})
        assert err.value.code == 400
    finally:
        server.stop()


def test_nicknames_in_view_callouts_and_answer():
    """Gespeichert bleibt der volle Name; gezeigt und gesagt wird der Rufname, auch bei Freunden ohne Ansagen."""
    said = []
    store = SettingsStore(None)
    friend = {"nickname": "Heiki", "iracing_name": "heiko  T", "iracing_id": 0, "garage61": "", "discord": "", "discord_id": "", "team": True, "callouts": False}
    store.update({"stints": SAVED, "profile": {"name": "Ingo R"}, "voice": {"varied": False, "driver": "Chef"}, "friends": {"list": [friend]}})
    info = SessionInfo(track="Spa", car="GT3", track_length_m=7000, session_type="Race")
    engineer = RaceEngineer(NullSpeaker())
    session = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, session, engineer, info, lambda voice: CallbackSpeaker(lambda text, _: said.append(text)))
    ctl.start()
    session.race = True
    session.update_stints({"state": 4, "time": 0.0, "time_total": 7200.0, "time_remain": 7200.0, "car_driver": "Ingo R"}, driving=True)
    assert [(r["driver"], r["nickname"]) for r in session.stints.view["rows"]] == [("Ingo R", "Chef"), ("Heiko T", "Heiki"), ("Ingo R", "Chef")]
    assert any("auf Heiki" in text for text in said) and "auf Heiki" in engineer.answer_stint(session.stints.view)
    session.update_waiting({"time": 1.0, "car_driver": "Heiko T", "user": {"id": 0, "name": "Ingo R"}}, None)
    assert session.teammate.view["driver"] == "Heiko T" and session.teammate.view["nickname"] == "Heiki"
    store.update({"friends": {"list": []}})
    session.update_stints({"state": 4, "time": 1.0, "time_total": 7200.0, "time_remain": 7199.0, "car_driver": "Ingo R"}, driving=True)
    assert session.stints.view["rows"][1]["nickname"] == ""
    ctl.close()
