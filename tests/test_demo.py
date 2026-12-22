import json
import time
import urllib.error
import urllib.request

import pytest

from myraceengineer.dashboard import DashboardServer
from myraceengineer.demo import RACE, DemoRunner, DemoUnavailable
from myraceengineer.settings import SettingsStore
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
    assert demo.status() == {"available": True, "running": False}
    assert demo.snapshot() == {"connected": False}
    demo.start()
    first = demo._run
    demo.start()  # läuft schon: kein zweiter Lauf
    assert demo._run is first
    assert wait_for(lambda: demo.snapshot().get("briefing_text"))
    snap = demo.snapshot()
    assert snap["connected"] and snap["mode"] == "race" and snap["session_id"] is None
    assert snap["briefing"]["field_size"] == RACE["opponents"] + 1
    assert snap["briefing"]["to_add"] > 0 and snap["briefing"]["race_laps"]
    assert wait_for(lambda: any(t.startswith("Startplatz") for t in said))  # gesagt wird es kurz nach dem Anzeigen
    demo.stop()
    assert not first.thread.is_alive()
    assert demo.status() == {"available": True, "running": False}
    assert store._listeners == []  # beendete Demo hört nicht mehr auf Einstellungen
    demo.start()  # lässt sich erneut starten
    assert wait_for(lambda: demo.snapshot()["connected"])


def test_demo_ends_by_itself():
    demo = DemoRunner(SettingsStore(None), lambda v: None,
                      lambda: SimulatedSource(**{**RACE, "laps": 1}, realtime=False))
    demo.start()
    assert wait_for(lambda: not demo.running)
    assert demo.snapshot() == {"connected": False}


def test_failing_demo_is_cleaned_up():
    def broken():
        raise RuntimeError("kaputt")
    demo = DemoRunner(SettingsStore(None), lambda v: None, broken)
    demo.start()
    assert wait_for(lambda: not demo.running)


def test_real_session_stops_and_blocks_demo(setup):
    demo, _, _ = setup
    demo.start()
    demo.block()
    assert demo.status() == {"available": False, "running": False}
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
        assert post(server, {"action": "start"}) == (200, {"available": True, "running": True})
        assert post(server, {"action": "stop"}) == (200, {"available": True, "running": False})
        assert post(server, {"action": "x"})[0] == 400
        assert post(server, [])[0] == 400
        assert post(plain, {"action": "start"})[0] == 404
        demo.block()
        assert post(server, {"action": "start"})[0] == 409
    finally:
        server.stop()
        plain.stop()
