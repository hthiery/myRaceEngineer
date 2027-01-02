import json
import time
import urllib.error
import urllib.request
from dataclasses import replace
from importlib import resources

import pytest

from myraceengineer.analysis import SessionStore
from myraceengineer.controller import LiveController
from myraceengineer.dashboard import DashboardServer
from myraceengineer.demo import FULL_RACE, RACE, DemoRunner, DemoUnavailable, _PracticeHistory, demo_stints
from myraceengineer.feed import feed, make_engineer
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.telemetry.replay import ReplaySource, recorded_tracks
from myraceengineer.telemetry.simulated import FUEL_PER_LAP, SCENARIOS, SIM_LAP_TIME, SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.contact import ContactJudge


def wait_for(cond, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def setup():
    said = []
    store = SettingsStore(None)
    store.update({"voice": {"enabled": True}})
    demo = DemoRunner(store, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)))
    yield demo, store, said
    demo.stop()


def test_start_shows_race_with_briefing_and_stop_ends_it(setup):
    demo, store, said = setup
    assert demo.status() == {"available": True, "running": False, "recorded": False, "scenario": None}
    assert demo.snapshot() == {"connected": False}
    demo.start()
    first = demo._run
    demo.start()  # läuft schon: kein zweiter Lauf
    assert demo._run is first
    assert wait_for(lambda: demo.snapshot().get("briefing_text"))
    snap = demo.snapshot()
    assert snap["connected"] and snap["mode"] == "race" and snap["session_id"] is None
    assert snap["briefing"]["field_size"] == RACE["opponents"] + 3
    assert snap["briefing"]["to_add"] > 0 and snap["briefing"]["race_laps"]
    assert wait_for(lambda: any("Startplatz" in t for t in said))  # gesagt wird es kurz nach dem Anzeigen
    demo.stop()
    assert not first.thread.is_alive()
    assert demo.status() == {"available": True, "running": False, "recorded": False, "scenario": None}
    assert store._listeners == []  # beendete Demo hört nicht mehr auf Einstellungen
    demo.start()  # lässt sich erneut starten
    assert wait_for(lambda: demo.snapshot()["connected"])


def test_demo_ends_by_itself():
    demo = DemoRunner(SettingsStore(None), lambda v: CallbackSpeaker(lambda text, prio: None),
                      lambda: SimulatedSource(**{**RACE, "laps": 1}, realtime=False))
    demo.start()
    assert wait_for(lambda: not demo.running)
    assert demo.snapshot() == {"connected": False}


def test_failing_demo_is_cleaned_up():
    def broken():
        raise RuntimeError("kaputt")
    demo = DemoRunner(SettingsStore(None), lambda v: CallbackSpeaker(lambda text, prio: None), broken)
    demo.start()
    assert wait_for(lambda: not demo.running)


def test_real_session_stops_and_blocks_demo(setup):
    demo, _, _ = setup
    demo.start()
    demo.block()
    assert demo.status() == {"available": False, "running": False, "recorded": False, "scenario": None}
    with pytest.raises(DemoUnavailable):
        demo.start()


def test_demo_does_not_ask_garage61(setup):
    demo, store, _ = setup
    store.update({"garage61": {"token": "test-token", "reference": "garage61"}})
    demo.start()
    assert wait_for(lambda: demo.snapshot().get("reference_status", {}).get("state") == "error")


