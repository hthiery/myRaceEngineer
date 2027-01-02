"""Setup-Assistent: erfundene Runden mit bekanntem Fahrverhalten müssen genau das als Befund ergeben."""

import csv
import dataclasses
import json
import math
import re
import sys
from pathlib import Path

import pytest

from myraceengineer import balance, setup_advice
from myraceengineer.analysis import SessionStore
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import SetupNews
from myraceengineer.phrases import TEXT
from myraceengineer.setup_advice import (
    SetupAdvisor,
    abs_tips,
    at_stop,
    car_rules,
    changed_keys,
    changed_steps,
    heights,
    ladder,
    lever_values,
    persisting,
    tips,
    tyre_tips,
    with_values,
)
from myraceengineer.setupnews import SetupWatcher, helped
from myraceengineer.setups import SetupLog
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.telemetry.simulated import SimulatedSource

SETUP = {"Chassis.FrontBrakesLights.ArbBlades": "4", "Chassis.Rear.ArbBlades": "3", "Chassis.Rear.RearWingAngle": "8 Grad",
         "Chassis.LeftFront.RideHeight": "50.0 mm", "Chassis.LeftRear.RideHeight": "73.0 mm", "Chassis.LeftRear.SpringRate": "160 N/mm",
         "Chassis.InCarAdjustments.BrakePressureBias": "58.1%", "Chassis.InCarAdjustments.TcSetting": "3 (TC)",
         "TiresAero.AeroBalanceCalc.RearWingAngle": "8 Grad", "TiresAero.AeroBalanceCalc.FrontRhAtSpeed": "43 mm"}
STEER, CURVES = 45.0, 4  # Lenkwinkel je Krümmung; vier gleiche Kurven, abwechselnd links und rechts


def write_lap(file, extra=0.0, spin=0, slow=22.0, yaw=True, contact=False, faster=0.0, fuel=None, abs_until=0.2):
    """extra: zusätzlicher Lenkwinkel am Limit im Verhältnis zum nötigen; spin: Winkel eines Drehers in Kurve 2."""
    names = ["session_time", "lap", "lap_dist_pct", "speed", "throttle", "brake", "clutch", "steering", "gear", "rpm", "lat_accel", "long_accel",
             "on_pit_road", "incident_report", "yaw_rate", "velocity_x", "velocity_y", "abs_active"]
    names = names if fuel is None else ["fuel_level", *names]
    count = 2400
    with file.open("w", newline="", encoding="utf-8") as fh:
        out = csv.writer(fh)
        out.writerow(names if yaw else names[:-4])
        for i in range(count):
            pct = i / count
            at = pct * CURVES % 1.0
            bend = max(0.0, math.cos((at - 0.5) * 2 * math.pi)) ** 1.5  # 1 am Scheitel
            side = 1 if int(pct * CURVES) % 2 else -1
            speed = 60 - (60 - slow - faster) * bend
            lat = side * 14 * bend
            curve = lat / speed**2
            need = STEER * curve
            steer = need + (need + side * 0.1) * extra * (abs(lat) > 9)
            slip = spin if spin and 0.30 < pct < 0.36 else 0
            row = [*([] if fuel is None else [fuel - pct]), i / 60, 1, pct, speed, 0.9 if slip or at > 0.6 else 0.2, 0.8 if 0.1 < at < 0.25 else 0.0, 1, steer, 3, 6000, lat, 0, False,
                   8 if contact and slip else 0, curve * speed, speed * math.cos(math.radians(slip)), speed * math.sin(math.radians(slip)), at < abs_until]
            out.writerow(row if yaw else row[:-4])


def session(base, name, laps, values=SETUP, fixed=False, **lap_info):
    folder = base / name
    folder.mkdir(parents=True)
    entries = []
    for n, lap in enumerate(laps, 1):
        options = dict(lap)
        valid, time = options.pop("valid", True), options.pop("time", 40.0 + n / 100)
        write_lap(folder / f"lap_{n:03d}.csv", **options)
        entries.append({"number": n, "start_time": 0.0, "lap_time": time, "complete": True, "pit": False, "valid": valid, "file": f"lap_{n:03d}.csv", "setup": 0, "samples": 2400, **lap_info})
    (folder / "session.json").write_text(json.dumps({
        "track": "Teststrecke", "car": "GT3", "track_length_m": 4000, "started": name, "best_lap": 40.0, "laps": entries,
        "setups": [{"name": "a.sto", "fixed": fixed, "modified": False, "values": values}]}), encoding="utf-8")


