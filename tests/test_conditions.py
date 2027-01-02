"""Faire Referenz: Temperatur, Sprit und Nässe zählen mit."""

import copy
import json
from dataclasses import replace
from datetime import datetime

import pytest

from myraceengineer.analysis import LapTrace, SessionStore, compare_corners, detect_corners
from myraceengineer.conditions import Conditions, current, difference, fairest, other_weather, slower
from myraceengineer.controller import REFERENCE_HOLD_S, LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.garage61 import Garage61Error, Garage61Service, lap_conditions
from myraceengineer.laps import ReferenceLap
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker

COOL, HOT = Conditions(20.0, 30.0, False), Conditions(30.0, 50.0, False)
META = {"car": "Simulator GT3", "track": "Simulator Ring", "track_length_m": 4000.0}


@pytest.fixture(scope="module")
def laps():
    live, done = LiveSession(), []
    for s in SimulatedSource(laps=5, realtime=False, seed=4).samples():
        lap = live.process(s)
        if lap is not None and lap.valid:
            done.append(lap)
    return sorted(done, key=lambda lap: lap.lap_time)


def read(lap):
    return lap


def test_heat_and_fuel_make_a_lap_slower():
    assert slower(COOL, HOT) == pytest.approx(0.011)
    assert slower(HOT, COOL) == pytest.approx(-0.011)
    assert slower(Conditions(0.0), Conditions(60.0)) == pytest.approx(0.016)  # weiter trägt die Messung nicht
    assert slower(None, HOT) == slower(COOL, None) == slower(Conditions(), HOT) == 0.0
    assert difference(COOL, HOT) == {"temp": 10, "fuel": 20} and difference(HOT, COOL) == {"temp": -10, "fuel": -20}
    assert difference(COOL, Conditions(24.0, 40.0)) == {} == difference(None, HOT)


def test_wetness_is_only_compared_when_known():
    wet = current({"track_temp": 18.0, "fuel_level": 40.0, "weather": {"wetness": 5}})
    assert wet == Conditions(18.0, 40.0, True) and current({}) == Conditions()
    assert other_weather(COOL, wet) and not other_weather(Conditions(), wet) and not other_weather(None, wet)
    assert lap_conditions({"track_temp": 20.0, "fuel_level": 9.0, "wetness": 0}) == Conditions(20.0, 9.0, False)
    assert lap_conditions({"wetness": 17}).wet and lap_conditions({}) == Conditions()


@pytest.mark.parametrize("now, expected", [
    (Conditions(21.0, None, False), 90.0),
    (Conditions(36.0, None, False), 90.6),  # bei ähnlicher Hitze gefahren und kaum langsamer
    (Conditions(10.0, None, False), 90.0),  # nicht die heiße, nur weil sie kühl schneller wäre
    (Conditions(51.0, None, False), 90.6),  # 50 °C passt am besten, ist aber viel zu langsam
    (Conditions(20.0, None, True), 99.0),
    (None, 90.0),
])
def test_fairest_lap(now, expected):
    laps = [(90.0, Conditions(20.0, wet=False)), (90.6, Conditions(35.0, wet=False)), (95.0, Conditions(50.0, wet=False)), (99.0, Conditions(18.0, wet=True))]
    assert fairest(laps, now, read)[0] == expected


def test_fairest_without_a_fitting_lap():
    assert fairest([], COOL, read) is None
    assert fairest([(90.0, COOL)], Conditions(20.0, wet=True), read)[0] == 90.0  # besser als keine
    assert fairest([(90.0, Conditions()), (90.5, Conditions(21.0))], COOL, read)[0] == 90.5


def test_expected_loss_is_not_held_against_you(laps):
    a, b = LapTrace.from_lap(laps[0]), LapTrace.from_lap(laps[-1])
    corners = detect_corners(a)
    plain, fair = compare_corners(a, b, corners, 4000.0), compare_corners(a, b, corners, 4000.0, 0.01)
    for p, f in zip(plain, fair, strict=True):
        assert f.time_loss == pytest.approx(p.time_loss - 0.01 * (a.time_at(p.corner.end_pct) - a.time_at(p.corner.start_pct)))
        assert p.min_speed_diff <= f.min_speed_diff <= max(0.0, p.min_speed_diff)  # mehr verlangt wird nie


def tips(lap, ref, now, fair=True):
    eng = RaceEngineer(NullSpeaker(), callouts={"corners"}, track_length_m=4000.0, min_corner_loss=0.01, corner_tips=5)
    eng.configure(fair_reference=fair)
    reference, driven = ReferenceLap(replace(ref, conditions=COOL)), replace(lap, conditions=now)
    for _ in range(3):
        eng.on_lap(driven, reference)
    return {t[0].corner.number: t[0].time_loss for t in eng.corner_tips_for(reference)}


