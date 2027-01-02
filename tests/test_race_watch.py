"""Spotter, Flaggen, Schäden, Rennverlauf und die Kreise in der Positionsanzeige."""

import time
from dataclasses import replace

import pytest

from myraceengineer.alerts import choose
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import DamageEvent, HalfTime, PlaceChange, RaceSummary, Remaining
from myraceengineer.live import LiveSession
from myraceengineer.phrases import TEXT, VARIANTS
from myraceengineer.settings import DEFAULTS, SettingsError, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, _QueueSpeaker
from myraceengineer.watchers.damage import DamageWatcher
from myraceengineer.watchers.flags import FlagWatcher
from myraceengineer.watchers.gaps import CarState, GapTracker
from myraceengineer.watchers.hazard import HazardWatcher
from myraceengineer.watchers.progress import ProgressWatcher
from myraceengineer.watchers.spotter import Spotter

YELLOW, CAUTION, GO, GREEN, WHITE, CHECKERED = 0x8, 0x4000, 0x80000000, 0x4, 0x2, 0x1


def run(watch, steps):
    """steps: (bis Sekunde, Wert); alle 0,1 s ein Aufruf. Liefert (Zeit, Ereignis)."""
    out, t = [], 0
    for until, value in steps:
        while t < until * 10:
            out += [(t / 10, e) for e in watch(t / 10, value)]
            t += 1
    return out


def test_spotter_calls_sides_and_clear():
    cfg, sp = DEFAULTS["spotter"], Spotter()
    events = run(lambda t, code: sp.update(t, code, True, cfg), [(1, 1), (7, 2), (9, 4), (11, 3), (13, 1)])
    assert [e for _, e in events] == ["left", "still_left", "both", "clear_left", "clear"]
    assert events[0][0] == pytest.approx(1.2, abs=0.11)


def test_spotter_ignores_flicker_and_pit_lane_and_can_be_quiet():
    cfg, sp = {**DEFAULTS["spotter"], "clear": False, "repeat_s": 0}, Spotter()
    assert run(lambda t, code: sp.update(t, code, True, cfg), [(1, 1), (1.1, 2), (3, 1)]) == []  # nur ein Messpunkt
    sp = Spotter()
    assert [e for _, e in run(lambda t, code: sp.update(t, code, True, cfg), [(1, 1), (12, 3), (14, 1)])] == ["right"]
    assert sp.update(15, 2, False, cfg) == [] and sp.side is None


def test_spotter_message_expires_quickly():
    said = []

    class Slow(_QueueSpeaker):
        def _speak(self, text):
            said.append(text)
            time.sleep(0.3)

        def close(self):
            self._closed = True

    speaker = Slow(max_age=10.0)
    speaker.say("lang", 1)
    time.sleep(0.1)
    speaker.say("Links!", 6, ttl=0.05)
    speaker.say("später", 1)
    assert speaker.wait_idle(5)
    assert said == ["lang", "später"] and speaker.dropped == 1


def test_flags_are_told_once_and_start_only_in_races():
    cfg, w = DEFAULTS["flags"], FlagWatcher()
    events = run(lambda t, bits: w.update(t, bits, True, cfg),
                 [(5, 0x20000000), (9, GO | GREEN), (20, GREEN), (25, YELLOW), (30, GREEN), (40, 0), (45, WHITE), (50, CHECKERED)])
    assert [e for _, e in events] == ["green", "yellow", "clear", "white", "checkered"]
    w = FlagWatcher()
    assert run(lambda t, bits: w.update(t, bits, False, cfg), [(5, 0), (9, GO | GREEN), (12, WHITE)]) == []


def test_flags_already_shown_are_no_news_but_stand_in_the_band():
    cfg, w = DEFAULTS["flags"], FlagWatcher()
    assert w.update(0, YELLOW | GREEN, True, cfg) == [] and w.alert(cfg)["kind"] == "flag_yellow"
    assert w.update(1, GREEN, True, cfg) == [] and w.alert(cfg) is None
    off = {**cfg, "yellow": False}
    assert w.update(2, YELLOW, True, off) == [] and w.alert(off) is None


def test_green_after_full_course_caution():
    cfg, w = DEFAULTS["flags"], FlagWatcher()
    events = run(lambda t, bits: w.update(t, bits, True, cfg), [(2, 0), (30, CAUTION), (40, GREEN)])
    assert [e for _, e in events] == ["yellow", "green"]


