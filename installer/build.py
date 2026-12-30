"""Baut den Windows-Installer: eigenes Python, alle Pakete, die App und die Lizenztexte in einer Datei.

python installer/build.py            alles; braucht Inno Setup 6 (https://jrsoftware.org/isinfo.php)
python installer/build.py --folder   nur den fertigen Programmordner installer/build/app, ohne Inno Setup

Läuft nur unter Windows (64 Bit). Welches Python das Skript startet, ist egal: In den Installer kommt PYTHON.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
APP = BUILD / "app"
PYTHON = "3.13.17"  # Paket "python" der Python Software Foundation bei NuGet: ohne Installation lauffähig und mit pip
PYTHON_SHA256 = "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"
UNUSED = ("include", "libs", "Scripts", "Lib/ensurepip", "Lib/idlelib", "Lib/pydoc_data", "Lib/test", "Lib/tkinter", "Lib/turtledemo", "Lib/venv")
ICON_SIZES = (16, 20, 24, 32, 48, 64, 128, 256)


def run(*command: object, **kwargs) -> None:
    print("  >", " ".join(Path(str(c)).name if i == 0 else str(c) for i, c in enumerate(command))[:160], flush=True)
    subprocess.run([str(c) for c in command], check=True, **kwargs)


def clean_env() -> dict[str, str]:
    """Ohne PYTHONPATH und Ähnliches vom Rechner, der baut."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "PIP_", "VIRTUAL_ENV"))} | {"PYTHONNOUSERSITE": "1"}


def fetch_python() -> bytes:
    cached = BUILD / f"python-{PYTHON}.nupkg"
    if not cached.is_file():
        with urllib.request.urlopen(f"https://www.nuget.org/api/v2/package/python/{PYTHON}", timeout=60) as res:
            cached.write_bytes(res.read())
    data = cached.read_bytes()
    if hashlib.sha256(data).hexdigest() != PYTHON_SHA256:
        cached.unlink()
        raise SystemExit("Das Python-Paket hat eine andere Prüfsumme als erwartet")
    return data


def unpack_python(target: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(fetch_python())) as package:
        for item in package.infolist():
            if item.filename.startswith("tools/") and not item.is_dir():
                file = target / item.filename.removeprefix("tools/")
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(package.read(item))


def isolate(target: Path) -> None:
    """Danach zählt nur der eigene Ordner: kein PYTHONPATH, keine Registry, keine Pakete eines anderen Python.

    Erst nach dem Installieren: pip baut srt aus dem Quelltext und braucht dafür PYTHONPATH.
    """
    major, minor, _ = PYTHON.split(".")
    (target / f"python{major}{minor}._pth").write_text("Lib\nDLLs\nLib\\site-packages\nimport site\n", encoding="ascii")


def install_packages(python: Path) -> None:
    pip = [python, "-m", "pip", "--isolated", "--disable-pip-version-check"]
    run(*pip, "install", "--quiet", "--no-warn-script-location", "--no-deps", "--require-hashes", "--only-binary", ":all:", "--no-binary", "srt",
        "-r", HERE / "requirements.txt", env=clean_env())
    wheels = BUILD / "wheel"
    # Sonst sammelt setuptools in ROOT/build, und dort liegen gebliebene Dateien kämen mit ins Paket
    config = BUILD / "setuptools.cfg"
    config.write_text(f"[build]\nbuild_base = {(BUILD / 'setuptools').as_posix()}\n", encoding="utf-8")
    run(*pip, "wheel", "--quiet", "--no-deps", "--wheel-dir", wheels, ROOT, env=clean_env() | {"DIST_EXTRA_CONFIG": str(config)})
    run(*pip, "install", "--quiet", "--no-warn-script-location", "--no-deps", *wheels.glob("myraceengineer-*.whl"), env=clean_env())
    run(*pip, "check", env=clean_env())


