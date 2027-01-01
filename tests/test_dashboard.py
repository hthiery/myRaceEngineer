import json
import re
import socket
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

import pytest

from myraceengineer.dashboard import DashboardServer, api
from myraceengineer.webserver import WebServer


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
                        ("/i18n.js", "javascript"), ("/sw.js", "javascript"), ("/icons.svg", "image/svg+xml"),
                        ("/favicon.svg", "image/svg+xml"), ("/tray.svg", "image/svg+xml"),
                        ("/barlow-400.woff2", "font/woff2"), ("/barlow-condensed-700.woff2", "font/woff2")]:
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


def read_events(res, count):
    events = []
    while len(events) < count:
        line = res.readline().decode("utf-8").strip()
        if line.startswith("event: "):
            events.append((line[7:], json.loads(res.readline().decode("utf-8")[6:])))
    return events


def test_live_stream_sends_state_then_only_changes(recorded_session):
    base, _, live = recorded_session
    speed = iter(range(1000))
    srv = DashboardServer(base, port=0, live_snapshot=live.snapshot,
                          live_fast=lambda: {**live.fast_snapshot(), "speed_kmh": next(speed)})
    srv.start()
    try:
        with urllib.request.urlopen(srv.url + "api/live/stream", timeout=5) as res:
            assert res.headers["Content-Type"].startswith("text/event-stream")
            events = read_events(res, 12)
        assert events[0][0] == "state" and events[0][1]["available"] is True
        assert {name for name, _ in events[1:]} == {"fast"}  # Zustand unverändert: nicht noch einmal
        assert [e["speed_kmh"] for _, e in events[1:]] == list(range(11))
        full = live.snapshot()
        assert all(full[k] == v for k, v in live.fast_snapshot().items())
    finally:
        srv.stop()


def test_live_stream_ends_with_server(recorded_session):
    srv = DashboardServer(recorded_session[0], port=0)
    events = srv.live_events()
    assert '"available": false' in next(events)
    srv._stopping.set()
    assert list(events) == []
    srv.httpd.server_close()


def test_taken_port_is_refused(tmp_path):
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # wie jeder Webserver von Python
        other.bind(("127.0.0.1", 0))
        other.listen()
        with pytest.raises(OSError):
            DashboardServer(tmp_path, port=other.getsockname()[1])


def test_api_table_and_its_description_match():
    """Jede Adresse steht in der Liste am Anfang von api.py, und die Liste nennt keine, die es nicht gibt."""
    listed, path = set(), ""
    for line in api.__doc__.splitlines():
        if found := re.match(r"  (GET|PUT|POST) +/api/([^\s?\[]+)", line):
            path = re.sub(r"<\w+>", "*", found[2])
            listed.add((found[1], path))
        if more := re.search(r"\bPOST (?:\{|fragt|verbindet)", line):
            assert more and path
            listed.add(("POST", path))
    assert listed - {("GET", "live/stream")} == set(api.ROUTES)


@pytest.mark.parametrize("method, path, status", [
    ("GET", "/api/sessions/a/laps", 404), ("GET", "/api/sessions/*/laps/x", 400), ("GET", "/api", 404), ("GET", "/api/briefing", 404),
    ("PUT", "/api/demo", 405), ("POST", "/api/settings", 405), ("POST", "/api/sessions", 404), ("POST", "/api/update", 404)])
def test_unknown_addresses_and_methods(tmp_path, method, path, status):
    srv = DashboardServer(tmp_path, port=0)
    try:
        with pytest.raises(api.ApiError) as exc:
            srv.handle_api(method, path, {}, {})
        assert exc.value.status == status
    finally:
        srv.httpd.server_close()


def test_an_unexpected_error_still_gets_an_answer(tmp_path, monkeypatch, capsys):
    """Ohne Antwort meldet die Seite, die Anwendung laufe nicht."""
    def broken(srv, req):
        raise OSError("Platte voll")
    monkeypatch.setitem(api.ROUTES, ("GET", "sessions"), broken)
    srv = DashboardServer(tmp_path, port=0)
    try:
        with pytest.raises(api.ApiError, match="Platte voll") as exc:
            srv.handle_api("GET", "/api/sessions", {})
        assert exc.value.status == 500 and "broken" in capsys.readouterr().err
    finally:
        srv.httpd.server_close()


def test_many_connections_at_once_are_not_refused():
    """Wie beim Laden der Seite: Der Server kommt noch nicht dazu, sie anzunehmen."""
    with WebServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as srv:
        waiting = [socket.create_connection(srv.server_address[:2], timeout=5) for _ in range(40)]
        for s in waiting:
            s.close()
