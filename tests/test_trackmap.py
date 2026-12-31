"""Streckenkarte: Linien aus Garage61- und iRacing-Dateien, Vergleich je Kurve."""

import csv
import io
import json
import math
import struct
from types import SimpleNamespace

import pytest

from myraceengineer.analysis import SessionStore
from myraceengineer.garage61 import parse_lap_csv
from myraceengineer.imports import ImportStore
from myraceengineer.garage61 import Garage61Service
from myraceengineer.trackmap import METRES_PER_DEGREE, TelemetryFiles, TrackMap, left_of, project

LAT, LON = 47.0, 14.0
RADIUS = 600.0


def position(pct, outwards=0.0):
    """Kreis gegen den Uhrzeigersinn, also lauter Linkskurven; outwards: Meter weiter außen."""
    a, r = 2 * math.pi * pct, RADIUS + outwards
    return LAT + r * math.sin(a) / METRES_PER_DEGREE, LON + r * math.cos(a) / (METRES_PER_DEGREE * math.cos(math.radians(LAT)))


def write_ibt(file, samples, outwards=0.0, closed=True, speed=1.0):
    """Schreibt Messpunkte so, wie iRacing sie ablegt. closed=False: Die Anzahl fehlt noch, wie während der Fahrt."""
    names = [("SessionTime", 5, "d"), ("Lap", 2, "i"), ("LapDistPct", 4, "f"), ("Lat", 5, "d"), ("Lon", 5, "d"), ("Speed", 4, "f")]
    heads, offset = b"", 0
    for name, kind, fmt in names:
        heads += struct.pack("<iii4x32s64s32s", kind, offset, 1, name.encode(), b"", b"")
        offset += struct.calcsize(fmt)
    start = 144 + len(heads)
    head = struct.pack("<10i8x", 2, 1, 60, 0, 0, start, len(names), 144, 1, offset) + struct.pack("<ii", 0, start)
    head = head.ljust(112, b"\0") + struct.pack("<qddii", 0, 0.0, 0.0, 0, len(samples) if closed else 0)
    rows = b"".join(struct.pack("<difddf", s.session_time, s.lap, s.lap_dist_pct, *position(s.lap_dist_pct, outwards), s.speed * speed) for s in samples)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(head.ljust(144, b"\0") + heads + rows)


def session_samples(base, sid):
    store = SessionStore(base)
    return [s for n in (1, 2, 3, 4) for s in store.load_lap(sid, n).samples]


def reference_csv(base, sid, number=2, outwards=0.0, gps=True):
    text = io.StringIO()
    out = csv.writer(text)
    out.writerow(["LapDistPct", "Speed", "Brake", "Throttle", "LatAccel", *(["Lat", "Lon"] if gps else [])])
    for s in SessionStore(base).load_lap(sid, number).samples:
        out.writerow([s.lap_dist_pct, s.speed, s.brake, s.throttle, s.lat_accel, *(position(s.lap_dist_pct, outwards) if gps else [])])
    return text.getvalue()


@pytest.fixture
def drawn(recorded_session, tmp_path):
    """TrackMap mit einer Telemetrie-Datei, in der die eigene Linie 2 m weiter außen liegt, und einer importierten Referenz."""
    base, sid, _ = recorded_session
    telemetry = tmp_path / "telemetry"
    write_ibt(telemetry / "auto_ring 2026-12-21 20-59-00.ibt", session_samples(base, sid), outwards=2.0)
    imports = ImportStore(tmp_path / "imports")
    meta = json.loads((base / sid / "session.json").read_text(encoding="utf-8"))
    lap_time = SessionStore(base).load_lap(sid, 2).lap_time
    entry = imports.add("Referenz.csv", reference_csv(base, sid), {**meta, "id": sid}, "Kim") if lap_time else None
    settings = {"reference": "garage61", "lap_id": entry["id"], "drivers": "visible", "team": ""}
    return SimpleNamespace(base=base, sid=sid, telemetry=telemetry, settings=settings, imports=imports, meta=meta,
                           garage61=Garage61Service(lambda: "", imports=imports), map=TrackMap(SessionStore(base), TelemetryFiles(telemetry)))


def test_garage61_laps_keep_their_position(recorded_session):
    base, sid, _ = recorded_session
    lap = parse_lap_csv(reference_csv(base, sid), 90.0)
    assert len(lap.line) > 1000 and lap.line[0][1:] == pytest.approx(position(lap.line[0][0]))
    assert parse_lap_csv(reference_csv(base, sid, gps=False), 90.0).line is None