def test_demo_api(tmp_path, setup):
    demo, _, _ = setup
    server = DashboardServer(tmp_path, port=0, live_snapshot=demo.snapshot, demo=demo)
    plain = DashboardServer(tmp_path, port=0)
    server.start()
    plain.start()

    def post(srv, body):
        req = urllib.request.Request(srv.url + "api/demo", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as err:
            return err.code, None

    try:
        assert post(server, {"action": "start"}) == (200, {"available": True, "running": True, "recorded": False, "scenario": "race"})
        assert post(server, {"action": "stop"}) == (200, {"available": True, "running": False, "recorded": False, "scenario": None})
        assert post(server, {"action": "start", "scenario": "pit"})[1]["scenario"] == "pit"
        assert post(server, {"action": "stop"})[0] == 200
        assert post(server, {"action": "start", "scenario": "quatsch"})[0] == 404
        assert post(server, {"action": "start", "scenario": 3})[0] == 400
        assert post(server, {"action": "x"})[0] == 400
        assert post(server, {"action": "skip", "seconds": -15})[0] == 200
        assert [post(server, {"action": "skip", "seconds": x})[0] for x in (None, "15", True, 601)] == [400] * 4
        assert post(server, [])[0] == 400
        assert post(plain, {"action": "start"})[0] == 404
        demo.block()
        assert post(server, {"action": "start"})[0] == 409
    finally:
        server.stop()
        plain.stop()


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    """Drei gültige Runden, aufgezeichnet als "Road America"."""
    base = tmp_path_factory.mktemp("sessions")
    info = SessionInfo(track="Road America", car="GT3", track_length_m=4000.0, session_type="Practice",
                       car_id=1, track_id=596, track_config="Full Course")
    live = LiveSession(SessionRecorder(base, info), info=info)
    for s in SimulatedSource(laps=3, realtime=False, seed=5).samples():
        live.process(s)
    return SessionStore(base), [lap["lap_time"] for lap in live.laps if lap["valid"]]


def test_recorded_track_is_offered(recordings):
    store, times = recordings
    [track] = recorded_tracks(store)
    assert (track["track"], track["config"], track["count"]) == ("Road America", "Full Course", len(times))
    assert track["best"] == pytest.approx(min(times))
    assert recorded_tracks(SessionStore(store.base_dir / "fehlt")) == []


def test_replay_drives_the_recorded_laps(recordings):
    store, times = recordings
    source = ReplaySource.from_store(store, recorded_tracks(store)[0]["id"], realtime=False, seed=1)
    assert source.session_info().track_id == 596 and source.session_info().session_type == "Race"
    live, last = LiveSession(info=source.session_info()), None
    for s in source.samples():
        live.process(s)
        assert last is None or s.lap > last.lap or s.lap_dist_pct >= last.lap_dist_pct
        last = s
    done = [lap["lap_time"] for lap in live.laps if lap["complete"] and not lap["pit"]]
    assert len(done) >= 4
    assert all(min(times) * 0.99 < t < max(times) * 1.02 for t in done) and len({round(t, 2) for t in done}) > 2
    cars, me = source.cars()
    assert me == 0 and len(cars) == 12 and all(0 <= c.pct < 1 for c in cars)
    [best] = [lap for lap in _drive(source.practice()) if lap["valid"]]
    assert best["lap_time"] == pytest.approx(min(times), abs=0.02)


def _drive(source):
    live = LiveSession(info=source.session_info())
    for s in source.samples():
        live.process(s)
    return live.laps


def test_demo_on_a_recorded_track(recordings):
    said = []
    store = SettingsStore(None)
    store.update({"voice": {"enabled": True}})
    demo = DemoRunner(store, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)), sessions=recordings[0])
    try:
        [track] = demo.tracks()
        json.dumps(track)
        with pytest.raises(KeyError):
            demo.start("quatsch")
        demo.start(track["id"])
        assert demo.status() == {"available": True, "running": True, "recorded": True, "scenario": "race"}
        assert wait_for(lambda: demo.snapshot().get("briefing_text"))
        snap = demo.snapshot()
        assert snap["track"] == "Road America" and snap["session_id"] is None and snap["briefing"]["to_add"] > 0
    finally:
        demo.stop()
    assert len(list(recordings[0].base_dir.iterdir())) == 1  # nichts aufgezeichnet


def run_scenario(name, source=None, seed=1):
    """Ablauf im Schnelldurchlauf: alle Ansagen, die Arten im Warnband und die Session."""
    scenario = SCENARIOS[name]
    source = source or SimulatedSource(**scenario.source_args(SIM_LAP_TIME, FUEL_PER_LAP), realtime=False, seed=seed)
    store, said, band = SettingsStore(None), [], set()
    store.update({"callouts": {"race": [*store.get()["callouts"]["race"], "contact"]}})
    info = source.session_info()
    engineer = make_engineer(store.get(), info)
    live, history = LiveSession(info=info, engineer=engineer), _PracticeHistory(source)
    if scenario.start_pct:
        history.seed(live)
    if scenario.stint_change:
        live.stints.override = demo_stints(source, live, store.get(), scenario.stint_change)
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda t, _: said.append(t)), history=history)
    ctl.start()
    for i, _ in enumerate(feed(source, live, ctl)):
        if i % 60 == 0:
            band |= {a["kind"] for a in ctl.status()["alerts"]}
    ctl.close()
    return said, band


