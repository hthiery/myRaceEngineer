import json
import time
import urllib.request

import paho.mqtt.client as mqtt
import pytest

from broker import Broker
from myraceengineer import teamlink, teams
from myraceengineer.dashboard import DashboardServer
from myraceengineer.demo import DemoRunner
from myraceengineer.engineer import RaceEngineer
from myraceengineer.friends import slug
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsError, SettingsStore, public_view, validate
from myraceengineer.stintfile import pack, stamp, unpack
from myraceengineer.teamlink import TeamLink, clean, fits
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker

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
    b = Broker()
    yield b
    b.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(teamlink, "SEND_S", 0.05)
    monkeypatch.setattr(teamlink, "PLAN_WAIT_S", 0.3)


def test_driver_sends_and_the_others_see_it(broker):
    driver, _ = link(broker, CAR, "Tim")
    waiting, store = link(broker)
    try:
        car = until(lambda: waiting.car("Tim Keller", 7, [12]))
        assert car == {"fuel": CAR["fuel"], "damage": ["repair"], "incidents": {"count": 3, "limit": 17}, "stop": None, "age": 0}
        until(lambda: driver.status()["peers"] == [{"name": "Ana", "driving": False}] and waiting.status()["peers"] == [{"name": "Tim", "driving": True}])
        assert driver.status() == {"team": "team-1", "state": "ok", "error": "", "peers": [{"name": "Ana", "driving": False}], "me": "Tim", "sending": True, "plan": {"changed": 0, "by": "", "kept": ""}} and not waiting.status()["sending"]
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


def test_team_is_shown_as_in_the_friends_list():
    store = SettingsStore(None)
    store.update({"friends": {"teams": ["LMP2", "Größe Älter! É"]}, "teams": {"active": "Größe Älter! É"}})
    tl = TeamLink(store, lambda: None, lambda: "Ana")
    assert store.get()["team"]["name"] == "groesse-aelter-e" and tl.status()["team"] == "Größe Älter! É" and slug("***") == ""
    store.update({"teams": {"active": ""}, "team": {"name": "anders"}})  # ohne Team, nur mit einem Namen für den Broker
    assert tl.status()["team"] == "anders"
    tl.close()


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
    assert odd == {"driver": "Tim", "driver_id": 0, "events": [1], "damage": ["repair"], "incidents": None, "stop": None,
                   "fuel": {"level": 10, "per_lap": None, "laps_left": None, "laps_to_go": None, "to_add": None}}
    assert clean({"driver": "Tim", "fuel": [], "damage": 4, "incidents": [], "events": {}})["fuel"] is None
    assert clean({"driver": "Tim", "damage": [[], {}]})["damage"] == []
    stop = {"state": "now", "lap": 3, "seconds": 12, "remaining": None, "tyres": {"lf": True, "rf": False}, "fuel": {"amount": 21.0, "added": 4.5, "done": False},
            "extras": {"tearoff": True}, "repair": 5, "repair_opt": 0, "repaired": False}
    assert clean({"driver": "Tim", "stop": stop})["stop"] == stop
    assert clean({"driver": "Tim", "stop": {**stop, "state": "<b>"}})["stop"] is None and clean({"driver": "Tim", "stop": [1]})["stop"] is None
    odd = clean({"driver": "Tim", "stop": {"state": "done", "lap": 3, "tyres": {"x": True, "lf": "<b>"}, "fuel": 7, "repair": "viel"}})["stop"]
    assert odd["tyres"] == {"lf": False} and odd["fuel"] is None and odd["repair"] == 0 and odd["seconds"] is None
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
        assert rt.snapshot()["team_link"]["state"] == "off"
        assert rt.snapshot()["waiting"]["car"]["age"] == 1 and rt.snapshot()["waiting"]["team"] is False
        rt.end()
    finally:
        rt.close()


def test_demo_shows_the_car_without_a_broker():
    demo = DemoRunner(SettingsStore(None), lambda v: NullSpeaker())
    assert demo.mate_car() is None


PLAN = {"enabled": True, "name": "24 h Spa", "drivers": ["Ana Beispiel", "Tim Keller"], "stops": 3, "start_time": "19:00"}