def test_fewer_tips_in_the_heat_but_none_more_in_the_cool(laps):
    same, hot = tips(laps[-1], laps[0], COOL), tips(laps[-1], laps[0], Conditions(40.0, 60.0, False))
    assert same and sum(hot.values()) < sum(same.values())
    assert tips(laps[-1], laps[0], Conditions(5.0, 5.0, False)) == same
    assert tips(laps[-1], laps[0], Conditions(40.0, 60.0, False), fair=False) == same


def coach(lang="de", **settings):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts={"corners"})
    eng.configure(mode="coaching", **settings)
    return eng, said


def test_difference_is_told_once_per_reference(laps):
    eng, said = coach()
    ref = ReferenceLap(replace(laps[0], conditions=COOL))
    eng.on_reference(ref, Conditions(22.0, 32.0, False))
    eng.on_reference(ref, COOL)
    assert said == []
    for _ in range(3):
        eng.on_reference(ref, Conditions(30.0, 32.0, False))
    assert len(said) == 1 and "10 Grad kühlerem Asphalt" in said[0] and "Liter" not in said[0]
    eng.on_reference(ref, HOT)  # jetzt auch schwerer
    assert len(said) == 2 and "20 Litern weniger" in said[1]
    eng.on_reference(ReferenceLap(replace(laps[0], conditions=HOT)), COOL)  # leichter als bei der Referenz: kein Wort
    eng.on_reference(ReferenceLap(laps[0]), HOT)  # unbekannt
    assert len(said) == 2


@pytest.mark.parametrize("lang, dry, wet", [("de", "im Trockenen", "im Nassen"), ("en", "in the dry", "in the wet")])
def test_other_weather_is_told_each_time_it_changes(laps, lang, dry, wet):
    eng, said = coach(lang)
    rain, ref = Conditions(18.0, 30.0, True), ReferenceLap(replace(laps[0], conditions=COOL))
    for now in (rain, rain, COOL, rain):
        eng.on_reference(ref, now)
    assert len(said) == 2 and all(dry in text for text in said)
    eng.on_reference(ReferenceLap(replace(laps[0], conditions=rain)), COOL)
    assert wet in said[2]
    eng.configure(mode="training")
    eng.on_reference(ReferenceLap(replace(laps[0], conditions=rain)), COOL)
    assert len(said) == 3  # nur im Coaching


def feed(live, lap, wetness, start):
    """Dieselbe Runde noch einmal fahren, bei dieser Nässe."""
    first = lap.samples[0].session_time
    live.update_car_state({"track_temp": 20.0, "weather": {"wetness": wetness}})
    for s in lap.samples:
        live.process(replace(s, session_time=start + s.session_time - first, lap=live.detector_lap))
    live.detector_lap += 1
    return start + lap.samples[-1].session_time - first + 1 / 60


def test_wet_laps_are_compared_with_wet_laps(laps):
    live = LiveSession(info=SimulatedSource().session_info(), engineer=RaceEngineer(NullSpeaker()))
    live.detector_lap, t = 1, 100.0
    whole = [lap for lap in laps if lap.complete]
    t = feed(live, whole[0], 1, t)
    t = feed(live, whole[0], 1, t)
    t = feed(live, whole[1], 1, t)
    dry = live.best
    assert dry is not None and live.reference is dry and dry.lap.conditions.wet is False
    live.set_external_reference(replace(whole[0], conditions=COOL), {"source": "garage61"})
    assert live.reference is live.external
    t = feed(live, whole[-1], 5, t)  # es regnet: Die Runde davor endet schon im Nassen
    wet = live.reference
    assert wet is not live.external and wet is not dry and live.snapshot()["reference"]["source"] == "own"
    assert live.best is dry  # die angezeigte Bestzeit bleibt
    live.fair = False
    assert live.reference is live.external
    live.fair = True
    t = feed(live, whole[-1], 1, t)
    feed(live, whole[-1], 1, t)
    assert live.reference is live.external


def record(base, seed, minute, temp, wet=False):
    src = SimulatedSource(laps=3, realtime=False, seed=seed)
    info = src.session_info()
    rec = SessionRecorder(base, info, started=datetime(2026, 12, 1, 20, minute, 0))
    live = LiveSession(rec, info=info)
    for s in src.samples():
        live.update_car_state({"track_temp": temp, "weather": {"wetness": 5 if wet else 1}})
        live.process(s)
    return rec.path.name, live.best.lap_time


def raw(t, temp, wetness=1):
    return {"time": t, "track_temp": temp, "fuel_level": 40.0, "weather": {"wetness": wetness}, "session_type": "Practice"}