def test_damage_holds_repeats_and_resets_after_repair():
    cfg, w = {**DEFAULTS["damage"], "repeat_s": 20}, DamageWatcher()
    watch = lambda t, bits: w.update(t, {"engine": bits, "water": 120.0}, 5000, False, cfg)  # noqa: E731
    events = run(watch, [(1, 0), (2, 0x01), (5, 0), (30, 0x01), (40, 0x80 | 0x100), (45, 0), (50, 0x80)])
    assert [(round(t), e.kind) for t, e in events] == [(7, "water"), (27, "water"), (32, "repair"), (47, "repair")]
    assert w.alert(cfg) == {"kind": "car_repair", "level": "red", "value": None}


def test_own_temperature_limit_and_pressure_with_engine_off():
    w, cfg = DamageWatcher(), {**DEFAULTS["damage"], "oil_max": 130}
    events = run(lambda t, oil: w.update(t, {"engine": 0, "oil": oil}, 5000, False, cfg), [(5, 129.0), (10, 131.0)])
    assert [e.kind for _, e in events] == ["oil"]
    w = DamageWatcher()
    assert run(lambda t, bits: w.update(t, {"engine": bits}, 0, False, DEFAULTS["damage"]), [(10, 0x04 | 0x08)]) == []


def progress(w, t, **kw):
    args = {"lap": 5, "time_left": None, "laps_left": None, "total": (None, None), "position": 5, "grid": 8,
            "on_pit_road": False, "checkered": False, "cfg": DEFAULTS["progress"], **kw}
    return w.update(t, True, **args)


def test_time_marks_halftime_and_laps():
    w, said = ProgressWatcher(), []
    for t in range(0, 1200):
        said += progress(w, t, time_left=1200.0 - t, total=(1200.0, None))
    assert [(e.kind, e.minutes if isinstance(e, HalfTime) else e.n) for e in said] == [("minutes", 15), ("half", 10), ("minutes", 5), ("minutes", 2)]
    w, said = ProgressWatcher(), []
    for t, left in enumerate(range(12, 0, -1)):
        said += progress(w, t, laps_left=left, total=(None, 12))
    assert [(e.kind, e.laps if isinstance(e, HalfTime) else e.n) for e in said] == [("laps", 10), ("half", 6), ("laps", 5), ("laps", 3), ("laps", 2)]


def test_position_change_must_settle_and_not_come_from_the_pits():
    w = ProgressWatcher()
    said = []
    for t in range(40):
        position = 5 if t < 5 else 4 if t < 7 else 5 if t < 10 else 3 if t < 20 else 9
        said += progress(w, t, position=position, on_pit_road=20 <= t < 25)
    assert said == [PlaceChange("gained", 2, 3)]


def test_summary_only_after_own_finish_line():
    w = ProgressWatcher()
    progress(w, 0, lap=1)
    assert progress(w, 10, lap=5) == []
    assert progress(w, 20, lap=5, checkered=True) == []  # der Sieger ist im Ziel, du noch nicht
    assert progress(w, 40, lap=6, checkered=True) == [RaceSummary(position=5, gained=3)]
    assert progress(w, 60, lap=7, checkered=True, position=1) == []


@pytest.mark.parametrize("lang", ["de", "en"])
def test_texts(lang):
    said = []
    e = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=lang, callouts=ALL_CALLOUTS)
    e.on_flags(["blue"])
    assert said == []  # das sagt schon der Verkehr
    e.on_progress([RaceSummary(position=5, gained=1)], 88.3, 1)
    e.on_progress([HalfTime(minutes=10)])
    e.configure(callouts=[])
    e.on_spotter(["left"]), e.on_flags(["yellow"]), e.on_damage([DamageEvent("water", 1)]), e.on_progress([Remaining("minutes", 5)])
    assert said == {
        "de": ["Du bist im Ziel! Platz 5. Einen Platz gewonnen. Beste Runde 1 Minute 28,3. 1 Incident.", "Halbzeit. Noch 10 Minuten."],
        "en": ["That's the finish! You are P5. One position gained. Best lap 1 minute 28.3. 1 incident.", "Halfway. 10 minutes to go."],
    }[lang]


