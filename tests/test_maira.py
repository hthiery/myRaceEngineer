import mmap
import struct
import sys

import pytest

from myraceengineer import maira
from myraceengineer.garage61 import Garage61Service
from myraceengineer.maira import HOLD_S, LAYOUT, SIZE, STALE_S, WINDOW_S, Frame, MairaLink, Meter, UnknownLayout, parse, read_memory
from myraceengineer.phrases import speak_ffb
from myraceengineer.runtime import Runtime
from myraceengineer.settings import DEFAULTS, SettingsError, SettingsStore, validate
from myraceengineer.voice.speaker import NullSpeaker
from test_devtools import call, wait_for


def memory(layout=LAYOUT, index=1, tick=7, output=0.4, clipping=False, strength=0.55):
    """So legt MAIRA die Werte ab; in den beiden anderen Puffern steht Veraltetes."""
    data = bytearray(SIZE)
    struct.pack_into("<ii", data, 0, layout, index)
    for i in range(3):
        at, now = 8 + i * 16912, i == index
        struct.pack_into("<iff4?", data, at, tick if now else 1, 12.0, output if now else 5.0, clipping if now else True, False, False, False)
        struct.pack_into("<f", data, at + 56, strength if now else 9.0)
    return bytes(data)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_reads_the_buffer_written_last(index):
    frame = parse(memory(index=index))
    assert frame is not None and frame.tick == (7, index) and frame.strength == pytest.approx(0.55) and not frame.clipping


@pytest.mark.parametrize(("output", "flag", "clipping"), [(0.98, False, False), (0.99, False, True), (-1.0, False, True), (0.2, True, True)])
def test_clipping_from_full_force_or_mairas_own_flag(output, flag, clipping):
    frame = parse(memory(output=output, clipping=flag))
    assert frame is not None and frame.clipping is clipping


def test_unknown_or_empty_memory_gives_no_values():
    assert parse(bytes(SIZE)) is None and parse(memory(output=float("nan"))) is None
    for data in (memory(layout=LAYOUT + 1), memory(layout=LAYOUT - 1)[:8], struct.pack("<ii", LAYOUT, 3)):
        with pytest.raises(UnknownLayout):
            parse(data)


def test_share_short_hold_and_end_of_the_values():
    meter = Meter()
    assert meter.view(0) is None
    for i in range(100):
        meter.add(i * 0.1, Frame((i, 0), 0.5, i == 99))
    assert meter.view(9.9) == {"strength": 50, "clipping": True, "clipping_pct": 1}
    assert meter.view(9.9 + HOLD_S + 0.1)["clipping"] is False
    meter.add(9.9 + STALE_S, Frame((99, 0), 0.5, True))  # derselbe Stand: MAIRA schreibt nicht mehr
    assert meter.view(9.9 + STALE_S + 0.1) is None
    meter.add(10 + WINDOW_S, Frame((100, 0), 0.6, False))
    assert meter.view(10 + WINDOW_S) == {"strength": 60, "clipping": False, "clipping_pct": 0}


@pytest.mark.skipif(sys.platform != "win32", reason="nur unter Windows")
def test_real_shared_memory_is_only_read_and_released(monkeypatch):
    """Mit eigenem Namen, damit ein laufendes MAIRA nichts davon merkt."""
    monkeypatch.setattr(maira, "MEMORY_NAME", "Local\\myRaceEngineerTest")
    assert read_memory() is None and read_memory() is None  # legt ihn nicht selbst an
    with mmap.mmap(-1, 60000, tagname=maira.MEMORY_NAME) as shared:
        shared[:SIZE] = memory()
        assert read_memory() == memory()
    assert read_memory() is None  # nichts mehr offen
    with mmap.mmap(-1, 16, tagname=maira.MEMORY_NAME) as shared:  # viel kleinerer Aufbau
        shared[:8] = struct.pack("<ii", 3, 0)
        with pytest.raises(UnknownLayout):
            parse(read_memory() or b"")


@pytest.fixture
def link():
    links = []

    def start(read, supported=True):
        links.append(MairaLink(SettingsStore(None), read, supported))
        return links[-1]

    yield start
    for x in links:
        x.close()