def test_distance_between_two_lines():
    a = project([(i / 500, *position(i / 500)) for i in range(501)], (0.0, LAT, LON))
    b = project([(i / 400, *position(i / 400, 2.0)) for i in range(401)], (0.0, LAT, LON))
    for pct in (0.1, 0.37, 0.8):
        assert left_of(a, b, pct) == pytest.approx(-2.0, abs=0.05)  # Linkskurve: außen ist rechts
        assert left_of(b, a, pct) == pytest.approx(2.0, abs=0.05)


def test_last_lap_and_reference(drawn):
    report = drawn.map.report(drawn.garage61, drawn.settings)
    assert report["state"] == "ok" and report["session"] == drawn.sid and report["lap"]["number"] == 4
    assert report["reference"]["driver"] == "Kim" and report["reference"]["source"] == "garage61"
    assert len(report["lap"]["line"]["x"]) == len(report["lap"]["line"]["brake"]) > 500 and any(report["lap"]["line"]["brake"])
    assert report["corners"] and all(c["outside"] == pytest.approx([2.0, 2.0, 2.0], abs=0.2) for c in report["corners"])
    json.dumps(report)
    assert drawn.map.report(drawn.garage61, drawn.settings, known=report["key"]) == {"same": True}


def test_a_lap_with_incidents_is_shown_but_no_pit_lap(drawn):
    file = drawn.base / drawn.sid / "session.json"
    meta = json.loads(file.read_text(encoding="utf-8"))
    meta["laps"][-1].update(valid=False, incidents=1)
    file.write_text(json.dumps(meta), encoding="utf-8")
    lap = drawn.map.report(drawn.garage61, drawn.settings)["lap"]
    assert (lap["number"], lap["valid"], lap["incidents"]) == (4, False, 1)
    meta["laps"][-1]["pit"] = True
    file.write_text(json.dumps(meta), encoding="utf-8")
    assert drawn.map.report(drawn.garage61, drawn.settings)["lap"]["number"] == 3


def test_own_line_appears_as_soon_as_the_file_can_be_read(drawn):
    file = next(drawn.telemetry.iterdir())
    content = file.read_bytes()
    file.write_bytes(content[:len(content) // 2])  # die Runde steht noch nicht darin
    before = drawn.map.report(drawn.garage61, drawn.settings)
    assert before["lap"]["line"] is None and before["reference"]["line"] and before["corners"][0]["outside"] is None
    file.write_bytes(content)
    after = drawn.map.report(drawn.garage61, drawn.settings, known=before["key"])
    assert after["lap"]["line"]


def test_file_of_the_running_drive_and_wrong_files(drawn):
    samples = session_samples(drawn.base, drawn.sid)
    lap = SessionStore(drawn.base).load_lap(drawn.sid, 3)
    files, started = TelemetryFiles(drawn.telemetry), drawn.meta["started"]
    file = next(drawn.telemetry.iterdir())
    write_ibt(file, samples, closed=False)
    assert files.line(lap, started)
    write_ibt(file, samples, speed=1.2)  # gleiche Zeit, aber ein anderes Tempo: eine andere Fahrt
    assert files.line(lap, started) is None
    file.write_bytes(b"kaputt")
    assert files.line(lap, started) is None
    write_ibt(file.with_name("auto_ring 2026-12-25 20-59-00.ibt"), samples)  # Tage später
    assert files.line(lap, started) is None
    assert TelemetryFiles(drawn.telemetry / "fehlt").line(lap, started) is None


def test_own_best_lap_when_there_is_no_other_reference(drawn):
    report = drawn.map.report(None, {"reference": "own"})
    valid = {l["number"]: l["lap_time"] for l in drawn.meta["laps"] if l["valid"] and l["number"] != 4}
    assert report["reference"]["source"] == "own" and report["reference"]["number"] == min(valid, key=valid.get)
    assert report["reference"]["line"] and report["corners"][0]["outside"] == pytest.approx([0, 0, 0], abs=0.2)


def test_reference_of_the_running_session_counts(drawn):
    lap = parse_lap_csv(reference_csv(drawn.base, drawn.sid, gps=False), 90.0)
    live = SimpleNamespace(recorder=SimpleNamespace(path=drawn.base / drawn.sid), external=SimpleNamespace(lap=lap),
                           external_info={"source": "rival", "driver": "Alex", "lap_id": "rival-3"})
    report = drawn.map.report(drawn.garage61, drawn.settings, live)
    assert report["reference"]["driver"] == "Alex" and report["reference"]["line"] is None
    assert report["lap"]["line"] and report["corners"][0]["outside"] is None


def test_nothing_recorded(tmp_path):
    assert TrackMap(SessionStore(tmp_path / "leer"), TelemetryFiles(tmp_path)).report() == {"state": "empty"}
