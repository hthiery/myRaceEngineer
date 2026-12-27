"""Boxenstopp: Strategie, Position danach, Boxengasse, Ansagen und die Demo."""

from dataclasses import replace

import pytest

from myraceengineer.alerts import choose
from myraceengineer.demo import RACE
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import PitBox, PitEvent, PitExit
from myraceengineer.feed import feed, make_engineer
from myraceengineer.controller import LiveController
from myraceengineer.live import LiveSession
from myraceengineer.garage61 import Garage61Service
from myraceengineer.pitlanes import PitLanes
from myraceengineer.runtime import Runtime
from myraceengineer.settings import DEFAULTS, SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker
from myraceengineer.watchers.gaps import CarState, GapTracker
from myraceengineer.watchers.pit import PitWatcher, stage

BASE = next(SimulatedSource().samples())
LANE = {"limit": 20.0, "limiter": None, "approaching": False, "in_stall": False, "service": False, "tank": 60.0,
        "repair": 0.0, "repair_opt": 0.0}


def fuel(left, to_go, per_lap=2.0):
    return {"level": left * per_lap, "per_lap": per_lap, "laps_left": left, "laps_to_go": to_go,
            "to_add": max(0.0, (to_go + 0.3 - left) * per_lap)}


def sample(t, lap=5, pct=0.0, **kw):
    return replace(BASE, session_time=t, lap=lap, lap_dist_pct=pct, speed=kw.pop("speed", 15.0), **kw)


def car(idx, progress, position, pit=False, class_id=0):
    return CarState(idx=idx, number=str(idx), name=f"F {idx}", lap=int(progress), pct=progress % 1, position=position,
                    class_position=position, class_id=class_id, on_pit_road=pit)


def kinds(events):
    return [e.kind for e in events]


@pytest.mark.parametrize("left, to_go, pct, expected", [
    (2.0, 10, 0.0, "box"), (2.5, 10, 0.0, "next"), (3.5, 10, 0.0, None),
    (1.5, 9.5, 0.5, "box"), (2.0, 2.0, 0.0, None),  # reicht bis ins Ziel
    (None, 10, 0.0, None), (1.0, None, 0.0, None)])
def test_stage(left, to_go, pct, expected):
    assert stage({"laps_left": left, "laps_to_go": to_go}, pct) == expected
    assert stage(None, 0.5) is None


def test_calls_the_box_in_time_and_only_once():
    p = PitWatcher()
    assert p.update(sample(1, lap=3), LANE, fuel(3.5, 20), True) == []
    assert kinds(p.update(sample(2, lap=4), LANE, fuel(2.5, 19), True)) == ["next"] and p.due is None
    assert p.update(sample(3, lap=4, pct=0.5), LANE, fuel(2.0, 18.5), True) == []
    [box] = p.update(sample(4, lap=5), LANE, fuel(1.5, 18), True)
    assert box == PitBox(litres=34, full=False, position=None) and p.due["litres"] == 34
    assert p.update(sample(5, lap=5, pct=0.5), LANE, fuel(1.8, 17.5), True) == [] and p.due  # Verbrauch schwankt
    assert kinds(p.update(sample(6, lap=5, pct=0.86), LANE, fuel(0.7, 17.1), True)) == ["box_again"]
    assert p.update(sample(7, lap=5, pct=0.9), LANE, fuel(0.6, 17.1), True) == []
    assert kinds(p.update(sample(8, lap=6), LANE, fuel(0.5, 17), True)) == ["box"]  # verpasst: wieder sagen


def test_no_strategy_outside_the_race_or_without_need():
    p = PitWatcher()
    assert p.update(sample(1), LANE, fuel(1.5, 18), False) == [] and p.due is None
    assert p.update(sample(2), LANE, fuel(3.0, 2.5), True) == []
    assert p.update(sample(3), LANE, None, True) == []


def test_more_than_a_tank_means_fill_it_up_and_window_opens_once():
    p = PitWatcher()
    lane = {**LANE, "tank": 20.0}  # 10 Runden
    [box] = p.update(sample(1), lane, fuel(1.5, 18), True)
    assert box.full
    p = PitWatcher()
    assert p.update(sample(1, lap=1), lane, fuel(8, 14), True) == []
    assert kinds(p.update(sample(2, lap=5), lane, fuel(5, 10.5), True)) == ["window"]
    assert p.update(sample(3, lap=5, pct=0.5), lane, fuel(4.5, 10), True) == []


