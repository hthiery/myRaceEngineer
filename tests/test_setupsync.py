import json
import os
import subprocess
import sys
import time

import pytest

from myraceengineer import setupsync
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.setupsync import SetupSync, chosen, matches, scan
from myraceengineer.voice.speaker import NullSpeaker
from test_devtools import call, wait_for


class Folders:
    """Zwei Ordner und ein Abgleich, der nur auf Zuruf läuft."""

    def __init__(self, base):
        self.base, self.own, self.shared = base, base / "setups", base / "drive"
        self.own.mkdir()
        self.shared.mkdir()
        self.driving = False
        self.store = SettingsStore(None)
        self.sync = SetupSync(self.store, base / "data", lambda: self.driving, lambda: self.own)
        self.sync._start = lambda: None  # kein Thread
        self.store.update({"setups": {"enabled": True, "folder": str(self.shared)}})

    def put(self, root, name, text, age=100):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (time.time() - age,) * 2)

    def round(self, **kw):
        self.sync.sync_now(**kw)
        self.sync.round()
        return self.sync.status()

    def files(self, root):
        return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def two(tmp_path):
    f = Folders(tmp_path)
    yield f
    f.sync.close()


def test_new_setups_go_both_ways_and_nothing_else(two):
    two.put(two.own, "bmwm4gt3/spa.sto", "A")
    two.put(two.own, "bmwm4gt3/-Current-", "wechselt ständig")
    two.put(two.own, "bmwm4gt3/runde.ld", "Telemetrie")
    two.put(two.shared, "ferrari296gt3/team/monza.STO", "B")
    two.put(two.shared, ".trash/alt.sto", "X")
    s = two.round()
    assert (s["state"], s["count"], s["failed_count"]) == ("ok", 2, 0)
    assert two.files(two.shared) == {"bmwm4gt3/spa.sto": "A", "ferrari296gt3/team/monza.STO": "B", ".trash/alt.sto": "X"}
    assert two.files(two.own).keys() == {"bmwm4gt3/spa.sto", "bmwm4gt3/-Current-", "bmwm4gt3/runde.ld", "ferrari296gt3/team/monza.STO"}
    assert {(n["name"], n["folder"], n["to"]) for n in s["news"]} == {("spa", "bmwm4gt3", "shared"), ("monza", "ferrari296gt3/team", "own")}
    assert abs((two.own / "ferrari296gt3/team/monza.STO").stat().st_mtime - (two.shared / "ferrari296gt3/team/monza.STO").stat().st_mtime) < 0.01


def test_nothing_is_read_again_without_a_change(two, monkeypatch):
    two.put(two.own, "a/x.sto", "A")
    two.round()
    monkeypatch.setattr(setupsync, "_read", lambda *a: pytest.fail("gelesen"))
    assert two.round()["failed_count"] == 0


@pytest.mark.parametrize("changed, other", [("own", "shared"), ("shared", "own")])
def test_a_change_replaces_the_other_side_and_keeps_the_old_one(two, changed, other):
    two.put(two.own, "a/x.sto", "alt")
    two.round()
    two.put(getattr(two, changed), "a/x.sto", "neuer", age=10)
    two.round()
    assert two.files(getattr(two, other)) == {"a/x.sto": "neuer"}
    kept = two.files(two.base / "data" / "replaced")
    assert list(kept.values()) == ["alt"] and next(iter(kept)).startswith("a/x ")


@pytest.mark.parametrize("known", [True, False], ids=["beide geändert", "erster Abgleich"])
@pytest.mark.parametrize("newer", ["own", "shared"])
def test_both_versions_survive_a_conflict(two, known, newer):
    if known:
        two.put(two.own, "a/x.sto", "alt")
        two.round()
    two.put(two.own, "a/x.sto", "von hier", age=10 if newer == "own" else 50)
    two.put(two.shared, "a/x.sto", "von drüben", age=10 if newer == "shared" else 50)
    s = two.round()
    files = two.files(two.own)
    assert files == two.files(two.shared) and files["a/x.sto"] == ("von hier" if newer == "own" else "von drüben")
    assert set(files.values()) == {"von hier", "von drüben"} and len(files) == 2 and any("(conflict " in n for n in files)
    assert s["news"][0]["conflict"]
    two.round()
    assert two.files(two.own) == files == two.files(two.shared)


