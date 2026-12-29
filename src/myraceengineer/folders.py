"""Wo Einstellungen und Daten liegen.

Reihenfolge: ein Ordner data/ mit eigenen Daten im aktuellen Verzeichnis, beim Start aus dem Quellcode dessen data/
(unter Linux nur, wenn es den Ordner gibt), sonst der übliche Platz des Systems: unter Windows
%LOCALAPPDATA%\\myRaceEngineer, unter Linux die XDG-Ordner.
Daten aus dem früheren ~/myRaceEngineer/data ziehen beim ersten Start dorthin um.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path

LOG = "app.log"


@dataclass(frozen=True)
class Folders:
    settings: Path  # Datei; daneben liegen ihre Sicherungskopien und discord.json
    sessions: Path  # Aufzeichnungen
    imports: Path
    voices: Path
    garage61: Path  # Zwischenspeicher
    log: Path  # Datei

    @property
    def speech(self) -> Path:
        """Sprachmodelle der Spracheingabe."""
        return self.voices.with_name("speech")

    @classmethod
    def beside(cls, settings: Path) -> Folders:
        """Alles zusammen in einem Ordner."""
        base = settings.parent
        return cls(settings, base / "sessions", base / "imports", base / "voices", base / "garage61", base / LOG)


def _xdg(name: str, default: str) -> Path:
    value = os.environ.get(name, "")
    base = Path(value) if os.path.isabs(value) else Path.home() / default  # relative Angaben gelten laut XDG nicht
    return base / "myraceengineer"


def system() -> Folders:
    """Der übliche Platz für eine installierte Anwendung."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return Folders.beside(base / "myRaceEngineer" / "settings.json")
    data = _xdg("XDG_DATA_HOME", ".local/share")
    return Folders(_xdg("XDG_CONFIG_HOME", ".config") / "settings.json", data / "sessions", data / "imports", data / "voices",
                   _xdg("XDG_CACHE_HOME", ".cache") / "garage61", _xdg("XDG_STATE_HOME", ".local/state") / LOG)


def _source_dir() -> Path | None:
    source = Path(__file__).resolve().parents[2]
    return source if (source / "pyproject.toml").is_file() else None


def _old_home() -> Path:
    return Path.home() / "myRaceEngineer"


def _in_place() -> Folders | None:
    """data/ im aktuellen Verzeichnis oder beim Quellcode."""
    here = Path.cwd() / "data"
    if here == _old_home() / "data" and not (_old_home() / "pyproject.toml").is_file():
        return None  # der frühere Platz: zieht um
    if (here / "settings.json").is_file() or (here / "sessions").is_dir():
        return Folders.beside(here / "settings.json")
    source = _source_dir()
    if source is None or sys.platform != "win32" and not (source / "data").is_dir():
        return None  # unter Linux legt erst ein eigenes data/ die Daten zum Quellcode
    return Folders.beside(source / "data" / "settings.json")


def resolve(config: str | None = None, data_dir: str | None = None) -> Folders:
    """Ordner für diesen Start; config und data_dir kommen von der Kommandozeile und gehen vor."""
    standard = _in_place() or system()
    if config is None:
        found = _move_old(standard) if standard == system() else standard
    else:  # der Wächter reicht den Standard ausdrücklich weiter
        found = next((f for f in (standard, system()) if Path(config) == f.settings), None) or Folders.beside(Path(config))
    if data_dir is not None:
        found = replace(found, sessions=Path(data_dir), imports=Path(data_dir).parent / "imports")
    return found


def _move_old(new: Folders) -> Folders:
    """Daten aus ~/myRaceEngineer/data übernehmen. Geht etwas schief, bleibt alles dort und wird dort weiter benutzt."""
    home = _old_home()
    old = Folders.beside(home / "data" / "settings.json")
    if not old.settings.parent.is_dir() or (home / "pyproject.toml").is_file():  # nichts da oder ein Klon des Quellcodes
        return new
    # Das Protokoll zuerst: Läuft die alte Anwendung noch, ist es unter Windows gesperrt
    pairs = [(old.log, new.log), (old.log.with_name(LOG + ".1"), new.log.with_name(LOG + ".1")),
             (old.sessions, new.sessions), (old.imports, new.imports), (old.voices, new.voices), (old.garage61, new.garage61),
             (old.settings.with_name("discord.json"), new.settings.with_name("discord.json")),
             *((p, new.settings.with_name(p.name)) for p in sorted(old.settings.parent.glob("settings.*.json"))),
             (old.settings, new.settings)]
    moved: list[tuple[Path, Path]] = []
    try:
        for source, target in pairs:
            if source.exists() and not target.exists():  # Vorhandenes wird nie überschrieben
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)  # ganz oder gar nicht; über Laufwerksgrenzen hinweg geht es nicht
                moved.append((source, target))
    except OSError as exc:
        for source, target in reversed(moved):
            try:
                target.rename(source)
            except OSError as undo:
                print(f"{target} ließ sich nicht zurücklegen: {undo}")
        print(f"Daten bleiben in {old.settings.parent}, Umzug nicht möglich: {exc}")
        return old
    if moved:
        print(f"Daten aus {old.settings.parent} übernommen, Einstellungen jetzt in {new.settings.parent}")
    for folder in (old.settings.parent, home):
        if Path.cwd().is_relative_to(folder.resolve()):
            break  # Linux löscht auch das aktuelle Verzeichnis, danach scheitert Path.cwd()
        try:
            folder.rmdir()  # nur wenn leer
        except OSError:
            break
    return new