def plan_link(broker, tmp_path, name, stints=None):
    store = SettingsStore(tmp_path / name / "settings.json")
    store.update({"team": {"enabled": True, "host": "127.0.0.1", "port": broker.port, "name": "team-1"}, **({"stints": stints} if stints else {})})
    return TeamLink(store, lambda: None, lambda: name), store


def plan_of(store):
    s = store.get()["stints"]
    return s["name"], s["drivers"], s["changed_by"]


def change(store, **values):
    store.update({"stints": {**values, "changed": stamp(store.get()["stints"]), "changed_by": ""}})


def test_plan_reaches_everyone_even_later(broker, tmp_path):
    ana, a = plan_link(broker, tmp_path, "Ana", PLAN)
    tim, t = plan_link(broker, tmp_path, "Tim")
    try:
        until(lambda: plan_of(t) == ("24 h Spa", PLAN["drivers"], "Ana"))
        assert t.get()["stints"]["enabled"] and t.get()["stints"]["changed"] == a.get()["stints"]["changed"] > 0 and plan_of(a)[2] == ""
        t.update({"stints": {"enabled": False, "window_laps": 5}})  # nur für Tim
        change(t, name="6 h Imola")
        until(lambda: plan_of(a) == ("6 h Imola", PLAN["drivers"], "Tim"))
        assert a.get()["stints"]["enabled"] and a.get()["stints"]["window_laps"] == 2
        change(a, stops=4)
        until(lambda: t.get()["stints"]["stops"] == 4)
        assert not t.get()["stints"]["enabled"] and t.get()["stints"]["window_laps"] == 5
        ana.close()
        tim.close()
        zoe, z = plan_link(broker, tmp_path, "Zoe")  # niemand sonst ist da
        try:
            until(lambda: plan_of(z) == ("6 h Imola", PLAN["drivers"], "Ana"))
        finally:
            zoe.close()
        time.sleep(0.5)
        assert sum(topic.endswith("/plan") for topic, _ in broker.messages) == 3  # kein Echo
    finally:
        ana.close()
        tim.close()


def test_newcomer_does_not_replace_the_plan_of_the_team(broker, tmp_path):
    ana, a = plan_link(broker, tmp_path, "Ana", PLAN)
    until(lambda: broker.retained)
    tim, t = plan_link(broker, tmp_path, "Tim", {"drivers": ["Tim Keller"], "name": "Meiner", "changed": 10**13})
    try:
        until(lambda: plan_of(t) == ("24 h Spa", PLAN["drivers"], "Ana"))
        assert tim.status()["plan"]["kept"] == "stintplan.vorher.json"
        kept = unpack((tmp_path / "Tim" / "stintplan.vorher.json").read_text(encoding="utf-8"), t.get())
        assert kept["name"] == "Meiner" and kept["drivers"] == ["Tim Keller"]
        time.sleep(0.5)
        assert plan_of(a) == ("24 h Spa", PLAN["drivers"], "") and ana.status()["plan"]["kept"] == ""
    finally:
        ana.close()
        tim.close()


def test_plan_moves_along_to_another_team(broker, tmp_path):
    ana, a = plan_link(broker, tmp_path, "Ana", PLAN)
    try:
        until(lambda: "myraceengineer/1/team-1/plan" in broker.retained)
        a.update({"team": {"name": "gt3-team"}})
        until(lambda: "myraceengineer/1/gt3-team/plan" in broker.retained)  # dort gab es noch keinen
        change(a, name="6 h Imola")
        until(lambda: b"6 h Imola" in broker.retained["myraceengineer/1/gt3-team/plan"])
        a.update({"team": {"name": "team-1"}})
        until(lambda: plan_of(a) == ("24 h Spa", PLAN["drivers"], ""))  # zurück: dort gilt der Plan des Teams
        assert b"24 h Spa" in broker.retained["myraceengineer/1/team-1/plan"]
    finally:
        ana.close()


def test_change_made_offline_arrives_after_reconnecting(broker, tmp_path):
    ana, a = plan_link(broker, tmp_path, "Ana", PLAN)
    tim, t = plan_link(broker, tmp_path, "Tim")
    try:
        until(lambda: plan_of(t)[0] == "24 h Spa")
        tim.close()
        change(t, name="Unterwegs geändert")
        tim = TeamLink(t, lambda: None, lambda: "Tim")
        until(lambda: plan_of(a)[0] == "Unterwegs geändert")
        assert plan_of(t) == ("Unterwegs geändert", PLAN["drivers"], "")
    finally:
        ana.close()
        tim.close()


