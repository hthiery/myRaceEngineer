"""Was IRacingSource aus den Daten von iRacing macht. Die Werte sind geformt wie in echten Aufzeichnungen, die Namen erfunden."""

import pytest

from myraceengineer.pitorders import Order
from myraceengineer.telemetry.iracing import IRacingSource
from myraceengineer.telemetry.simulated import SimulatedSource

GONE, OUT, PITS, TRACK = -1, 0, 1, 3  # irsdk_TrkLoc
ME = 2


class SDK(dict):
    """Wie pyirsdk: Was es nicht gibt, ist None."""

    is_initialized = is_connected = True

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.calls = []

    def __missing__(self, key):
        return None

    def startup(self):
        self.calls.append("startup")
        return self.is_initialized

    def shutdown(self):
        self.calls.append("shutdown")

    def pit_command(self, *args):
        self.calls.append(args)


def driver(idx, name, class_id=87222, **kw):
    return {"CarIdx": idx, "UserID": 1000 + idx, "UserName": name, "CarNumber": str(idx + 10), "CarScreenName": "Ferrari 296 GT3", "CarID": 173,
            "CarClassID": class_id, "CarClassEstLapTime": 120.3248, "IRating": 3070, "CarIsPaceCar": 0, "IsSpectator": 0, **kw}


@pytest.fixture
def ir():
    """Rennen mit zwei Klassen: 0 und 1 vor dir, 3 in der anderen Klasse, dazu ein Zuschauer und das Pace-Car."""
    return SDK({
        "WeekendInfo": {"TrackName": "roadamerica 2026 full", "TrackID": 596, "TrackLength": "6.4121 km", "TrackDisplayName": "Road America",
                        "TrackConfigName": "Full Course", "TrackPitSpeedLimit": "72.42 kph", "SubSessionID": 11, "SessionID": 22, "LeagueID": 0,
                        "WeekendOptions": {"StandingStart": 0, "IncidentLimit": "unlimited", "IncidentWarningInitialLimit": 45,
                                           "IncidentWarningSubsequentLimit": 15, "IsFixedSetup": 1}},
        "SessionNum": 1,
        "SessionInfo": {"Sessions": [{"SessionNum": 0, "SessionType": "Open Qualify", "SessionLaps": "unlimited", "SessionTime": "2700.0000 sec"},
                                     {"SessionNum": 1, "SessionType": "Race", "SessionLaps": "unlimited", "SessionTime": "14400.0000 sec"}]},
        "QualifyResultsInfo": {"Results": [{"Position": 0, "ClassPosition": 0, "CarIdx": 3}, {"Position": 1, "ClassPosition": 0, "CarIdx": 0},
                                           {"Position": 2, "ClassPosition": 1, "CarIdx": ME}, {"Position": 3, "ClassPosition": 2, "CarIdx": 1}]},
        "SplitTimeInfo": {"Sectors": [{"SectorNum": 0, "SectorStartPct": 0.0}, {"SectorNum": 1, "SectorStartPct": 0.4}]},
        "DriverInfo": {"DriverCarIdx": ME, "DriverUserID": 1002, "DriverCarFuelMaxLtr": 108.0, "DriverCarMaxFuelPct": 1.0, "DriverPitTrkPct": 0.980418,
                       "DriverSetupName": "roadamerica_r.sto", "DriverSetupIsModified": 1,
                       "DriverTires": [{"TireIndex": 0, "TireCompoundType": "Hard"}, {"TireIndex": 1, "TireCompoundType": "Wet"}],
                       "Drivers": [driver(0, "Ana Alt"), driver(1, "Ben Bach"), driver(ME, "Ich Selbst"), driver(3, "Cleo Carl", class_id=9, CarClassEstLapTime=110.0),
                                   driver(4, "Zoe Zuschau", IsSpectator=1), driver(5, "Pace Car", class_id=11, CarIsPaceCar=1)]},
        "CarIdxLap": [7, 6, 7, 8, 0, 0], "CarIdxLapDistPct": [0.5, 0.9, 0.4, 0.1, 0.2, 0.0], "CarIdxEstTime": [54.14616, 0.0, 42.11368, 8.8, 20.0, 0.0],
        "CarIdxPosition": [2, 4, 3, 1, 0, 0], "CarIdxClassPosition": [1, 3, 2, 1, 0, 0], "CarIdxClass": [87222, 87222, 87222, 9, 0, 11],
        "CarIdxOnPitRoad": [False, True, False, False, False, True], "CarIdxTrackSurface": [OUT, PITS, TRACK, TRACK, GONE, PITS],
        "CarIdxLastLapTime": [121.5, -1.0, 122.25, 111.0, -1.0, -1.0], "CarIdxBestLapTime": [120.5, 123.0, 121.75, 110.5, -1.0, -1.0],
        "SessionState": 4, "SessionTime": 900.0, "SessionTimeRemain": 13500.0, "SessionLapsRemainEx": 32767, "SessionFlags": 0x4,
        "Speed": 50.0, "OnPitRoad": False, "FuelLevel": 61.5, "dcBrakeBias": 54.5, "dcTractionControl": 4.0, "TrackTempCrew": 31.0, "TrackTemp": 29.0, "AirTemp": 19.5,
        "CarLeftRight": 2, "EngineWarnings": 0x10, "WaterTemp": 88.5, "OilTemp": 101.0,
    })


