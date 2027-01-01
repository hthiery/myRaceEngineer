"""IRacingSource gegen eine Attrappe der iRacing-Bibliothek mit künstlicher Uhr."""

import math
import sys
import types
from collections import defaultdict

import pytest

HZ = 60


class FakeSDK:
    """Wie pyirsdk: freeze wartet auf das nächste Datensignal; ein verpasstes Signal ist weg."""

    def __init__(self, clock, ticks, on_track=lambda tick: True, signalled=False):
        self.clock, self.ticks, self.on_track, self.signalled = clock, ticks, on_track, signalled
        self.is_initialized = True
        self.tick = 0
        self.reads = 0

    @property
    def is_connected(self):
        return self.clock.now * HZ < self.ticks

    def freeze_var_buffer_latest(self):
        self.reads += 1
        if not self.signalled:
            self.clock.now = (math.floor(self.clock.now * HZ + 1e-6) + 1) / HZ
        self.tick = math.floor(self.clock.now * HZ + 1e-6)

    def unfreeze_var_buffer_latest(self):
        pass

    def __getitem__(self, key):
        values = defaultdict(float, SessionTick=self.tick, SessionTime=self.tick / HZ,
                             IsOnTrack=self.on_track(self.tick), Lap=1, Gear=3)
        return values[key]


@pytest.fixture
def make_source(monkeypatch):
    from myraceengineer.telemetry import iracing

    clock = types.SimpleNamespace(now=0.0)

    def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(iracing, "time", types.SimpleNamespace(sleep=sleep, monotonic=lambda: clock.now))

    def make(ticks, **kw):
        sdk = FakeSDK(clock, ticks, **kw)
        monkeypatch.setitem(sys.modules, "irsdk", types.SimpleNamespace(IRSDK=lambda: sdk))
        monkeypatch.setattr(sys, "platform", "win32")
        return iracing.IRacingSource(), sdk, clock

    return make


def test_every_tick_is_delivered(make_source):
    source, _, clock = make_source(300)
    times = []
    for s in source.samples():
        times.append(round(s.session_time * HZ))
        clock.now += 0.004  # Verarbeitung dauert auch etwas
    assert times == list(range(1, 301))


def test_no_duplicates_and_no_busy_loop_when_signal_stays_set(make_source):
    source, sdk, _ = make_source(60, signalled=True)
    times = [round(s.session_time * HZ) for s in source.samples()]
    assert times == list(range(0, 60))
    assert sdk.reads < 60 * 12  # höchstens alle 2 ms nachsehen


def test_only_on_track(make_source):
    source, _, _ = make_source(100, on_track=lambda tick: tick > 50)
    assert [round(s.session_time * HZ) for s in source.samples()] == list(range(51, 101))


def test_empty_first_sample_after_getting_in_is_skipped(make_source, monkeypatch):
    """Direkt nach dem Einsteigen meldet iRacing einmal Runde 0 auf der Ziellinie."""
    source, sdk, _ = make_source(20)
    values = type(sdk).__getitem__
    monkeypatch.setattr(type(sdk), "__getitem__", lambda self, key: {"Lap": 0 if self.tick == 5 else 90, "LapDistPct": 0.0 if self.tick == 5 else 0.98}.get(key, values(self, key)))
    assert [round(s.session_time * HZ) for s in source.samples()] == [t for t in range(1, 21) if t != 5]


def test_idle_once_a_second_while_not_in_the_car(make_source):
    source, _, clock = make_source(300, on_track=lambda tick: tick > 180)
    calls = []
    source.idle = lambda: calls.append(clock.now)
    list(source.samples())
    assert len(calls) == 3 and max(calls) <= 3.0