@pytest.fixture
def advisor(tmp_path):
    return SetupAdvisor(SessionStore(tmp_path))


def kinds(report):
    return {(f["kind"], f["phase"]) for f in report["findings"]}


def test_a_neutral_car_gets_no_advice(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{}] * 6)
    report = advisor.report()
    assert report["state"] == "ok" and report["findings"] == report["tips"] == report["slides"] == []
    assert len(report["corners"]) == CURVES and report["compare"] is None


@pytest.mark.parametrize("extra, kind, lever", [(0.8, "understeer", "front_arb-"), (-0.6, "oversteer", "rear_arb-")])
def test_steering_at_the_limit_shows_the_balance(advisor, tmp_path, extra, kind, lever):
    session(tmp_path, "20260101_100000_a", [{"extra": extra}] * 6)
    report = advisor.report()
    assert (kind, "mid") in kinds(report) and {k for k, _ in kinds(report)} == {kind}
    first = report["findings"][0]
    assert first["speed"] == "slow" and first["corners"] == [1, 2, 3, 4] and first["sure"] == "high"
    assert lever in {t["lever"] + t["way"] for t in report["tips"]} and len(report["tips"]) <= setup_advice.MAX_TIPS


def test_fast_corners_need_aero(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8, "slow": 53.0}] * 6)
    report = advisor.report()
    assert {f["speed"] for f in report["findings"]} == {"fast"}
    assert [t["lever"] + t["way"] for t in report["tips"]] == ["wing-", "rear_ride+", "front_ride-"][:len(report["tips"])] and len(report["tips"]) == 3


def test_overwritten_laps_do_not_count(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{}] * 5)
    file = tmp_path / "20260101_100000_a" / "session.json"
    meta = json.loads(file.read_text(encoding="utf-8"))
    meta["laps"] += [dict(lap) for lap in meta["laps"][:2]]  # ältere Aufzeichnung: zwei Dateien enthalten jetzt spätere Runden
    file.write_text(json.dumps(meta), encoding="utf-8")
    assert advisor.report()["laps"] == 5


def test_too_few_laps_and_no_laps(advisor, tmp_path):
    assert advisor.report()["state"] == "empty"
    session(tmp_path, "20260101_100000_a", [{}, {}, {"valid": False}])
    report = advisor.report()
    assert report["state"] == "few" and report["laps"] == 2


def test_a_single_spin_is_a_driving_error_but_repeated_slides_are_not(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{}] * 5 + [{"spin": 90, "valid": False}])
    report = advisor.report()
    assert [(s["spin"], s["corner"], s["lap"]) for s in report["slides"]] == [(True, 2, 6)] and report["findings"] == []
    session(tmp_path, "20260102_100000_a", [{}] * 5 + [{"spin": 20}, {"spin": 30, "valid": False}])
    report = advisor.report()
    (found,) = report["findings"]
    assert found["kind"] == "oversteer" and found["slides"] == 3 and found["corners"] == [2]
    assert "tc+" in {t["lever"] + t["way"] for t in report["tips"]} or found["phase"] != "exit"


def test_a_spin_after_contact_does_not_count(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{}] * 4 + [{"spin": 90, "contact": True, "valid": False}])
    assert advisor.report()["slides"] == []


def test_laps_without_yaw_rate_only_tell_understeer(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8, "yaw": False}] * 4)
    report = advisor.report()
    assert report["yaw"] is False and report["abs"] is None and {k for k, _ in kinds(report)} == {"understeer"}
    session(tmp_path, "20260102_100000_a", [{"extra": -0.6, "yaw": False}] * 4)
    assert advisor.report("20260102_100000_a")["yaw"] is False
    session(tmp_path / "other", "20260102_100000_a", [{"extra": -0.6, "yaw": False}] * 4)
    assert SetupAdvisor(SessionStore(tmp_path / "other")).report()["findings"] == []


