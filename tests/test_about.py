import re

import pytest
from importlib.metadata import PackageNotFoundError, distribution
from packaging.requirements import Requirement

from myraceengineer import about
from myraceengineer.dashboard import DashboardServer

PYPROJECT = about.Path(__file__).parents[1] / "pyproject.toml"


def needed(names):
    """Alle installierten Pakete, die diese mitbringen, auch über mehrere Ecken."""
    seen, todo = set(), list(names)
    while todo:
        name = re.sub(r"[-_.]+", "-", todo.pop()).lower()
        if name in seen:
            continue
        try:
            requires = distribution(name).requires or []
        except PackageNotFoundError:
            continue
        seen.add(name)
        found = [Requirement(r) for r in requires]
        todo += [r.name for r in found if r.marker is None or r.marker.evaluate({"extra": ""})]
    return seen


def test_every_package_the_app_brings_along_is_named():
    import tomllib

    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    wanted = [Requirement(r).name for r in [*project["dependencies"], *project["optional-dependencies"]["voice"]]]
    named = {p.package.lower() for p in about.PARTS if p.package}
    assert {n.lower() for n in wanted} <= named
    assert needed(wanted) <= named


def test_every_installed_part_has_its_licence_text():
    for part in about.PARTS:
        if part.file or part.package and about._installed(part.package) is not None:
            assert len(about.text(part.name)) > 200, part.name
    assert about.text("gibt es nicht") is None
    assert "Barlow Project Authors" in about.text("Barlow") and "Mihail Latyshov" in about.text("pyirsdk")


def test_everything_in_the_installer_has_a_licence_text():
    """Was die App selbst mitbringt, braucht eine Datei: Ohne sie bricht der Bau des Installers ab."""
    assert [p.name for p in about.PARTS if not (p.package or p.file or p.optional)] == ["Python", "GCC-Laufzeit (in vosk)"]
    assert "CC BY-NC-SA 4.0" in about.text("lovely-track-data")


def test_own_licence_forbids_commercial_use():
    own = about.text(about.NAME)
    assert own.startswith("Required Notice: Copyright 2026 Heiko Thiery") and "PolyForm Noncommercial License 1.0.0" in own
    assert 'license = "PolyForm-Noncommercial-1.0.0"' in PYPROJECT.read_text(encoding="utf-8")


def test_api(tmp_path):
    srv = DashboardServer(tmp_path, port=0)
    try:
        data = srv.handle_api("GET", "/api/about", {})
        assert data["license"] == about.LICENSE and data["version"]
        names = [p["name"] for p in data["parts"]]
        assert {"Python", "Barlow", "Phosphor Icons", "pyirsdk", "piper-tts"} <= set(names)
        assert "MIT License" in srv.handle_api("GET", "/api/about/license", {"part": ["Phosphor Icons"]})["text"]
        with pytest.raises(Exception) as exc:
            srv.handle_api("GET", "/api/about/license", {"part": ["../x"]})
        assert exc.value.status == 404
    finally:
        srv.httpd.server_close()


def test_finds_piper_where_the_app_installs_it(tmp_path, monkeypatch):
    info = tmp_path / "piper_tts-9.9.9.dist-info"
    (info / "licenses").mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.4\nName: piper-tts\nVersion: 9.9.9\n", encoding="utf-8")
    (info / "licenses" / "COPYING").write_text("GNU GENERAL PUBLIC LICENSE", encoding="utf-8")
    (info / "RECORD").write_text("piper_tts-9.9.9.dist-info/licenses/COPYING,,\n", encoding="utf-8")
    monkeypatch.setattr(about.sys, "path", [])  # im Python der App fehlt Piper
    assert about.text("piper-tts") == ""
    assert about.text("piper-tts", tmp_path) == "GNU GENERAL PUBLIC LICENSE"
    piper = next(p for p in about.overview(tmp_path)["parts"] if p["name"] == "piper-tts")
    assert piper["version"] == "9.9.9"