def test_position_after_the_stop_from_observed_stops():
    p = PitWatcher()

    def cars(t, second_in_pit, second_lost=0.0):
        run = 5 + t / 100
        return [car(0, run, 1), car(1, run - 0.1 - second_lost, 2, pit=second_in_pit), car(2, run - 0.2, 3),
                car(3, run - 0.4, 4), car(4, run + 3, 1, class_id=1)]

    p.on_cars(0, cars(0, False), 0, 100.0)
    assert p.loss is None and p.position(30) == 3 and p.position(0) == 1
    p.on_cars(10, cars(10, True), 0, 100.0)
    p.on_cars(40, cars(40, True, 0.2), 0, 100.0)
    p.on_cars(45, cars(45, False, 0.25), 0, 100.0)
    assert p.loss == pytest.approx(25)  # 35 s in der Gasse, 10 s hätte das Stück auf der Strecke gekostet
    p.update(sample(46), LANE, fuel(1.5, 18), True)
    assert p.due["position"] == 2  # hinter Auto 2 (20 s), vor 1 (35 s) und 3 (40 s), andere Klasse zählt nicht


def test_cars_already_in_the_pits_and_repairs_do_not_count():
    p = PitWatcher()
    p.on_cars(0, [car(0, 5, 1), car(1, 5, 2, pit=True)], 0, 100.0)
    p.on_cars(30, [car(0, 5.3, 1), car(1, 5.05, 2)], 0, 100.0)
    p.on_cars(40, [car(0, 5.4, 1), car(1, 5.1, 2, pit=True)], 0, 100.0)
    p.on_cars(240, [car(0, 7.4, 1), car(1, 5.15, 2)], 0, 100.0)
    assert not p.losses


def test_pit_lane():
    p, f = PitWatcher(), fuel(1.0, 1.5)
    assert p.update(sample(100, pct=0.9), LANE, f, False) == []
    near = {**LANE, "approaching": True}
    assert p.update(sample(101, pct=0.93), near, f, False) == [PitEvent("approach", limit=72, metres=None)]
    assert p.update(sample(102, pct=0.94), near, f, False) == []
    inside = dict(on_pit_road=True, pct=0.96)
    assert p.update(sample(103, speed=25.0, **inside), LANE, f, False) == [PitEvent("speeding", limit=72)]
    assert p.update(sample(104, speed=25.0, **inside), LANE, f, False) == []  # nicht dauernd
    assert p.update(sample(110, speed=20.3, **inside), LANE, f, False) == []
    work = {**LANE, "in_stall": True, "service": True, "repair": 39.2, "repair_opt": 10.0}
    assert p.update(sample(111, speed=0.0, **inside), work, f, False) == [
        PitEvent("repair", seconds=40), PitEvent("repair_opt", seconds=10)]
    assert kinds(p.update(sample(160, speed=0.0, **inside), {**work, "service": False}, f, False)) == ["go"]
    out = {**LANE, "approaching": True, "limiter": True}  # Ausfahrt: dieselbe Zone, keine neue Anfahrt
    assert p.update(sample(165, lap=6, pct=0.04), out, f, False) == []
    assert kinds(p.update(sample(167, lap=6, pct=0.05), out, f, False)) == ["limiter_off"]
    assert p.update(sample(170, lap=6, pct=0.07), out, f, False) == []
    assert kinds(p.update(sample(171.2, lap=6, pct=0.08), out, f, False)) == ["limiter_off"]  # immer noch an
    [late] = p.update(sample(172, lap=6, pct=0.09), {**out, "limiter": False}, f, False)
    assert late == PitEvent("limiter_late", seconds=7.0)
    assert p.update(sample(173, lap=6, pct=0.1), {**out, "limiter": True}, f, False) == []  # hat nichts mehr mit der Ausfahrt zu tun


def test_after_the_stop_position_and_fuel():
    for level, left, short in ((30.0, 15, 0), (12.0, 6, 9), (2.0, 1, None)):
        p = PitWatcher()
        p.on_cars(0, [car(0, 5, 2), car(1, 6, 1)], 0, 100.0)
        p.update(sample(1, fuel_level=2.0), LANE, None, True)
        p.update(sample(2, fuel_level=2.0, on_pit_road=True), LANE, None, True)
        p.update(sample(30, lap=6, fuel_level=level), LANE, fuel(left, 10), True)
        events = [e for e in p.update(sample(32, lap=6, fuel_level=level), LANE, fuel(left, 10), True) if e.kind == "exit"]
        assert events == [PitExit(position=2, short=short)]