def test_as_fast_with_less_steering_is_driving_style(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.45, "faster": 1.0}] * 3 + [{"extra": 1.2}] * 3)
    report = advisor.report()
    assert report["findings"] and all(f["style"] and f["sure"] == "low" for f in report["findings"]) and report["tips"] == []


def test_fixed_setups_only_get_in_car_changes(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 6, fixed=True)
    report = advisor.report()
    assert report["fixed"] and report["findings"] and {t["lever"] for t in report["tips"]} <= set(setup_advice.IN_CAR)


def test_comparison_tells_whether_the_change_helped(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 5, track_temp=30.0)
    changed = {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3"}
    session(tmp_path, "20260102_100000_a", [{"extra": 0.0, "time": 39.5}] * 5, changed, track_temp=22.0)
    report = advisor.report()
    assert report["findings"] == [] and len(report["setups"]) == 2
    compare = report["compare"]
    assert {r["state"] for r in compare["rows"]} == {"better"} and compare["median_diff"] < 0 and compare["temps"] == [30.0, 22.0]
    old, new = report["against"], report["setup"]
    back = advisor.report(setup=old, against=new)["compare"]
    assert back["rows"] == [] and back["median_diff"] > 0  # umgekehrt: vorher war nichts auffällig
    assert advisor.report(against="none")["compare"] is None  # ausdrücklich ohne Vergleich


def test_tips_name_the_value_to_change_and_stay_until_the_new_setup_has_laps(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 5)
    first = advisor.report()["tips"]
    assert first[0]["parts"] == [{"key": "Chassis.FrontBrakesLights.ArbBlades", "from": "4", "to": "3"}]
    changed = {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3"}
    session(tmp_path, "20260102_100000_a", [{}], changed)
    report = advisor.report()
    assert report["state"] == "few" and report["laps"] == 1 and report["tips"] == first and report["findings"]
    assert report["values"] == changed
    assert "tips" not in advisor.report(setup=report["setup"])  # ausdrücklich gewählt: nur, was es dazu gibt


def test_a_session_without_laps_uses_the_earlier_ones(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 5)
    session(tmp_path, "20260102_100000_a", [])  # App gerade neu gestartet
    report = advisor.report("20260102_100000_a")
    assert report["state"] == "ok" and report["laps"] == 5 and report["tips"]
    assert advisor.report("gibt es nicht")["state"] == "empty"


def test_values_of_a_tip():
    values = {**SETUP, "Chassis.RightRear.RideHeight": "73.0 mm", "Chassis.Rear.ArbBlades": "0"}
    tip = lambda lever, way, value: with_values([{"lever": lever, "way": way, "value": value}], values)[0]["parts"]  # noqa: E731
    assert [p["key"] for p in tip("rear_ride", "-", "73.0 mm")] == ["Chassis.LeftRear.RideHeight", "Chassis.RightRear.RideHeight"]
    assert all(p["from"] is None and p["to"] is None for p in tip("rear_ride", "-", ""))  # aufgebockt gemessen
    assert tip("tc", "+", "3 (TC)") == [{"key": "Chassis.InCarAdjustments.TcSetting", "from": "3 (TC)", "to": "4"}]
    assert tip("rear_arb", "-", "0")[0]["to"] is None and tip("wing", "+", "8 Grad")[0]["to"] is None


def test_fuel_does_not_make_a_new_setup(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{}] * 2)
    session(tmp_path, "20260102_100000_a", [{}] * 2, {**SETUP, "Chassis.LeftFront.RideHeight": "49.6 mm"})
    report = advisor.report()
    assert len(report["setups"]) == 1 and report["laps"] == 4
    session(tmp_path, "20260103_100000_a", [{}] * 2, {**SETUP, "Chassis.LeftFront.RideHeight": "46.0 mm"})
    assert len(advisor.report()["setups"]) == 2


def test_ride_heights_of_a_jacked_up_car_or_with_perches_are_unknown():
    assert heights(SETUP) == (50.0, 73.0)
    assert heights({**SETUP, "Chassis.LeftFront.RideHeight": "166.3 mm"}) is None
    assert heights({**SETUP, "Chassis.LeftFront.SpringPerchOffset": "6.25 mm"}) is None
    assert lever_values({**SETUP, "Chassis.LeftFront.RideHeight": "166.3 mm"})["front_ride"] == ""


def test_levers_of_other_cars():
    porsche = lever_values({"Chassis.Front.ArbSetting": "1", "Chassis.Rear.ArbSetting": "6", "Chassis.Rear.WingAngle": "12", "Chassis.InCarDials.TcSetting": "2 (TC)"})
    assert porsche == {"front_arb": "1", "rear_arb": "6", "wing": "12", "tc": "2 (TC)"}
    assert lever_values(SETUP, fixed=True) == {"bias": "58.1%", "tc": "3 (TC)"}


def test_tips_never_pull_one_lever_both_ways():
    found = [{"kind": k, "phase": "mid", "speed": "slow", "style": False} for k in ("understeer", "oversteer")]
    out = tips(found, lever_values(SETUP))
    assert len({t["lever"] for t in out}) == len(out) <= 3


def test_a_value_at_its_stop_is_not_pushed_further():
    levers = {"front_spring": "140 N/mm", "front_ride": "50.4 mm", "rear_ride": "", "rear_camber": "-3.0 deg"}
    assert at_stop(levers, {"front_spring-": "140 N/mm", "front_ride-": "50.0 mm", "rear_ride-": "", "rear_camber+": "-3.0 deg", "wing-": "1"}) == {
        "front_spring-", "front_ride-", "rear_ride-", "rear_camber+"}
    assert at_stop(levers, {"front_spring-": "120 N/mm", "front_spring+": "300 N/mm", "front_ride-": "48.0 mm"}) == set()
    assert at_stop({"front_spring": "130 N/mm"}, {"front_spring-": "140 N/mm"}) == {"front_spring-"}  # noch weicher geht erst recht nicht


def test_the_next_lever_takes_over_at_the_stop(tmp_path):
    stops: dict[str, dict[str, str]] = {}
    advisor = SetupAdvisor(SessionStore(tmp_path), lambda car: stops.get(car, {}))
    values = {**SETUP, "Chassis.LeftFront.SpringRate": "140 N/mm", "Chassis.RightFront.SpringRate": "140 N/mm"}
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 6, values)

    def steps():
        return [t["lever"] + t["way"] for t in advisor.report()["tips"]]

    assert steps() == ["front_arb-", "bias-", "rear_arb+"] and advisor.report()["stops"] == []
    stops["GT3"] = {"front_arb-": "4", "rear_arb+": "3"}
    assert steps() == ["front_spring-", "bias-", "rear_spring+"] and advisor.report()["stops"] == [
        {"lever": "front_arb", "way": "-", "value": "4"}, {"lever": "rear_arb", "way": "+", "value": "3"}]
    stops["GT3"]["front_spring-"] = "140 N/mm"
    assert "front_spring-" not in steps() and "bias-" in steps()
    stops["GT3"] = {"front_arb-": "1"}  # so weit ist es noch nicht
    assert steps() == ["front_arb-", "bias-", "rear_arb+"]
    stops["GT3"], stops["GT4"] = {}, {"front_arb-": "4"}  # gilt nur für das Auto
    assert steps() == ["front_arb-", "bias-", "rear_arb+"]