@pytest.mark.parametrize("gone, other", [("own", "shared"), ("shared", "own")])
def test_deleted_setups_stay_on_the_other_side_and_do_not_return(two, gone, other):
    for name in ("x", "y"):
        two.put(two.own, f"a/{name}.sto", name)
    two.round()
    (getattr(two, gone) / "a/x.sto").unlink()
    for _ in range(3):
        two.round()
    assert two.files(getattr(two, gone)) == {"a/y.sto": "y"} and two.files(getattr(two, other)) == {"a/x.sto": "x", "a/y.sto": "y"}
    two.put(getattr(two, other), "a/x.sto", "neu", age=10)  # eine neue Fassung kommt wieder
    two.round()
    assert two.files(getattr(two, gone))["a/x.sto"] == "neu"


def test_a_missing_or_empty_drive_changes_nothing(two):
    two.put(two.own, "a/x.sto", "A")
    two.round()
    two.shared.rename(two.base / "weg")
    assert two.round()["state"] == "missing" and not two.shared.exists()
    two.shared.mkdir()  # leerer Einhängepunkt
    assert two.round()["state"] == "empty" and two.files(two.shared) == {}
    assert two.round(refill=True)["state"] == "ok" and two.files(two.shared) == {"a/x.sto": "A"}


def test_a_half_read_folder_is_not_taken_for_deleted(two, monkeypatch):
    two.put(two.own, "a/x.sto", "A")
    two.put(two.own, "b/y.sto", "B")
    two.round()
    before = (two.base / "data/state.json").read_text()

    real = os.scandir

    def broken(folder):
        if os.path.basename(folder) == "b":
            raise PermissionError(13, "gesperrt")
        return real(folder)
    monkeypatch.setattr(setupsync.os, "scandir", broken)
    s = two.round()
    assert (s["state"], s["error"]) == ("error", "gesperrt") and (two.base / "data/state.json").read_text() == before


def test_files_being_written_wait(two):
    two.put(two.shared, "a/x.sto", "halb", age=0)
    assert two.round()["failed_count"] == 0 and two.files(two.own) == {}
    two.put(two.shared, "a/x.sto", "ganz", age=5)
    two.round()
    assert two.files(two.own) == {"a/x.sto": "ganz"}


def test_one_bad_file_does_not_stop_the_others(two):
    two.put(two.own, "a/leer.sto", "")
    two.put(two.own, "a/x.sto", "A")
    s = two.round()
    assert s["state"] == "ok" and [f["name"] for f in s["failed"]] == ["a/leer.sto"] and two.files(two.shared) == {"a/x.sto": "A"}


def test_paused_while_driving_even_in_the_middle(two, monkeypatch):
    for i in range(4):
        two.put(two.own, f"a/{i}.sto", str(i))
    two.driving = True
    assert two.round()["state"] == "driving" and two.files(two.shared) == {}
    two.driving = False
    copy = setupsync.Pair._copy

    def and_drive(*args, **kw):
        copy(*args, **kw)
        two.driving = True
    monkeypatch.setattr(setupsync.Pair, "_copy", and_drive)
    assert two.round()["state"] == "driving" and len(two.files(two.shared)) == 1
    two.driving = False
    monkeypatch.setattr(setupsync.Pair, "_copy", copy)
    assert two.round()["state"] == "ok" and len(two.files(two.shared)) == 4


