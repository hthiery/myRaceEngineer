"""Garage61-Anbindung gegen einen lokalen Attrappen-Server (kein Netzwerkzugriff nach außen)."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from myraceengineer.analysis import LapTrace
from myraceengineer.dashboard import DashboardServer
from myraceengineer.garage61 import Garage61Client, Garage61Error, Garage61Service, match_id, parse_lap_csv
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource

TOKEN = "test-token-abc123"


def _sim_lap():
    from myraceengineer.live import LiveSession

    live = LiveSession()
    for s in SimulatedSource(laps=2, realtime=False, seed=21).samples():
        live.process(s)
    return live.best.lap


def _csv_for(lap, speed_kmh=False):
    out = io.StringIO()
    out.write("LapDistPct,Speed,Throttle,Brake,Gear,RPM,SteeringWheelAngle,PositionType\n")
    for s in lap.samples:
        speed = s.speed * 3.6 if speed_kmh else s.speed
        out.write(f"{s.lap_dist_pct:.5f},{speed:.3f},{s.throttle:.3f},{s.brake:.3f},{s.gear},{s.rpm:.0f},"
                  f"{s.steering:.4f},3\n")
    return out.getvalue()


class FakeGarage61:
    def __init__(self, lap):
        self.lap = lap
        self.requests = []
        self.csv_calls = 0
        self.members_hidden = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                url = urlparse(self.path)
                fake.requests.append((url.path, parse_qs(url.query)))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._json(401, {"message": "unauthorized", "code": "unauthorized"})
                path = url.path.removeprefix("/api/v1")
                if path == "/me":
                    return self._json(200, {"firstName": "Max", "lastName": "Test", "slug": "max-test",
                                            "subscriptionPlan": "free", "apiPermissions": ["driving_data"],
                                            "teams": [{"id": "t1", "slug": "fast-team", "name": "Fast Team"}]})
                if path == "/teams/fast-team":
                    account = {"platform": "iracing", "id": "4711", "name": "Ana Fast2", "ratings": []}
                    return self._json(200, {"slug": "fast-team", **({} if fake.members_hidden else {"members": [
                        {"slug": "max-test", "firstName": "Max", "lastName": "Test", "accounts": [{**account, "id": "1"}]},
                        {"slug": "zoe", "firstName": "Zoe", "lastName": "Neu", "accounts": []},
                        {"slug": "ana-fast", "firstName": "Ana", "lastName": "Fast", "accounts": [account, {"platform": "acc", "id": "x"}]}]})})
                if path == "/cars":
                    return self._json(200, {"items": [
                        {"id": 7, "name": "Simulator GT3", "platform": "iracing", "platform_id": "999"},
                        {"id": 8, "name": "Other", "platform": "iracing", "platform_id": "1"}]})
                if path == "/tracks":
                    return self._json(200, {"items": [
                        {"id": 42, "name": "Simulator Ring", "variant": "Grand Prix", "platform": "iracing"}]})
                if path == "/laps":
                    return self._json(200, {"total": 3, "items": [
                        {"id": "slow", "lapTime": fake.lap.lap_time + 2, "canViewTelemetry": True,
                         "driver": {"slug": "lena", "firstName": "Lena", "lastName": "Slow"}},
                        {"id": "fast", "lapTime": fake.lap.lap_time, "canViewTelemetry": True, "clean": True,
                         "driver": {"slug": "ana-fast", "firstName": "Ana", "lastName": "Fast"}, "startTime": "2026-12-01T10:00:00Z"},
                        {"id": "hidden", "lapTime": fake.lap.lap_time - 1, "canViewTelemetry": False,
                         "driver": {"nickName": "Ghost"}},
                    ]})
                if path == "/laps/fast/csv":
                    fake.csv_calls += 1
                    body = _csv_for(fake.lap).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return None
                if path == "/limited":
                    return self._json(429, {"message": "Rate limit", "code": "rate_limited",
                                            "details": {"retryAfterSeconds": 97}})
                return self._json(404, {"message": "not found"})

            def _json(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/v1"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture(scope="module")
def sim_lap():
    return _sim_lap()


@pytest.fixture
def fake(sim_lap):
    f = FakeGarage61(sim_lap)
    yield f
    f.close()


def test_client_requires_token():
    with pytest.raises(Garage61Error):
        Garage61Client("")


def test_client_auth_and_errors(fake):
    client = Garage61Client(TOKEN, base_url=fake.base_url)
    assert client.me()["slug"] == "max-test"
    with pytest.raises(Garage61Error) as exc:
        Garage61Client("wrong", base_url=fake.base_url).me()
    assert exc.value.status == 401 and "Token" in str(exc.value)
    with pytest.raises(Garage61Error) as exc:
        client._json("/limited")  # 97 s > automatische Wartezeit → sofort Fehler
    assert exc.value.status == 429 and "97" in str(exc.value)


def test_client_rejects_bad_lap_id(fake):
    with pytest.raises(Garage61Error):
        Garage61Client(TOKEN, base_url=fake.base_url).lap_csv("../me")


def test_match_id():
    items = [{"id": 1, "name": "Daytona International Speedway", "variant": "Oval", "platform": "iracing",
              "platform_id": "191"},
             {"id": 2, "name": "Daytona International Speedway", "variant": "Road Course", "platform": "iracing"}]
    assert match_id(items, 191, None) == 1
    assert match_id(items, None, "Daytona International Speedway", "Road Course") == 2
    assert match_id(items, None, "Nowhere") is None


def test_parse_csv_roundtrip(sim_lap):
    lap = parse_lap_csv(_csv_for(sim_lap), lap_time=sim_lap.lap_time, track_length_m=4000)
    assert lap.valid and abs(lap.lap_time - sim_lap.lap_time) < 1e-9
    trace = LapTrace.from_lap(lap)
    ref = LapTrace.from_lap(sim_lap)
    # Zeit über die Distanz ist aus der Geschwindigkeit rekonstruiert: wenige Zehntel genau
    for pct in (0.25, 0.5, 0.75):
        assert abs(trace.time_at(pct) - ref.time_at(pct)) < 0.5


def test_parse_csv_kmh_and_unknown_format(sim_lap):
    lap = parse_lap_csv(_csv_for(sim_lap, speed_kmh=True), lap_time=sim_lap.lap_time)
    assert max(s.speed for s in lap.samples) < 120
    with pytest.raises(Garage61Error):
        parse_lap_csv("a,b\n1,2\n", lap_time=90)


def test_service_reference_laps_and_cache(fake, tmp_path, sim_lap):
    svc = Garage61Service(lambda: TOKEN, cache_dir=tmp_path / "cache", base_url=fake.base_url)
    meta = {"car": "Simulator GT3", "car_id": 999, "track": "Simulator Ring", "track_length_m": 4000}
    result = svc.reference_laps(meta)
    assert result["car_id"] == 7 and result["track_id"] == 42
    assert [l["id"] for l in result["laps"]] == ["hidden", "fast", "slow"]
    laps_query = [q for p, q in fake.requests if p.endswith("/laps")][-1]
    assert laps_query["cars"] == ["7"] and laps_query["tracks"] == ["42"]

    entry, lap = svc.fastest_reference(meta)
    assert entry["id"] == "fast" and entry["driver"] == "Ana Fast"
    assert abs(lap.lap_time - sim_lap.lap_time) < 1e-9
    svc.load_lap("fast", sim_lap.lap_time)
    assert fake.csv_calls == 1  # zweiter Aufruf aus dem Cache

    status = svc.status()
    assert status["ok"] and status["driving_data"] and status["user"] == "Max Test"


def test_service_no_match(fake):
    svc = Garage61Service(lambda: TOKEN, base_url=fake.base_url)
    with pytest.raises(Garage61Error) as exc:
        svc.reference_laps({"car": "Unknown Car", "track": "Simulator Ring"})
    assert exc.value.code == "no_match"


def test_team_drivers_with_iracing_accounts(fake):
    token = [TOKEN]
    svc = Garage61Service(lambda: token[0], base_url=fake.base_url)
    found = svc.team_drivers()
    assert found == {"hidden_teams": [], "drivers": [
        {"slug": "ana-fast", "name": "Ana Fast", "teams": ["Fast Team"], "accounts": [{"id": 4711, "name": "Ana Fast2"}]},
        {"slug": "zoe", "name": "Zoe Neu", "teams": ["Fast Team"], "accounts": []}]}
    calls = len(fake.requests)
    assert svc.team_drivers() is found and len(fake.requests) == calls
    fake.members_hidden = True
    assert Garage61Service(lambda: TOKEN, base_url=fake.base_url).team_drivers() == {"drivers": [], "hidden_teams": ["Fast Team"]}
    token[0] = "anderer"  # ein neuer Token gilt sofort
    with pytest.raises(Garage61Error):
        svc.team_drivers()


def test_dashboard_garage61_endpoints(fake, recorded_session, tmp_path):
    base, sid, _ = recorded_session
    store = SettingsStore(None)
    svc = Garage61Service(lambda: store.get()["garage61"]["token"], base_url=fake.base_url)
    srv = DashboardServer(base, port=0, settings=store, garage61=svc)
    try:
        status = srv.handle_api("GET", "/api/garage61/status", {})
        assert status == {"configured": False}
        store.update({"garage61": {"token": TOKEN}})
        assert srv.handle_api("GET", "/api/garage61/drivers", {})["drivers"][0]["slug"] == "ana-fast"
        laps = srv.handle_api("GET", "/api/garage61/laps", {"session": [sid]})
        assert laps["laps"][1]["id"] == "fast"
        lap_time = laps["laps"][1]["lap_time"]
        trace = srv.handle_api("GET", "/api/garage61/laps/fast", {"lap_time": [str(lap_time)], "points": ["100"]})
        assert len(trace["pct"]) == 100
        cmp = srv.handle_api("GET", "/api/garage61/compare",
                             {"session": [sid], "b": ["2"], "lap": ["fast"], "lap_time": [str(lap_time)]})
        assert len(cmp["delta"]) == len(cmp["pct"])
    finally:
        srv.httpd.server_close()


def test_team_filter_and_chosen_reference(fake, sim_lap):
    svc = Garage61Service(lambda: TOKEN, base_url=fake.base_url)
    meta = {"car": "Simulator GT3", "car_id": 999, "track": "Simulator Ring"}
    svc.reference_laps(meta, drivers="team", team="fast-team")
    query = [q for p, q in fake.requests if p.endswith("/laps")][-1]
    assert query["teams"] == ["fast-team"] and "drivers" not in query
    assert svc.status(force=True)["teams"] == [{"slug": "fast-team", "name": "Fast Team"}]

    # fest gewählte Runde, Auto/Strecke passen
    g61 = {"lap_id": "fast", "lap_time": sim_lap.lap_time, "lap_driver": "Ana", "lap_car": 7, "lap_track": 42,
           "drivers": "visible", "team": ""}
    entry, _ = svc.chosen_reference(meta, g61)
    assert entry == {"id": "fast", "lap_time": sim_lap.lap_time, "driver": "Ana"}
    # andere Strecke gespeichert → schnellste sichtbare Runde
    entry, _ = svc.chosen_reference(meta, {**g61, "lap_track": 1, "lap_id": "fast"})
    assert entry["id"] == "fast" and entry["driver"] == "Ana Fast"


@pytest.mark.parametrize("answer", ["silence", "html", "cut"])
def test_broken_answers_become_a_readable_error(answer):
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if answer == "silence":
                done.wait(5)
                return
            self.send_response(200)
            self.send_header("Content-Length", "13" if answer == "html" else "99")
            self.end_headers()
            self.wfile.write(b"<html></html>")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        service = Garage61Service(lambda: TOKEN, base_url=f"http://127.0.0.1:{server.server_port}")
        client = Garage61Client(TOKEN, service.base_url, timeout=0.3)
        with pytest.raises(Garage61Error):
            client.me()
        if answer != "silence":
            assert service.status()["ok"] is False
    finally:
        done.set()
        server.shutdown()
        server.server_close()


def test_unusable_telemetry_is_not_kept(tmp_path, sim_lap, monkeypatch):
    service, answers = Garage61Service(lambda: TOKEN, cache_dir=tmp_path), ["<html>Login</html>", _csv_for(sim_lap)]
    monkeypatch.setattr(Garage61Client, "lap_csv", lambda self, lap_id: answers.pop(0))
    with pytest.raises(Garage61Error):
        service.load_lap("abc", sim_lap.lap_time)
    assert list(tmp_path.iterdir()) == []
    assert service.load_lap("abc", sim_lap.lap_time).valid
    assert service.load_lap("abc", sim_lap.lap_time).valid and answers == []  # aus dem Zwischenspeicher

    (tmp_path / "abc.csv").write_text("LapDistPct,Sp", encoding="utf-8")  # beim Schreiben abgebrochen
    answers.append(_csv_for(sim_lap))
    assert service.load_lap("abc", sim_lap.lap_time).valid and answers == []


def test_telemetry_without_distance():
    with pytest.raises(Garage61Error, match="keine gefahrene Strecke"):
        parse_lap_csv("LapDist,Speed\n" + "0,50\n" * 50, 90.0)
