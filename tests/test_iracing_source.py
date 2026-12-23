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