@pytest.fixture
def source(ir):
    made = IRacingSource.__new__(IRacingSource)
    made._ir, made._limited_by_time = ir, (None, False)
    return made


# --- Autos im Feld ----------------------------------------------------------------------


def test_cars_on_track_with_their_values(source):
    cars, player = source.cars()
    assert player == ME and [c.idx for c in cars] == [0, 1, 2, 3]  # ohne Zuschauer und Pace-Car
    ana, ben, me, cleo = cars
    assert (ana.name, ana.number, ana.lap, ana.pct, ana.user_id) == ("Ana Alt", "10", 7, 0.5, 1000)
    assert [(c.position, c.class_position, c.class_id) for c in cars] == [(2, 1, 87222), (4, 3, 87222), (3, 2, 87222), (1, 1, 9)]
    assert [c.on_pit_road for c in cars] == [False, True, False, False] and [c.off_track for c in cars] == [True, False, False, False]
    assert (me.last_lap, me.best_lap, me.class_lap_time) == (122.25, 121.75, 120.3248) and cleo.class_lap_time == 110.0
    assert [c.time_pct for c in cars] == pytest.approx([0.45, -1.0, 0.35, 0.08])  # je Klasse auf die eigene Runde bezogen; Ben: noch keine Zeit
    assert ben.last_lap is None and ben.best_lap == 123.0  # iRacing meldet -1, solange es keine Zeit gibt


def test_cars_that_are_not_in_the_world_are_left_out(source, ir):
    ir["CarIdxLapDistPct"][0] = -1.0
    assert [c.idx for c in source.cars()[0]] == [1, 2, 3]


@pytest.mark.parametrize("kind", ["Practice", "Open Qualify"])
def test_positions_count_only_in_the_race(source, ir, kind):
    """Im Training sortiert iRacing nach Bestzeit, das ist nicht der Platz auf der Strecke."""
    ir["SessionInfo"]["Sessions"][1]["SessionType"] = kind
    assert all(c.position == c.class_position == 0 for c in source.cars()[0])


def test_cars_without_the_optional_values(source, ir):
    for key in ("CarIdxPosition", "CarIdxClassPosition", "CarIdxClass", "CarIdxOnPitRoad", "CarIdxTrackSurface", "CarIdxLastLapTime", "CarIdxBestLapTime", "CarIdxEstTime"):
        del ir[key]
    me = source.cars()[0][2]
    assert (me.lap, me.pct, me.position, me.class_id, me.on_pit_road, me.off_track, me.last_lap, me.time_pct) == (7, 0.4, 0, 0, False, False, None, -1.0)


@pytest.mark.parametrize("key", ["DriverInfo", "CarIdxLap", "CarIdxLapDistPct"])
def test_no_cars_while_iracing_is_still_loading(source, ir, key):
    del ir[key]
    assert source.cars() is None


# --- Sitzung, Briefing, Strecke ---------------------------------------------------------


