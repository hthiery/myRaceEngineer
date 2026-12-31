"""Wetter und Reifenwahl."""

import json

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.weather import WeatherWatcher, verdict


def raw(t, wetness=1, tyre="dry", rain=0.0, state=4, **kw):
    return {"session_num": 1, "session_type": "Race", "state": state, "time": float(t),
            "weather": {"wetness": wetness, "rain": rain, "declared_wet": True, "tyre": tyre, "wets": True,
                        "on_pit_road": False, **kw}}


def run(watch, start, end, **kw):
    return [(t, e) for t in range(start, end) for e in watch.update(raw(t, **kw))]


@pytest.mark.parametrize("wetness, tyre, extra, expected", [
    (1, "dry", {}, "ok_dry"), (2, "wet", {}, "wrong_wet"), (3, "dry", {}, "damp"), (3, "wet", {}, "damp"),
    (4, "dry", {}, "wrong_dry"), (6, "wet", {}, "ok_wet"), (5, "dry", {"declared_wet": False}, "not_allowed"),
    (5, "dry", {"wets": False}, None), (0, "dry", {}, None), (None, "dry", {}, None), (5, None, {}, None)])
def test_verdict(wetness, tyre, extra, expected):
    assert verdict(raw(0, wetness, tyre, **extra)["weather"]) == expected


def test_grid_check_comes_once_and_at_once():
    w = WeatherWatcher()
    assert w.update(raw(0, 5, state=2)) == ["wrong_dry"]
    assert run(w, 1, 100, wetness=5) == []  # nicht gleich nochmal
    assert WeatherWatcher().update(raw(0, state=2)) == ["ok_dry"]
    assert WeatherWatcher().update(raw(0, state=4)) == []  # im Rennen nur bei falschen Reifen
    practice = {**raw(0, state=2), "session_type": "Practice"}
    assert WeatherWatcher().update(practice) == []


def test_warning_needs_a_steady_track_and_is_limited():
    w = WeatherWatcher()
    assert run(w, 0, 20) == []
    assert run(w, 20, 23, wetness=4) == [] and run(w, 23, 40) == []  # nur kurz
    assert [e for _, e in run(w, 40, 60, wetness=4)] == ["wrong_dry"]
    assert [t for t, _ in run(w, 60, 1500, wetness=4)] == [225, 405]  # alle drei Minuten, höchstens dreimal
    assert run(w, 1500, 1520, wetness=4, tyre="wet") == []  # gewechselt
    assert [e for _, e in run(w, 1520, 1600, wetness=2, tyre="wet")] == ["wrong_wet"]
    assert run(WeatherWatcher(), 0, 60, wetness=5, on_pit_road=True) == []


def test_rain_and_changing_track():
    w = WeatherWatcher()
    run(w, 0, 10)
    assert run(w, 10, 30, rain=0.3) == [(15, "rain_start")]
    assert run(w, 30, 60) == []  # Regenpause
    assert run(w, 60, 90, rain=0.3, wetness=3) == [(65, "damp_up")]
    assert run(w, 90, 200, wetness=3) == [(150, "rain_stop")]
    run(w, 200, 230, wetness=5, tyre="wet")
    assert [e for _, e in run(w, 230, 260, wetness=3, tyre="wet")] == ["damp_down"]


def controller(callouts=None):
    said = []
    store = SettingsStore(None)
    if callouts is not None:
        store.update({"callouts": {"race": callouts}})
    info = SimulatedSource(session_type="Race").session_info()
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    ctl = LiveController(store, LiveSession(info=info, engineer=eng), eng, info,
                         lambda v: CallbackSpeaker(lambda text, prio: said.append(text)))
    ctl.start()
    return ctl, said


def test_tyre_choice_opens_the_briefing():
    ctl, said = controller()
    ctl.on_briefing_info({**raw(0, 5, rain=0.4, state=2), "track_temp": 20, "air_temp": 15})
    assert said == ["Es regnet. Achtung, falsche Reifen: Strecke nass, Regenreifen wären richtig. "
                    "Strecke 20 Grad, Luft 15 Grad. Viel Erfolg!"]
    ctl, said = controller(["weather"])  # ohne Briefing
    ctl.on_briefing_info(raw(0, state=2))
    assert said == ["Strecke trocken, Trockenreifen sind die richtige Wahl."]
    ctl, said = controller(["laps"])
    ctl.on_briefing_info(raw(0, 5, state=2))
    assert said == []