@pytest.mark.parametrize("data", [{}, {"changed": 5}, {"changed": -1, "plan": pack(validate({"stints": PLAN})["stints"])}, {"changed": True},
                                  {"changed": 5, "plan": {**pack(validate({"stints": PLAN})["stints"]), "version": 99}}, {"changed": 5, "plan": [1]}])
def test_unusable_plans_change_nothing(data):
    store = SettingsStore(None)
    tl = TeamLink(store, lambda: None, lambda: "Ana")
    before = store.get()
    try:
        tl._take_plan(data)
    except SettingsError:
        pass
    assert store.get() == before
    tl.close()


def test_start_time_follows_the_time_zone(monkeypatch):
    assert teamlink._shifted("23:30", 60) == "00:30" and teamlink._shifted("00:30", -60) == "23:30" and teamlink._shifted("", 60) == ""
    store = SettingsStore(None)
    tl = TeamLink(store, lambda: None, lambda: "Ana")
    monkeypatch.setattr(teamlink, "_utc_offset", lambda: 0)
    tl._take_plan({"changed": 5, "by": "Tim", "utc_offset": 60, "plan": pack(validate({"stints": PLAN})["stints"])})
    assert store.get()["stints"]["start_time"] == "18:00"
    tl.close()


def test_only_a_changed_plan_gets_a_new_time(tmp_path):
    store = SettingsStore(None)
    server = DashboardServer(tmp_path, port=0, settings=store)
    server.start()

    def put(stints):
        request = urllib.request.Request(server.url + "api/settings", json.dumps({"stints": stints}).encode(), {"Content-Type": "application/json"}, method="PUT")
        return json.load(urllib.request.urlopen(request, timeout=5))["settings"]["stints"]
    try:
        first = put(PLAN)
        assert first["changed"] > 0 and first["name"] == "24 h Spa"
        store.update({"stints": {"changed_by": "Tim"}})
        assert put({"window_laps": 4, "enabled": False})["changed"] == first["changed"] == put(PLAN)["changed"]
        again = put({"name": "Neu"})
        assert again["changed"] > first["changed"] and again["changed_by"] == ""
    finally:
        server.stop()


def test_messages_reach_whoever_they_are_for(broker):
    heard = {"Tim": [], "Ana": []}
    links = {}
    for name, own in (("Tim", CAR), ("Ana", None)):
        store = SettingsStore(None)
        store.update({"team": {"enabled": True, "host": "127.0.0.1", "port": broker.port, "name": "team-1"}})
        links[name] = TeamLink(store, lambda own=own: own, lambda name=name: name,
                               lambda *m, name=name: heard[name].append(m) or ("spoken" if m[3] else "shown"))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.connect("127.0.0.1", broker.port)
    client.loop_start()
    base = "myraceengineer/1/team-1"

    def say(msg, to, **more):
        client.publish(f"{base}/say", json.dumps({"id": "handy", "msg": msg, "name": "Timmi", "to": to, **more}))

    def got():
        return [(d["msg"], d["name"], d["result"]) for topic, c in list(broker.messages) if topic == f"{base}/got" for d in [json.loads(c)]]
    try:
        until(lambda: all(x.status()["state"] == "ok" for x in links.values()))
        say("1", "driver", hint="box", text="Box this lap")
        until(lambda: got() == [("1", "Tim", "spoken")])
        assert heard == {"Tim": [("Timmi", "Box this lap", "box", True)], "Ana": []}
        say("1", "driver", hint="box")  # dieselbe noch einmal
        say("2", [links["Ana"]._id], text="Du bist gleich dran", hint="gibt es nicht")
        until(lambda: ("2", "Ana", "shown") in got())
        assert heard["Ana"] == [("Timmi", "Du bist gleich dran", "", False)] and len(heard["Tim"]) == 1
        say("3", "all", text="Gut gemacht")
        until(lambda: {("3", "Tim", "spoken"), ("3", "Ana", "shown")} <= set(got()))
    finally:
        client.loop_stop()
        client.disconnect()
        for x in links.values():
            x.close()


