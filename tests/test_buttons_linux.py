"""Lenkradknöpfe unter Linux; die Gerätedatei ist hier eine benannte Pipe."""

import os
import struct
import sys

import pytest

from myraceengineer import buttons
from myraceengineer.buttons import ButtonWatcher, LinuxInput

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="nur Linux")


def event(number, value, kind=1):
    return struct.pack("=IhBB", 0, value, kind, number)


@pytest.fixture
def wheel(tmp_path):
    dev, sysfs = tmp_path / "dev", tmp_path / "sys"
    ids = sysfs / "js0" / "device" / "id"
    ids.mkdir(parents=True)
    dev.mkdir()
    (ids / "vendor").write_text("2433\n")
    (ids / "product").write_text("f402\n")
    (sysfs / "js0" / "device" / "name").write_text("Test Wheel\n")
    os.mkfifo(dev / "js0")
    keep = os.open(dev / "js0", os.O_RDWR | os.O_NONBLOCK)
    yield dev, sysfs, keep
    os.close(keep)


def test_reads_buttons(wheel):
    dev, sysfs, fd = wheel
    src = LinuxInput(dev, sysfs)
    assert src.problem() is None and src.pressed() == set()
    os.write(fd, event(11, 1, 0x81) + event(4, 1) + event(4, 1, kind=2) + event(40, 1))  # Anfangszustand, Knopf, Achse, Nr. 41
    assert src.pressed() == {"joy:2433:F402:12", "joy:2433:F402:5"}
    assert src.is_pressed("joy:2433:F402:5") and not src.is_pressed("key:120")
    os.write(fd, event(4, 0))
    assert not src.is_pressed("joy:2433:F402:5")
    src.close()


def test_name_and_missing_wheel(wheel, tmp_path):
    _, sysfs, _ = wheel
    assert buttons._linux_name("2433:F402", sysfs) == "Test Wheel"
    assert buttons._linux_name("0000:0001", sysfs) == "0000:0001"
    with pytest.raises(ValueError, match="Kein Lenkrad"):
        ButtonWatcher(dict, lambda action: None, LinuxInput(tmp_path / "leer", sysfs)).learn(0.1)


def test_unplugged_and_plugged_in_again(wheel, monkeypatch):
    dev, sysfs, fd = wheel
    monkeypatch.setattr(buttons, "RESCAN_S", 0)
    src = LinuxInput(dev, sysfs)
    real = os.read

    def gone(*args):
        raise OSError(19, "No such device")

    monkeypatch.setattr(buttons.os, "read", gone)
    assert src.pressed() == set() and src.problem()
    monkeypatch.setattr(buttons.os, "read", real)
    assert not src.is_pressed("joy:2433:F402:5")  # sucht neu
    os.write(fd, event(4, 1))
    assert src.is_pressed("joy:2433:F402:5")
    src.close()
