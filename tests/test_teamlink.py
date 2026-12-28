import json
import time

import pytest

from broker import Broker
from myraceengineer import teamlink
from myraceengineer.demo import DemoRunner
from myraceengineer.settings import SettingsError, SettingsStore, public_view, validate
from myraceengineer.teamlink import TeamLink, clean, fits
from myraceengineer.voice.speaker import NullSpeaker

CAR = {"driver": "Tim Keller", "driver_id": 7, "events": [11, 12], "damage": ["repair"], "incidents": {"count": 3, "limit": 17},
       "fuel": {"level": 32.3, "per_lap": 2.58, "laps_left": 12.5, "laps_to_go": 20.1, "to_add": 19.4}}


def until(check, timeout=8.0):
    end = time.monotonic() + timeout
    while not (result := check()):
        assert time.monotonic() < end, "nicht rechtzeitig"
        time.sleep(0.02)
    return result


def link(broker, own=None, name="Ana", **cfg):
    store = SettingsStore(None)
    store.update({"team": {"enabled": True, "host": "127.0.0.1", "port": broker.port, "name": "Team-1", **cfg}})
    return TeamLink(store, lambda: own, lambda: name), store


@pytest.fixture
def broker():
    pytest.importorskip("paho.mqtt.client")
    b = Broker()
    yield b
    b.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(teamlink, "SEND_S", 0.05)


def test_driver_sends_and_the_others_see_it(broker):
    driver, _ = link(broker, CAR, "Tim")
    waiting, store = link(broker)
    try:
        car = until(lambda: waiting.car("Tim Keller", 7, [12]))
        assert car == {"fuel": CAR["fuel"], "damage": ["repair"], "incidents": {"count": 3, "limit": 17}, "age": 0}
        until(lambda: driver.status()["peers"] == [{"name": "Ana", "driving": False}] and waiting.status()["peers"] == [{"name": "Tim", "driving": True}])
        assert driver.status() == {"state": "ok", "error": "", "peers": [{"name": "Ana", "driving": False}], "me": "Tim", "sending": True} and not waiting.status()["sending"]
        assert waiting.car("Ingo R", 8, [12]) is None and waiting.car("Tim Keller", 7, [99]) is None  # anderer Fahrer, anderes Rennen
        assert driver.car("Tim Keller", 7, []) is None  # die eigenen Daten zählen nicht
        assert {topic for topic, _ in broker.messages} == {"myraceengineer/1/team-1/car", "myraceengineer/1/team-1/here"}
        store.update({"team": {"enabled": False}})
        assert waiting.status()["state"] == "off" and waiting.car("Tim Keller", 7, [12]) is None
    finally:
        driver.close()
        waiting.close()


def test_other_teams_do_not_mix(broker):
    driver, _ = link(broker, CAR, name="Tim")
    other = SettingsStore(None)
    other.update({"team": {"enabled": True, "host": "127.0.0.1", "port": broker.port, "name": "team-2"}})
    stranger = TeamLink(other, lambda: None, lambda: "Fremd")
    try:
        until(lambda: driver.status()["sending"] and stranger.status()["state"] == "ok")
        time.sleep(0.3)
        assert stranger.car("Tim Keller", 7, []) is None and stranger.status()["peers"] == [] == driver.status()["peers"]
    finally:
        driver.close()
        stranger.close()


def test_connection_comes_back(broker, monkeypatch):
    a, _ = link(broker, CAR)
    try:
        until(lambda: a.status()["sending"])
        broker.drop()
        until(lambda: len(broker.logins) >= 2 and a.status()["state"] == "ok")
    finally:
        a.close()


def test_whoever_leaves_disappears_at_once(broker):
    a, _ = link(broker)
    b, _ = link(broker, name="Tim")
    c, _ = link(broker, name="Zoe")
    names = lambda: [p["name"] for p in a.status()["peers"]]  # noqa: E731
    try:
        until(lambda: names() == ["Tim", "Zoe"])
        b.close()  # beendet
        until(lambda: names() == ["Zoe"], 3)
        c._client.reconnect_delay_set(60, 60)
        c._client.socket().shutdown(2)  # abgerissen: das meldet der Broker
        until(lambda: names() == [], 3)
    finally:
        for x in (a, b, c):
            x.close()


def test_password():
    pytest.importorskip("paho.mqtt.client")
    b = Broker(password="richtig")
    a, store = link(b, user="tim", password="falsch")
    try:
        until(lambda: a.status()["state"] == "denied")
        store.update({"team": {"password": "richtig"}})
        until(lambda: a.status()["state"] == "ok")
        assert b.logins[-1][-2:] == ["tim", "richtig"]
    finally:
        a.close()
        b.close()


def test_user_without_the_right_to_read():
    pytest.importorskip("paho.mqtt.client")
    b = Broker(readable=False)
    a, _ = link(b)
    try:
        until(lambda: a.status()["state"] == "no_rights")
    finally:
        a.close()
        b.close()


def test_states_without_a_broker(broker, monkeypatch):
    broker.close()
    a, store = link(broker)
    try:
        until(lambda: a.status()["state"] == "error")
        assert a.status()["error"] in ("refused", "network")
        store.update({"team": {"name": ""}})
        assert a.status()["state"] == "setup"
        monkeypatch.setattr(teamlink, "installed", lambda: False)
        store.update({"team": {"port": 1}})
        assert a.status()["state"] == "no_package"
    finally:
        a.close()