def test_the_driver_can_ask_about_the_damage():
    scenario, answers = SCENARIOS["damage"], {}
    source = SimulatedSource(**scenario.source_args(SIM_LAP_TIME, FUEL_PER_LAP), realtime=False, seed=1)
    store, info = SettingsStore(None), source.session_info()
    engineer = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda t, _: None))
    ctl.start()
    for i, _ in enumerate(feed(source, live, ctl)):
        if i % 30 == 0:
            text = ctl.on_spoken("Was ist kaputt?")[1]
            answers.setdefault(text, len(answers))
    ctl.close()
    said = list(answers)
    assert "Es sind keine Schäden gemeldet." in said and any(t.startswith("Wasser zu heiß, 124 Grad!") for t in said)
    assert any(t.startswith("Schaden am Auto") and t.endswith("Reparatur, 20 Sekunden.") for t in said)
    assert any(t.endswith("Reparatur, 10 Sekunden.") for t in said)  # in der Box zählt sie herunter


def test_the_driver_can_ask_about_the_weather():
    source = SimulatedSource(**SCENARIOS["rain"].source_args(SIM_LAP_TIME, FUEL_PER_LAP), realtime=False, seed=1)
    store, info = SettingsStore(None), source.session_info()
    engineer = make_engineer(store.get(), info)
    live, answers = LiveSession(info=info, engineer=engineer), set()
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda t, _: None))
    ctl.start()
    for i, _ in enumerate(feed(source, live, ctl)):
        if i % 300 == 299:
            answers.add(ctl.on_spoken("Regnet es?")[1])
    ctl.close()
    assert any(a.startswith("Es regnet nicht. Strecke trocken") for a in answers) and any(a.startswith("Es regnet. ") for a in answers), answers


EXPECTED = {
    "pit": (["Box diese Runde. ", "Einfahrt in 500 Metern.", "Boxengasse", "100 Meter.", "50 Meter.", "Noch etwa ", "Gleich fertig.", "Fertig, los!", "Achtung, Auto kommt, ", "Limiter aus!", "Du bist auf P", "Limiter 2,"], {"box"}),
    "fuel": (["Nächste Runde Box.", "Box diese Runde. ", "Jetzt rein in die Box!", "Boxengasse", "Fertig, los!"], {"fuel", "box"}),
    "pit_exit": (["Boxengasse", "Fertig, los!", "Achtung, Auto kommt, ", "Ausfahrt frei."], set()),
    "crash": (["Kontakt", "Boxengasse", "Reparatur, 25 Sekunden.", "Fertig, los!"], set()),
    "rain": (["Es fängt an zu regnen.", "Der Regen hat aufgehört."], {"wrong_dry"}),
    "traffic": (["Blaue Flagge", "Schnellere Klasse"], {"leader", "faster_class"}),
    "penalty": (["Strecke verlassen", "Kontakt", "Kontrolle verloren"], {"limit", "penalty"}),
    "battle": (["Links!", "Immer noch links.", "Rechts!", "Drei nebeneinander", "Rechts frei.", ("Du bist an ", " direkt vor dir, ", " ist in Reichweite, "), ("Vordermann ", " vor dir fährt", " vor dir biegt"), ("Hintermann ", " hinter dir fährt", " hinter dir biegt")], set()),
    "ahead_off": (["Fahrzeug vor dir von der Strecke."], set()),
    "flags": (["Gelbe Flagge! In ", "Gefahrenstelle, 300 Meter.", "Strecke wieder frei.", "Achtung, Schmutz", "Schwarze Flagge"],
              {"flag_yellow", "flag_blue", "flag_debris", "flag_black"}),
    "safety_car": (["Das Safety-Car ist auf der Strecke.", "Das Safety-Car fährt etwa 90 km/h.", "Das Safety-Car fährt in die Box."], {"flag_yellow"}),
    "damage": (["Wasser zu heiß, 124 Grad!", "Leichter Schaden.", "Schaden am Auto", "Reparatur, 20 Sekunden."],
               {"car_water", "car_repair_opt", "car_repair"}),
    "finish": (["Noch 2 Minuten.", "Weiße Flagge", "Du bist im Ziel! Platz ", "Rennen beendet."], {"flag_white", "flag_checkered"}),
    "qualifying_end": (["Qualifying beendet."], set()),
    "stints": (["Stintplan: 2 Fahrerwechsel", "Diese Runde an die Box, Fahrerwechsel auf Tim.", "Fertig, los!"], set()),
}


