"""Urheber und Lizenzen der App und aller fremden Teile, für „Über“ in den Einstellungen.

Ein neues Paket in pyproject.toml gehört auch hierher; tests/test_about.py prüft das samt allem, was es selbst mitbringt.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from importlib.metadata import Distribution, distributions
from pathlib import Path

NAME, COPYRIGHT, LICENSE = "myRaceEngineer", "© 2026 Heiko Thiery", "PolyForm Noncommercial 1.0.0"
URL, LICENSE_URL = "https://github.com/hthiery/myRaceEngineer", "https://polyformproject.org/licenses/noncommercial/1.0.0"
_STATIC = Path(__file__).with_name("dashboard") / "static"
_LICENSE_FILE = re.compile(r"(licen[cs]e|copying|notice|thirdpartynotices|epl-v|edl-v)[^/]*$", re.IGNORECASE)
_CODE = (".py", ".pyc", ".pyi", ".h")


@dataclass(frozen=True)
class Part:
    """package: Name bei PyPI; file: Lizenztext im Ordner static. Ohne beides führt nur url zur Lizenz."""

    name: str
    license: str
    holder: str
    url: str
    package: str = ""
    file: str = ""
    optional: bool = False  # kommt nicht mit der App, sondern erst auf Wunsch


def _package(name: str, license: str, holder: str, url: str, optional: bool = False) -> Part:
    return Part(name, license, holder, url, package=name, optional=optional)


PARTS = (
    Part("Python", "PSF-2.0", "Python Software Foundation", "https://docs.python.org/3/license.html"),
    Part("Barlow", "OFL-1.1", "2017 The Barlow Project Authors", "https://github.com/jpt/barlow", file="barlow-OFL.txt"),
    Part("Phosphor Icons", "MIT", "2023 Phosphor Icons", "https://phosphoricons.com", file="phosphor-LICENSE.txt"),
    Part("lovely-track-data", "CC BY-NC-SA 4.0", "2025 Lovely Sim Racing", "https://github.com/Lovely-Sim-Racing/lovely-track-data",
         file="lovely-track-data-LICENSE.txt"),
    _package("pyirsdk", "MIT", "2014 Mihail Latyshov", "https://github.com/kutu/pyirsdk"),
    _package("PyYAML", "MIT", "2017-2021 Ingy döt Net, 2006-2016 Kirill Simonov", "https://pyyaml.org"),
    _package("paho-mqtt", "EPL-2.0 / BSD-3-Clause", "Roger Light, Eclipse Foundation", "https://eclipse.dev/paho/"),
    _package("vosk", "Apache-2.0", "Alpha Cephei Inc.", "https://github.com/alphacep/vosk-api"),
    Part("GCC-Laufzeit (in vosk)", "GPL-3.0 + GCC Runtime Exception / MIT", "Free Software Foundation, mingw-w64 project", "https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html"),
    _package("cffi", "MIT-0", "Armin Rigo, Maciej Fijalkowski", "https://github.com/python-cffi/cffi"),
    _package("pycparser", "BSD-3-Clause", "2008-2027 Eli Bendersky", "https://github.com/eliben/pycparser"),
    _package("requests", "Apache-2.0", "2019 Kenneth Reitz", "https://github.com/psf/requests"),
    _package("urllib3", "MIT", "2008-2020 Andrey Petrov and contributors", "https://github.com/urllib3/urllib3"),
    _package("idna", "BSD-3-Clause", "2013-2026 Kim Davies and contributors", "https://github.com/kjd/idna"),
    _package("certifi", "MPL-2.0", "Kenneth Reitz, Mozilla", "https://github.com/certifi/python-certifi"),
    _package("charset-normalizer", "MIT", "2025 Ahmed R. TAHRI", "https://github.com/jawah/charset_normalizer"),
    _package("tqdm", "MPL-2.0 / MIT", "2015-2026 Casper da Costa-Luis, 2016 Google Inc., 2013 Noam Yorav-Raphael", "https://github.com/tqdm/tqdm"),
    _package("colorama", "BSD-3-Clause", "2010 Jonathan Hartley", "https://github.com/tartley/colorama"),
    _package("srt", "MIT", "2014 Christopher Down", "https://github.com/cdown/srt"),
    _package("websockets", "BSD-3-Clause", "Aymeric Augustin and contributors", "https://github.com/python-websockets/websockets"),
    Part("vosk-model-small (de, en)", "Apache-2.0", "2020 Alpha Cephei Inc.", "https://alphacephei.com/vosk/models", optional=True),
    _package("piper-tts", "GPL-3.0-or-later", "The Home Assistant Authors", "https://github.com/OHF-Voice/piper1-gpl", True),
    _package("onnxruntime", "MIT", "Microsoft Corporation", "https://github.com/microsoft/onnxruntime", True),
    _package("numpy", "BSD-3-Clause", "2005-2025 NumPy Developers", "https://numpy.org", True),
    _package("protobuf", "BSD-3-Clause", "2008 Google Inc.", "https://github.com/protocolbuffers/protobuf", True),
    _package("flatbuffers", "Apache-2.0", "Google Inc.", "https://github.com/google/flatbuffers", True),
    _package("packaging", "Apache-2.0 / BSD-2-Clause", "Donald Stufft and individual contributors", "https://github.com/pypa/packaging", True),
    _package("pathvalidate", "MIT", "2016-2025 Tsuyoshi Hombashi", "https://github.com/thombashi/pathvalidate", True),
    Part("piper-voices: Thorsten", "CC0-1.0", "Thorsten Müller", "https://github.com/thorstenMueller/Thorsten-Voice", optional=True),
    Part("piper-voices: Norman", "Public Domain", "Bryce Beattie, LibriVox", "https://brycebeattie.com/files/tts/", optional=True),
)


def _installed(package: str, folder: Path | None = None) -> Distribution | None:
    """folder: dort liegt Piper, wenn die App es installiert hat (piper_install.py)."""
    path = [*sys.path, str(folder)] if folder is not None else sys.path
    return next(iter(distributions(name=package, path=path)), None) if package else None


def _texts(dist: Distribution) -> str:
    """Alle Lizenz- und Hinweisdateien eines installierten Pakets hintereinander."""
    texts: list[str] = []
    for file in dist.files or ():
        if _LICENSE_FILE.search(str(file)) and file.suffix.lower() not in _CODE:
            try:
                text = Path(str(file.locate())).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if text not in texts:
                texts.append(text)
    return "\n\n\n".join(texts)


def _own_text() -> str:
    source = Path(__file__).resolve().parents[2] / "LICENSE.md"
    if source.is_file():
        return source.read_text(encoding="utf-8")
    dist = _installed(NAME.lower())
    return _texts(dist) if dist is not None else ""


def _apache() -> str:
    """Vosk liefert den Text nicht mit; es ist derselbe wie bei requests, das mit Vosk kommt."""
    dist = _installed("requests")
    return _texts(dist).split("\n\n\n")[0] if dist is not None else ""


def text(name: str, folder: Path | None = None) -> str | None:
    """Lizenztext; leer, wenn er nicht auf dem Rechner liegt, None bei unbekanntem Namen."""
    if name == NAME:
        return _own_text()
    part = next((p for p in PARTS if p.name == name), None)
    if part is None:
        return None
    if part.name == "Python":
        file = Path(sys.base_prefix) / "LICENSE.txt"
        return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
    if part.file:
        return (_STATIC / part.file).read_text(encoding="utf-8")
    dist = _installed(part.package, folder)
    return (_texts(dist) if dist is not None else "") or (_apache() if part.license == "Apache-2.0" else "")


def overview(folder: Path | None = None) -> dict[str, object]:
    """Was mit der App kommt, steht nur da, wenn es installiert ist (colorama braucht nur Windows)."""
    parts = []
    for p in PARTS:
        dist = _installed(p.package, folder)
        if p.package and dist is None and not p.optional:
            continue
        version = sys.version.split()[0] if p.name == "Python" else dist.version if dist is not None else ""
        parts.append({"name": p.name, "version": version, "license": p.license, "holder": p.holder, "url": p.url, "optional": p.optional})
    return {"name": NAME, "copyright": COPYRIGHT, "license": LICENSE, "license_url": LICENSE_URL, "url": URL, "parts": parts}