def test_band_order_and_no_duplicates():
    cfg = DEFAULTS["alerts"]
    yellow, blue = {"kind": "flag_yellow", "level": "yellow"}, {"kind": "flag_blue", "level": "blue"}
    repair = {"kind": "car_repair", "level": "red", "value": None}
    traffic = {"behind": {"kind": "leader", "number": "1", "name": "A", "gap": 2.0}, "ahead": None}
    kinds = lambda *a: [x["kind"] for x in choose(cfg, *a)]  # noqa: E731
    assert kinds("training", None, None, None, None, yellow, repair) == ["flag_yellow", "car_repair"]
    assert kinds("race", None, traffic, None, None, blue, None) == ["leader"]
    assert kinds("race", None, None, None, None, {"kind": "flag_repair", "level": "red"}, repair) == ["flag_repair"]
    assert choose({**cfg, "race": ["tyres"]}, "race", None, None, None, None, yellow, repair) == []


def test_side_reaches_the_dashboard_and_can_be_switched_off():
    live = LiveSession()
    live.process(replace(next(SimulatedSource().samples()), speed=50.0))
    live.update_track({"side": 2, "flags": 0, "engine": 0})
    assert live.fast_snapshot()["side"] == live.snapshot()["side"] == "left"
    live.watch_cfg = {**live.watch_cfg, "spotter": {**DEFAULTS["spotter"], "display": False}}
    assert live.fast_snapshot()["side"] is None


def test_settings_are_checked():
    ok = validate({"progress": {"minutes": [5, 20, 5], "laps": []}, "damage": {"water_max": 115}})
    assert ok["progress"]["minutes"] == [20, 5] and ok["progress"]["laps"] == [] and ok["damage"]["water_max"] == 115
    for bad in ({"spotter": {"repeat_s": -1}}, {"flags": {"yellow": 1}}, {"progress": {"minutes": [0]}}, {"progress": {"laps": "5"}},
                {"damage": {"oil_max": 999}}, {"flags": {"pink": True}}):
        with pytest.raises(SettingsError):
            validate(bad)


def test_nearby_cars_have_a_role_unless_they_are_neighbours():
    def car(idx, progress, position, **kw):
        return CarState(idx=idx, number=str(idx), name=f"F {idx}", lap=int(progress), pct=progress % 1, position=position,
                        class_position=position, class_id=0, **kw)
    g = GapTracker()
    for p in (0.0, 1.0):  # die erste Runde ist Startgetümmel
        cars = [car(0, 5.50 + p, 5), car(1, 5.52 + p, 4), car(2, 5.48 + p, 6), car(3, 6.49 + p, 1), car(4, 4.51 + p, 9),
                car(5, 5.47 + p, 7), car(6, 5.515 + p, 8, on_pit_road=True),
                car(7, 5.61 + p, 3), car(8, 5.59 + p, 2)]  # 11 s und 9 s voraus
        g.update(cars, 0, 100.0)
    found = {c["idx"]: (c["side"], c["role"], round(c["gap"], 1), c["position"]) for c in g.status()["nearby"]}
    assert found == {3: ("behind", "faster", 1.0, None), 4: ("ahead", "slower", 1.0, None), 5: ("behind", None, 3.0, 7),
                     8: ("ahead", None, 9.0, 2)}


def test_every_callout_has_a_sample_and_the_page_plays_them_in_turn(tmp_path):
    import json
    import urllib.request

    from myraceengineer.dashboard.server import DashboardServer
    from myraceengineer.samples import CALLOUTS, KINDS, kind_sample
    from myraceengineer.settings import CALLOUT_KINDS, SettingsStore

    assert set(KINDS) == set(CALLOUT_KINDS)
    store, said = SettingsStore(None), []
    for lang in ("de", "en"):
        store.update({"voice": {"lang": lang}})
        for kind, names in KINDS.items():
            assert kind == "contact" or set(names) <= set(CALLOUTS)
            assert all(kind_sample(kind, i, store.get())[0] for i in range(len(names)))
    store.update({"engineer": {"contact_comments": "strong"}})
    assert kind_sample("contact", 0, store.get())[1] == {"upset": True}
    assert [kind_sample("progress", i, store.get())[1] for i in (2, 3, 4)] == [{}, {"mood": "happy"}, {"mood": "sad"}]
    server = DashboardServer(tmp_path, port=0, settings=store, voice_test=lambda text, upset=False: said.append(text))
    server.start()
    try:
        def play(kind):
            request = urllib.request.Request(server.url + "api/voice-test", json.dumps({"callout": kind}).encode(),
                                             {"Content-Type": "application/json"}, method="POST")
            return json.load(urllib.request.urlopen(request, timeout=5))["text"]
        assert [play("spotter"), play("spotter")] == said == ["Car left!", "Car right!"]
        with pytest.raises(urllib.error.HTTPError):
            play("quatsch")
        server.voice_test, free = lambda text, upset=False: False, server.voice_test  # es läuft noch eine Ansage
        with pytest.raises(KeyError):
            play("spotter")
        server.voice_test = free
        assert play("spotter") == kind_sample("spotter", 2, store.get())[0]  # kein Beispiel übersprungen
        page = urllib.request.urlopen(server.url, timeout=5).read().decode()
        assert all(f'data-callout="{kind}"' in page for kind in KINDS)
    finally:
        server.stop()