def test_every_tip_has_a_text_in_both_languages():
    text = (Path(setup_advice.__file__).parent / "dashboard" / "static" / "i18n.js").read_text(encoding="utf-8")
    steps = {"abs-"} | {f"{axle}_pressure{way}" for axle in ("front", "rear") for way in "+-"} | {s for table in (setup_advice._SLOW, setup_advice._FAST, setup_advice._FRONT) for way in table.values() for s in way} | {f"{axle}_camber{way}" for axle in ("front", "rear") for way in "+-"}
    assert {s[:-1] for s in steps} == set(setup_advice.LEVERS) and all(f"su_do_{s}" in TEXT[lang] for s in steps for lang in ("de", "en"))
    for key in [f"sa.{part}.{s}" for s in steps for part in ("do", "side")] + [f"sa.{k}" for k in ("empty", "few", "unclear", "better", "worse", "same", "nextStep", "tried", "front", "rear", "tyresIn", "tyresOut", "tyresMiddle", "tyresEdges", "absWhy", "unfair", "alike", "many", "wet", "wetOnly", "rules.gt", "rules.road", "rules.front", "rules.aero", "now.camber+", "now.camber-", "stop", "stopHint", "atStop", "unstop", "unstopHint")]:
        assert len(re.findall(rf'"{re.escape(key)}":', text)) == 2, key


