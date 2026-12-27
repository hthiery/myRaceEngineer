import json
import urllib.error
import urllib.request

import pytest

from myraceengineer.analysis import LapTrace
from myraceengineer.dashboard import DashboardServer
from myraceengineer.garage61 import Garage61Service, parse_lap_csv
from myraceengineer.imports import ImportFailed, ImportStore, _from_filename, find_session
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource

META = {"car": "Simulator GT3", "track": "Simulator Ring", "track_length_m": 4000.0}
NAMES = ("Speed", "LapDistPct", "Brake", "Throttle", "RPM", "SteeringWheelAngle", "Gear", "PositionType")


@pytest.fixture(scope="module")
def lap():
    live = LiveSession()
    for s in SimulatedSource(laps=2, realtime=False, seed=21).samples():
        live.process(s)
    return live.best.lap


def rows(lap):
    return [[round(s.speed, 3), round(s.lap_dist_pct, 6), round(s.brake, 3), round(s.throttle, 3), round(s.rpm),
             round(s.steering, 4), s.gear, 3] for s in lap.samples]


def as_csv(lap, sep=",", decimal="."):
    lines = [sep.join(NAMES)] + [sep.join(str(v).replace(".", decimal) for v in r) for r in rows(lap)]
    return "\ufeff" + "\r\n".join(lines)


def test_csv_without_time_gets_lap_time_from_telemetry(tmp_path, lap):
    store = ImportStore(tmp_path / "imports")
    entry = store.add("runde.csv", as_csv(lap), META, driver=" Ana ")
    assert entry["lap_time_source"] == "computed" and entry["driver"] == "Ana"
    assert entry["lap_time"] == pytest.approx(lap.lap_time, abs=0.02)
    a, b = LapTrace.from_lap(lap), LapTrace.from_lap(store.load(entry["id"]))
    for pct in (0.2, 0.5, 0.8):
        assert b.time_at(pct) == pytest.approx(a.time_at(pct), abs=0.02)
        assert b.channel_at("speed_kmh", pct) == pytest.approx(a.channel_at("speed_kmh", pct), abs=0.5)


def test_filename_gives_time_and_driver(tmp_path, lap):
    m, s = divmod(lap.lap_time, 60)
    name = f"Garage 61 - Ana Fast - Simulator GT3 - Ring - {int(m):02d}.{s:06.3f} - 01ABC.csv"
    entry = ImportStore(tmp_path).add(name, as_csv(lap), META)
    assert entry["driver"] == "Ana Fast" and entry["lap_time_source"] == "file"
    assert entry["lap_time"] == pytest.approx(lap.lap_time, abs=0.001)
    assert _from_filename("daten_2026.12.22.csv") == {}


def test_semicolon_and_decimal_comma(tmp_path, lap):
    entry = ImportStore(tmp_path).add("x.csv", as_csv(lap, ";", ","), META)
    assert entry["lap_time"] == pytest.approx(lap.lap_time, abs=0.1)


@pytest.mark.parametrize("shape", ["records", "series", "table"])
def test_json_shapes(tmp_path, lap, shape):
    data = rows(lap)
    payload = {
        "records": {"lapTime": lap.lap_time, "driver": {"firstName": "Ana", "lastName": "F"},
                    "telemetry": [dict(zip(NAMES, r)) for r in data]},
        "series": {"lapTime": lap.lap_time, "driver": "Ana F", "data": dict(zip(NAMES, map(list, zip(*data))))},
        "table": {"lapTime": lap.lap_time, "driver": "Ana F", "columns": list(NAMES), "rows": data},
    }[shape]
    entry = ImportStore(tmp_path).add("x.json", json.dumps(payload), META)
    assert entry["driver"] == "Ana F" and entry["lap_time"] == pytest.approx(lap.lap_time, abs=0.001)


def test_snake_case_and_kph_columns(lap):
    text = "lap_distance_pct,speed_kph,throttle,brake\n" + "\n".join(
        f"{s.lap_dist_pct:.6f},{s.speed_kmh:.2f},{s.throttle:.3f},{s.brake:.3f}" for s in lap.samples)
    got = parse_lap_csv(text, lap.lap_time)
    assert got.samples[500].speed == pytest.approx(lap.samples[500].speed, abs=0.01)


