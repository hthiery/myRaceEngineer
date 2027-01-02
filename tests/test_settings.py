import json
import socket
import urllib.error
import urllib.request

import pytest

from myraceengineer import settings as settings_module
from myraceengineer.controller import LiveController
from myraceengineer.dashboard import DashboardServer
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, callouts_for, public_view, validate
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker


# --- Modell -------------------------------------------------------------------------

def test_validate_defaults_and_partial():
    full = validate({})
    assert full == DEFAULTS
    changed = validate({"voice": {"rate": 3}}, full)
    assert changed["voice"]["rate"] == 3 and changed["voice"]["lang"] == "de"


@pytest.mark.parametrize("bad", [
    {"voice": {"volume": float("inf")}},
    {"voice": {"rate": 99}},
    {"voice": {"lang": "fr"}},
    {"callouts": {"training": ["sectors", "jokes"]}},
    {"voice": {"name": "Hedda'; rm"}},
    {"voice": {"driver": "Max\nBox"}},
    {"voice": {"driver": "x" * 31}},
    {"voice": {"driver": 7}},
    {"engineer": {"sectors": 0}},
    {"garage61": {"reference": "fastest"}},
    {"garage61": {"token": "has space"}},
    {"unknown": {}},
    {"voice": {"pitch": 1}},
    {"engineer": {"corner_timing": "during"}},
    {"engineer": {"corner_tips": 9}},
    {"engineer": {"brake_cue": "horn"}},
    {"engineer": {"brake_lead": 5}},
    {"engineer": {"brake_feedback": "ja"}},
    {"engineer": {"gear_feedback": 1}},
    {"engineer": {"corner_names": "an"}},
    {"garage61": {"drivers": "team"}},
    {"garage61": {"team": "../x"}},
    {"garage61": {"lap_id": "abc"}},
])
def test_validate_rejects(bad):
    with pytest.raises(SettingsError):
        validate(bad)


def test_public_view_masks_token():
    data = validate({"garage61": {"token": "abcdefgh12345678"}})
    view = public_view(data)
    assert view["garage61"]["token"] == ""
    assert view["garage61"]["token_set"] is True
    assert view["garage61"]["token_hint"] == "…5678"
    # Zurückgesendete Anzeige-Felder stören nicht und löschen den Token nicht
    again = validate({"garage61": {k: v for k, v in view["garage61"].items() if k != "token"}}, data)
    assert again["garage61"]["token"] == "abcdefgh12345678"