@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("name", SCENARIOS)
def test_scenarios_show_what_they_promise(name, recorded, recordings):
    source = None
    if recorded:
        store = recordings[0]
        source = ReplaySource.from_store(store, recorded_tracks(store)[0]["id"], realtime=False, seed=3, scenario=SCENARIOS[name])
    said, band = run_scenario(name, source)
    texts, kinds = EXPECTED[name]
    found = [next((i for i, t in enumerate(said) if (t.startswith(x) if isinstance(x, str) else any(y in t for y in x))), None)
             for x in texts]
    assert None not in found and found == sorted(found), said
    assert kinds <= band


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("recorded", [False, True])
def test_fuel_demo_shows_every_colour_of_the_tile_once(recorded, seed, recordings):
    scenario = SCENARIOS["fuel"]
    if recorded:
        store = recordings[0]
        source = ReplaySource.from_store(store, recorded_tracks(store)[0]["id"], realtime=False, seed=seed, scenario=scenario)
    else:
        source = SimulatedSource(**scenario.source_args(SIM_LAP_TIME, FUEL_PER_LAP), realtime=False, seed=seed)
    live = LiveSession(info=source.session_info())
    _PracticeHistory(source).seed(live)
    shown = []  # (Farbe, ab wann)
    for s in source.samples():
        live.process(s)
        warn = live.fuel.status(s)["warn"]
        if not s.on_pit_road and (not shown or shown[-1][0] != warn):
            shown.append((warn, s.session_time))
    assert [w for w, _ in shown] == [None, "low", "last", None]
    normal, low, last, _ = [t for _, t in shown]
    assert low - normal > 3 and last - low > 15


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("recorded", [False, True])
def test_pit_exit_demo_shows_every_case_once(recorded, seed, recordings):
    source = None
    if recorded:
        store = recordings[0]
        source = ReplaySource.from_store(store, recorded_tracks(store)[0]["id"], realtime=False, seed=seed, scenario=SCENARIOS["pit_exit"])
    said, _ = run_scenario("pit_exit", source, seed)
    calls = [t for t in said if t.startswith(("Achtung, Auto", "Ausfahrt frei", "Jetzt frei"))]
    ends = ["Neumann, hinter dir platziert, P", "Ausfahrt frei.", "Überrundet dich, vorbeilassen."]
    assert len(calls) == len(ends) and all(x in c for x, c in zip(ends, calls)), said


@pytest.mark.parametrize("recorded", [False, True])
def test_full_race_begins_on_the_grid(recorded, recordings):
    if recorded:
        store = recordings[0]
        source = ReplaySource.from_store(store, recorded_tracks(store)[0]["id"], realtime=False, seed=3)
    else:
        source = SimulatedSource(**RACE, realtime=False, seed=1)
    green, said, race_time = source.GRID_SECONDS, [], RACE["race_seconds"]
    settings, info = SettingsStore(None), source.session_info()
    engineer = make_engineer(settings.get(), info)
    live, history = LiveSession(info=info, engineer=engineer), _PracticeHistory(source)
    ctl = LiveController(settings, live, engineer, info,
                         lambda v: CallbackSpeaker(lambda t, _: said.append((source._state[0], t))), history=history)
    ctl.start()
    grid = None
    for s, _ in feed(source, live, ctl):
        cars, _ = source.cars() if s.session_time < green + 30 and round(s.session_time * 60) % 30 == 0 else (None, 0)
        if s.session_time < green:
            assert s.speed == 0 and s.lap == 0 and s.session_time_remain == race_time
            if cars:
                here = {c.idx: c.lap + c.pct for c in cars}
                assert grid in (None, here) and max(here.values()) < 1  # alle stehen, keiner über der Linie
                grid = here
        elif cars:  # Start: alle fahren los, keiner fährt rückwärts
            assert all(c.lap + c.pct >= grid[c.idx] - 1e-6 for c in cars if c.idx in grid)
        if s.session_time > green + 30:
            break
    ctl.close()
    assert s.lap == 1 and s.speed > 10 and all(c.lap + c.pct > grid[c.idx] + 0.1 for c in source.cars()[0] if c.idx in grid)
    before = [t for at, t in said if at < green]  # im Grid nur das Briefing und der Countdown
    assert "Startplatz" in before[0] and before[1:] == ["Noch 30 Sekunden bis zum Start.", "Mach dich bereit, gleich geht es los!"]
    starts = [at for at, t in said if t == "Grün, los!"]
    assert len(starts) == 1 and green <= starts[0] < green + 0.5
    assert not any("Startplatz" in t for at, t in said if at >= green)


