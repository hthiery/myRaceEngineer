import os
from pathlib import Path

import pytest

from myraceengineer import setupfiles
from myraceengineer.setupfiles import TRACKS, SetupFiles, describe
from test_setupsync import Folders


@pytest.mark.parametrize("name, provider, car, track, season", [
    ("lamborghinievogt3/roadatlanta full/25s3/GO 25S3 IMSA LamboGT3 RATL E Q .sto", "GO Setups", "Lamborghini Huracán GT3 EVO", "Road Atlanta", "25S3"),
    ("porsche992cup/GO 26S1 9922Cup Monza S R.sto", "GO Setups", "Porsche 911 Cup (992)", "Monza", "26S1"),
    ("porsche9922cup/imola/CDA 26S1 PCUP 9922CUP IMO WQ01SAFE.sto", "Coach Dave", "Porsche 911 Cup (992.2)", "Imola", "26S1"),
    ("porsche9922cup/CDA/CDA 26S1 PCUP 9922CUP NDS24 WQ01.sto", "Coach Dave", "Porsche 911 Cup (992.2)", "Nürburgring Nordschleife", "26S1"),
    ("mx5 mx52016/Coach Dave Academy/eigener Name.sto", "Coach Dave", "Mazda MX-5 Cup", "", ""),
    ("porsche992rgt3/Garage 61 - T/2025/Season 3/Week 03/Autodromo Internazionale Enzo e Dino Ferrari - Grand Prix/HYMO_eQ.sto", "HYMO", "Porsche 911 GT3 R (992)", "Imola", "25S3"),
    ("porsche992rgt3/Garage 61 - T/HYMO/2025/Season 2/Week 1/N\u00fcrburgring Combined - Gesamtstrecke VLN/x.sto", "HYMO", "Porsche 911 GT3 R (992)", "Nürburgring Nordschleife", "25S2"),
    ("porsche992rgt3/2025/Season 3/Week 01/All Tracks/HYMO_Baseline_25S3_992R_HDF_eQ.sto", "HYMO", "Porsche 911 GT3 R (992)", "", "25S3"),
    ("bmwm4gt3/26S3-GnG-DTM-Nuerburgring-BMW-Q.sto", "Grid-and-Go", "BMW M4 GT3", "Nürburgring", "26S3"),
    ("unbekannt/neue strecke gp/27s1/GO 27S1 X R.sto", "GO Setups", "unbekannt", "neue strecke gp", "27S1"),
    ("unbekannt/2027/Season 1/Week 2/Neue Strecke - GP/x.sto", "", "unbekannt", "Neue Strecke - GP", "27S1"),
    ("bmwm4gt3/SnailPaceRacing good space 2026.sto", "", "BMW M4 GT3", "", ""),
    ("lose.sto", "", "", "", ""),
])
def test_names_are_understood(name, provider, car, track, season):
    found = describe(name)
    assert (found["provider"], found["car"], found["track"], found["season"]) == (provider, car, track, season)


@pytest.mark.parametrize("name, labels", [
    ("CDA 26S1 IMSA LAMGT3 MON E01", "endurance"),  # E und S heißen bei Coach Dave etwas anderes als bei GO
    ("CDA 26S1 IMSA LAMGT3 MON S01SAFE", "sprint safe"),
    ("CDA 26S1 PCUP 9922CUP IMO WQ01SAFE", "quali wet safe"),
    ("CDA 25S4 BASE LAMGT3 HDF QC02", "quali safe hdf alternative"),
    ("GO 26S1 GTS LamboGT3 Adelaide E R", "race esport"),
    ("GO 26S1 GTS LamboGT3 Adelaide S R Endu", "endurance safe"),
    ("GO 26S1 GTS LamboGT3 Adelaide WET Q", "quali wet"),
    ("GO 26S4 GTS HuracanGT3 silverstone 2019 gp R Esport Alternative", "race esport alternative"),
    ("GO 27S1 GTS M4GT3 Spa R Hybrid", "race hybrid"),
    ("GO 27S1 IMSA M Hybrid V8 Spa Q LFM", "quali lfm"),  # hier gehört Hybrid zum Auto
    ("HYMO_GTS_25S3_992R_Daytona_sR_end", "endurance safe"),
    ("HYMO_NEC_25S2_992R_eQ1_wet", "quali wet esport"),
    ("HYMO_GTS_25S3_992R_Daytona_Wet", "race wet"),
    ("HYMO_Baseline_25S3_992R_LDF_sQ", "quali safe ldf"),
    ("26S3-W09-GnG-Mclaren-Nuerburgring-R-Safe", "race safe"),
    ("high_downforce_sprint", "sprint hdf"),
    ("eigenes E S 85L", ""),  # ohne Anbieter sagen E und S nichts
])
def test_labels_follow_the_codes_of_the_provider(name, labels):
    assert describe(f"auto/{name}.sto")["labels"] == labels.split()


def test_a_garage61_group_is_named_but_not_mistaken_for_a_provider():
    found = describe("bmwm4gt3/Garage 61 - HYMO Monza/fest.sto")
    assert (found["group"], found["provider"], found["track"]) == ("HYMO Monza", "", "")
    assert describe("bmwm4gt3/Garage 61/fest.sto")["group"] == ""


def test_every_track_is_found_by_its_own_name():
    odd = {"St. Petersburg", "COTA"}  # stehen so nicht in Namen
    assert [t for t in TRACKS if t not in odd and describe(f"auto/{t}/x.sto")["track"] != t] == []


@pytest.fixture
def two(tmp_path):
    f = Folders(tmp_path)
    yield f
    f.sync.close()


def test_equal_files_share_a_number_and_only_news_is_read(two, monkeypatch):
    for name, text in {"a/x.sto": "gleich", "b/y.sto": "gleich", "a/z.sto": "anders", "a/lang.sto": "ein anderer Inhalt"}.items():
        two.put(two.own, name, text)
    files = SetupFiles()
    same = {f["name"]: f["same"] for f in files.overview(two.own)["files"]}
    assert same == {"x": 1, "y": 1, "z": None, "lang": None}
    read = []
    original = setupfiles.Path.read_bytes
    monkeypatch.setattr(setupfiles.Path, "read_bytes", lambda p: read.append(p.name) or original(p))
    files.overview(two.own)
    assert read == []
    two.put(two.own, "b/y.sto", "neuers", age=50)
    assert {f["same"] for f in files.overview(two.own)["files"]} == {None} and read == ["y.sto"]


def test_looking_changes_nothing(two):
    two.put(two.own, "a/x.sto", "A")
    before = {p: os.stat(p).st_mtime_ns for p in two.own.rglob("*")}
    SetupFiles().overview(two.own)
    assert {p: os.stat(p).st_mtime_ns for p in two.own.rglob("*")} == before


def test_without_a_folder_the_list_is_empty(tmp_path):
    assert SetupFiles().overview(None) == {"folder": "", "found": False, "files": []}
    assert SetupFiles().overview(tmp_path / "fehlt")["found"] is False


def test_every_label_has_a_name_and_an_explanation():
    text = (Path(setupfiles.__file__).parent / "dashboard/static/i18n.js").read_text(encoding="utf-8")
    assert [(kind, x) for kind in "lx" for x in setupfiles.LABELS if text.count(f'"sf.{kind}.{x}": ') != 2] == []  # Deutsch und Englisch
