"""Der Windows-Installer, soweit es ohne Bauen geht; die fertige Datei prüft installer/check.py auf GitHub."""

import importlib.util
import re
import struct
import sys
from pathlib import Path

import pytest

from myraceengineer import about, updates
from myraceengineer.tray import icon_png

ROOT = Path(__file__).parents[1]
FOLDER = ROOT / "installer"


@pytest.fixture
def build():
    spec = importlib.util.spec_from_file_location("installer_build", FOLDER / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_package_is_pinned_with_a_hash_and_named_in_about():
    lines = [x for x in (FOLDER / "requirements.txt").read_text(encoding="utf-8").splitlines() if x and not x.startswith("#")]
    # Dependabot trägt die Prüfsummen aller Dateien einer Version ein
    names = {re.fullmatch(r"([\w.-]+)==\S+( --hash=sha256:[0-9a-f]{64})+", x)[1].lower() for x in lines}
    assert names == {p.package.lower() for p in about.PARTS if p.package and not p.optional}
    wanted = re.search(r"\ndependencies = \[(.*?)\n\]", (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.S)[1]
    assert {n.lower() for n in re.findall(r'^    "([\w-]+)', wanted, re.M)} <= names


def test_version_for_the_file_properties(build):
    assert build.numeric("0.5.2-dev.86+6001d70.dirty") == "0.5.2.86"
    assert build.numeric("1.2.3") == "1.2.3.0"


def test_icon_holds_every_size(build, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "BUILD", tmp_path)
    monkeypatch.setattr(build, "ICON_SIZES", (16, 32))
    (tmp_path / "icons").mkdir()
    for size in (16, 32):
        (tmp_path / "icons" / f"{size}.png").write_bytes(icon_png(size))
    build.write_icon(tmp_path / "x.ico")
    data = (tmp_path / "x.ico").read_bytes()
    assert struct.unpack("<HHH", data[:6]) == (0, 1, 2)
    for i, size in enumerate((16, 32)):
        width, length, offset = data[6 + 16 * i], *struct.unpack("<II", data[14 + 16 * i:22 + 16 * i])
        assert width == size and data[offset:offset + length] == icon_png(size)


def test_app_knows_whether_the_installer_set_it_up(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python" / "pythonw.exe"))
    assert not updates.installed()
    (tmp_path / "unins000.exe").touch()
    assert updates.installed()


def test_setup_restarts_the_app_after_an_update():
    script = (FOLDER / "myRaceEngineer.iss").read_text(encoding="utf-8-sig")
    [line] = [x for x in script.splitlines() if x.endswith("Check: Updating")]
    assert "--port {param:update|" in line and "skipifsilent" not in line


def test_setup_and_check_use_the_same_id():
    app_id = re.search(r"AppId=\{(\{[0-9A-F-]+\})", (FOLDER / "myRaceEngineer.iss").read_text(encoding="utf-8-sig"))[1]
    assert app_id in (FOLDER / "check.py").read_text(encoding="utf-8")
