"""Start-Briefing in der Startaufstellung."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from myraceengineer import briefing
from myraceengineer.analysis import SessionStore
from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.settings import DEFAULTS, SettingsStore
from myraceengineer.telemetry.iracing import _session_laps, _session_seconds
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker

RAW = {"session_num": 2, "session_type": "Race", "state": 2, "grid_position": 7, "grid_class_position": 3,
       "field_size": 22, "class_size": 22, "fuel_level": 40.0, "laps_total": None, "time_total": 1800.0,
       "brake_bias": 54.5, "tc": 3.0, "abs": 2.0, "track_temp": 31.6, "air_temp": 19.2}


def test_watcher_only_while_standing_on_the_grid():
    w = briefing.BriefingWatcher()
    assert not w.check({**RAW, "on_pit_road": True, "speed": 0.0})  # in der Box
    assert not w.check({**RAW, "state": 3, "speed": 30.0})  # Einführungsrunde
    assert not w.check({**RAW, "state": 4, "speed": 0.0})  # Rennen läuft
    assert w.check({**RAW, "on_pit_road": False, "speed": 0.0})


def test_watcher_once_per_race_session_on_grid():
    w = briefing.BriefingWatcher()
    assert not w.check({**RAW, "session_type": "Practice"})
    assert not w.check({**RAW, "state": 4})  # zu spät eingestiegen
    assert w.check(RAW)
    assert not w.check({**RAW, "state": 3})
    assert w.check({**RAW, "session_num": 3})  # nächstes Rennen (z. B. Heat/Feature)


def test_build_time_race():
    b = briefing.build(RAW, fuel_per_lap=2.5, lap_time=90.0)
    assert b["race_laps"] == 20  # 1800 / 90
    assert b["fuel_laps"] == pytest.approx(16.0)
    assert b["to_add"] == pytest.approx((20 + 0.3) * 2.5 - 40)
    assert b["grid_class_position"] is None  # keine Mehrklassen
    full = briefing.build({**RAW, "fuel_level": 60.0, "laps_total": 15, "time_total": None}, 2.5, None)
    assert full["race_laps"] == 15 and full["to_add"] == 0
    unknown = briefing.build(RAW, None, None)
    assert unknown["fuel_laps"] is None and unknown["to_add"] is None and unknown["race_laps"] is None


def test_briefing_text_de_and_en():
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None), callouts={"briefing"})
    b = briefing.build(RAW, 2.5, 90.0)
    assert eng.briefing_text(b) == (
        "Startplatz 7 von 22. Getankt 40,0 Liter, reicht für etwa 16 Runden. Rennen 30 Minuten, etwa 20 Runden. "
        "Bis ins Ziel fehlen etwa 11 Liter, Boxenstopp einplanen. Bremsbalance 54,5, Traktionskontrolle 3, ABS 2. "
        "Strecke 32 Grad, Luft 19 Grad. Viel Erfolg!")
    multi = briefing.build({**RAW, "class_size": 12}, None, None)
    eng.configure(lang="en")
    text = eng.briefing_text(multi)
    assert text.startswith("Starting P7, P3 of 12 in class. Fuel on board 40.0 litres. Race 30 minutes.")
    assert eng.briefing_text(briefing.build({"state": 2}, None, None)) == ""


def test_each_part_can_be_switched_off():
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None), callouts={"briefing", "weather"})
    b = briefing.build(RAW, 2.5, 90.0, quali_fuel=True) | {
        "grid_ahead": {"name": "Max Keller", "nickname": ""}, "grid_behind": {"name": "Ana Sommer", "nickname": "Ani"},
        "weather": {"event": "ok_dry", "wetness": 1, "rain": 0.0}}
    sentences = {
        "position": "Startplatz 7 von 22.", "neighbours": "Vor dir Keller, hinter dir Ani.", "fuel": "Getankt 40,0 Liter",
        "fuel_laps": "reicht für etwa 16 Runden.", "fuel_finish": "Bis ins Ziel fehlen", "quali_fuel": "gleiche Spritmenge wie im Qualifying!",
        "race": "Rennen 30 Minuten, etwa 20 Runden.", "temps": "Strecke 32 Grad", "weather": "Strecke trocken", "aids": "Bremsbalance"}
    assert set(sentences) == set(DEFAULTS["briefing"])
    everything = eng.briefing_text(b)
    assert all(s in everything for s in sentences.values())
    for part, sentence in sentences.items():
        eng.configure(briefing_parts={part: False})
        text = eng.briefing_text(b)
        assert [k for k, s in sentences.items() if s not in text] == [part], text
        eng.configure(briefing_parts={k: k == part for k in sentences})
        assert [k for k, s in sentences.items() if s in eng.briefing_text(b)] == [part]
    eng.configure(briefing_parts=dict.fromkeys(sentences, False))
    assert eng.briefing_text(b) == ""
    wrong = eng.briefing_text(b | {"weather": {"event": "wrong_dry", "wetness": 5, "rain": 0.4}})
    assert "falsche Reifen" in wrong  # wichtig genug, solange die Wetteransagen an sind


def test_neighbours_at_the_ends_of_the_grid():
    drivers = [{"CarIdx": i, "UserName": n, "UserID": 10 + i} for i, n in ((3, "A Eins"), (5, "B Zwei"), (8, "C Drei"))]
    places = {3: 0, 5: 1, 8: 3, 9: 2}  # 9 ist nicht mehr da
    assert briefing.grid_neighbours(places, drivers, 5) == {
        "grid_ahead": {"name": "A Eins", "user_id": 13}, "grid_behind": {"name": "C Drei", "user_id": 18}}
    assert briefing.grid_neighbours(places, drivers, 3)["grid_ahead"] is None
    assert briefing.grid_neighbours(places, drivers, 8)["grid_behind"] is None
    assert briefing.grid_neighbours({}, drivers, 5) == {"grid_ahead": None, "grid_behind": None}
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    assert eng.briefing_text({"grid_ahead": None, "grid_behind": {"name": "C Drei"}}).startswith("Hinter dir Drei.")


def test_same_fuel_as_in_qualifying():
    q = briefing.QualifyingFuel()
    assert not q.same(40.0)
    q.update({**RAW, "fuel_level": 40.0, "session_type": "Practice"})
    assert not q.same(40.0)
    for level in (12.0, 11.0, 9.0):
        q.update({**RAW, "fuel_level": level, "session_type": "Open Qualify", "session_num": 1})
    assert q.same(12.0) and q.same(8.8) and not q.same(10.5) and not q.same(40.0) and not q.same(None)
    q.update({**RAW, "fuel_level": 15.0, "session_type": "Open Qualify", "session_num": 1})  # nachgetankt
    assert q.same(15.0) and not q.same(12.0)
    assert briefing.build({**RAW, "fuel_level": 15.0}, 2.5, 90.0, True)["quali_fuel"]
    assert briefing.build({**RAW, "fuel_level": 15.0}, None, None, True)["quali_fuel"]  # Bedarf unbekannt
    assert not briefing.build({**RAW, "fuel_level": 60.0}, 2.5, 90.0, True)["quali_fuel"]  # reicht ohnehin


def test_controller_warns_about_qualifying_fuel_and_knows_friends():
    said, store = [], SettingsStore(None)
    store.update({"friends": {"list": [{"iracing_name": "Ana Sommer", "nickname": "Ani", "callouts": False}]}})
    info = SimulatedSource(session_type="Race").session_info()
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    ctl = LiveController(store, LiveSession(info=info, engineer=eng), eng, info, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)))
    ctl.start()
    ctl.on_briefing_info({**RAW, "session_num": 1, "session_type": "Lone Qualify", "state": 4, "speed": 40.0, "fuel_level": 12.0})
    ctl.on_briefing_info({**RAW, "fuel_level": 12.0, "grid_ahead": {"name": "Max Keller", "user_id": 1}, "grid_behind": {"name": "Ana Sommer", "user_id": 2}})
    assert "Vor dir Keller, hinter dir Ani." in said[-1] and "gleiche Spritmenge wie im Qualifying" in said[-1]
    store.update({"briefing": {"neighbours": False}})
    assert "Vor dir" not in ctl.briefing_text()


def test_briefing_respects_callouts_unless_forced():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"laps"})
    b = briefing.build(RAW, None, None)
    assert eng.announce_briefing(b) is None and said == []
    assert eng.announce_briefing(b, force=True) and len(said) == 1


def test_session_strings():
    assert _session_laps("20") == 20 and _session_laps("unlimited") is None
    assert _session_seconds("1800.0000 sec") == 1800.0 and _session_seconds("unlimited") is None


def test_fuel_per_lap_from_history(tmp_path):
    src = SimulatedSource(laps=3, realtime=False, seed=2)
    rec = SessionRecorder(tmp_path, src.session_info(), started=datetime(2026, 1, 1))
    live = LiveSession(rec)
    for s in src.samples():
        live.process(s)
    meta = {"car": "Simulator GT3", "track": "Simulator Ring"}
    avg = SessionStore(tmp_path).fuel_per_lap(meta)
    assert avg == pytest.approx(live.fuel.per_lap)
    assert SessionStore(tmp_path).fuel_per_lap({**meta, "car": "Anderes Auto"}) is None


def test_controller_announces_briefing_in_simulated_race(tmp_path):
    from myraceengineer.controller import LiveController
    from myraceengineer.settings import SettingsStore

    # Vorher ein Training: liefert Verbrauch und Rundenzeit
    practice = SimulatedSource(laps=2, realtime=False, seed=2)
    rec = SessionRecorder(tmp_path, practice.session_info(), started=datetime(2026, 1, 1))
    live = LiveSession(rec)
    for s in practice.samples():
        live.process(s)

    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)))
    src = SimulatedSource(laps=1, realtime=False, seed=3, session_type="Race", race_seconds=900,
                          opponents=5, fuel=20.0)
    info = src.session_info()
    session = LiveSession(info=info, engineer=eng)
    store = SettingsStore(None)
    store.update({"voice": {"enabled": True}})
    ctl = LiveController(store, session, eng, info, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)),
                         history=SessionStore(tmp_path))
    ctl.start()
    gen = src.samples()
    session.process(next(gen))
    ctl.on_briefing_info(src.briefing_info())
    ctl.on_briefing_info(src.briefing_info())  # nur einmal
    briefs = [t for t in said if "Startplatz" in t]
    assert len(briefs) == 1
    b = ctl.status()["briefing"]
    assert 1 <= b["grid_position"] <= 6 and b["field_size"] == 6
    assert b["fuel_laps"] == pytest.approx(20.0 / live.fuel.per_lap)
    assert b["race_laps"] >= 9 and b["to_add"] > 0
    assert "Boxenstopp einplanen" in briefs[0]
    assert ctl.status()["briefing_text"] == briefs[0]
    assert ctl.repeat_briefing() == briefs[0]


def test_briefing_api(tmp_path):
    import urllib.error
    import urllib.request

    from myraceengineer.dashboard import DashboardServer

    calls = []
    server = DashboardServer(tmp_path, port=0, live_snapshot=lambda: {}, briefing=lambda: calls.pop() if calls else None)
    server.start()
    try:
        def post():
            req = urllib.request.Request(server.url + "api/briefing", data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json", "Origin": server.url.rstrip("/")})
            return urllib.request.urlopen(req)
        with pytest.raises(urllib.error.HTTPError) as err:
            post()
        assert err.value.code == 409
        calls.append("Startplatz 3 von 10.")
        assert json.loads(post().read())["text"] == "Startplatz 3 von 10."
    finally:
        server.stop()