def test_new_session_resets_but_keeps_the_loss():
    p = PitWatcher()
    p.losses.append(30.0)
    p.update(sample(500), LANE, None, False)
    p.update(sample(501, on_pit_road=True), LANE, None, False)
    assert p.update(sample(1), LANE, None, False) == [] and p.loss == 30 and p._was_on_road is False


@pytest.mark.parametrize("lang, texts", [
    ("de", ["Box diese Runde. 42 Liter tanken. Danach etwa P8.", "Box diese Runde. Volltanken.",
            "Du bist auf P3. Bis ins Ziel fehlen 9 Liter.", "Zu schnell! Limit 72!", "Reparatur, 40 Sekunden."]),
    ("en", ["Box this lap. Take 42 litres. You should come out around P8.", "Box this lap. Fill it up.",
            "You are P3. 9 litres short to the finish.", "Too fast! Limit 72!", "Repairs, 40 seconds."])])
def test_texts(lang, texts):
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=lang, callouts=ALL_CALLOUTS)
    events = [PitBox(litres=42, full=False, position=8), PitBox(litres=90, full=True, position=None),
              PitExit(position=3, short=9), PitEvent("speeding", limit=72), PitEvent("repair", seconds=40)]
    e.on_pit(events)
    assert said == texts
    e.on_pit([PitExit(position=None, short=None)])
    e.configure(callouts=ALL_CALLOUTS - {"pit"})
    e.on_pit(events)
    assert said == texts


def test_fuel_callout_leaves_the_last_laps_to_the_box_call():
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), callouts={"fuel", "pit"})
    e._fuel_callout(fuel(2.0, 10))
    assert said == []
    e._fuel_callout(fuel(4.0, 10))
    e.configure(callouts={"fuel"})
    e._fuel_callout(fuel(2.0, 10))
    assert len(said) == 2


def test_band_shows_the_box_instead_of_low_fuel():
    cfg, due = DEFAULTS["alerts"], {"litres": 42, "full": False, "position": 8}
    assert choose(cfg, "race", None, None, None, {**fuel(1.5, 9), "box": due}) == [{"kind": "box", "level": "yellow", **due}]
    assert choose({**cfg, "race": ["tyres"]}, "race", None, None, None, {**fuel(1.5, 9), "box": due}) == []


def test_no_pressure_from_behind_while_in_the_pits():
    g = GapTracker()
    for me_pit, expected in ((True, False), (False, True)):
        g.update([car(0, 1.5, 1), car(1, 1.495, 2)], 0, 100.0)
        events = g.update([car(0, 3.5, 1, pit=me_pit), car(1, 3.495, 2)], 0, 100.0)
        assert bool(events.close_behind) is expected


def drive(p, points, info, t=100.0):
    """points: (Rundenanteil, Tempo, in_stall, service); liefert je Punkt Ansagen und Anzeige."""
    out = []
    for i, (pct, speed, here, service) in enumerate(points):
        s = sample(t + i, pct=pct, speed=speed, on_pit_road=True)
        out.append((p.update(s, {**info, "in_stall": here, "service": service}, None, False), p.view))
    return out


def test_metres_to_the_stall():
    p, info = PitWatcher(), {**LANE, "stall_pct": 0.01, "length": 5000.0}  # Standplatz hinter der Ziellinie
    p.update(sample(99, pct=0.96), info, None, False)
    assert p.view is None
    out = drive(p, [(0.97, 20.0, False, False), (0.98, 20.0, False, False), (0.9875, 20.0, False, False),
                    (0.998, 20.0, False, False), (0.001, 10.0, False, False), (0.008, 5.0, False, False),
                    (0.0101, 0.0, True, False), (0.0101, 0.0, True, True), (0.0101, 0.0, True, False),
                    (0.0102, 5.0, False, False), (0.03, 20.0, False, False)], info)
    said = [(e.kind, getattr(e, "metres", None)) for events, _ in out for e in events]
    assert said == [("stall", 200), ("stall_mark", 100), ("stall_mark", 50), ("go", None)]
    views = [v for _, v in out]
    assert [v["distance"] for v in views] == [200, 150, 112, 60, 45, 10] + [None] * 5  # Ausfahrt noch unbekannt
    assert [v["phase"] for v in views] == ["entry"] * 6 + ["stall"] * 3 + ["exit"] * 2
    ways = [v["way"] for v in views]
    assert ways == sorted(ways) and ways[6] == ways[8] == views[6]["box"] and ways[-2] >= ways[8] and ways[-1] <= 1
    assert [(v["service"], v["serviced"]) for v in views[6:9]] == [(False, False), (True, True), (False, True)]
    p.update(sample(120, pct=0.05), info, None, False)
    assert p.view is None


