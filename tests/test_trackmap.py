"""Streckenkarte: Linien aus Garage61- und iRacing-Dateien, Vergleich je Kurve."""

import csv
import io
import json
import math
import shutil
import struct
from types import SimpleNamespace

import pytest

from myraceengineer.analysis import SessionStore
from myraceengineer.garage61 import parse_lap_csv
from myraceengineer.imports import ImportStore
from myraceengineer.garage61 import Garage61Service
from myraceengineer.trackmap import METRES_PER_DEGREE, SURFACE_LAPS, TelemetryFiles, TrackMap, left_of, project
from myraceengineer.tracksurface import LEFT, RIGHT, Kerb, Surface, estimate

LAT, LON = 47.0, 14.0
RADIUS = 600.0
LAP = 5000  # Messpunkte je Runde im Kreis


def position(pct, outwards=0.0):
    """Kreis gegen den Uhrzeigersinn, also lauter Linkskurven; outwards: Meter weiter außen."""
    a, r = 2 * math.pi * pct, RADIUS + outwards
    return LAT + r * math.sin(a) / METRES_PER_DEGREE, LON + r * math.cos(a) / (METRES_PER_DEGREE * math.cos(math.radians(LAT)))


def write_ibt(file, samples, outwards=0.0, closed=True, speed=1.0, place=3, rumble=None):
    """Schreibt Messpunkte so, wie iRacing sie ablegt. closed=False: Die Anzahl fehlt noch, wie während der Fahrt.

    rumble(Rundenanteil): LEFT oder RIGHT, wenn dort ein Hinterreifen rüttelt. Ältere Dateien haben diese Werte nicht.
    """
    names = [("SessionTime", 5, "d"), ("Lap", 2, "i"), ("LapDistPct", 4, "f"), ("Lat", 5, "d"), ("Lon", 5, "d"), ("Speed", 4, "f"),
             ("PlayerTrackSurface", 2, "i"), ("OnPitRoad", 1, "?")]
    tyres = ("TireLF", "TireRF", "TireLR", "TireRR") if rumble else ()
    names += [(f"{tyre}_RumblePitch", 4, "f") for tyre in tyres]
    heads, offset = b"", 0
    for name, kind, fmt in names:
        heads += struct.pack("<iii4x32s64s32s", kind, offset, 1, name.encode(), b"", b"")
        offset += struct.calcsize("<" + fmt)
    start = 144 + len(heads)
    head = struct.pack("<10i8x", 2, 1, 60, 0, 0, start, len(names), 144, 1, offset) + struct.pack("<ii", 0, start)
    head = head.ljust(112, b"\0") + struct.pack("<qddii", 0, 0.0, 0.0, 0, len(samples) if closed else 0)
    rows = b"".join(struct.pack(f"<difddfi?{len(tyres)}f", s.session_time, s.lap, s.lap_dist_pct, *position(s.lap_dist_pct, outwards), s.speed * speed, place, s.on_pit_road,
                                *((0, 0, *(40.0 if rumble(s.lap_dist_pct) & bit else 0.0 for bit in (LEFT, RIGHT))) if rumble else ())) for s in samples)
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
    drawn.map.wait_surface()
    report = drawn.map.report(drawn.garage61, drawn.settings)
    assert report["surface"] is None and not report["surface_loading"]  # zu wenige Runden für die Fahrbahn
    assert drawn.map.report(drawn.garage61, drawn.settings, known=report["key"]) == {"same": True}