def test_remaining_time_runs_on_after_leaving_the_car(make_source, tmp_path):
    from myraceengineer.controller import LiveController
    from myraceengineer.feed import feed, make_engineer
    from myraceengineer.live import LiveSession
    from myraceengineer.settings import SettingsStore
    from myraceengineer.telemetry.models import SessionInfo
    from myraceengineer.voice.speaker import NullSpeaker

    source, sdk, _ = make_source(300, on_track=lambda tick: tick <= 60)  # nach einer Sekunde steigt der Fahrer aus
    base = type(sdk)

    class Timed(base):
        def __getitem__(self, key):
            if key in ("DriverInfo", "SessionInfo", "QualifyResultsInfo", "WeekendInfo", "SessionNum"):
                return None
            special = {"SessionTimeRemain": 600 - self.tick / HZ, "SessionLapsRemainEx": 32767}
            return special[key] if key in special else super().__getitem__(key)

    sdk.__class__ = Timed
    for name in ("cars", "pit_info", "track_info", "setup_info"):
        setattr(source, name, lambda: None)
    source.standings = list
    store, info = SettingsStore(tmp_path / "settings.json"), SessionInfo("Teststrecke", "Testauto")
    engineer = make_engineer(store.get(), info)
    session = LiveSession(info=info, engineer=engineer)
    ctl = LiveController(store, session, engineer, info, lambda *a, **kw: NullSpeaker())
    for _ in feed(source, session, ctl):
        pass
    state = session.snapshot()
    assert 595 <= state["session_time_remain"] < 597 and state["session_laps_remain"] is None
    assert state["gear"] == 3 and state["lap"] == 1  # alles andere bleibt beim letzten Messpunkt


@pytest.mark.skipif(sys.platform == "win32", reason="Linux")
def test_no_connection_attempt_outside_windows():
    from myraceengineer.cli import main
    from myraceengineer.telemetry.iracing import IRacingSource

    with pytest.raises(RuntimeError, match="nur unter Windows"):
        IRacingSource()
    with pytest.raises(SystemExit, match="mre live --sim"):
        main(["live"])


@pytest.mark.parametrize("info, starts", [
    ({"Sectors": [{"SectorNum": 0, "SectorStartPct": 0.0}, {"SectorNum": 1, "SectorStartPct": 0.31},
                  {"SectorNum": 2, "SectorStartPct": 0.72}]}, (0.31, 0.72)),
    ({"Sectors": [{"SectorNum": 0, "SectorStartPct": 0.0}]}, None),
    ({"Sectors": [{"SectorNum": 0}]}, None),
    ({"Sectors": None}, None),
    (None, None),
    (0.0, None),
])
def test_sector_starts_of_the_track(info, starts):
    from myraceengineer.telemetry.iracing import _sector_starts

    assert _sector_starts(info) == starts


def test_pit_info(make_source):
    source, sdk, _ = make_source(100)
    values = {"DriverInfo": {"DriverCarFuelMaxLtr": 120.0, "DriverCarMaxFuelPct": 0.5, "DriverPitTrkPct": 0.98},
              "WeekendInfo": {"TrackPitSpeedLimit": "72.42 kph"}, "EngineWarnings": 0x11, "PlayerTrackSurface": 2,
              "PlayerCarInPitStall": True, "PitstopActive": True, "PitRepairLeft": 12.5, "PitOptRepairLeft": 0.0,
              "PitSvFlags": 0x1F, "PitSvFuel": 42.0, "PitSvTireCompound": 1, "WeatherDeclaredWet": False, "FastRepairAvailable": 1}
    values["DriverInfo"]["DriverTires"] = [{"TireIndex": 0, "TireCompoundType": "Hard"}, {"TireIndex": 1, "TireCompoundType": "Wet"}]
    type(sdk).__getitem__, original = lambda self, key: values.get(key), type(sdk).__getitem__
    try:
        info = source.pit_info()
        assert info["limit"] == pytest.approx(20.117, abs=0.01) and info["tank"] == 60 and info["repair"] == 12.5
        assert info["stall_pct"] == 0.98 and info["work"] == 0x1F and info["fuel_add"] == 42.0
        assert info["compounds"] == ["dry", "wet"] and info["compound"] == "wet" and info["wet_allowed"] is False and info["fast_repairs"] == 1
        assert info["limiter"] and info["approaching"] and info["in_stall"] and info["service"]
        values.clear()  # Auto ohne diese Werte
        assert source.pit_info() == {"limit": None, "limiter": None, "approaching": False, "in_stall": False,
                                     "service": False, "tank": None, "stall_pct": None, "work": None, "fuel_add": None,
                                     "repair": None, "repair_opt": None, "compounds": [], "compound": None, "wet_allowed": None, "fast_repairs": None}
    finally:
        type(sdk).__getitem__ = original


@pytest.mark.parametrize("text, speed", [("80.00 kph", 22.22), ("45.00 mph", 20.12), ("", None), (None, None), ("x y", None)])
def test_pit_speed_limit_units(text, speed):
    from myraceengineer.telemetry.iracing import _parse_speed

    assert _parse_speed(text) == (pytest.approx(speed, abs=0.01) if speed else None)
