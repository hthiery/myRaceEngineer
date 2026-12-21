import json
import urllib.error
import urllib.request

import pytest

from myraceengineer.dashboard import DashboardServer


@pytest.fixture
def server(recorded_session):
    base, sid, live = recorded_session
    srv = DashboardServer(base, port=0, live_snapshot=live.snapshot)
    srv.start()
    yield srv, sid
    srv.stop()


def get(srv, path):
    with urllib.request.urlopen(srv.url.rstrip("/") + path, timeout=5) as res:
        return res.status, res.headers.get("Content-Type"), res.read()


def get_json(srv, path):
    status, _, body = get(srv, path)
    return status, json.loads(body)


def error_status(srv, path):
    with pytest.raises(urllib.error.HTTPError) as exc:
        get(srv, path)
    return exc.value.code


def test_static_files_served(server):
    srv, _ = server
    for path, ctype in [("/", "text/html"), ("/app.js", "javascript"), ("/style.css", "text/css"),
                        ("/i18n.js", "javascript")]:
        status, content_type, body = get(srv, path)
        assert status == 200 and ctype in content_type and body


def test_sessions_and_detail(server):
    srv, sid = server
    _, sessions = get_json(srv, "/api/sessions")
    assert sessions[0]["id"] == sid
    _, detail = get_json(srv, f"/api/sessions/{sid}?sectors=5")
    assert detail["sector_count"] == 5
    assert len(detail["best_sectors"]) == 5


def test_lap_channels_and_compare(server):
    srv, sid = server
    _, lap = get_json(srv, f"/api/sessions/{sid}/laps/2?points=50")
    assert len(lap["speed_kmh"]) == 50 and lap["lap_time"] > 0
    _, cmp = get_json(srv, f"/api/compare?session={sid}&a=2&b=3&points=40")
    assert len(cmp["delta"]) == 40
    assert cmp["delta"][-1] == pytest.approx(cmp["lap_time_b"] - cmp["lap_time_a"])


def test_live_endpoint(server):
    srv, _ = server
    _, live = get_json(srv, "/api/live")
    assert live["available"] is True and live["connected"] is True


def test_live_unavailable_without_session(recorded_session):
    base, _, _ = recorded_session
    srv = DashboardServer(base, port=0)
    srv.start()
    try:
        _, live = get_json(srv, "/api/live")
        assert live == {"available": False}
    finally:
        srv.stop()


def test_urls_local_only(server):
    srv, _ = server
    assert not srv.public
    assert srv.urls() == [srv.url]
    assert srv.url.startswith("http://127.0.0.1:")


def test_urls_all_interfaces(recorded_session):
    base, _, _ = recorded_session
    srv = DashboardServer(base, host="0.0.0.0", port=0)
    srv.start()
    try:
        assert srv.public
        assert srv.url.startswith("http://127.0.0.1:")
        urls = srv.urls()
        assert urls[0] == srv.url
        assert all(u.endswith(f":{srv.port}/") for u in urls)
        status, _ = get_json(srv, "/api/sessions")  # lokal weiterhin erreichbar
        assert status == 200
    finally:
        srv.stop()


def test_errors(server):
    srv, sid = server
    assert error_status(srv, "/api/sessions/gibtsnicht") == 404
    assert error_status(srv, "/api/sessions/..%2F..") == 404
    assert error_status(srv, f"/api/sessions/{sid}/laps/99") == 404
    assert error_status(srv, f"/api/sessions/{sid}/laps/1") == 422  # Out-Lap
    assert error_status(srv, f"/api/sessions/{sid}/laps/x") == 400
    assert error_status(srv, f"/api/compare?session={sid}&a=2") == 400
    assert error_status(srv, "/api/unbekannt") == 404
    assert error_status(srv, "/geheim.txt") == 404
