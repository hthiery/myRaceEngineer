import json
import urllib.request

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.dashboard import DashboardServer
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import StintEvent
from myraceengineer.live import LiveSession
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.telemetry.iracing import IRacingSource
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker
from myraceengineer.watchers.stints import StintWatcher, plan

CFG = {**DEFAULTS["stints"], "enabled": True, "drivers": ["Ingo R", "Heiko T"], "me": "Ingo R", "stint_minutes": 45}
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


def test_settings():
    st = validate({"stints": {"drivers": [" Ingo  R ", "", "Heiko T"], "me": "Ingo R", "change_minutes": [90, 45, 45]}})["stints"]
    assert st["drivers"] == ["Ingo R", "Heiko T"] and st["me"] == "Ingo R" and st["change_minutes"] == [45, 90] and not st["enabled"]
    assert validate({"stints": {"drivers": ["A"], "me": "B"}})["stints"]["me"] == ""
    for bad in ({"drivers": "A"}, {"drivers": [1]}, {"me": 5}, {"change_minutes": [0]}, {"stint_minutes": 0}, {"stops": -1}, {"event_id": -1}, {"enabled": 1}):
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
    store.update({"stints": {**CFG, "me": "Heiko T"}, "voice": {"varied": False}})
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
    assert session.snapshot()["stints"]["rows"][1] == {"driver": "Heiko T", "start": 2700.0, "end": 5400.0, "me": True, "swap": True, "state": "now"}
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
        store.update({"stints": {**CFG, "event_id": event_id}})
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


def test_event_ids_from_iracing():
    source = IRacingSource.__new__(IRacingSource)
    for weekend, expected in (({"SubSessionID": 11, "SessionID": 22}, [11, 22]), ({"SubSessionID": 0, "SessionID": 0}, []), (None, [])):
        source._ir = {"WeekendInfo": weekend}
        assert source._event_ids() == expected


def test_preview_knows_the_event(tmp_path):
    server = DashboardServer(tmp_path, port=0, settings=SettingsStore(None), live_snapshot=lambda: {"race_length": 7200.0, "event_ids": [11, 22]})
    server.start()
    try:
        for event_id, fits, length in ((0, True, 7200.0), (22, True, 7200.0), (99, False, None)):
            request = urllib.request.Request(server.url + "api/stints/preview", json.dumps({**CFG, "event_id": event_id}).encode(), {"Content-Type": "application/json"}, method="POST")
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
        assert ask(CFG)["stints"][1] == {"driver": "Heiko T", "start": 2700.0, "end": 5400.0, "me": False} and ask(CFG)["race_length"] == 7200.0
        assert len(ask({**CFG, "race_minutes": 360})["stints"]) == 8
        with pytest.raises(urllib.error.HTTPError) as err:
            ask({**CFG, "stops": -1})
        assert err.value.code == 400
    finally:
        server.stop()
