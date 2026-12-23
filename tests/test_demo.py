import json
import time
import urllib.error
import urllib.request

import pytest

from myraceengineer.analysis import SessionStore
from myraceengineer.dashboard import DashboardServer
from myraceengineer.demo import RACE, DemoRunner, DemoUnavailable
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.telemetry.replay import ReplaySource, recorded_tracks
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker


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
    assert demo.status() == {"available": True, "running": False, "recorded": False}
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
    assert demo.status() == {"available": True, "running": False, "recorded": False}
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
    assert demo.status() == {"available": False, "running": False, "recorded": False}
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
        assert post(server, {"action": "start"}) == (200, {"available": True, "running": True, "recorded": False})
        assert post(server, {"action": "stop"}) == (200, {"available": True, "running": False, "recorded": False})
        assert post(server, {"action": "x"})[0] == 400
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
        assert demo.status() == {"available": True, "running": True, "recorded": True}
        assert wait_for(lambda: demo.snapshot().get("briefing_text"))
        snap = demo.snapshot()
        assert snap["track"] == "Road America" and snap["session_id"] is None and snap["briefing"]["to_add"] > 0
    finally:
        demo.stop()
    assert len(list(recordings[0].base_dir.iterdir())) == 1  # nichts aufgezeichnet