def test_crash_is_always_someone_elses_fault():
    scenario = replace(SCENARIOS["crash"], laps=1, events=SCENARIOS["crash"].events[:1])
    for seed in range(12):
        source = SimulatedSource(**scenario.source_args(SIM_LAP_TIME, FUEL_PER_LAP), realtime=False, seed=seed)
        judge, last, verdicts = ContactJudge(source.TRACK_LENGTH_M), -1.0, []
        for s in source.samples():
            if s.session_time - last >= 0.25:
                last = s.session_time
                judge.on_cars(*source.cars())
            verdicts.append(judge.on_sample(s, bool(s.incident_report)))
            if s.session_time > 8:
                break
        assert [v.kind for v in verdicts if v] == ["hit"], seed


def test_every_scenario_can_be_chosen():
    static = resources.files("myraceengineer.dashboard").joinpath("static")
    texts, dev = (static.joinpath(n).read_text(encoding="utf-8") for n in ("i18n.js", "dev.html"))
    for name in (FULL_RACE, *SCENARIOS):
        assert texts.count(f'"demo.sc_{name}"') == 2 and f'<option value="{name}">' in dev


def test_skipping_forward_and_back(setup):
    demo, _, said = setup
    demo.skip(15)  # ohne Demo passiert nichts
    demo.start(scenario="stints")
    assert wait_for(lambda: demo.live is not None and demo.source.position > 0)
    first = demo.live
    before = len(said)
    demo.skip(30), demo.skip(30)
    assert demo.source.position >= 60
    assert wait_for(lambda: not demo.source.behind())
    assert demo.live is first and "Diese Runde an die Box" in str(list(first[1].engineer.history))
    assert not [t for t in said[before:] if "Diese Runde an die Box" in t]  # übersprungen, also nicht gesprochen
    times = [c["time"] for c in first[1].engineer.history]
    assert times == sorted(times) and times[-1] - times[0] > 5  # nicht alle zur selben Uhrzeit

    demo.skip(-15), demo.skip(-15)
    assert demo.live is not None  # der alte Stand bleibt sichtbar, bis der neue so weit ist
    assert wait_for(lambda: demo.live is not None and demo.live is not first)
    assert demo.running and 25 < demo.source.position < 45
    demo.skip(-600)
    second = demo.live
    assert wait_for(lambda: demo.live is not None and demo.live is not second and demo.source.position < 10)


def test_the_same_demo_after_going_back(setup):
    demo, _, _ = setup
    demo.start()
    assert wait_for(lambda: demo.live is not None)
    demo.skip(200)
    assert wait_for(lambda: not demo.source.behind())
    old, laps = demo.live, [x["lap_time"] for x in demo.live[0].laps]
    demo.skip(-5)
    assert wait_for(lambda: demo.live is not None and demo.live is not old)
    assert laps and [x["lap_time"] for x in demo.live[0].laps] == laps


def test_going_back_while_the_mate_drives(setup):
    demo, _, _ = setup
    demo.start(scenario="stints")
    assert wait_for(lambda: demo.live is not None)
    demo.skip(180)
    assert wait_for(lambda: demo.snapshot().get("waiting"))
    demo.skip(-150)
    assert wait_for(lambda: demo.running and demo.snapshot()["connected"] and demo.snapshot()["waiting"] is None)
    demo.skip(150)
    assert wait_for(lambda: demo.snapshot().get("waiting"))
    began = time.monotonic()
    demo.stop()
    assert time.monotonic() - began < 3 and not demo.running