def test_folders_inside_each_other_are_refused(two):
    for folder in (two.own, two.own / "drive", two.base):
        folder.mkdir(exist_ok=True)
        two.store.update({"setups": {"folder": str(folder)}})
        assert two.round()["state"] == "nested"
    two.store.update({"setups": {"folder": ""}})
    assert two.round()["state"] == "unset"
    two.store.update({"setups": {"iracing": str(two.base / "nirgends")}})
    assert two.round()["state"] == "no_iracing"


def test_another_folder_starts_afresh_and_a_broken_state_costs_nothing(two):
    two.put(two.own, "a/x.sto", "A")
    two.round()
    other = two.base / "nas"
    other.mkdir()
    two.store.update({"setups": {"folder": str(other)}})
    two.round()
    assert two.files(other) == {"a/x.sto": "A"}
    (two.base / "data/state.json").write_text("{kaputt")
    two.round()
    assert two.files(two.own) == two.files(other) == {"a/x.sto": "A"}
    assert len(json.loads((two.base / "data/state.json").read_text())["setups"]) == 1


@pytest.mark.parametrize("pattern, hits", [
    ("bmwm4gt3", {"bmwm4gt3/Spa_Q.sto", "bmwm4gt3/team/monza.sto"}), ("*spa*", {"bmwm4gt3/Spa_Q.sto", "ferrari/spa/r [nass].sto"}),
    ("bmwm4gt3/team", {"bmwm4gt3/team/monza.sto"}), ("BMW*/spa_?", {"bmwm4gt3/Spa_Q.sto"}), ("monza.sto", {"bmwm4gt3/team/monza.sto"}),
    ("*[nass]", {"ferrari/spa/r [nass].sto"}), ("spa", {"ferrari/spa/r [nass].sto"}), ("bmw", set()), ("team/monza", set()), ("*", None)])
def test_patterns(pattern, hits):
    names = {"bmwm4gt3/Spa_Q.sto", "bmwm4gt3/team/monza.sto", "ferrari/spa/r [nass].sto"}
    assert {n for n in names if matches(n, [pattern])} == (names if hits is None else hits)
    assert {n for n in names if chosen(n, [], [pattern])} == names - (names if hits is None else hits)


def test_the_filter_applies_both_ways_and_the_exclusion_wins(two):
    two.store.update({"setups": {"only": ["bmw", "*spa*"], "skip": ["*test*"]}})
    for root, side in ((two.own, "hier"), (two.shared, "dort")):
        for name in ("bmw/monza", "audi/spa", "audi/monza", "bmw/test"):
            two.put(root, f"{name} {side}.sto", name)
    assert two.sync.preview(["bmw"], []) == {"count": 2, "total": 4, "examples": ["bmw/monza hier", "bmw/test hier"]}
    s = two.round()
    assert (s["count"], s["total"]) == (4, 8)
    new = lambda root, side: {n for n in two.files(root) if side in n}  # noqa: E731
    assert new(two.shared, "hier") == {"bmw/monza hier.sto", "audi/spa hier.sto"} and new(two.own, "dort") == {"bmw/monza dort.sto", "audi/spa dort.sto"}


def test_narrowing_the_filter_removes_nothing_and_deletions_stay_known(two):
    for name in ("a/x", "b/x"):
        two.put(two.own, f"{name}.sto", name)
    two.round()
    two.store.update({"setups": {"only": ["a"]}})
    (two.own / "b/x.sto").unlink()
    two.put(two.own, "a/x.sto", "neu", age=10)
    two.round()
    assert two.files(two.shared) == {"a/x.sto": "neu", "b/x.sto": "b/x"}
    two.store.update({"setups": {"only": []}})
    two.round()
    assert two.files(two.own) == {"a/x.sto": "neu"}  # in der Zwischenzeit gelöscht: kommt nicht zurück


