import http.server
import threading
import time
from types import SimpleNamespace

import pytest

from myraceengineer import iracing_check
from myraceengineer.iracing_check import STEPS, check, sim_running
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.simulated import SimulatedSource


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(iracing_check, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(iracing_check.importlib.util, "find_spec", lambda name: object())


@pytest.mark.parametrize("running, available, state, done", [
    (None, True, "service", 0), (False, True, "off", 1), (True, True, "loading", 2), (True, False, "nolive", 2)])
def test_steps_without_a_session(windows, monkeypatch, running, available, state, done):
    monkeypatch.setattr(iracing_check, "sim_running", lambda: running)
    monkeypatch.setattr(iracing_check, "_processes", lambda: ["iRacingService64.exe", "iRacingUI.exe"])
    result = check(None, available)
    assert result["state"] == state and list(result["steps"]) == list(STEPS)
    assert sum(result["steps"].values()) == done


def test_iracing_closed_although_the_service_answers(windows, monkeypatch):
    monkeypatch.setattr(iracing_check, "sim_running", lambda: False)
    monkeypatch.setattr(iracing_check, "_processes", lambda: ["iRacingService64.exe"])
    assert check()["state"] == "closed" and not any(check()["steps"].values())

    def fail():
        raise OSError
    monkeypatch.setattr(iracing_check, "_processes", fail)
    assert check()["state"] == "off"  # nicht feststellbar: nichts Falsches behaupten


def test_session_in_the_garage_and_on_track(monkeypatch):
    monkeypatch.setattr(iracing_check, "sim_running", lambda: pytest.fail("mit Session unnötig"))
    source = SimulatedSource(laps=1)
    live = LiveSession(info=source.session_info())
    result = check(live)
    assert result["state"] == "garage" and not result["steps"]["driving"] and result["track"] == live.info.track
    live.process(next(iter(source.samples())))
    assert check(live)["state"] == "driving" and all(check(live)["steps"].values())
    live.last_seen = time.monotonic() - 5
    assert check(live)["state"] == "garage"


def test_other_system_or_missing_library(windows, monkeypatch):
    monkeypatch.setattr(iracing_check.importlib.util, "find_spec", lambda name: None)
    assert check()["state"] == "library"
    monkeypatch.setattr(iracing_check, "sys", SimpleNamespace(platform="linux"))
    assert check() == {"state": "unsupported", "steps": None}


def test_answers_of_the_iracing_service(monkeypatch):
    answer = {"text": b"var simStatus={\r\n   running:1\r\n};"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(answer["text"])

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(iracing_check, "STATUS_URL", f"http://127.0.0.1:{server.server_port}/")
    assert sim_running() is True
    answer["text"] = b"var simStatus={\r\n   running:0\r\n};"
    assert sim_running() is False
    server.shutdown()
    server.server_close()
    assert sim_running() is None


def test_every_state_and_step_has_a_text():
    from myraceengineer.dashboard import server

    text = (server.Path(server.__file__).parent / "static/i18n.js").read_text(encoding="utf-8")
    keys = ["driving", "garage", "loading", "off", "closed", "stages", "service", "library", "nolive", "unsupported", "windowsOnly", "notHere", "restart", *(f"step_{s}" for s in ("waiting", *STEPS))]
    assert [k for k in keys if text.count(f'"ir.{k}":') != 2] == []


def test_dashboard_reports_the_check(tmp_path, monkeypatch):
    import json
    import urllib.request

    from myraceengineer.dashboard import DashboardServer

    seen = []
    monkeypatch.setattr(iracing_check, "check", lambda live, available: seen.append((live, available)) or {"state": "off"})
    for access, expected in ((None, (None, False)), (lambda: None, (None, True)), (lambda: ("live", "controller"), ("live", True))):
        server = DashboardServer(tmp_path, port=0, live_access=access)
        server.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.port}/api/iracing") as answer:
                assert json.loads(answer.read()) == {"state": "off"}
        finally:
            server.stop()
        assert seen.pop() == expected
