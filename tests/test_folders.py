"""Wo Einstellungen und Daten liegen, und der Umzug aus dem früheren Ordner."""

import argparse
import sys
from dataclasses import fields
from pathlib import Path

import pytest

from myraceengineer import folders
from myraceengineer.folders import Folders, resolve


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Installierte Anwendung in einem leeren Benutzerordner."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.delenv(f"XDG_{name}_HOME", raising=False)
    monkeypatch.setattr(folders, "_source_dir", lambda: None)
    (tmp_path / "home").mkdir()
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    return tmp_path / "home"


@pytest.fixture(params=["win32", "linux"])
def platform(request, monkeypatch):
    monkeypatch.setattr(sys, "platform", request.param)
    return request.param


OLD = {"settings.json": "neu", "settings.v9.json": "alt", "discord.json": "d", "app.log": "l", "app.log.1": "l1", "sessions/a/lap_001.csv": "r",
       "imports/x.csv": "i", "voices/v.onnx": "v", "garage61/g.csv": "g"}


def fill(base):
    for name, text in OLD.items():
        (base / name).parent.mkdir(parents=True, exist_ok=True)
        (base / name).write_text(text)


def content(base):
    return {p.relative_to(base).as_posix(): p.read_text() for p in base.rglob("*") if p.is_file()} if base.is_dir() else {}


def test_tests_never_use_the_real_folders(tmp_path_factory, platform):
    base = tmp_path_factory.getbasetemp()
    assert all(getattr(resolve(), f.name).is_relative_to(base) for f in fields(Folders))
    assert Path.cwd().is_relative_to(base) and folders._old_home().is_relative_to(base)


def test_windows_keeps_everything_in_one_folder(home, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    base = tmp_path / "local" / "myRaceEngineer"
    assert resolve() == Folders(base / "settings.json", base / "sessions", base / "imports", base / "voices", base / "garage61", base / "app.log")
    monkeypatch.delenv("LOCALAPPDATA")
    assert resolve().settings == home / "AppData" / "Local" / "myRaceEngineer" / "settings.json"
    assert not base.exists()  # Nachsehen legt nichts an


def test_linux_follows_xdg(home, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    data = home / ".local/share/myraceengineer"
    assert resolve() == Folders(home / ".config/myraceengineer/settings.json", data / "sessions", data / "imports", data / "voices",
                                home / ".cache/myraceengineer/garage61", home / ".local/state/myraceengineer/app.log")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", "relativ")  # gilt laut XDG nicht
    assert resolve().settings == tmp_path / "cfg/myraceengineer/settings.json" and resolve().voices == data / "voices"


def test_data_in_place_comes_first(home, tmp_path, monkeypatch, platform):
    source, work = tmp_path / "source", tmp_path / "work"
    (work / "data").mkdir()  # irgendein fremder Ordner data
    assert resolve() == folders.system()
    monkeypatch.setattr(folders, "_source_dir", lambda: source)
    (source / "data").mkdir(parents=True)
    assert resolve() == Folders.beside(source / "data" / "settings.json")
    (work / "data" / "sessions").mkdir()
    assert resolve() == Folders.beside(work / "data" / "settings.json")


def test_source_without_data_uses_the_user_folders_on_linux(home, tmp_path, monkeypatch, platform):
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr(folders, "_source_dir", lambda: source)
    found = resolve()
    assert found == (Folders.beside(source / "data" / "settings.json") if platform == "win32" else folders.system())
    assert not (source / "data").exists()
    (source / "data").mkdir()  # kommt der Ordner später dazu, bleibt eine laufende Anwendung nach einem Neustart bei ihrem Platz
    assert resolve(str(found.settings), str(found.sessions)) == found


def test_command_line_wins(home, tmp_path, platform):
    fill(home / "myRaceEngineer" / "data")
    own = resolve(str(tmp_path / "x" / "s.json"))
    assert own == Folders.beside(tmp_path / "x" / "s.json")
    assert content(home / "myRaceEngineer" / "data") == OLD  # dabei zieht nichts um
    assert resolve(str(tmp_path / "x" / "s.json"), str(tmp_path / "y" / "laps")).imports == tmp_path / "y" / "imports"
    found = folders.system()  # so ruft der Wächter die Anwendung auf
    assert resolve(str(found.settings), str(found.sessions)) == found


def test_old_data_moves_once(home, platform, capsys, monkeypatch):
    fill(home / "myRaceEngineer" / "data")
    monkeypatch.chdir(home)
    new = resolve()
    assert new == folders.system() and not (home / "myRaceEngineer").exists()
    assert new.settings.read_text() == "neu" and (new.settings.with_name("settings.v9.json")).read_text() == "alt"
    assert new.settings.with_name("discord.json").read_text() == "d"
    assert (new.log.read_text(), new.log.with_name("app.log.1").read_text()) == ("l", "l1")
    assert [content(d) for d in (new.sessions, new.imports, new.voices, new.garage61)] == [
        {"a/lap_001.csv": "r"}, {"x.csv": "i"}, {"v.onnx": "v"}, {"g.csv": "g"}]
    assert "übernommen" in capsys.readouterr().out
    assert resolve() == new and capsys.readouterr().out == ""


def test_old_folder_as_working_directory_moves_too(home, platform, monkeypatch):
    fill(home / "myRaceEngineer" / "data")
    monkeypatch.chdir(home / "myRaceEngineer")
    assert resolve() == folders.system() and resolve().settings.read_text() == "neu"


def test_move_never_overwrites_and_leaves_foreign_files(home, platform):
    old, new = home / "myRaceEngineer" / "data", folders.system()
    fill(old)
    (old / "notiz.txt").write_text("fremd")
    new.settings.parent.mkdir(parents=True)
    new.settings.write_text("schon da")
    assert resolve() == new and new.settings.read_text() == "schon da" and new.sessions.is_dir()
    assert content(old) == {"notiz.txt": "fremd", "settings.json": "neu"}


def test_failed_move_is_undone(home, platform, monkeypatch, capsys):
    old = home / "myRaceEngineer" / "data"
    fill(old)
    rename = Path.rename

    def locked(self, target):
        if self == old / "voices":
            raise PermissionError("gesperrt")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", locked)
    found = resolve()
    assert found == Folders.beside(old / "settings.json") and content(old) == OLD
    assert "gesperrt" in capsys.readouterr().out
    assert resolve(str(found.settings), str(found.sessions)) == found  # der Wächter bleibt dabei


def test_a_source_checkout_in_the_old_place_is_left_alone(home, platform):
    fill(home / "myRaceEngineer" / "data")
    (home / "myRaceEngineer" / "pyproject.toml").write_text("")
    assert resolve() == folders.system() and content(home / "myRaceEngineer" / "data") == OLD


def test_commands_use_the_folders(home, platform):
    from myraceengineer.cli import _folders, build_parser

    for command in (["live"], ["dashboard"], ["voices"], ["say", "x"], ["app"]):
        assert _folders(build_parser().parse_args(command)) == folders.system()
    args = argparse.Namespace(config="a/s.json", data_dir=None)
    assert _folders(args) is _folders(args) and args.folders.voices == Path("a/voices")