def hazard_car(idx, pct, **kw):
    return CarState(idx=idx, number=str(idx), name=f"F {idx}", lap=3, pct=pct % 1.0, **kw)


def test_hazard_is_the_nearest_stopped_or_slow_car_ahead():
    w = HazardWatcher()
    for i in range(5):
        t = i * 0.25
        w.on_cars(t, [hazard_car(0, 0.9), hazard_car(1, 0.95 + t * 0.012), hazard_car(2, 0.05), hazard_car(3, 0.8),
                      hazard_car(4, 0.97, on_pit_road=True), hazard_car(5, 0.02 + t * 0.005, off_track=True)], 0, 4000.0)
    found = w.ahead(0.9)  # 1 fährt schnell, 3 steht hinter dir, 4 ist in der Box
    assert (found["idx"], found["hazard"]) == (5, "off") and found["metres"] == pytest.approx(500, abs=1)
    assert w.ahead(0.03)["idx"] == 2 and w.ahead(0.06) is None  # vorbei
    assert not w.remind(found, True)
    near = w.ahead(0.03)
    assert not w.remind(near, False) and w.remind(near, True) and not w.remind(near, True)


def test_yellow_distance_counts_down_and_can_be_switched_off():
    live = LiveSession(info=SimulatedSource().session_info())
    s = replace(next(SimulatedSource().samples()), speed=50.0)
    for i in range(5):
        live.process(replace(s, session_time=i * 0.3, lap_dist_pct=0.1 + i * 0.001))
        live.update_cars([hazard_car(0, 0.1), hazard_car(2, 0.2)], 0)
        live.update_track({"side": 1, "flags": YELLOW if i else 0, "engine": 0})
    alert = live.watch_alerts()[0]
    assert (alert["number"], alert["hazard"], round(alert["metres"])) == ("2", "stopped", 384)
    live.process(replace(s, session_time=1.6, lap_dist_pct=0.15))
    assert round(live.fast_snapshot()["flag_metres"]) == round(live.snapshot()["flag_metres"]) == 200
    live.watch_cfg = {**live.watch_cfg, "flags": {**DEFAULTS["flags"], "distance": False}}
    assert live.watch_alerts()[0] == {"kind": "flag_yellow", "level": "yellow"} and live.fast_snapshot()["flag_metres"] is None


def test_voice_sounds_happy_or_disappointed_only_about_places():
    said = []

    class Voice(CallbackSpeaker):
        def say(self, text, priority=1, **kw):
            said.append(kw.get("mood"))

    e = RaceEngineer(Voice(None), callouts=ALL_CALLOUTS)
    e.on_progress([PlaceChange("gained", 1, 4), PlaceChange("lost", 2, 6), HalfTime(minutes=10), RaceSummary(position=5, gained=1)])
    assert said == ["happy", "sad", None, None]


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("n", [1, 2])
def test_joy_and_disappointment_about_places(lang, n):
    """Gewonnen klingt begeistert, verloren enttäuscht, und jede Formulierung nennt den neuen Platz."""
    suffix = "_n" if n > 1 else ""
    for kind in ("gained", "lost"):
        for text in (TEXT[lang][f"prog_{kind}{suffix}"], *VARIANTS[lang][f"prog_{kind}{suffix}"]):
            assert ("!" in text) is (kind == "gained")
            assert "P{p}" in text and ("{n}" in text) is (n > 1)


def test_lap_after_the_finish_is_not_announced():
    said = []
    live = LiveSession(engineer=RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), callouts=ALL_CALLOUTS))
    samples = [x for x in SimulatedSource(laps=3, realtime=False, incident_rate=0.0, seed=1).samples()]
    for x in samples:
        live.process(x)
        live.progress.finished = x.lap >= 2  # im Ziel, danach wird nur noch ausgelaufen
    assert [t[:7] for t in said if t.startswith("Runde")] == ["Runde 1"] and len(live.laps) == 3
