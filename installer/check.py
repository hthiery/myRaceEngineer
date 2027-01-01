"""Probiert die fertige Setup-Datei aus: installieren, starten, bei laufender App aktualisieren (von Hand und aus der App), entfernen.

python installer/check.py [setup.exe]   Ziel und Benutzerdaten liegen in einem temporären Ordner; Startmenü und Registry
des Benutzers werden kurz benutzt. Ist myRaceEngineer schon installiert, bricht die Prüfung ab.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
from pathlib import Path

PORT = 8797
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{7C0A6E0B-52E1-4C0B-9B0B-3E5D3C1B7A61}_is1"
MENU = Path(os.environ["APPDATA"]) / r"Microsoft\Windows\Start Menu\Programs\myRaceEngineer.lnk"


def registered() -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY))
        return True
    except FileNotFoundError:
        return False


def expect(ok: object, text: str) -> None:
    print("ok  " if ok else "FEHLT", text, flush=True)
    if not ok:
        raise SystemExit(1)


def api(path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/{path}", timeout=5) as res:
        return json.load(res)


def clean_env(home: Path) -> dict[str, str]:
    """Ohne ein anderes Python im Pfad und mit eigenen Benutzerordnern."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    env |= {"PATH": r"C:\Windows\System32;C:\Windows;C:\Windows\System32\WindowsPowerShell\v1.0", "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "Local"), "PYTHONPATH": str(home / "fremd")}
    return env


def answers(seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            api("about")
            return True
        except OSError:
            time.sleep(0.3)
    return False


def start(app: Path, home: Path) -> subprocess.Popen[bytes]:
    """Wie über das Startmenü."""
    process = subprocess.Popen([str(app / "python" / "pythonw.exe"), "-m", "myraceengineer", "app", "--no-browser", "--port", str(PORT)], cwd=app, env=clean_env(home))
    if answers(40):
        return process
    process.kill()
    raise SystemExit("Die App startet nicht")


# So startet die App das Setup; das Hilfsprogramm endet sofort, sonst wartete quit.py darauf
LAUNCH = "import sys; from pathlib import Path; from myraceengineer.update_install import launch; launch(Path(sys.argv[1]), int(sys.argv[2]))"


def main() -> int:
    found = [Path(sys.argv[1])] if len(sys.argv) > 1 else sorted((Path(__file__).parent / "dist").glob("*.exe"), key=lambda p: p.stat().st_mtime)
    setup = found[-1].resolve()
    if registered() or MENU.exists():
        raise SystemExit("myRaceEngineer ist auf diesem Rechner schon installiert")
    base = Path(tempfile.mkdtemp(prefix="mre-setup-")).resolve()
    app, home, log = base / "Programm mit Leerzeichen", base / "home", base / "setup.log"
    (home / "fremd").mkdir(parents=True)
    (home / "fremd" / "yaml.py").write_text("raise SystemExit('falsches Paket')", encoding="utf-8")
    install = [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/TASKS=", f"/DIR={app}", f"/LOG={log}"]
    try:
        expect(subprocess.run(install).returncode == 0, "installiert")
        expect(registered() and MENU.exists(), "Startmenü und Eintrag unter den installierten Apps")
        first = start(app, home)
        expect(api("update")["installed"], "die App weiß, dass sie installiert ist")
        expect(api("listen")["package"], "Spracheingabe dabei")
        expect(not api("piper")["obstacle"], "natürliche Stimme installierbar")
        expect(api("voices"), "Stimmen von Windows gefunden")
        expect((home / "Local" / "myRaceEngineer").is_dir(), "Daten liegen beim Benutzer")
        old = app / "python" / "Lib" / "site-packages" / "altes_paket.py"
        old.write_text("", encoding="utf-8")
        expect(subprocess.run(install).returncode == 0 and first.wait(10) is not None, "bei laufender App aktualisiert, sie wurde beendet")
        expect(not old.exists(), "Reste der alten Version sind weg")
        second = start(app, home)
        old.write_text("", encoding="utf-8")
        subprocess.run([str(app / "python" / "python.exe"), "-c", LAUNCH, str(setup), str(PORT)], check=True, cwd=base,
                       env=clean_env(home) | {"MRE_WATCHDOG": "first"})  # wie in der überwachten App
        expect(second.wait(120) is not None and answers(120), "Update aus der App: beendet, installiert und wieder gestartet")
        expect(not old.exists() and api("update")["installed"], "danach läuft die neue Version")
        uninstall = subprocess.run([str(app / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
        expect(uninstall.returncode == 0 and not answers(1), "bei laufender App entfernt")
        end = time.monotonic() + 15  # das Deinstallationsprogramm löscht sich selbst zuletzt
        while app.exists() and time.monotonic() < end:
            time.sleep(0.3)
        expect(not app.exists() and not registered() and not MENU.exists(), "nichts bleibt zurück")
        expect((home / "Local" / "myRaceEngineer" / "app.log").is_file(), "eigene Daten bleiben erhalten")
    except BaseException:
        if log.is_file():
            print(*[x for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if "rror" in x or "xception" in x][-20:], sep="\n")
        if (app / "unins000.exe").is_file():
            subprocess.run([str(app / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
        raise
    shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