def test_stall_close_to_the_entry_skips_marks_and_overshooting_is_quiet():
    p, info = PitWatcher(), {**LANE, "stall_pct": 0.98, "length": 5000.0}
    p.update(sample(99, pct=0.95), info, None, False)
    out = drive(p, [(0.964, 20.0, False, False), (0.9745, 20.0, False, False), (0.99, 20.0, False, False)], info)
    assert [e.metres for events, _ in out for e in events] == [50]
    assert out[-1][1]["phase"] == "exit" and out[-1][1]["distance"] is None


def test_without_stall_position_the_view_has_no_metres():
    p = PitWatcher()
    [(events, view)] = drive(p, [(0.97, 25.0, False, False)], LANE)
    assert view["phase"] == "entry" and view["distance"] is None and view["limit"] == 72 and view["speeding"]
    assert not any(e.kind.startswith("stall") for e in events)


@pytest.mark.parametrize("lang, texts", [("de", ["Noch 200 Meter bis zu deinem Platz.", "50 Meter."]),
                                         ("en", ["200 metres to your stall.", "50 metres."])])
def test_metre_texts(lang, texts):
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=lang, callouts={"pit"})
    e.on_pit([PitEvent("stall", metres=200), PitEvent("stall_mark", metres=50)])
    assert said == texts


def test_demo_race_makes_a_stop():
    source = SimulatedSource(**RACE, realtime=False, seed=1)
    info, store, said = source.session_info(), SettingsStore(None), []
    engineer = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda t, _: said.append(t)))
    ctl.start()
    band = set()
    for s, _ in feed(source, live, ctl):
        if s.lap_dist_pct % 0.05 < 0.0005:
            band |= {a["kind"] for a in ctl.status()["alerts"]}
    ctl.close()
    order = [next(i for i, t in enumerate(said) if t.startswith(x)) for x in
             ("Nächste Runde Box", "Box diese Runde", "Jetzt rein", "Boxengasse", "Noch 1", "100 Meter", "50 Meter", "Fertig", "Du bist auf P")]
    assert order == sorted(order) and "box" in band
    assert "Danach etwa P" in said[order[1]] and said[order[-1]].endswith("Reicht bis ins Ziel.")
    assert not any(t.startswith("Zu schnell") for t in said) and s.fuel_level > 0
    assert [lap["pit"] for lap in live.laps].count(True) == 2  # Runde mit Einfahrt und mit Ausfahrt


def test_pit_on_request_in_the_demo():
    source = SimulatedSource(laps=2, realtime=False, seed=1)
    source.inject("pit", None)
    with pytest.raises(ValueError):
        source.inject("pit", 3)
    on_road = [s for s in source.samples() if s.on_pit_road]
    assert on_road and max(s.speed for s in on_road) < 23 and min(s.speed for s in on_road) == 0


def test_traffic_in_the_pit_lane_is_shown_but_announced_only_after_the_exit():
    g = GapTracker()

    def step(progress, pit):
        return g.update([car(0, progress, 2, pit=pit), car(1, progress + 0.985, 1)], 0, 100.0).traffic

    step(1.5, False)
    assert [step(3.5 + i / 1000, True) for i in range(5)] == [[]] * 5
    assert g.traffic()["behind"]["kind"] == "leader"
    [(side, leader)] = step(3.51, False)
    assert side == "behind" and leader.kind == "leader"


def test_no_warning_band_inputs_in_the_pit_lane():
    live = LiveSession()
    live.process(sample(1.0, on_pit_road=True))
    assert live.alert_inputs() == (None, None)