def test_session_info(source, ir):
    info = source.session_info()
    assert (info.track, info.track_config, info.track_name, info.track_id) == ("Road America", "Full Course", "roadamerica 2026 full", 596)
    assert (info.car, info.car_id, info.session_type, info.sector_starts) == ("Ferrari 296 GT3", 173, "Race", (0.4,))
    assert info.track_length_m == pytest.approx(6412.1)
    ir.clear()  # iRacing lädt noch; daran erkennt es die App
    info = source.session_info()
    assert (info.track, info.car, info.track_length_m, info.session_type, info.sector_starts) == ("unbekannt", "unbekannt", None, None, None)


@pytest.mark.parametrize("length, metres", [("5.79 km", 5790), ("", None), (None, None), ("lang", None)])
def test_track_length(source, ir, length, metres):
    ir["WeekendInfo"]["TrackLength"] = length
    assert source.session_info().track_length_m == (pytest.approx(metres) if metres else None)


@pytest.mark.parametrize("num, kind", [(0, "Open Qualify"), (1, "Race"), (2, None), (-1, None), (None, None)])
def test_session_type(source, ir, num, kind):
    ir["SessionNum"] = num
    assert source.current_session_type() == kind


def test_briefing_in_the_race(source):
    info = source.briefing_info()
    assert (info["grid_position"], info["grid_class_position"]) == (3, 2)  # iRacing zählt im Ergebnis ab 0
    assert (info["grid_ahead"], info["grid_behind"]) == ({"name": "Ana Alt", "user_id": 1000}, {"name": "Ben Bach", "user_id": 1001})
    assert (info["field_size"], info["class_size"]) == (4, 3)
    assert (info["time_total"], info["race_time_total"], info["laps_total"]) == (14400.0, 14400.0, None)
    assert (info["time_remain"], info["laps_remain"]) == (13500.0, None)  # 32767 Runden heißt unbegrenzt
    assert (info["fuel_level"], info["tank"], info["brake_bias"], info["tc"], info["abs"]) == (61.5, 108.0, 54.5, 4.0, None)
    assert (info["track_temp"], info["air_temp"]) == (31.0, 19.5)
    assert info["user"] == {"id": 1002, "name": "Ich Selbst"} and info["event_ids"] == [11, 22]
    assert info["incidents"] == {"team": None, "first": 45, "every": 15, "dq": None}
    assert (info["standing_start"], info["pace_car"], info["car_in_pits"], info["car_driver"]) == (False, "pits", False, "Ich Selbst")


def test_grid_from_the_current_places_without_a_qualifying(source, ir):
    del ir["QualifyResultsInfo"]
    info = source.briefing_info()
    assert (info["grid_position"], info["grid_class_position"]) == (3, 2)  # hier zählt iRacing ab 1
    assert (info["grid_ahead"]["name"], info["grid_behind"]["name"]) == ("Ana Alt", "Ben Bach")
    ir["CarIdxPosition"] = ir["CarIdxClassPosition"] = [0] * 6  # noch keine Plätze
    info = source.briefing_info()
    assert info["grid_position"] is info["grid_class_position"] is info["grid_ahead"] is info["grid_behind"] is None


def test_briefing_of_a_race_over_laps(source, ir):
    ir["SessionInfo"]["Sessions"][1].update(SessionLaps=20, SessionTime="unlimited")
    ir["SessionLapsRemainEx"], ir["SessionTimeRemain"] = 14, 604800.0
    info = source.briefing_info()
    assert (info["laps_total"], info["time_total"], info["laps_remain"], info["time_remain"]) == (20, None, 14, None)


@pytest.mark.parametrize("laps, lap_time, counts", [(120, 100.0, False), (12, 100.0, True), (120, None, True)])
def test_race_with_both_limits_ends_with_the_first(source, ir, laps, lap_time, counts):
    """Porsche Cup: 30 Minuten und 120 Runden. Mit den Runden gerechnet, fehlten "228 Liter bis ins Ziel"."""
    ir["SessionInfo"]["Sessions"][1].update(SessionLaps=laps, SessionTime="1800.0000 sec")
    ir["DriverInfo"]["DriverCarEstLapTime"] = lap_time
    ir["SessionLapsRemainEx"], ir["SessionTimeRemain"] = laps - 3, 1500.0
    info = source.briefing_info()
    assert (info["laps_total"], info["laps_remain"]) == ((laps, laps - 3) if counts else (None, None))
    assert (info["time_total"], info["time_remain"]) == (1800.0, 1500.0)