def test_stale_data_disappears(broker, monkeypatch):
    a, _ = link(broker)
    try:
        a._car = clean(CAR), time.monotonic() - 30
        assert a.car("Tim Keller", 7, [])["age"] == 30
        a._car = clean(CAR), time.monotonic() - teamlink.LOST_S - 1
        assert a.car("Tim Keller", 7, []) is None
    finally:
        a.close()


@pytest.mark.parametrize("bad", [{}, {"driver": 5}, {"driver": "a\nb"}, {"driver_id": True}, {"driver_id": -1}])
def test_without_a_driver_it_is_useless(bad):
    assert clean(bad) is None


def test_foreign_values_are_cleaned():
    odd = clean({"driver": "Tim", "events": [1, "x", None, True, -4], "damage": ["repair", "<b>", 3], "extra": 1,
                 "fuel": {"level": 10, "per_lap": float("nan"), "laps_left": "viel", "to_add": -3, "html": "<b>"}, "incidents": {"count": "4"}})
    assert odd == {"driver": "Tim", "driver_id": 0, "events": [1], "damage": ["repair"], "incidents": None,
                   "fuel": {"level": 10, "per_lap": None, "laps_left": None, "laps_to_go": None, "to_add": None}}
    assert clean({"driver": "Tim", "fuel": [], "damage": 4, "incidents": [], "events": {}})["fuel"] is None
    assert clean({"driver": "Tim", "damage": [[], {}]})["damage"] == []
    for payload in (b"\xff", b"[]", b"[" * 4000, b'{"a":"' + b"x" * 5000 + b'"}'):
        assert teamlink._parse(payload) == {}


def test_fits():
    car = clean(CAR)
    assert fits(car, "egal", 7, []) and not fits(car, "Tim Keller", 8, []) and fits(car, " tim  KELLER", None, [11]) and not fits(car, None, None, [])


def test_settings():
    def team(**cfg):
        return validate({"team": cfg})["team"]
    assert team(host=" mqtts://ABC.emqxsl.com:8884/ ")["host"] == "abc.emqxsl.com" and team(host="a.de:1884")["port"] == 1884
    assert team(host="abc123.s1.eu.hivemq.cloud:8883")["host"] == "abc123.s1.eu.hivemq.cloud"
    assert team(name=" Mein-Team_1 ")["name"] == "mein-team_1" and team()["enabled"] is False
    for bad in ({"host": "a b"}, {"host": "a/b"}, {"host": 3}, {"port": 0}, {"name": "a/b"}, {"name": "#"}, {"name": "Müller"}, {"user": 1}, {"password": "a\n"}):
        with pytest.raises(SettingsError):
            team(**bad)
    view = public_view(validate({"team": {"password": "geheim1234"}}))["team"]
    assert view["password"] == "" and view["password_set"] and view["password_hint"] == ""


def test_encrypted_except_on_this_computer(monkeypatch):
    mqtt = pytest.importorskip("paho.mqtt.client")
    used = []
    monkeypatch.setattr(mqtt.Client, "tls_set_context", lambda self, context: used.append(context.check_hostname))
    monkeypatch.setattr(mqtt.Client, "connect_async", lambda self, *a, **k: None)
    monkeypatch.setattr(mqtt.Client, "loop_start", lambda self: None)
    for host, expected in (("localhost", []), ("broker.example", [True])):
        store = SettingsStore(None)
        store.update({"team": {"enabled": True, "host": host, "name": "t"}})
        TeamLink(store, lambda: None, lambda: "").close()
        assert used == expected


def test_live_session_provides_the_data(tmp_path):
    from myraceengineer.garage61 import Garage61Service
    from myraceengineer.runtime import Runtime
    from myraceengineer.telemetry.simulated import SimulatedSource
    store = SettingsStore(None)
    store.update({"profile": {"name": "Ingo R", "iracing_id": 5}, "voice": {"enabled": False}})
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(store, tmp_path / "g61"), tmp_path / "s", tmp_path / "v", record=False)
    try:
        assert rt._team_data() is None
        source = SimulatedSource(laps=3, realtime=False, seed=1)
        rt.begin(source)
        for _ in rt.feed(source):
            pass
        data = rt._team_data()
        assert data["driver"] == "Ingo R" and data["driver_id"] == 5 and data["damage"] == [] and data["fuel"]["per_lap"] > 1
        assert clean(json.loads(json.dumps(data)))["fuel"] == data["fuel"]
        rt._live[0].last_seen -= 10  # ausgestiegen
        assert rt._team_data() is None
        rt.team.car = lambda *who: {"fuel": None, "damage": [], "incidents": None, "age": 1}
        rt._live[0].teammate.view = {"driver": "Tim Keller", "driver_id": 7}
        assert rt.snapshot()["waiting"]["car"]["age"] == 1 and rt.snapshot()["waiting"]["team"] is False
        rt.end()
    finally:
        rt.close()


def test_demo_shows_the_car_without_a_broker():
    demo = DemoRunner(SettingsStore(None), lambda v: NullSpeaker())
    assert demo.mate_car() is None