def test_settings():
    assert validate({"setups": {"only": [" bmwm4gt3\\team\\ ", "", "*spa*", "*spa*"]}})["setups"]["only"] == ["bmwm4gt3/team", "*spa*"]
    folder = os.path.abspath("x")
    assert validate({"setups": {"folder": f' "{folder}" '}})["setups"]["folder"] == folder  # so kopiert der Explorer einen Pfad
    for bad in ({"folder": "nur/ein/teil"}, {"folder": 3}, {"enabled": "ja"}, {"iracing": folder + "\n"}, {"folder": folder + "x" * 1000}, {"only": "spa"}, {"skip": [3]}, {"only": ["x"] * 51}):
        with pytest.raises(SettingsError):
            validate({"setups": bad})


def test_through_the_running_app(tmp_path):
    own, shared = tmp_path / "setups", tmp_path / "drive"
    for folder in (own / "a", shared):
        folder.mkdir(parents=True)
    (own / "a/x.sto").write_text("A")
    os.utime(own / "a/x.sto", (1e9, 1e9))
    store = SettingsStore(None)
    rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False)
    try:
        url = rt.open_dashboard("127.0.0.1", 0).url
        state = lambda: json.loads(call(url + "api/setup-sync")[1])["state"]  # noqa: E731
        assert state() == "off" and rt.setups._thread is None
        store.update({"setups": {"enabled": True, "iracing": str(own), "folder": str(shared)}})
        wait_for(lambda: state() == "ok")
        assert (shared / "a/x.sto").read_text() == "A"
        (shared / "a/y.sto").write_text("B")
        os.utime(shared / "a/y.sto", (1e9, 1e9))
        call(url + "api/setup-sync", {"refill": False})
        wait_for(lambda: (own / "a/y.sto").exists())
        assert call(url + "api/setup-sync", {"refill": "ja"})[0] == 400
        assert json.loads(call(url + "api/setup-sync/preview", {"only": ["x"]})[1]) == {"count": 1, "total": 2, "examples": ["a/x"]}
        assert call(url + "api/setup-sync/preview", {"only": "x"})[0] == 400
        assert {f["name"] for f in json.loads(call(url + "api/setup-files")[1])["files"]} == {"x", "y"}
    finally:
        rt.close()
    assert not rt.setups._thread.is_alive()


def test_scan_lists_setups_without_asking_each_file(two, monkeypatch):
    for name in ("b/z.sto", "b/Ä ö/regen.STO", "b/a.sto", "oben.sto", "b/notiz.txt", ".papierkorb/alt.sto", "b/.halb.sto"):
        two.put(two.own, name, name)
    (two.own / "ordner.sto").mkdir()
    expected = {n.casefold(): (n, setupsync._stat(two.own / n)) for n in ("oben.sto", "b/a.sto", "b/z.sto", "b/Ä ö/regen.STO")}
    monkeypatch.setattr(setupsync, "_stat", lambda path: pytest.fail("einzeln gefragt"))
    found = scan(two.own)
    assert {key: (f.name, f.stat) for key, f in found.items()} == expected and list(found) == list(expected)


def test_scan_does_not_follow_links(two):
    two.put(two.own, "echt/spa.sto", "A")
    try:
        os.symlink(two.own / "echt", two.own / "verweis", target_is_directory=True)
        os.symlink(two.own / "echt/spa.sto", two.own / "verweis.sto")
    except OSError:
        pytest.skip("Verweise brauchen unter Windows besondere Rechte")
    assert list(scan(two.own)) == ["echt/spa.sto"]


@pytest.mark.skipif(sys.platform != "win32", reason="Junctions")
def test_scan_reads_junctions_like_folders(two):
    """Wer den Ordner eines Teams so einbindet, dessen Setups dürfen nicht wie gelöscht aussehen."""
    two.put(two.base, "team/spa.sto", "A")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(two.own / "team"), str(two.base / "team")], check=True, capture_output=True)
    assert list(scan(two.own)) == ["team/spa.sto"]