# Läuft im fertigen Python: Alles da? Dann die Lizenztexte schreiben und die Version nennen.
FINISH = r"""
import re, sys
from pathlib import Path
import cffi, irsdk, paho.mqtt.client, pip, ssl, vosk, yaml
from myraceengineer import about, tray, version
folder = Path(sys.argv[1])
folder.mkdir()
overview = about.overview()
lines = [f"{overview['name']} {version.version()}", overview["copyright"], overview["license"], "", "Fremde Teile / Third-party parts:", ""]
for name in [about.NAME, *(p["name"] for p in overview["parts"] if not p["optional"])]:
    text = about.text(name)
    if not text and not name.startswith("GCC"):  # kommt aus installer/licenses
        raise SystemExit(f"Lizenztext fehlt: {name}")
    if text:
        (folder / (re.sub(r"[^\w.-]+", "-", name) + ".txt")).write_text(text, encoding="utf-8")
lines += [f"{p['name']} {p['version']}: {p['license']}, (c) {p['holder']}, {p['url']}" for p in overview["parts"] if not p["optional"]]
(folder / "Uebersicht.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
icons = Path(sys.argv[2])
icons.mkdir()
for size in map(int, sys.argv[3:]):
    (icons / f"{size}.png").write_bytes(tray.icon_png(size, None))
print(version.version())
"""


def finish(python: Path) -> str:
    out = subprocess.run([str(python), "-X", "utf8", "-c", FINISH, str(APP / "Lizenzen"), str(BUILD / "icons"), *map(str, ICON_SIZES)],
                         check=True, stdout=subprocess.PIPE, text=True, encoding="utf-8", env=clean_env(), cwd=APP).stdout
    return out.split()[-1]


def write_icon(target: Path) -> None:
    images = [(size, (BUILD / "icons" / f"{size}.png").read_bytes()) for size in ICON_SIZES]
    offset, head, body = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images)), b""
    for size, png in images:
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(body))
        body += png
    target.write_bytes(head + body)


def slim(folder: Path) -> None:
    for name in UNUSED:
        shutil.rmtree(folder / name, ignore_errors=True)
    # Fertig übersetzt startet die App schon beim ersten Mal schnell; die Prüfung nach Datum entfällt, weil sich beim Installieren Zeiten ändern
    run(folder / "python.exe", "-m", "compileall", "-q", "-f", "--invalidation-mode", "unchecked-hash", folder / "Lib", env=clean_env())


def build_folder() -> str:
    for name in ("app", "wheel", "icons", "setuptools"):
        shutil.rmtree(BUILD / name, ignore_errors=True)
    APP.mkdir(parents=True)
    unpack_python(APP / "python")
    python = APP / "python" / "python.exe"
    install_packages(python)
    isolate(python.parent)
    version = finish(python)
    write_icon(APP / "myRaceEngineer.ico")
    shutil.copy(HERE / "quit.py", APP)
    shutil.copytree(HERE / "licenses", APP / "Lizenzen" / "GCC-Laufzeit")  # liegen in vosk ohne Lizenztext
    slim(APP / "python")
    return version


def compiler() -> Path | None:
    folders = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles")] + [os.environ.get("LOCALAPPDATA", "") + r"\Programs"]
    found = [Path(f) / "Inno Setup 6" / "ISCC.exe" for f in folders]
    own = os.environ.get("ISCC") or shutil.which("ISCC")
    return next((p for p in [*([Path(own)] if own else []), *found] if p.is_file()), None)


def numeric(version: str) -> str:
    """Für die Dateieigenschaften: "0.5.2-dev.3+abc" wird "0.5.2.3"."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)(?:-dev\.(\d+))?", version)
    return ".".join(x or "0" for x in m.groups()) if m else "0.0.0.0"


def main() -> int:
    parser = argparse.ArgumentParser(description="Windows-Installer bauen")
    parser.add_argument("--folder", action="store_true", help="nur den Programmordner")
    args = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("Der Installer lässt sich nur unter Windows bauen")
    iscc = compiler()
    if iscc is None and not args.folder:
        raise SystemExit("Inno Setup 6 fehlt: https://jrsoftware.org/isdl.php")
    version = build_folder()
    size = sum(f.stat().st_size for f in APP.rglob("*") if f.is_file())
    print(f"{version}: {APP} ({size / 1e6:.0f} MB)")
    if not args.folder:
        run(iscc, "/Qp", f"/DVersion={version}", f"/DNumeric={numeric(version)}", HERE / "myRaceEngineer.iss")
        print(*(HERE / "dist").glob("*.exe"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