def test_the_simulator_delivers_the_new_channels():
    sample = next(iter(SimulatedSource(realtime=False).samples()))
    assert None not in (sample.yaw_rate, sample.velocity_x, sample.velocity_y, sample.abs_active)


def test_recorded_laps_keep_the_channels(tmp_path):
    session(tmp_path, "20260101_100000_a", [{"spin": 90}, {"yaw": False}])
    store = SessionStore(tmp_path)
    first, old = (store.load_lap("20260101_100000_a", n).samples[800] for n in (1, 2))
    assert first.velocity_y > 0 and first.yaw_rate and first.abs_active is False
    assert (old.velocity_y, old.yaw_rate, old.abs_active) == (None, None, None)
    channels = balance.read(tmp_path / "20260101_100000_a" / "lap_001.csv")
    assert channels.slip is not None and max(channels.slip) == pytest.approx(90)


def test_laps_stay_small_in_memory(tmp_path):
    """Der Setup-Assistent hält bis zu 80 Runden; als Listen wären es 2 MB je Runde."""
    session(tmp_path, "20260101_100000_a", [{}])
    channels = balance.read(tmp_path / "20260101_100000_a" / "lap_001.csv")
    fields = [getattr(channels, f.name) for f in dataclasses.fields(channels)]
    size = sum(sys.getsizeof(v) for v in fields)
    assert len(channels.pct) > 500 and size < len(channels.pct) * 70 + 2000
    assert not any(isinstance(v, list) for v in fields)