def test_shows_the_track_being_driven(drawn):
    """Vor der ersten Runde: eine frühere Session von dieser Strecke und Variante, am liebsten mit demselben Auto."""
    meta = json.loads((drawn.base / drawn.sid / "session.json").read_text(encoding="utf-8"))
    for name, changed in (("20261222_200000_auto", {"car": "Anderes Auto"}), ("20261223_200000_variante", {"track_config": "Kurz"}), ("20261224_200000_woanders", {"track": "Woanders"})):
        shutil.copytree(drawn.base / drawn.sid, drawn.base / name)
        (drawn.base / name / "session.json").write_text(json.dumps({**meta, **changed}), encoding="utf-8")

    def shown(where):
        report = drawn.map.report(drawn.garage61, drawn.settings, where=where)
        return report["session"], report["live"]

    track, config, car = meta["track"], meta.get("track_config"), meta["car"]
    assert shown(None) == ("20261224_200000_woanders", False)
    assert shown((track, config, car)) == (drawn.sid, True)
    assert shown((track, config, "Anderes Auto")) == ("20261222_200000_auto", True)
    assert shown((track, config, "Drittes Auto")) == ("20261222_200000_auto", True)
    assert shown((track, "Kurz", car)) == ("20261223_200000_variante", True)
    assert shown(("Nie gefahren", None, car)) == ("20261224_200000_woanders", False)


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


def test_map_shows_the_own_lap_the_coaching_uses(drawn):
    """Bei anderen Bedingungen ist das nicht die schnellste."""
    laps = sorted((l for l in drawn.meta["laps"] if l["valid"] and l["number"] != 4), key=lambda l: l["lap_time"])
    used = laps[-1]
    live = SimpleNamespace(recorder=SimpleNamespace(path=drawn.base / drawn.sid), external=SimpleNamespace(lap=None, lap_time=used["lap_time"]),
                           external_info={"source": "alltime", "session": drawn.sid, "lap_number": used["number"], "started": drawn.meta["started"]})
    report = drawn.map.report(drawn.garage61, {"reference": "alltime"}, live)
    assert report["reference"]["number"] == used["number"] != laps[0]["number"] and report["reference"]["line"]


def laps_on_circle(*outwards, pit=False, first=0):
    """Je Wert eine Runde, so viele Meter weiter außen."""
    return [SimpleNamespace(session_time=0.0, lap=first + n, lap_dist_pct=i / LAP, speed=40.0, on_pit_road=pit and 700 < i < 800, outwards=out)
            for n, out in enumerate(outwards) for i in range(LAP)]


def radius(fix):
    _, x, y = project([fix], (0.0, LAT, LON))[0]
    return math.hypot(x, y)


def test_road_reaches_as_far_as_the_laps():
    spread = [-5.0, -4.9, 5.0, 4.9, 0.0, 0.0, 0.1, -0.1]
    tracks = [(s.lap, s.lap_dist_pct, *position(s.lap_dist_pct, s.outwards)) for s in laps_on_circle(*spread)]
    road = estimate(tracks, 2 * math.pi * RADIUS)
    assert road.laps == 8 and road.width == pytest.approx(12.0, abs=0.2)  # 10 m Spur und ein halbes Auto auf jeder Seite
    assert all(radius(fix) == pytest.approx(RADIUS - 6, abs=0.5) for fix in road.left)  # Linkskurve: innen ist links
    assert all(radius(fix) == pytest.approx(RADIUS + 6, abs=0.5) for fix in road.right)
    assert estimate(tracks[:LAP * 3], 2 * math.pi * RADIUS) is None  # drei Runden sind zu wenig
    assert estimate([], 4000.0) is None


def write_circle(file, *outwards, **options):
    file.parent.mkdir(parents=True, exist_ok=True)
    parts = []
    for n, out in enumerate(outwards):
        write_ibt(file, laps_on_circle(0.0, first=n, pit=options.get("pit", False)), outwards=out, place=options.get("place", 3),
                  rumble=(options["rumble"](out) if "rumble" in options else None))
        parts.append(file.read_bytes())
    head = struct.unpack_from("<i", parts[0], 52)[0]
    file.write_bytes(parts[0] + b"".join(p[head:] for p in parts[1:]) + parts[0][head:][:3000])  # und der Anfang der nächsten Runde