def test_position_in_the_lane_continues_to_the_exit():
    p, info = PitWatcher(), {**LANE, "stall_pct": 0.99, "length": 5000.0}
    p.on_cars(0, [car(1, 5.972, 1)], 0, 100.0)  # ein anderer zeigt, wo die Gasse beginnt und endet
    p.on_cars(1, [car(1, 5.974, 1, pit=True)], 0, 100.0)
    p.on_cars(30, [car(1, 6.009, 1, pit=True)], 0, 100.0)
    p.on_cars(31, [car(1, 6.01, 1)], 0, 100.0)
    p.update(sample(99, pct=0.9695), info, None, False)
    views = [v for _, v in drive(p, [(0.97, 20.0, False, False), (0.99, 0.0, True, True), (0.0, 20.0, False, False)], info)]
    assert [v["way"] for v in views] == pytest.approx([0, 0.5, 0.75]) and views[0]["box"] == pytest.approx(0.5)
    assert views[2]["phase"] == "exit" and views[2]["distance"] == 50
    p.update(sample(104, lap=6, pct=0.0101), {**info, "approaching": True}, None, False)  # Ausfahrtsspur
    assert p.view["phase"] == "exit" and p.view["way"] == 1 and p.view["limit"] is None
    p.update(sample(105, lap=6, pct=0.02), info, None, False)
    assert p.view is None


def test_towed_cars_do_not_move_the_pit_entry():
    p = PitWatcher()
    p.on_cars(0, [car(1, 5.4, 1), car(2, 5.0, 2)], 0, 100.0)
    p.on_cars(1, [car(1, 5.98, 1, pit=True), CarState(2, "2", "F 2", -1, -1.0, on_pit_road=True)], 0, 100.0)
    assert p._lane_ends == {}


def test_own_stall_is_remembered_if_iracing_does_not_report_it():
    p, info = PitWatcher(), {**LANE, "length": 5000.0}
    out = drive(p, [(0.98, 0.0, True, True), (0.99, 20.0, False, False)], info)
    assert out[1][1]["phase"] == "exit" and out[1][1]["way"] > out[1][1]["box"]


def approach(p, speed=50.0, near_from=None, start=0.80, fuel_now=None, race=False, called=False, info=LANE, end=0.965):
    """Anfahrt mit festem Tempo auf 5000 m; die Boxengasse beginnt bei 0.96. Liefert (Art, Meter, wirklich noch)."""
    out, t, pct = [], 1000.0, start
    while pct < end:
        near = near_from is not None and pct >= near_from
        s = sample(t, pct=pct, speed=speed)
        for e in p.update(s, {**info, "length": 5000.0, "approaching": near}, fuel_now, race, called):
            out.append((e.kind, getattr(e, "metres", None), round((0.96 - pct) * 5000 - speed * 0.7)))
        t, pct = t + 0.2, pct + 0.2 * speed / 5000
    return out


def known(own=True):
    p = PitWatcher()
    p.lane_ends = {"in": {"pct": 0.96, "own": own}}
    return p


def test_distance_to_the_pit_entry():
    assert approach(known()) == []  # wer nur vorbeifährt, hört nichts
    said = approach(known(), near_from=0.92)
    assert [x[:2] for x in said] == [("approach", 160)]  # für mehr ist bei diesem Tempo keine Zeit
    said = approach(known(), speed=20.0, near_from=0.90)
    assert [x[:2] for x in said] == [("approach", 290), ("entry_mark", 100)] and abs(said[1][2] - 100) < 10
    for reason in ({"called": True}, {"fuel_now": {**fuel(0.2, 9), "laps_to_go": None}}):
        said = approach(known(), **reason)
        assert [x[:2] for x in said] == [("entry_mark", 500), ("entry_mark", 100)]
        assert all(abs(metres - real) <= 10 for _, metres, real in said)
    said = approach(known(), called=True, near_from=0.94)  # die Zufahrt beginnt gleich nach "in 100 Metern"
    assert [x[:2] for x in said] == [("entry_mark", 500), ("entry_mark", 100), ("approach", None)]
    assert approach(known(), fuel_now=fuel(0.9, 0.5)) == []  # reicht ins Ziel
    assert [x[:2] for x in approach(PitWatcher(), near_from=0.92)] == [("approach", None)]  # Einfahrt noch unbekannt
    assert approach(PitWatcher(), called=True) == []


def test_the_reminder_to_box_comes_with_the_distance():
    said = approach(known(), start=0.3, fuel_now=fuel(1.0, 10), race=True)
    assert [x[:2] for x in said if x[0] != "window"] == [("box", None), ("box_again", 500), ("entry_mark", 100)]
    said = approach(PitWatcher(), start=0.3, fuel_now=fuel(1.0, 10), race=True)
    assert [x[:2] for x in said if x[0] != "window"] == [("box", None), ("box_again", None)]