def test_a_change_without_effect_leads_to_the_next_step(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 5)
    softer = {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3"}
    session(tmp_path, "20260102_100000_a", [{"extra": 0.8}] * 5, softer)
    report = advisor.report()
    mid = next(f for f in report["findings"] if f["phase"] == "mid")
    assert mid["tried"] == ["front_arb-"]
    assert "front_arb-" not in {t["lever"] + t["way"] for t in report["tips"] if report["findings"].index(mid) in t["findings"]}
    assert advisor.report(against="none")["findings"][0].get("tried") is None  # ohne Vergleich ist nichts bekannt
    assert all("tried" not in f for f in advisor.report(setup=report["against"], against=report["setup"])["findings"])  # rückwärts verglichen

    both = {**softer, "Chassis.Rear.ArbBlades": "4"}
    session(tmp_path, "20260103_100000_a", [{"extra": 0.8}] * 5, both)
    mid = next(f for f in advisor.report()["findings"] if f["phase"] == "mid")
    assert set(mid["tried"]) == {"front_arb-", "rear_arb+"}  # auch der Schritt davor zählt noch
    session(tmp_path, "20260104_100000_a", [{}], {**both, "Chassis.Rear.RearWingAngle": "7 Grad"})
    report = advisor.report()
    assert report["state"] == "few" and any("tried" in f for f in report["findings"])  # die Vorschläge springen nicht zurück


def test_what_helped_is_not_called_tried(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 1.4}] * 5)
    session(tmp_path, "20260102_100000_a", [{"extra": 0.7}] * 5, {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3"})
    report = advisor.report()
    assert report["findings"] and all("tried" not in f for f in report["findings"])


def test_medium_corners_reach_the_aero_after_the_mechanics():
    finding = {"kind": "understeer", "phase": "mid", "speed": "medium", "corners": [7], "style": False, "strength": 0.46, "sure": "medium", "slides": 0}
    tried = ["front_arb-", "rear_arb+", "front_spring-"]
    assert ladder(finding)[:3] == tried and ladder({**finding, "tried": tried}) == ["wing-", "rear_ride+", "front_ride-"]
    assert ladder({**finding, "speed": "slow", "tried": tried}) == []
    row = {**{k: finding[k] for k in ("kind", "phase", "speed", "corners")}, "before": 0.46, "after": 0.44, "state": "same"}
    (kept,) = persisting([row], [finding], [], tried, 4)  # jetzt knapp unter der Meldeschwelle
    assert kept["tried"] == tried and kept["sure"] == "low"
    assert persisting([{**row, "after": 0.2}], [finding], [], tried, 4) == persisting([row], [finding], [], ["bias-"], 4) == []
    assert persisting([{**row, "state": "better"}], [finding], [], tried, 4) == []


def test_changed_steps():
    new = {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3", "Chassis.LeftFront.RideHeight": "50.6 mm", "Chassis.LeftRear.RideHeight": "75.0 mm",
           "Chassis.InCarAdjustments.BrakePressureBias": "56.7%"}
    assert set(changed_steps(lever_values(SETUP), lever_values(new))) == {"front_arb-", "rear_ride+", "bias-"}


@pytest.mark.parametrize("inside, laps, expected", [(13, 6, []), (22, 6, ["front_camber+"]), (22, 2, []), (-4, 6, ["front_camber-"])])
def test_tyres_suggest_camber_only_when_clear(inside, laps, expected):
    wheel = lambda d: {"temps": [70.0, 75.0, 70.0 + d], "tread": [98.0, 97.0, 96.0]}  # noqa: E731
    reading = {"laps": laps, "wheels": {"LF": wheel(inside), "RF": wheel(inside), "LR": wheel(8), "RR": wheel(8)}}
    values = lever_values({**SETUP, "Chassis.LeftFront.Camber": "-4.0 Grad", "Chassis.LeftRear.Camber": "-3.3 Grad"})
    assert [t["lever"] + t["way"] for t in tyre_tips([reading], values)] == expected
    assert tyre_tips([reading], lever_values(SETUP, fixed=True)) == []


def test_tyres_of_a_session_reach_the_tips(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{}] * 5, {**SETUP, "Chassis.LeftFront.Camber": "-4.0 Grad", "Chassis.RightFront.Camber": "-4.0 Grad"})
    file = tmp_path / "20260101_100000_a" / "session.json"
    meta = json.loads(file.read_text(encoding="utf-8"))
    wheel = {"temps": [60.0, 70.0, 85.0], "tread": [98.0, 97.0, 96.0], "hot_pressure": None}
    meta["tyres"] = [{"setup": 0, "laps": 5, "track_temp": 25.0, "wheels": {k: wheel for k in ("LF", "RF", "LR", "RR")}}]
    file.write_text(json.dumps(meta), encoding="utf-8")
    (tip,) = advisor.report()["tips"]
    assert tip["lever"] == "front_camber" and tip["tyres"] == {"axle": "front", "inside": 25} and [p["from"] for p in tip["parts"]] == ["-4.0 Grad"] * 2


SOFTER = {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3"}


def test_only_laps_under_similar_conditions_are_compared(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8, "fuel": 60.0}] * 3 + [{"extra": 0.8, "fuel": 20.0, "time": 38.0}] * 3, track_temp=25.0)
    session(tmp_path, "20260102_100000_a", [{"extra": 0.8, "fuel": 55.0}] * 4, SOFTER, track_temp=27.0)
    found = advisor.report()["compare"]
    assert found["fair"] and found["laps"] == [3, 4] and found["fuel"] == [60.0, 55.0] and abs(found["median_diff"]) < 0.1  # die leichten Runden zählen nicht
    assert found["changed"] == ["Chassis.FrontBrakesLights.ArbBlades"]


@pytest.mark.parametrize("fuel, temp", [(20.0, 25.0), (60.0, 35.0)])
def test_an_unfair_comparison_does_not_count_as_tried(advisor, tmp_path, fuel, temp):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8, "fuel": 60.0}] * 5, track_temp=25.0)
    session(tmp_path, "20260102_100000_a", [{"extra": 0.8, "fuel": fuel}] * 5, SOFTER, track_temp=temp)
    report = advisor.report()
    assert report["compare"]["fair"] is False and report["findings"] and all("tried" not in f for f in report["findings"])
    assert helped(report["compare"]) == "unclear"