def test_road_comes_from_the_drives_on_this_track(tmp_path):
    files, length = TelemetryFiles(tmp_path), 2 * math.pi * RADIUS
    write_circle(tmp_path / "auto_spielberg gp 2026-12-01 10-00-00.ibt", -4, 4, -4, 4, 0, 0)
    write_circle(tmp_path / "auto_spielberg gp 2026-12-02 10-00-00.ibt", -30, 30, 30, pit=True)  # durch die Box
    write_circle(tmp_path / "auto_spielberg gp 2026-12-03 10-00-00.ibt", -30, 30, 30, place=0)  # neben der Strecke
    write_circle(tmp_path / "auto_spielberg national 2026-12-04 10-00-00.ibt", -30, 30, 30)
    (tmp_path / "auto_spielberg gp 2026-12-05 10-00-00.ibt").write_bytes(b"kaputt")
    road = files.surface("spielberg gp", length)
    assert road.laps == 6 and road.width == pytest.approx(10.0, abs=0.2)
    assert files.surface("monza full", length) is None and TelemetryFiles(tmp_path / "fehlt").surface("spielberg gp", length) is None


def test_kerbs_are_where_the_tyres_rumble_and_mark_the_edge(tmp_path):
    def rumble(outwards):
        """Linkskurve: Außen ist rechts. Ganz außen rüttelt es rechts, ganz innen links; eine einzelne Runde zählt nicht."""
        return lambda pct: (RIGHT if outwards == 3 and 0.30 < pct < 0.33 else LEFT if outwards == -3 and (pct > 0.99 or pct < 0.01)
                            else LEFT if outwards == -2 and 0.6 < pct < 0.63 else 0)
    write_circle(tmp_path / "auto_ring 2026-12-01 10-00-00.ibt", 3, 3, -3, -3, -2, 0, 0, 0, 0, 0, rumble=rumble)
    write_circle(tmp_path / "auto_ring 2026-11-01 10-00-00.ibt", 0, 0)  # ohne Angaben zu den Reifen
    road = TelemetryFiles(tmp_path).surface("ring", 2 * math.pi * RADIUS)
    n = len(road.left)
    assert road.laps == 12 and [(k.side, k.share, k.width) for k in sorted(road.kerbs, key=lambda k: k.side)] == [("left", 0.17, 0.8), ("right", 0.17, 0.8)]
    inside, outside = sorted(road.kerbs, key=lambda k: k.side)
    assert inside.first / n == pytest.approx(0.99, abs=0.003) and inside.last / n == pytest.approx(0.01, abs=0.003)  # über Start und Ziel
    assert (outside.first / n, outside.last / n) == pytest.approx((0.30, 0.33), abs=0.003)
    assert radius(road.right[round(0.315 * n)]) == pytest.approx(RADIUS + 3.8, abs=0.3)  # wo der Reifen rüttelt, ist der Rand
    assert radius(road.left[0]) == pytest.approx(RADIUS - 3.8, abs=0.3)
    assert road.touched([(0.315, *position(0.315, 3), RIGHT)]) == {outside} and road.touched([(0.0, *position(0.0, -3), LEFT)]) == {inside}
    assert road.touched([(0.315, *position(0.315, -3), LEFT), (0.5, *position(0.5, 3), RIGHT)]) == set()


def test_a_kerb_everyone_uses_stays_on_one_side():
    """Mitten auf dem Randstein am Ausgang fahren alle so weit außen, dass auch die inneren Reifen rütteln."""
    def out(pct):
        return 2.0 - abs(pct - 0.45) * 40 if 0.4 < pct < 0.5 else 0.0
    samples = [(lap, i / LAP, *position(i / LAP, out(i / LAP) + lap * 0.1)) for lap in range(8) for i in range(LAP)]
    rumbles = [(lap, (pct, lat, lon, RIGHT if out(pct) < 1.2 else LEFT)) for lap, pct, lat, lon in samples if 0.42 < pct < 0.48]
    kerb, = estimate(samples, 2 * math.pi * RADIUS, rumbles).kerbs
    assert kerb.side == "right" and kerb.share == 1.0