@pytest.mark.parametrize("state", [5, 6])
def test_no_time_is_left_after_the_checkered_flag(source, ir, state):
    """Danach zählt iRacing erst die Frist bis zum Ziel herunter, dann die Zeit, bis der Server schließt."""
    ir["SessionState"], ir["SessionTimeRemain"], ir["SessionLapsRemainEx"] = state, 126.8, 98
    info = source.briefing_info()
    assert (info["time_remain"], info["laps_remain"]) == (0.0, None)


def test_briefing_while_iracing_is_still_loading(source, ir):
    ir.clear()
    info = source.briefing_info()
    assert info["field_size"] is info["grid_position"] is info["session_type"] is info["fuel_level"] is info["user"] is info["tank"] is None


def test_track_info(source, ir):
    assert source.track_info() == {"side": 2, "flags": 0x4, "engine": 0x10, "water": 88.5, "oil": 101.0}
    ir.clear()
    assert set(source.track_info().values()) == {None}


# --- Setup und Reifen -------------------------------------------------------------------


def test_setup_info(source, ir):
    assert source.setup_info() is None  # noch nie in der Garage
    ir["CarSetup"] = {"UpdateCount": 3, "Chassis": {"LeftFront": {"Camber": "-4.0 deg", "LastHotPressure": "172 kPa"}}}
    assert source.setup_info() == {"name": "roadamerica_r.sto", "fixed": True, "modified": True, "values": {"Chassis.LeftFront.Camber": "-4.0 deg"}, "tyres": None}


def test_tyres_are_read_from_the_outside_in(source, ir):
    """iRacing nennt links, Mitte, rechts; beim rechten Reifen liegt außen rechts."""
    for wheel in ("LF", "RF", "LR", "RR"):
        ir.update({f"{wheel}tempC{pos}": t for pos, t in zip("LMR", (70.04, 80.0, 90.0))} | {f"{wheel}wear{pos}": w for pos, w in zip("LMR", (0.91, 0.95, 0.99))})
    tyres = source.tyre_info()
    assert tyres["LF"] == tyres["LR"] == {"temps": [70.0, 80.0, 90.0], "tread": [91.0, 95.0, 99.0], "hot_pressure": None}
    assert tyres["RF"] == tyres["RR"] == {"temps": [90.0, 80.0, 70.0], "tread": [99.0, 95.0, 91.0], "hot_pressure": None}
    del ir["RRwearM"]
    assert source.tyre_info() is None


# --- Verbindung und Boxenmenü -----------------------------------------------------------


def test_nothing_is_read_without_a_connection(source, ir):
    ir.is_connected = False
    assert [read() for read in (source.cars, source.briefing_info, source.track_info, source.pit_info, source.setup_info, source.tyre_info)] == [None] * 6
    assert not source.order_fuel(20) and not source.order_tyres(Order(frozenset({"lf"}))) and not source.order_extra("tearoff", True)
    assert ir.calls == []


def test_connect_starts_afresh_unless_connected(source, ir):
    assert source.connect() and ir.calls == []
    ir.is_connected = False
    assert not source.connect() and ir.calls == ["shutdown", "startup"]


def test_same_fields_as_the_simulator():
    """Sonst klappt etwas in der Demo und im Test, aber nicht im echten Rennen."""
    simulated = SimulatedSource(realtime=False, laps=1, opponents=3, session_type="Race")
    next(simulated.samples())
    real = IRacingSource.__new__(IRacingSource)
    real._ir, real._limited_by_time = SDK(CarSetup={"Chassis": {}}), (None, False)
    only_simulated = {"entry_pct", "exit_pct"}  # wo die Boxengasse liegt, lernt die App beim Fahren
    for name in ("briefing_info", "pit_info", "track_info", "setup_info"):
        assert set(getattr(real, name)()) == set(getattr(simulated, name)()) - only_simulated, name
    assert set(real.briefing_info()["weather"]) == set(simulated.briefing_info()["weather"])