@pytest.mark.parametrize("lang", ["de", "en"])
def test_every_event_has_a_text(lang):
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None), lang=lang)
    for event in ("ok_dry", "ok_wet", "damp", "not_allowed", "wrong_dry", "wrong_wet", "rain_start", "rain_stop",
                  "damp_up", "damp_down"):
        for wetness in range(1, 8):
            assert "{" not in eng.weather_text(event, {"wetness": wetness, "rain": 0.0})


def test_driver_is_addressed_in_the_warning():
    eng = RaceEngineer(CallbackSpeaker(lambda *a: None))
    eng.configure(driver="Ingo")
    assert eng.weather_text("wrong_dry", {"wetness": 5, "rain": 0.4}) == (
        "Es regnet. Ingo, Achtung, falsche Reifen: Strecke nass, Regenreifen wären richtig.")


def test_shower_in_the_simulator():
    src, w, events = SimulatedSource(session_type="Race", rain=True), WeatherWatcher(), []
    for t in range(600):
        src._state = (float(t), 1, 0.0)
        events += w.update(src.briefing_info())
    assert events == ["ok_dry", "rain_start", "damp_up", "wrong_dry", "rain_stop"]


def test_iracing_reads_tyres_and_wetness():
    from myraceengineer.telemetry.iracing import IRacingSource

    source = IRacingSource.__new__(IRacingSource)
    values = {"TrackWetness": 5, "Precipitation": 0.4, "WeatherDeclaredWet": True, "PlayerTireCompound": 1}
    source._ir = type("SDK", (), {"__getitem__": lambda self, key: values.get(key)})()
    tyres = {"DriverTires": [{"TireIndex": 0, "TireCompoundType": "Hard"}, {"TireIndex": 1, "TireCompoundType": "Wet"}]}
    w = source._weather(tyres)
    assert (w["wetness"], w["tyre"], w["wets"], w["declared_wet"]) == (5, "wet", True, True)
    values["PlayerTireCompound"] = 0
    assert source._weather(tyres)["tyre"] == "dry"
    assert source._weather({})["tyre"] is None and source._weather({})["wets"] is False


def test_stored_settings_get_the_new_callout_once(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"voice": {"callouts": ["laps"]}, "mode": {"race_callouts": ["fuel"]}}))
    store = SettingsStore(path)
    assert store.get()["callouts"]["training"] == ["laps", "weather", "spotter", "flags", "damage", "discord", "friends", "rejoin", "asetek", "session", "team", "setup"]
    assert store.get()["callouts"]["race"] == ["fuel", "traffic", "pit", "weather", "spotter", "flags", "damage", "progress", "friends", "rejoin", "asetek", "session", "start", "stints", "team"]
    store.update({"callouts": {"race": ["fuel"]}})  # abgewählt bleibt abgewählt
    assert SettingsStore(path).get()["callouts"]["race"] == ["fuel"]


def test_dashboard_gets_weather_and_verdict():
    c, _ = controller()
    c.on_briefing_info({**raw(0), "track_temp": 31.0, "air_temp": 19.0})
    assert c.status()["weather"] == {"wetness": 1, "rain": False, "verdict": "ok_dry", "track_temp": 31.0, "air_temp": 19.0}
    for t in range(1, 10):
        c.on_briefing_info(raw(t))
    c.on_briefing_info(raw(10, 5, rain=0.3))
    assert c.status()["weather"]["verdict"] == "ok_dry"  # noch nicht beständig nass
    for t in range(11, 20):
        c.on_briefing_info(raw(t, 5, rain=0.3))
    assert c.status()["weather"]["verdict"] == "wrong_dry" and c.status()["weather"]["rain"]
    c.on_briefing_info({"time": 21.0})
    assert c.status()["weather"] is None


def test_running_lap_has_sector_times():
    source = SimulatedSource(laps=3, realtime=False, seed=1)
    session = LiveSession(sectors=3)
    seen = []
    for sample in source.samples():
        session.process(sample)
        splits = session.snapshot()["splits"] if 0.9 < sample.lap_dist_pct < 0.95 else None
        if splits:
            seen.append((sample.lap, splits))
    laps = {lap["number"]: lap["sectors"] for lap in session.laps if lap["sectors"]}
    checked = [(splits, laps[n]) for n, splits in seen if n in laps]
    assert checked
    for splits, final in checked:
        assert splits == pytest.approx(final[:2], abs=0.05)