def test_wet_laps_are_judged_apart(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 5)
    session(tmp_path, "20260102_100000_a", [{}] * 4, wet=True)
    report = advisor.report()
    assert report["wet"] and report["laps"] == 4 and report["findings"] == [] and report["compare"] is None
    assert [(s["laps"], s["wet"]) for s in report["setups"]] == [(4, True), (5, False)]
    dry = report["setups"][1]["id"]
    assert advisor.report(setup=dry)["findings"] and advisor.report(setup=dry, against=report["setup"])["compare"] is None


def test_laps_remember_whether_the_track_was_wet():
    log = SetupLog()
    for wetness, wet in ((1, False), (2, False), (3, True), (7, True), (0, None), (None, None)):
        log.on_car_state({"weather": {"wetness": wetness}})
        assert log.on_lap()["wet"] is wet


def test_several_changes_are_listed_once_per_axle():
    new = {**SOFTER, "Chassis.LeftRear.SpringRate": "170 N/mm", "Chassis.RightRear.SpringRate": "170 N/mm", "Chassis.LeftRear.RideHeight": "76.0 mm"}
    old = {**SETUP, "Chassis.RightRear.SpringRate": "160 N/mm"}
    assert set(changed_keys(old, new)) == {"Chassis.FrontBrakesLights.ArbBlades", "Chassis.LeftRear.SpringRate"}  # die Höhe folgt aus der Feder
    assert changed_keys(SETUP, {**SETUP, "Chassis.LeftRear.RideHeight": "76.0 mm"}) == ["Chassis.LeftRear.RideHeight"]
    assert changed_keys(SETUP, {**SETUP, "Chassis.LeftRear.RideHeight": "73.4 mm"}) == []


@pytest.mark.parametrize("car, wing, rules", [("Lamborghini Temerario GT3", True, "gt"), ("Mazda MX-5 Cup", False, "road"), ("Audi RS 3 LMS TCR", True, "front"), ("Honda Civic Type R", False, "front"),
                                              ("Dallara P217", True, "aero"), ("Porsche 963 GTP", True, "aero"), ("Formula Vee", False, "road"), ("Ray FF1600", False, "road"), ("Porsche 911 Cup (992.2)", True, "gt")])
def test_rules_depend_on_the_car(car, wing, rules):
    assert car_rules(car, SETUP if wing else {}) == rules


def test_order_of_the_steps_by_car():
    finding = {"kind": "understeer", "phase": "exit", "speed": "medium"}
    assert ladder(finding, "gt")[0] == "rear_arb+" and ladder(finding, "aero")[0] == "wing-" and ladder(finding, "front")[0] == "preload+"
    fast = {**finding, "phase": "mid", "speed": "fast"}
    assert ladder(fast, "road") == ladder({**fast, "speed": "slow"}, "road") and not any(s.startswith("wing") for s in ladder(fast, "front"))


def test_much_abs_suggests_less_of_it():
    values = {"abs": "4 (ABS)"}
    (tip,) = abs_tips(0.72, values, [])
    assert (tip["lever"], tip["way"], tip["abs"]) == ("abs", "-", 0.72)
    assert with_values([tip], {"Chassis.InCarAdjustments.AbsSetting": "4 (ABS)"})[0]["parts"][0]["to"] == "3"
    assert abs_tips(0.5, values, []) == abs_tips(None, values, []) == abs_tips(0.9, {"abs": "1 (ABS)"}, []) == abs_tips(0.9, {}, []) == abs_tips(0.9, values, ["abs-"]) == []


def test_abs_of_recorded_laps_reaches_the_tips(advisor, tmp_path):
    session(tmp_path, "20260101_100000_a", [{"abs_until": 0.24}] * 5, {**SETUP, "Chassis.InCarAdjustments.AbsSetting": "4 (ABS)"}, fixed=True)
    report = advisor.report()
    assert report["abs_much"] and [t["lever"] + t["way"] for t in report["tips"]] == ["abs-"]