def test_samples_across_the_line_are_trimmed(lap):
    lines = as_csv(lap).lstrip("\ufeff").split("\r\n")
    text = "\n".join([lines[0], "60,0.9995,0,1,7000,0,5,3"] + lines[1:] + ["60,0.0004,0,1,7000,0,5,3"])
    got = parse_lap_csv(text, lap.lap_time)
    assert len(got.samples) == len(rows(lap))
    assert LapTrace.from_lap(got).channel_at("speed_kmh", 0.5) == pytest.approx(
        LapTrace.from_lap(lap).channel_at("speed_kmh", 0.5), abs=0.5)


@pytest.mark.parametrize("name,text,words", [
    ("x.csv", "", "leer"),
    ("x.json", "{kaputt", "JSON"),
    ("x.json", '{"items": [{"id": "a", "lapTime": 80.1}]}', "keine Telemetriedaten"),
    ("x.csv", "a,b\n" + "1,2\n" * 20, "Unbekanntes CSV-Format"),
])
def test_unusable_files_explain_themselves(tmp_path, name, text, words):
    with pytest.raises(ImportFailed, match=words):
        ImportStore(tmp_path).add(name, text, META)
    assert ImportStore(tmp_path).list() == []


def test_wrong_track_and_partial_lap_are_rejected(tmp_path, lap):
    store = ImportStore(tmp_path)
    data = json.dumps({"lapTime": lap.lap_time, "columns": list(NAMES), "rows": rows(lap)})
    with pytest.raises(ImportFailed, match="Passt nicht zu"):
        store.add("x.json", data, {**META, "track_length_m": 5700.0})
    half = "\n".join(as_csv(lap).split("\r\n")[: len(lap.samples) // 2])
    with pytest.raises(ImportFailed, match="vollständige Runde"):
        store.add("x.csv", half, META)


def test_wrong_track_without_lap_time_is_rejected(tmp_path, lap):
    with pytest.raises(ImportFailed, match="Gehört die Datei zu"):
        ImportStore(tmp_path).add("x.csv", as_csv(lap), {**META, "track_length_m": 5700.0})


def test_list_is_bound_to_car_and_track_and_ids_are_checked(tmp_path, lap):
    store = ImportStore(tmp_path)
    entry = store.add("x.csv", as_csv(lap), META)
    assert [e["id"] for e in store.list(META)] == [entry["id"]]
    assert store.list({**META, "track": "Woanders"}) == []
    for bad in ("import-../../settings", "import-xyz", "../x"):
        with pytest.raises(KeyError):
            store.load(bad)
    store.delete(entry["id"])
    assert store.list() == [] and list(tmp_path.iterdir()) == []


def test_import_is_live_reference_without_token(tmp_path, lap):
    from myraceengineer.controller import LiveController
    from myraceengineer.feed import make_engineer
    from myraceengineer.voice.speaker import NullSpeaker

    imports = ImportStore(tmp_path)
    entry = imports.add("x.csv", as_csv(lap), META, driver="Ana")
    store = SettingsStore(None)
    store.update({"garage61": {"reference": "garage61", "lap_id": entry["id"], "lap_time": entry["lap_time"]}})
    service = Garage61Service(lambda: "", imports=imports)
    info = SimulatedSource().session_info()
    engineer = make_engineer(store.get(), info)
    session = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, session, engineer, info, lambda v: NullSpeaker(), service)
    ctl.start()
    ctl.wait_reference()
    assert ctl.status()["reference_status"]["state"] == "ok"
    assert ctl.status()["reference_status"]["driver"] == "Ana"
    for s in SimulatedSource(laps=1, realtime=False, seed=5).samples():
        session.process(s)
    assert session.snapshot()["reference"]["source"] == "garage61"
    assert session.delta is not None and engineer.pending_tips is not None
    # andere Strecke: nichts Falsches verwenden
    assert service.chosen_reference({**META, "track": "Woanders"}, store.get()["garage61"]) is None


MONZA = "Garage 61 - Ana Fast - Huracán GT3 EVO - Simulator Ring (Grand Prix) - {t} - 01ABC.csv"


def named(lap, track="Simulator Ring (Grand Prix)"):
    m, s = divmod(lap.lap_time, 60)
    return MONZA.format(t=f"{int(m):02d}.{s:06.3f}").replace("Simulator Ring (Grand Prix)", track)


def test_filename_gives_car_and_track(lap):
    name = _from_filename(named(lap))
    assert (name["car"], name["track"], name["track_config"]) == ("Huracán GT3 EVO", "Simulator Ring", "Grand Prix")


def test_import_before_first_visit_applies_once_there(tmp_path, lap):
    store = ImportStore(tmp_path)
    meta = find_session(named(lap), None, [{**META, "track": "Woanders"}])
    assert meta["track_only"]
    entry = store.add(named(lap), as_csv(lap), meta)
    assert store.list({**META, "car_id": 7, "track_id": 8}) == [entry]  # iRacing nennt hier kein Layout
    assert store.list({**META, "track": "Woanders"}) == []
    assert store.list({**META, "track_config": "Kurz"}) == []
    assert store.list({**META, "track_length_m": 3000.0}) == []
    service = Garage61Service(lambda: "", imports=store)
    assert service.chosen_reference(META, {"lap_id": ""})[0]["id"] == entry["id"]


def test_file_goes_to_the_session_of_its_track(lap):
    here, there = {**META, "track": "Woanders"}, {**META, "id": "x"}
    assert find_session(named(lap), here, [here, there]) is there
    assert find_session("runde.csv", here, [there]) is here
    with pytest.raises(ImportFailed, match="Strecke nicht erkennbar"):
        find_session("runde.csv", None, [there])


def test_own_car_is_preferred_as_reference(tmp_path, lap):
    store = ImportStore(tmp_path)
    store.add(named(lap), as_csv(lap), META)
    m, s = divmod(lap.lap_time + 0.1, 60)
    slower = MONZA.format(t=f"{int(m):02d}.{s:06.3f}").replace("Huracán GT3 EVO", "Simulator GT3")
    own = store.add(slower, as_csv(lap, ";"), {**META, "track_length_m": 4001.0})
    service = Garage61Service(lambda: "", imports=store)
    assert len(store.list(META)) == 2
    assert service.chosen_reference(META, {"lap_id": ""})[0]["id"] == own["id"]


def test_import_api(tmp_path, lap):
    from datetime import datetime

    from myraceengineer.recorder import SessionRecorder

    sessions = tmp_path / "sessions"
    src = SimulatedSource(laps=2, realtime=False, seed=3)
    live = LiveSession(SessionRecorder(sessions, src.session_info(), started=datetime(2026, 1, 1)))
    for s in src.samples():
        live.process(s)
    sid = live.recorder.path.name
    service = Garage61Service(lambda: "", imports=ImportStore(tmp_path / "imports"))
    server = DashboardServer(sessions, port=0, settings=SettingsStore(None), garage61=service)
    server.start()

    def call(path, body=None):
        req = urllib.request.Request(server.url + "api/" + path, method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    try:
        status, entry = call("imports", {"session": sid, "filename": "x.csv", "text": as_csv(lap), "driver": "Ana"})
        assert status == 200
        assert [e["id"] for e in call(f"imports?session={sid}")[1]["laps"]] == [entry["id"]]
        q = f"lap_time={entry['lap_time']}"
        assert call(f"garage61/laps/{entry['id']}?{q}")[0] == 200
        status, cmp = call(f"garage61/compare?session={sid}&b=1&lap={entry['id']}&{q}")
        assert status == 200 and len(cmp["delta"]) > 100
        assert call(f"garage61/laps/fast?{q}")[0] == 409  # echte Garage61-Runden brauchen weiter den Token
        assert call("imports", {"session": "gibtsnicht", "filename": "x", "text": "a"})[0] == 404
        assert call("imports", {"session": sid, "filename": "x", "text": 5})[0] == 400
        assert call("imports", {"session": sid, "filename": "x.csv", "text": "a,b"})[0] == 422
        status, later = call("imports", {"session": "", "filename": named(lap, "Neue Strecke"), "text": as_csv(lap)})
        assert status == 200 and later["track_only"] and later["session"] is None
        status, routed = call("imports", {"session": "", "filename": named(lap), "text": as_csv(lap)})
        assert status == 200 and routed["session"] == sid
        assert len(call("imports")[1]["laps"]) == 2  # dieselbe Runde noch einmal ergibt keinen zweiten Eintrag
        assert call("imports", {"session": "", "filename": "x.csv", "text": as_csv(lap)})[0] == 422
        assert "personal_best" in call(f"imports?session={sid}")[1]
        assert call("imports/delete", {"id": entry["id"]})[0] == 200
        assert call("imports/delete", {"id": entry["id"]})[0] == 404
    finally:
        server.stop()


def test_unreadable_csv_is_explained(tmp_path):
    with pytest.raises(ImportFailed, match="Keine lesbare CSV"):
        ImportStore(tmp_path).add("a.csv", 'Speed,LapDistPct\n"' + "x" * 200_000 + '"\n', META)
