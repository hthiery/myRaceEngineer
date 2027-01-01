"""Merkt die App, wenn iRacing nach einem Update etwas anders liefert?"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from myraceengineer import iracing_check
from myraceengineer.live import LiveSession
from myraceengineer.recorder import SessionRecorder, read_session
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry import iracing
from myraceengineer.telemetry.expected import DRIVER, OPTIONAL, PRESENT, SECTIONS, SESSION, TYPES, VALUES, describe, deviations
from myraceengineer.telemetry.iracing import IRacingSource
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import NullSpeaker


class SDK(dict):
    """Liefert alles so, wie es sein soll; Angaben zur Sitzung sind die Einträge des dict."""

    def __init__(self):
        super().__init__({section: dict.fromkeys(keys) for section, keys in SECTIONS.items()})
        self["DriverInfo"]["Drivers"], self["SessionInfo"]["Sessions"] = [dict.fromkeys(DRIVER)], [dict.fromkeys(SESSION)]
        self._var_headers_dict = {name: SimpleNamespace(type=TYPES.index(types[-1]), count=1, unit=unit) for name, (types, unit) in VALUES.items()}
        self._var_headers_dict |= {name: SimpleNamespace(type=2, count=64, unit="") for name in PRESENT}

    def __missing__(self, key):
        return None


@pytest.fixture
def ir():
    return SDK()


def test_nothing_to_report(ir):
    assert deviations(ir) == []
    ir._var_headers_dict["Neu"] = SimpleNamespace(type=4, count=1, unit="")  # neue Werte stören nicht
    ir._var_headers_dict["Lap"].type = TYPES.index("I")  # ganze Zahl bleibt ganze Zahl
    ir["DriverInfo"]["Drivers"] = []  # noch niemand da
    assert deviations(ir) == []


def test_missing_values_and_other_units(ir):
    del ir._var_headers_dict["Speed"], ir._var_headers_dict["CarIdxLap"]
    ir._var_headers_dict["FuelLevel"].unit = "gal"
    ir._var_headers_dict["Gear"].type = TYPES.index("f")
    ir._var_headers_dict["RPM"].count = 6  # auf einmal eine Liste
    found = deviations(ir)
    assert found == [{"name": "FuelLevel", "problem": "unit", "unit": "gal", "expected": "l"}, {"name": "Gear", "problem": "type"},
                     {"name": "RPM", "problem": "type"}, {"name": "Speed", "problem": "missing"}, {"name": "CarIdxLap", "problem": "missing"}]
    assert describe(found).startswith("FuelLevel in „gal“ statt „l“, Gear hat einen anderen Typ, ") and describe(found).endswith("CarIdxLap fehlt")


def test_session_data(ir):
    del ir["WeekendInfo"]["TrackLength"], ir["DriverInfo"]["Drivers"][0]["UserName"], ir["SessionInfo"]
    assert [d["name"] for d in deviations(ir)] == ["WeekendInfo.TrackLength", "SessionInfo.Sessions", "DriverInfo.Drivers.UserName"]


def test_every_value_the_source_reads_is_checked():
    """Wer einen neuen Wert liest, trägt ihn in expected.py ein."""
    text = Path(iracing.__file__).read_text(encoding="utf-8")
    read = set(re.findall(r'\b_?ir\["(\w+)"\]', text)) | set(re.findall(r'"(\w+)"', " ".join(re.findall(r"for (?:k|name) in \(([^)]*)\)", text))))
    sections = {*SECTIONS, "QualifyResultsInfo", "SplitTimeInfo", "CarSetup"}  # die letzten drei gibt es nicht immer
    assert len(read) > 50 and read - sections <= {*VALUES, *PRESENT, *OPTIONAL}
    unused = {*VALUES, *PRESENT, *OPTIONAL} - read
    assert all(re.fullmatch(r"[LR][FR](tempC|wear)[LMR]", name) for name in unused)


def test_a_check_that_fails_does_not_stop_the_connection(capsys):
    source = IRacingSource.__new__(IRacingSource)
    source._ir = {}  # etwa nach einem Umbau von pyirsdk
    assert source.deviations() == [] and "nicht prüfbar" in capsys.readouterr().out


def test_from_the_connection_to_log_and_dashboard(tmp_path, capsys):
    class Source(SimulatedSource):
        def session_info(self):
            return SessionInfo("Teststrecke", "Testauto", build="2026.12.16.02")

        def deviations(self):
            return [{"name": "Speed", "problem": "missing"}]

    rt = Runtime(SettingsStore(None), lambda v: NullSpeaker(), None, tmp_path / "sessions", tmp_path / "voices", record=True)
    try:
        session, _ = rt.begin(Source(laps=1))
        status = iracing_check.check(session)
        assert (status["build"], status["deviations"]) == ("2026.12.16.02", [{"name": "Speed", "problem": "missing"}])
        out = capsys.readouterr().out
        assert "iRacing 2026.12.16.02" in out and "anders als erwartet: Speed fehlt" in out
    finally:
        rt.end()
        rt.close()
    assert iracing_check.check(LiveSession())["deviations"] == []


def test_build_is_recorded(tmp_path):
    recorder = SessionRecorder(tmp_path, SessionInfo("Teststrecke", "Testauto", build="2026.12.16.02"))
    assert read_session(recorder.path)["build"] == "2026.12.16.02"