@pytest.mark.parametrize("middle, expected", [(3, []), (8, ["rear_pressure-"]), (-8, ["rear_pressure+"])])
def test_tyres_suggest_pressure_only_when_clear(middle, expected):
    wheel = lambda d: {"temps": [70.0, 75.0 + d, 80.0], "tread": [98.0, 97.0, 96.0]}  # noqa: E731
    reading = {"laps": 5, "wheels": {"LF": wheel(0), "RF": wheel(0), "LR": wheel(middle), "RR": wheel(middle)}}
    for name in ("StartingPressure", "ColdPressure"):
        values = lever_values({f"Tires.{w}.{name}": "170 kPa" for w in ("LeftFront", "LeftRear", "RightFront", "RightRear")})
        assert [t["lever"] + t["way"] for t in tyre_tips([reading], values)] == expected


def report_of(setup="a", laps=3, states=("better",), fair=True, tip="front_arb-"):
    return {"state": "ok", "setup": setup, "laps": laps, "tips": [{"lever": tip[:-1], "way": tip[-1]}] if tip else [], "compare": {"rows": [{"state": s} for s in states], "fair": fair}}


def test_news_come_once_and_again_only_if_they_changed():
    watch = SetupWatcher()
    said = [watch.update(report_of(laps=n)) for n in range(1, 8)]
    assert said == [None, None, SetupNews("better", "front_arb-"), None, None, None, None]
    said = [watch.update(report_of("b", n, ("same",) if n < 6 else ("worse",))) for n in range(1, 7)]
    assert [s for s in said if s] == [SetupNews("same", "front_arb-"), SetupNews("worse", "front_arb-")]
    old = [watch.update(report_of("c", 20 + n)) for n in range(3)]
    assert old[2] == SetupNews(None, "front_arb-")  # die Änderung liegt schon länger zurück
    assert not any(watch.update(report_of("d", n, (), tip="")) for n in range(1, 7)) and watch.update({"state": "empty", "setups": []}) is None


@pytest.mark.parametrize("states, verdict", [((), None), (("better", "same"), "better"), (("worse", "better", "worse"), "worse"), (("same", "same"), "same"), (("better", "worse"), "mixed")])
def test_verdict_on_the_change(states, verdict):
    assert helped(report_of(states=states)["compare"]) == verdict and helped(None) is None


def test_setup_news_are_spoken_only_if_wanted():
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)), lang="de", callouts=ALL_CALLOUTS)
    engineer.on_setup_news(SetupNews("same", "rear_arb+"))
    engineer.on_setup_news(SetupNews("unclear", "rear_arb+"))
    engineer.configure(callouts=["laps"])
    engineer.on_setup_news(SetupNews("better", None))
    assert said == ["Die Änderung am Setup hat nichts gebracht. Nächster Versuch: Stabilisator hinten härter.", TEXT["de"]["su_unclear"]]


def test_the_engineer_reports_while_driving(tmp_path, capsys):
    from types import SimpleNamespace

    from myraceengineer.controller import LiveController
    from myraceengineer.live import LiveSession
    from myraceengineer.settings import SettingsStore

    session(tmp_path, "20260101_100000_a", [{"extra": 0.8}] * 5)
    session(tmp_path, "20260102_100000_a", [{"extra": 0.8}] * 3, SOFTER)
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)), lang="de", callouts=ALL_CALLOUTS)
    live = LiveSession(recorder=SimpleNamespace(path=tmp_path / "20260102_100000_a"), engineer=engineer)
    info = SimpleNamespace(session_type="Practice", car="GT3", track="Teststrecke", track_config=None, car_id=None, track_id=None, track_name=None, sector_starts=None, track_length_m=4000.0)
    controller = LiveController(SettingsStore(tmp_path / "settings.json"), live, engineer, info, lambda *_: CallbackSpeaker(lambda text, _: said.append(text)), history=SessionStore(tmp_path))
    controller.start()
    engineer.configure(speaker=CallbackSpeaker(lambda text, _: said.append(text)))
    try:
        for _ in range(3):
            live.on_clean_lap()
            controller._setup_thread.join(20)
        assert [t for t in said if "Setup" in t] == ["Die Änderung am Setup hat nichts gebracht. Nächster Versuch: Stabilisator hinten härter."]
        controller._advisor = None  # ein Fehler darf die Fahrt nicht stören
        live.on_clean_lap()
        controller._setup_thread.join(20)
        assert "Setup-Assistent: AttributeError" in capsys.readouterr().out
    finally:
        controller.close()