def test_personal_best_follows_the_conditions(tmp_path):
    a, b = record(tmp_path, 1, 0, 20.0), record(tmp_path, 2, 1, 45.0)
    (cool, fast), (hot, slow) = sorted((a, b), key=lambda x: x[1])
    for sid, temp in ((cool, 20.0), (hot, 45.0)):  # die langsamere Session war die heiße, wie auch immer der Zufall fiel
        file = tmp_path / sid / "session.json"
        meta = json.loads(file.read_text(encoding="utf-8"))
        assert all(lap["wet"] is False for lap in meta["laps"])
        for lap in meta["laps"]:
            lap["track_temp"] = temp
        file.write_text(json.dumps(meta), encoding="utf-8")
    store = SessionStore(tmp_path)
    assert store.fair_best(META, Conditions(22.0))["session"] == cool and store.fair_best(META, Conditions(44.0))["session"] == hot
    assert store.fair_best(META, Conditions(22.0), exclude=cool)["session"] == hot
    store.alltime(META)  # legt die Kopie der schnellsten an
    assert store.fair_best(META, Conditions(44.0))["session"] == hot
    assert store.fair_best({**META, "car": "Anderes"}, COOL) is None

    settings = SettingsStore(None)
    settings.update({"voice": {"enabled": False}, "garage61": {"reference": "alltime"}})
    info, eng = SimulatedSource().session_info(), RaceEngineer(NullSpeaker())
    live = LiveSession(info=info, engineer=eng)
    ctl = LiveController(settings, live, eng, info, lambda v: NullSpeaker(), history=store)
    ctl.start()
    assert live.external.lap_time == pytest.approx(fast)  # noch ohne Bedingungen
    ctl.on_briefing_info(raw(0.0, 44.0))
    ctl.wait_reference()
    assert live.external_info["session"] == hot and live.external.lap.conditions.temp == 45.0 and live.external.lap.conditions.fuel
    assert live.external_info["personal_best"] == pytest.approx(fast)  # „Persönliche Bestzeit“ heißt weiter die schnellste
    kept = live.external
    ctl.on_briefing_info(raw(10.0, 22.0))
    ctl.wait_reference()
    assert live.external is kept  # nicht schon wieder wechseln
    ctl.on_briefing_info(raw(REFERENCE_HOLD_S + 1, 22.0))
    ctl.wait_reference()
    assert live.external_info["session"] != hot
    kept = live.external
    settings.update({"garage61": {"fair": False}})
    ctl.wait_reference()
    assert live.external.lap_time == pytest.approx(fast)


def service(monkeypatch, entries, lap, error=None):
    svc = Garage61Service(lambda: "token")
    def found(meta, **_):
        if error:
            raise error
        return {"laps": copy.deepcopy(entries)}
    monkeypatch.setattr(svc, "reference_laps", found)
    monkeypatch.setattr(svc, "load_lap", lambda lap_id, lap_time, length=None: lap)
    return svc


LISTED = "01JH8M3S3V7Q2K9ZB4C5D6E7F8"


def test_garage61_lap_for_these_conditions(monkeypatch, laps):
    entries = [{"id": "hidden", "lap_time": 89.0, "telemetry": False, "track_temp": 40.0, "fuel_level": 9.0, "wetness": 0},
               {"id": "cool", "lap_time": 90.0, "telemetry": True, "track_temp": 20.0, "fuel_level": 9.0, "wetness": 0},
               {"id": LISTED, "lap_time": 90.5, "telemetry": True, "track_temp": 40.0, "fuel_level": 9.0, "wetness": 0}]
    svc = service(monkeypatch, entries, laps[0])
    assert svc.fastest_reference(META)[0]["id"] == "cool"
    assert svc.fastest_reference(META, now=Conditions(41.0, 40.0, False))[0]["id"] == LISTED
    assert svc.chosen_reference(META, {}, Conditions(21.0, 40.0, False))[0]["id"] == "cool"
    hot = Conditions(40.0, 9.0, False)
    assert svc.conditions(entries[2], META) == hot
    assert svc.conditions({"id": LISTED}, META) == hot  # fest gewählt
    assert svc.conditions({"id": "import-1", "filename": f"Garage 61 - Ana - {LISTED}.csv"}, META) == hot
    assert svc.conditions({"id": "import-2", "filename": "runde.csv"}, META) == Conditions()
    assert service(monkeypatch, [], laps[0], Garage61Error("weg")).conditions({"id": LISTED}, META) == Conditions()
    assert service(monkeypatch, [], laps[0]).fastest_reference(META, now=COOL) is None