def test_kerbs_of_each_corner(drawn, monkeypatch):
    edges = [[(i / 1000, *position(i / 1000, out)) for i in range(1000)] for out in (-6.0, 6.0)]
    first = drawn.map.report(drawn.garage61, drawn.settings)["corners"][0]
    assert "kerbs" not in first  # ohne Fahrbahn
    apex, leave = round(first["apex"] * 1000), round(first["to"] * 1000)
    kerbs = (Kerb("left", apex - 1, apex + 1, 1.0, 0.5), Kerb("right", leave + 2, leave + 6, 1.0, 0.25))
    monkeypatch.setattr(TelemetryFiles, "surface", lambda self, name, length: Surface(*edges, 12.0, 80, kerbs))
    file = drawn.base / drawn.sid / "session.json"
    file.write_text(json.dumps({**drawn.meta, "track_name": "ring"}), encoding="utf-8")
    write_ibt(next(drawn.telemetry.iterdir()), session_samples(drawn.base, drawn.sid), outwards=5.0,
              rumble=lambda pct: RIGHT if leave + 3 < pct * 1000 < leave + 5 else 0)
    fresh = TrackMap(SessionStore(drawn.base), TelemetryFiles(drawn.telemetry))
    fresh.report(drawn.garage61, drawn.settings)
    fresh.wait_surface()
    report = fresh.report(drawn.garage61, drawn.settings)
    assert report["corners"][0]["kerbs"] == [{"place": "inside", "share": 0.5, "hit": False}, {"place": "exit", "share": 0.25, "hit": True}]
    assert [k["side"] for k in report["surface"]["kerbs"]] == ["left", "right"]
    json.dumps(report)


def test_road_is_estimated_in_the_background_and_kept(drawn, tmp_path, monkeypatch):
    asked = []
    edge = [(i / 100, *position(i / 100)) for i in range(100)]
    road = Surface(edge, edge, 12.0, SURFACE_LAPS, (Kerb("left", 98, 2, 1.0, 0.5),))
    monkeypatch.setattr(TelemetryFiles, "surface", lambda self, name, length: asked.append(name) or road)
    file = drawn.base / drawn.sid / "session.json"
    file.write_text(json.dumps({**drawn.meta, "track_name": "spielberg gp"}), encoding="utf-8")

    def new_map():
        return TrackMap(SessionStore(drawn.base), TelemetryFiles(drawn.telemetry), tmp_path / "fahrbahnen")
    first = new_map()
    before = first.report(drawn.garage61, drawn.settings)
    first.wait_surface()
    after = first.report(drawn.garage61, drawn.settings, known=before["key"])
    assert before["surface_loading"] and not after["surface_loading"]
    assert after["surface"]["width"] == 12.0 and len(after["surface"]["left"]["x"]) == 100
    again = new_map().report(drawn.garage61, drawn.settings)
    assert again["surface"] == after["surface"] and not again["surface_loading"] and asked == ["spielberg gp"]
    saved = next((tmp_path / "fahrbahnen").iterdir())
    saved.write_text("{}", encoding="utf-8")  # unlesbar oder von einer älteren Fassung: neu schätzen
    broken = new_map()
    broken.report(drawn.garage61, drawn.settings)
    broken.wait_surface()
    assert asked == ["spielberg gp"] * 2


def test_road_of_a_new_track_follows_the_laps(drawn, monkeypatch):
    edge = [(i / 100, *position(i / 100)) for i in range(100)]
    found = [None, Surface(edge, edge, 12.0, 5), Surface(edge, edge, 12.0, 4), Surface(edge, edge, 12.0, 30)]
    monkeypatch.setattr(TelemetryFiles, "surface", lambda self, name, length: found.pop(0))
    file = drawn.base / drawn.sid / "session.json"

    def drive(laps):
        file.write_text(json.dumps({**drawn.meta, "track_name": "neu", "laps": drawn.meta["laps"][:laps]}), encoding="utf-8")
        drawn.map.report(drawn.garage61, drawn.settings)
        drawn.map.wait_surface()
        report = drawn.map.report(drawn.garage61, drawn.settings)
        assert not report["surface_loading"]
        return report["surface"] and report["surface"]["laps"]
    assert drive(2) is None  # noch zu wenige Runden
    assert len(found) == 3 and drive(3) == 5  # mit der nächsten Runde geht es
    assert drive(4) == 5  # schlechter wird sie nicht
    assert drive(3) == 30 and drive(4) == 30 and not found  # jetzt sind es genug


def test_nothing_recorded(tmp_path):
    assert TrackMap(SessionStore(tmp_path / "leer"), TelemetryFiles(tmp_path)).report() == {"state": "empty"}