@pytest.mark.parametrize("bad", [{}, {"to": "all"}, {"to": "all", "text": "\n\u200d"}, {"to": "all", "hint": ["box"]}, {"to": "driver", "text": "x"},
                                 {"to": ["andere"], "text": "x"}, {"to": 5, "text": "x"}, {"to": "all", "text": "x", "msg": ""}])
def test_unusable_messages(bad):
    assert teamlink.message_for({"msg": "1", **bad}, "ich", False) is None


def test_long_messages_are_cut():
    assert len(teamlink.message_for({"msg": "1", "to": ["ich"], "text": "x" * 999}, "ich", False)[2]) == teamlink.MAX_TEXT
    assert teamlink.message_for({"msg": "1", "to": "all", "text": " Gut\n gemacht "}, "ich", False)[2] == "Gut gemacht"


@pytest.mark.parametrize("lang,text", [("de", "Timmi: Box diese Runde."), ("en", "Timmi: Box this lap.")])
def test_driver_hears_the_message(lang, text):
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=lang)
    assert engineer.on_team("Timmi [GT3]", "egal", "box", True) == "spoken" and said == [text]
    assert engineer.on_team("Timmi", "Super Runde", "", False) == "shown" and len(said) == 1  # wer wartet, liest sie nur
    assert [h["text"] for h in engineer.history] == [text, "Timmi: Super Runde."]
    engineer.quiet = True
    assert engineer.on_team("", "Regen!", "", True) == "spoken" and said[-1] == "Team: Regen!"  # auch bei Funkstille
    engineer.configure(callouts=["laps"])
    assert engineer.on_team("Timmi", "", "push", True) == "shown" and len(said) == 2
    assert RaceEngineer(NullSpeaker(), lang=lang).on_team("Timmi", "", "push", True) == "shown"  # ohne Stimme


def test_without_a_session_messages_are_on_the_start_page(tmp_path, monkeypatch):
    store = SettingsStore(None)
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(store, tmp_path / "g"), tmp_path / "s", tmp_path / "v", record=False)
    try:
        assert rt.snapshot()["team_messages"] == []
        for n in range(4):
            assert rt._on_team("Timmi", f"Hallo {n}", "", False) == "shown"
        assert [m["text"] for m in rt.snapshot()["team_messages"]] == ["Timmi: Hallo 3.", "Timmi: Hallo 2.", "Timmi: Hallo 1."]
        store.update({"voice": {"lang": "en"}})
        rt._on_team("Timmi", "Box diese Runde", "box", False)
        assert rt.snapshot()["team_messages"][0]["text"] == "Timmi: Box this lap."
        monkeypatch.setattr("myraceengineer.runtime.MESSAGE_S", 0)
        assert rt.snapshot()["team_messages"] == []
    finally:
        rt.close()


def test_every_team_shares_its_own_plan(broker):
    def published(team):
        return json.loads(broker.retained.get(f"myraceengineer/1/{team}/plan", b"{}")).get("plan", {}).get("stints", {}).get("drivers")

    store = SettingsStore(None)
    store.update(teams.edit({"friends": {"teams": ["GT3", "LMP2"]}, "team": {"enabled": True, "host": "127.0.0.1", "port": broker.port},
                             "teams": {"active": "GT3", "plans": {"GT3": {"drivers": ["Ana Beispiel"]}, "LMP2": {"drivers": ["Tim Keller"]}}}}, store.get()))
    tl = TeamLink(store, lambda: None, lambda: "Ana")
    try:
        until(lambda: published("gt3") == ["Ana Beispiel"])
        store.update(teams.edit({"teams": {"active": "LMP2"}}, store.get()))
        until(lambda: published("lmp2") == ["Tim Keller"])
        store.update(teams.edit({"teams": {"active": "GT3"}}, store.get()))
        until(lambda: tl.status()["state"] == "ok")
        time.sleep(0.5)  # länger als PLAN_WAIT_S
        s = store.get()
        assert published("gt3") == s["stints"]["drivers"] == ["Ana Beispiel"] and s["teams"]["plans"]["LMP2"]["drivers"] == ["Tim Keller"]
        assert tl.status()["plan"]["kept"] == ""
    finally:
        tl.close()