def test_link_reads_only_while_switched_on(link, monkeypatch, capsys):
    monkeypatch.setattr(maira, "RETRY_S", 0.01)
    source, reads = {"data": None}, []
    x = link(lambda: reads.append(1) or source["data"])
    assert x.status() == {"state": "off"} and x.view() is None and not reads
    x.store.update({"maira": {"enabled": True}})
    wait_for(lambda: reads)
    assert x.status() == {"state": "waiting"} and x.view() is None
    source["data"] = memory(output=1.0)
    wait_for(lambda: x.view())
    assert x.status() == {"state": "ok", "strength": 55, "clipping": True, "clipping_pct": 100}
    source["data"] = memory(layout=LAYOUT + 1)
    wait_for(lambda: x.status() == {"state": "version"})
    assert x.view() is None
    x.store.update({"maira": {"enabled": False}})
    x._thread.join(2)
    assert not x._thread.is_alive() and x.status() == {"state": "off"}
    assert capsys.readouterr().out.count("MAIRA") == 1  # nur einmal gemeldet


def test_other_systems_do_not_even_try(link):
    x = link(lambda: pytest.fail("nicht lesen"), supported=False)
    x.store.update({"maira": {"enabled": True}})
    assert x._thread is None and x.status() == {"state": "unsupported"}


def test_setting():
    assert DEFAULTS["maira"] == {"enabled": False}
    with pytest.raises(SettingsError):
        validate({"maira": {"enabled": 1}})


def test_demo_shows_made_up_values_only_when_switched_on(tmp_path):
    store = SettingsStore(None)
    runtime = Runtime(store, lambda v: NullSpeaker(), Garage61Service(store, tmp_path / "g61"), tmp_path / "sessions", tmp_path / "voices")
    runtime.maira._supported = False  # unabhängig davon, ob hier gerade MAIRA läuft
    try:
        server = runtime.open_dashboard("127.0.0.1", 0)
        assert b'"state": "off"' in call(server.url + "api/maira")[1]
        runtime.demo.start(scenario="battle")
        wait_for(lambda: runtime.snapshot().get("connected"))
        assert runtime.snapshot()["maira"] is None
        ask = lambda text: runtime.controller.on_spoken(text)[1]  # noqa: E731
        assert ask("Wie stark ist das Force Feedback?").startswith("Die Werte von MAIRA sind ausgeschaltet.")
        store.update({"maira": {"enabled": True}})
        assert runtime.snapshot()["maira"]["strength"] == 55
        assert ask("Wie stark ist das Force Feedback?") == "Force Feedback 55 Prozent."
        assert ask("Habe ich Clipping?") == "Clipping 4 Prozent in den letzten 30 Sekunden."
        runtime.demo.stop()
        assert runtime.snapshot()["maira"] is None
    finally:
        runtime.close()


def test_spoken_answers():
    values = {"state": "ok", "strength": 60, "clipping": False, "clipping_pct": 0}
    assert speak_ffb("ffb", values, "de") == "Force Feedback 60 Prozent." and speak_ffb("ffb", values, "en") == "Force feedback 60 percent."
    assert speak_ffb("clipping", values, "de") == "Kein Clipping in den letzten 30 Sekunden."
    for state in ("waiting", "version", "unsupported"):
        assert speak_ffb("clipping", {"state": state}, "de") == "Von MAIRA kommen keine Werte."


def test_question_is_answered_from_maira_with_and_without_a_session(tmp_path):
    from myraceengineer.telemetry.simulated import SimulatedSource

    store = SettingsStore(None)
    store.update({"voice": {"enabled": False}})
    runtime = Runtime(store, lambda v: NullSpeaker(), Garage61Service(store, tmp_path / "g61"), tmp_path / "sessions", tmp_path / "voices", record=False)
    runtime.maira.status = lambda: {"state": "ok", "strength": 48, "clipping": False, "clipping_pct": 2}
    try:
        assert runtime._on_spoken("Wie stark ist das Force Feedback?") == {"kind": "sure", "intents": ["ffb"], "answer": "Force Feedback 48 Prozent."}
        assert runtime.dev.hear("Habe ich Clipping?")["text"].startswith("Clipping 2 Prozent")
        runtime.begin(SimulatedSource(realtime=False))
        assert runtime.controller is not None and runtime._on_spoken("Habe ich Clipping?")["answer"].startswith("Clipping 2 Prozent")
    finally:
        runtime.close()