def test_store_persists_and_notifies(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    seen = []
    store.subscribe(lambda old, new: seen.append((old["engineer"]["sectors"], new["engineer"]["sectors"])))
    store.update({"engineer": {"sectors": 5}})
    assert seen == [(3, 5)]
    assert json.loads(path.read_text(encoding="utf-8"))["engineer"]["sectors"] == 5
    assert SettingsStore(path).get()["engineer"]["sectors"] == 5
    store.update({"engineer": {"sectors": 7}}, persist=False)
    assert SettingsStore(path).get()["engineer"]["sectors"] == 5


def test_store_ignores_broken_file(tmp_path, capsys):
    path = tmp_path / "settings.json"
    path.write_text("{kaputt", encoding="utf-8")
    assert SettingsStore(path).get() == DEFAULTS
    assert "Standardwerte" in capsys.readouterr().out


# --- Übernahme in die laufende Session -----------------------------------------------

def _run_laps(live, laps=3, seed=5):
    src = SimulatedSource(laps=laps, realtime=False, seed=seed)
    for s in src.samples():
        live.process(s)
    return src


def test_controller_applies_voice_and_sectors(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    spoken = []
    store.update({"voice": {"enabled": False}})
    factory_calls = []

    def factory(v):
        factory_calls.append(dict(v))
        return CallbackSpeaker(lambda text, prio: spoken.append(text))

    info = SimulatedSource().session_info()
    engineer = RaceEngineer(NullSpeaker(), sectors=3)
    live = LiveSession(info=info, sectors=3, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, factory)
    ctl.start()
    assert isinstance(ctl.speaker, NullSpeaker) and factory_calls == []

    _run_laps(live)
    assert spoken == []
    assert len(live.snapshot()["best_sectors"]) == 3

    store.update({"voice": {"enabled": True, "lang": "en"}, "engineer": {"sectors": 5}})
    assert factory_calls[-1]["lang"] == "en"
    assert engineer.speaker is ctl.speaker and engineer.lang == "en"
    snap = live.snapshot()
    assert snap["sector_count"] == 5 and len(snap["best_sectors"]) == 5
    assert all(len(l["sectors"]) == 5 for l in snap["laps"] if l["valid"])

    engineer.greet()
    assert len(spoken) == 1

    store.update({"voice": {"enabled": False}})
    assert isinstance(engineer.speaker, NullSpeaker)


def test_controller_reference_without_token(tmp_path):
    store = SettingsStore(None)
    info = SimulatedSource().session_info()
    engineer = RaceEngineer(NullSpeaker())
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info, lambda v: NullSpeaker(), garage61=None)
    ctl.start()
    store.update({"garage61": {"reference": "garage61"}})
    assert ctl.reference_status["state"] == "error"
    assert live.external is None


def test_external_reference_drives_delta():
    src = SimulatedSource(laps=2, realtime=False, seed=3)
    live = LiveSession(info=src.session_info())
    for s in src.samples():
        live.process(s)
    own_best = live.best
    other = LiveSession(info=src.session_info())
    other.set_external_reference(own_best.lap, {"driver": "Ghost"})
    assert other.snapshot()["reference"]["source"] == "garage61"
    for s in SimulatedSource(laps=1, realtime=False, seed=4).samples():
        other.process(s)
    snap = other.snapshot()
    assert snap["reference"]["source"] == "garage61" and snap["reference"]["driver"] == "Ghost"
    assert snap["delta"] is not None
    other.set_external_reference(None)
    assert other.snapshot()["reference"]["source"] == "own"


# --- API ------------------------------------------------------------------------------

@pytest.fixture
def api(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    said = []
    srv = DashboardServer(tmp_path, port=0, settings=store, voices=lambda: [{"name": "Test", "culture": "de-DE"}],
                          voice_test=lambda text: said.append(text))
    srv.start()
    yield srv, store, said
    srv.stop()


def request(srv, method, path, payload=None, headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(srv.url.rstrip("/") + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, json.loads(res.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_api_get_and_put_settings(api):
    srv, store, _ = api
    status, body = request(srv, "GET", "/api/settings")
    assert status == 200 and body["settings"]["voice"]["enabled"] is True and body["live"] is False
    status, body = request(srv, "PUT", "/api/settings", {"voice": {"enabled": False}, "garage61": {"token": "secret-token-1234"}})
    assert status == 200
    assert body["settings"]["voice"]["enabled"] is False
    assert body["settings"]["garage61"]["token"] == "" and body["settings"]["garage61"]["token_set"]
    assert "secret-token-1234" not in json.dumps(body)
    assert store.get()["garage61"]["token"] == "secret-token-1234"


def test_api_put_rejects_invalid(api):
    srv, store, _ = api
    status, body = request(srv, "PUT", "/api/settings", {"voice": {"rate": 50}})
    assert status == 400 and "rate" in body["error"]
    assert store.get()["voice"]["rate"] == 1


def test_api_put_blocks_foreign_origin_and_non_json(api):
    srv, store, _ = api
    status, _ = request(srv, "PUT", "/api/settings", {"voice": {"enabled": False}},
                        headers={"Origin": "http://evil.example"})
    assert status == 403
    status, _ = request(srv, "PUT", "/api/settings", {"voice": {"enabled": False}},
                        headers={"Content-Type": "text/plain"})
    assert status == 415
    assert store.get()["voice"]["enabled"] is True
    host = srv.url.split("//")[1].rstrip("/")
    status, _ = request(srv, "PUT", "/api/settings", {"voice": {"enabled": False}},
                        headers={"Origin": f"http://{host}"})
    assert status == 200


@pytest.mark.parametrize("path, header, status", [
    ("/api/settings", "Origin: http://evil.example", 403), ("/api/settings", "Content-Type: text/plain", 415), ("/woanders", "X: 1", 404)])
def test_refused_request_is_read_to_the_end(api, path, header, status):
    """Antwortet der Server vorher und schließt, bricht Windows die Verbindung ab."""
    srv, _, _ = api
    host = srv.url.split("//")[1].rstrip("/")
    with socket.create_connection(host.split(":"), timeout=5) as conn:
        conn.sendall(f"PUT {path} HTTP/1.1\r\nHost: {host}\r\nContent-Length: 2\r\n{header}\r\n\r\n{{".encode())
        conn.settimeout(0.2)
        with pytest.raises(TimeoutError):
            conn.recv(1)
        conn.settimeout(5)
        conn.sendall(b"}")
        assert conn.recv(100).split()[1] == str(status).encode()


def test_api_voices_and_voice_test(api):
    srv, _, said = api
    assert request(srv, "GET", "/api/voices") == (200, [{"name": "Test", "culture": "de-DE"}])
    status, _ = request(srv, "POST", "/api/voice-test", {"text": "Hallo"})
    assert status == 200 and said == ["Hallo"]
    status, _ = request(srv, "POST", "/api/voice-test", {"text": "x" * 500})
    assert status == 400


def test_fixed_lap_and_reset():
    data = validate({"garage61": {"lap_id": "abc", "lap_time": 88.5, "lap_driver": "Ana", "lap_car": 7,
                                  "lap_track": 42, "drivers": "team", "team": "my-team"}})
    assert data["garage61"]["lap_id"] == "abc" and data["garage61"]["team"] == "my-team"
    reset = validate({"garage61": {"lap_id": ""}}, data)
    assert reset["garage61"]["lap_time"] == 0 and reset["garage61"]["lap_driver"] == ""


# --- Modus Training / Rennen ---------------------------------------------------------

from myraceengineer.settings import effective_mode  # noqa: E402


@pytest.mark.parametrize("session, without, with_coaching", [
    ("Race", "race", "race"),
    ("Heat Race", "race", "race"),
    ("Lone Qualify", "qualifying", "qualifying"),
    ("Open Qualify", "qualifying", "qualifying"),
    ("Practice", "training", "coaching"),
    ("Offline Testing", "training", "coaching"),
    (None, "training", "coaching"),
])
def test_effective_mode(session, without, with_coaching):
    assert effective_mode(session) == without and effective_mode(session, coaching=True) == with_coaching


def test_mode_validation():
    assert validate({"callouts": {"race": ["laps", "sectors", "laps"]}})["callouts"]["race"] == ["sectors", "laps"]
    # Ältere Einstellungen mit Kurven-Tipps im Training bleiben lesbar
    assert validate({"callouts": {"training": ["laps", "corners"]}})["callouts"]["training"] == ["laps"]
    assert validate({"callouts": {"race": ["fuel", "corners"]}})["callouts"]["race"] == ["fuel"]  # nur noch auf Knopfdruck
    assert validate({"callouts": {"coaching": ["fuel", "corners"]}})["callouts"]["coaching"] == ["fuel"]
    for bad in ({"mode": {"coaching": "quatsch"}}, {"mode": {"active": "race"}}, {"callouts": {"coaching": ["quatsch"]}}, {"callouts": {"qualifying": "laps"}}, {"callouts": {"quatsch": []}}):
        with pytest.raises(SettingsError):
            validate(bad)


def test_master_switch_mutes_a_kind_in_every_mode_and_keeps_the_choice(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    chosen = store.get()["callouts"]
    store.update({"engineer": {"muted": ["laps", "corners", "laps"]}})
    again = SettingsStore(path).get()
    assert again["engineer"]["muted"] == ["laps", "corners"] and again["callouts"] == chosen
    for mode in chosen:
        assert not {"laps", "corners"} & set(callouts_for(mode, again)) and "flags" in callouts_for(mode, again)
    store.update({"engineer": {"muted": []}})
    assert "laps" in callouts_for("race", store.get()) and "corners" in callouts_for("coaching", store.get())
    for bad in ("laps", ["quatsch"], [["laps"]]):
        with pytest.raises(SettingsError):
            validate({"engineer": {"muted": bad}})


def test_master_switch_reaches_the_running_engineer():
    from myraceengineer.controller import LiveController
    from myraceengineer.feed import make_engineer
    from myraceengineer.live import LiveSession
    from myraceengineer.telemetry.models import SessionInfo
    from myraceengineer.voice.speaker import NullSpeaker

    store, info = SettingsStore(None), SessionInfo("Teststrecke", "Testauto")
    engineer = make_engineer(store.get(), info)
    ctl = LiveController(store, LiveSession(info=info, engineer=engineer), engineer, info, lambda *a, **kw: NullSpeaker())
    ctl.start()
    assert "spotter" in engineer.callouts
    store.update({"engineer": {"muted": ["spotter"]}})
    assert "spotter" not in engineer.callouts and "laps" in engineer.callouts
    ctl.close()


def test_qualifying_has_its_own_callouts_and_starts_with_those_from_practice(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"voice": {"callouts": ["laps", "gaps"]}, "mode": {"callouts_version": 8}}), encoding="utf-8")
    store = SettingsStore(path)
    assert callouts_for("qualifying", store.get()) == ["laps", "gaps", "asetek", "session", "team"]  # galt dort bisher
    store.update({"callouts": {"qualifying": ["laps", "corners"]}})
    assert callouts_for("qualifying", store.get()) == ["laps"] and callouts_for("training", store.get()) == ["laps", "gaps", "asetek", "session", "team", "setup"]
    assert callouts_for("qualifying", SettingsStore(path).get()) == ["laps"]


def test_auto_follows_the_weekend(tmp_path):
    store, spoken, info = SettingsStore(None), [], SimulatedSource().session_info()
    store.update({"voice": {"enabled": True}})
    engineer = RaceEngineer(NullSpeaker())
    ctl = LiveController(store, LiveSession(info=info, engineer=engineer), engineer, info,
                         lambda v: CallbackSpeaker(lambda text, prio: spoken.append(text)))
    ctl.start()
    ctl.set_session_type("Lone Qualify")
    assert ctl.mode == "qualifying" and engineer.callouts == set(store.get()["callouts"]["qualifying"])
    assert spoken[-1].startswith("Qualifying")
    ctl.set_session_type("Race")
    assert ctl.mode == "race"
    ctl.close()


def test_controller_switches_mode_on_session_change(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.update({"voice": {"enabled": True}})
    spoken = []
    info = SimulatedSource().session_info()  # "Practice"
    engineer = RaceEngineer(NullSpeaker())
    live = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, live, engineer, info,
                         lambda v: CallbackSpeaker(lambda text, prio: spoken.append(text)))
    ctl.start()
    assert ctl.mode == "training" and engineer.callouts == {"sectors", "laps", "incidents", "gaps", "weather", "spotter", "flags", "damage", "discord", "friends", "rejoin", "asetek", "session", "team", "setup"}

    # Fremde Referenz (wie eine geladene Garage61-Runde) gilt nur im Training
    src = SimulatedSource(laps=1, realtime=False, seed=2)
    ref_session = LiveSession(info=info)
    for s in src.samples():
        ref_session.process(s)
    ctl._g61_ref = (ref_session.best.lap, {"driver": "Ana"})
    ctl._apply_external()
    assert live.external is not None

    store.update({"mode": {"coaching": True}})
    assert ctl.mode == "coaching"
    ctl.set_session_type("Race")  # Coaching ist an, gilt im Rennen aber nicht
    assert ctl.mode == "race" and engineer.callouts == {"laps", "fuel", "incidents", "gaps", "traffic", "pit", "briefing", "weather",
                                                         "spotter", "flags", "damage", "progress", "friends", "rejoin", "asetek", "session", "start", "stints", "team"}
    assert live.external is None
    assert spoken[-1].startswith("Rennmodus")
    assert ctl.status()["mode"] == "race" and ctl.status()["coaching"] is True
    n = len(spoken)
    store.update({"mode": {"coaching": False}})  # im Rennen umgeschaltet: wirkt erst danach
    assert ctl.mode == "race" and len(spoken) == n

    ctl.set_session_type("Practice")
    assert ctl.mode == "training" and live.external is not None
    assert spoken[-1].startswith("Trainingsmodus")

    store.update({"mode": {"coaching": True}})  # Tipps zur Referenz gibt es nur hier
    assert engineer.callouts == {"laps", "corners", "incidents", "gaps", "weather", "spotter", "flags", "damage", "discord", "friends", "rejoin", "asetek", "session", "team", "setup"} and live.external is not None
    assert spoken[-1].startswith("Coaching")
    engineer.pending_tips = [[0.5, "Kurve 1", 1, False, None]]
    store.update({"mode": {"coaching": False}})
    assert engineer.pending_tips == [] and "corners" not in engineer.callouts

    n = len(spoken)
    ctl.set_session_type("Offline Testing")  # bleibt Training, keine neue Ansage
    assert ctl.mode == "training" and len(spoken) == n


def test_sectors_of_the_track_win_over_the_setting(tmp_path):
    from dataclasses import replace

    from myraceengineer.analysis import SessionStore
    from myraceengineer.recorder import SessionRecorder

    source = SimulatedSource(laps=3, realtime=False, seed=1)
    info = replace(source.session_info(), sector_starts=(0.2, 0.75))
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), sectors=3)
    recorder = SessionRecorder(tmp_path / "data", info)
    live = LiveSession(recorder, info=info, sectors=3, engineer=engineer)
    store = SettingsStore(tmp_path / "s.json")
    ctl = LiveController(store, live, engineer, info, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)))
    ctl.start()
    store.update({"engineer": {"sectors": 5}})  # Ersatzwert: darf die echten Grenzen nicht verdrängen
    where = []
    for sample in source.samples():
        before = len(said)
        live.process(sample)
        where += [round(sample.lap_dist_pct, 2) for text in said[before:] if text.startswith("Sektor")]
    snap = live.snapshot()
    assert engineer.sectors == (0.2, 0.75) and snap["sector_cuts"] == [0.2, 0.75] and snap["sector_count"] == 3
    assert where and set(where) <= {0.2, 0.21, 0.75, 0.76}
    lap = next(l for l in snap["laps"] if l["valid"])
    assert sum(lap["sectors"]) == pytest.approx(lap["lap_time"])

    sessions = SessionStore(tmp_path / "data")
    detail = sessions.session_detail(recorder.path.name)
    assert detail["sector_cuts"] == [0.2, 0.75] and detail["best_sectors"] == pytest.approx(snap["best_sectors"], abs=0.01)
    assert sessions.session_detail(recorder.path.name, sectors=5)["sector_count"] == 5
    ctl.close()


def test_every_section_is_checked():
    assert settings_module._CHECKS.keys() == DEFAULTS.keys()


def test_stops_of_the_setup_assistant_are_checked():
    stops = {"GT3": {"front_spring-": "140 N/mm", "rear_ride-": ""}, "GT4": {}}
    assert validate({"setups": {"stops": stops}})["setups"]["stops"] == {"GT3": stops["GT3"]}
    for bad in ([], {"": {"tc+": "3"}}, {"GT3": []}, {"GT3": {"tc": "3"}}, {"GT3": {"": "3"}}, {"GT3": {"turbo+": "3"}}, {"GT3": {"tc+": 3}}, {"GT3": {"tc+": "x" * 41}}):
        with pytest.raises(SettingsError):
            validate({"setups": {"stops": bad}})