def test_limiter_in_time_is_not_mentioned_and_an_unknown_one_neither():
    for states in ((True, False, False), (None, None, None), (False, False, False)):
        p = PitWatcher()
        p.update(sample(100, on_pit_road=True), LANE, None, False)
        said = [p.update(sample(101 + dt, pct=0.01), {**LANE, "limiter": on}, None, False)
                for dt, on in zip((0.0, 0.8, 3.0), states)]
        assert said == [[], [], []]


def test_limiter_reminders_end():
    p = PitWatcher()
    p.update(sample(100, on_pit_road=True), LANE, None, False)
    said = [e for i in range(200) for e in p.update(sample(101 + i / 5, pct=0.01), {**LANE, "limiter": True}, None, False)]
    assert kinds(said) == ["limiter_off"] * 3
    assert p.update(sample(145, pct=0.01), {**LANE, "limiter": False}, None, False) == []


@pytest.mark.parametrize("lang, texts", [
    ("de", ["Einfahrt in 500 Metern.", "Boxengasse in 180 Metern, Limit 72.", "Boxengasse, Limit 72.", "Jetzt rein in die Box! Noch 500 Meter.",
            "Limiter 2,3 Sekunden zu spät ausgeschaltet."]),
    ("en", ["Pit entry in 500 metres.", "Pit lane in 180 metres, limit 72.", "Pit lane, limit 72.", "Box now, box now! 500 metres to go.",
            "Limiter off 2.3 seconds late."])])
def test_entry_and_limiter_texts(lang, texts):
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=lang, callouts={"pit"})
    e.configure(varied=False)
    e.on_pit([PitEvent("entry_mark", metres=500), PitEvent("approach", limit=72, metres=180), PitEvent("approach", limit=72, metres=None),
              PitEvent("box_again", metres=500), PitEvent("limiter_late", seconds=2.3)])
    assert said == texts


def test_pit_lane_is_remembered_per_track(tmp_path):
    lanes = PitLanes(tmp_path / "sessions")
    assert lanes.get("Monza") == {}
    p = known()
    p.on_cars(0, [car(1, 5.93, 1)], 0, 100.0)  # was andere fahren, ist ungenauer und ändert das eigene nicht
    p.on_cars(1, [car(1, 5.935, 1, pit=True)], 0, 100.0)
    lanes.put("Monza", p.lane_ends)
    lanes.put("Spa", {"out": {"pct": 0.02, "own": False}})
    again = PitWatcher()
    again.lane_ends = lanes.get("Monza")
    assert again.entry_pct == 0.96 and again.lane_ends == p.lane_ends and lanes.get("Spa")["out"]["own"] is False
    for broken in ("{", "[]", '{"Monza": 3}', '{"Monza": {"in": {"pct": "x"}, "out": 5}}'):
        lanes.path.write_text(broken, encoding="utf-8")
        assert lanes.get("Monza") == {}


def test_runtime_keeps_the_pit_lane_for_the_next_session(tmp_path):
    def runtime(record=True):
        return Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: "", cache_dir=tmp_path / "g"),
                       tmp_path / "sessions", tmp_path / "voices", record=record)
    r, source = runtime(), SimulatedSource(laps=2, realtime=False, seed=1)
    source.inject("pit", None)
    r.begin(source)
    for _ in r.feed(source):
        pass
    r.end()
    r.close()
    r = runtime(record=False)
    live, _ = r.begin(SimulatedSource(laps=1, realtime=False))
    assert live.pit.entry_pct == pytest.approx(0.95, abs=0.003) and live.pit.exit_pct == pytest.approx(0.04, abs=0.003)
    r.end()
    r.close()


def test_new_session_resets_even_without_a_stop():
    """Zwei Rennen nacheinander, im ersten nie an der Box: Der Hinweis auf den Stopp kommt auch im zweiten."""
    w = PitWatcher()
    for start in (1000.0, 10.0):
        assert "next" in kinds(w.update(sample(start, pct=0.5), {}, fuel(2.0, 8.0), True))
        assert "next" not in kinds(w.update(sample(start + 1, pct=0.51), {}, fuel(2.0, 8.0), True))
