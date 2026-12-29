"""Spracheingabe: Sprechtaste halten, fragen, loslassen.

Der Listener gehört zur Runtime und hält den Hörprozess (voice/listen_worker.py) bereit, solange die Spracheingabe
eingeschaltet ist. Das Sprachmodell lädt er nur auf Klick in den Einstellungen. Was gehört wurde, geht als Text an on_text.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from myraceengineer.friends import call_names
from myraceengineer.settings import SettingsStore
from myraceengineer.understanding import vocabulary, words
from myraceengineer.voice.cue import play_signal

HOLD_S = 14.0  # länger spricht niemand: Die Taste klemmt oder das Loslassen ging verloren
TRIAL_S = 5.0  # so lange gilt der Sprachtest ohne neue Meldung der Seite
RETRY_S = 5.0  # frühestens so bald startet ein ausgefallener Hörprozess wieder


@dataclass(frozen=True)
class Model:
    """Sprachmodell von https://alphacephei.com/vosk/models (Apache 2.0); Größe und MD5 aus der dortigen model-list.json."""

    name: str
    size: int
    md5: str

    @property
    def url(self) -> str:
        return f"https://alphacephei.com/vosk/models/{self.name}.zip"


MODELS = {
    "de": Model("vosk-model-small-de-0.15", 46499967, "4f21f92c0897b48287ef8839420608eb"),
    "en": Model("vosk-model-small-en-us-0.15", 41205931, "09ab50ccd62b674cbaa231b825f9c1cb"),
}


class ListenError(Exception):
    pass


def package_installed() -> bool:
    return importlib.util.find_spec("vosk") is not None


def fetch(model: Model, folder: Path, progress: Callable[[float], None], opener: Callable = urllib.request.urlopen) -> Path:
    """Modell laden, prüfen und entpacken; unter dem endgültigen Namen steht nur ein vollständiges."""
    target = folder / model.name
    if target.is_dir():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="neu-") as tmp:
        archive, checksum, size = Path(tmp) / "modell.zip", hashlib.md5(usedforsecurity=False), 0
        with opener(model.url, timeout=30) as res, archive.open("wb") as out:
            while block := res.read(1 << 18):
                size += len(block)
                if size > model.size:
                    break
                checksum.update(block)
                out.write(block)
                progress(size / model.size)
        if size != model.size or checksum.hexdigest() != model.md5:
            raise ListenError("Das Sprachmodell kam unvollständig oder verändert an")
        with zipfile.ZipFile(archive) as z:
            z.extractall(Path(tmp) / "inhalt")
        (Path(tmp) / "inhalt" / model.name).rename(target)
    return target


class _Worker:
    """Ein Hörprozess; meldet jede Zeile und am Ende None."""

    def __init__(self, command: list[str], on_line: Callable[[_Worker, str | None], None]) -> None:
        self._proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._on_line = on_line
        threading.Thread(target=self._read, name="listening", daemon=True).start()

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for raw in self._proc.stdout:
            self._on_line(self, raw.decode("utf-8", "replace").strip())
        self._on_line(self, None)

    def send(self, command: str) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write(f"{command}\n".encode())
        self._proc.stdin.flush()

    def close(self) -> None:
        """Ohne Eingabe schließt der Prozess das Mikrofon und endet von selbst."""
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        try:
            self._proc.wait(3)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()


def _command(model: Path, lang: str, device: str, extra: tuple[str, ...]) -> list[str]:
    return [sys.executable, "-m", "myraceengineer.voice.listen_worker", str(model), lang, device, json.dumps(extra)]


class Listener:
    def __init__(self, store: SettingsStore, folder: Path, on_text: Callable[[str], dict],
                 command: Callable[[Path, str, str, tuple[str, ...]], list[str]] = _command, installed: Callable[[], bool] = package_installed,
                 play: Callable[[str, int], None] = play_signal, on_talk: Callable[[bool], None] = lambda on: None) -> None:
        self._store, self._folder, self._on_text = store, Path(folder), on_text
        self._command, self._installed, self._play = command, installed, play
        self._on_talk = on_talk  # Sprechtaste gehalten: ja oder nein; muss sofort zurückkehren
        self._lock = threading.RLock()
        self._worker: _Worker | None = None
        self._running: tuple[str, str, tuple[str, ...]] | None = None  # Sprache, Mikrofon und eigene Wörter des laufenden Prozesses
        self.missing: frozenset[str] | None = None  # Wörter, die das Sprachmodell nicht kennt; None = noch nicht bekannt
        self._state = "off"  # vom Prozess: "starting", "ready", "listening", "thinking" oder "error"
        self._error = ""
        self._started = float("-inf")
        self._download: dict[str, float] | None = None  # Sprache -> Anteil
        self._download_error = ""
        self._heard: dict | None = None
        self._count = 0
        self._trial_until = float("-inf")
        self.keep: Path | None = None  # im Probebetrieb: Aufnahme hier als WAV behalten, nur beim Personentest mit Zustimmung
        self._hold: threading.Timer | None = None
        self._closed = False
        store.subscribe(self._on_settings)
        self.sync()

    # --- Zustand ---------------------------------------------------------------------

    def _wanted(self) -> tuple[str, str, tuple[str, ...]]:
        settings = self._store.get()
        lang, listen = settings["voice"]["lang"], settings["listen"]
        own = {w for phrases in listen["phrases"][lang].values() for p in phrases for w in words(p)}
        own |= {w for called in call_names(settings["friends"]["list"]).values() for name in called for w in words(name)}  # danach darf man fragen
        return lang, listen["microphone"], tuple(sorted(own - set(vocabulary(lang))))

    def _model(self) -> Path:
        return self._folder / MODELS[self._wanted()[0]].name

    def _missing(self) -> str | None:
        """Was zum Zuhören fehlt: "off", "no_package", "no_model" oder None."""
        if not self._store.get()["listen"]["enabled"]:
            return "off"
        if not self._installed():
            return "no_package"
        if not self._model().is_dir():
            return "no_model"
        return None

    def state(self) -> str:
        return self._missing() or self._state

    def brief(self) -> dict | None:
        """Für die Live-Ansicht; None = ausgeschaltet."""
        state = self.state()
        return None if state == "off" else {"state": state, "heard": self._heard}

    def status(self) -> dict:
        """Für die Einstellungen."""
        model = MODELS[self._wanted()[0]]
        with self._lock:
            return {"state": self.state(), "error": self._error, "heard": self._heard, "package": self._installed(),
                    "model": self._model().is_dir(), "size_mb": round(model.size / 1e6),
                    "unknown_names": self._unknown_names(), "progress": None if self._download is None else next(iter(self._download.values())), "download_error": self._download_error}

    def _unknown_names(self) -> list[str]:
        """Freunde, nach denen man nicht fragen kann: Das Sprachmodell kennt weder Rufnamen noch Vornamen."""
        missing = self.missing or frozenset()
        return [who for who, called in call_names(self._store.get()["friends"]["list"]).items() if all(missing.intersection(words(c)) or not words(c) for c in called)] if missing else []

    # --- Hörprozess ------------------------------------------------------------------

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["listen"] != new["listen"] or old["friends"] != new["friends"] or old["voice"]["lang"] != new["voice"]["lang"]:
            threading.Thread(target=self.sync, name="listen-sync", daemon=True).start()  # das Beenden kann dauern

    def sync(self) -> None:
        """Hörprozess an die Einstellungen anpassen."""
        with self._lock:
            wanted = self._wanted() if not self._closed and self._missing() is None else None
            if self._worker is not None and self._running != wanted:
                self._stop()
            if self._worker is None and wanted is not None:
                self._start(wanted)

    def _start(self, wanted: tuple[str, str, tuple[str, ...]]) -> None:
        self.missing = None
        self._started, self._running = time.monotonic(), wanted
        self._state, self._error = "starting", ""
        try:
            self._worker = _Worker(self._command(self._model(), *wanted), self._on_line)
        except OSError as exc:
            self._fail(f"Spracheingabe startet nicht: {exc}")

    def _stop(self) -> None:
        worker, self._worker, self._running = self._worker, None, None
        self._cancel_hold()
        self._state = "off"
        if worker is not None:
            worker.close()

    def _signal(self, kind: str) -> None:
        """Hörbar machen, was sonst nur im Dashboard steht: "open" oder "failed"."""
        settings = self._store.get()
        if settings["listen"]["tones"]:
            self._play(kind, settings["voice"]["volume"])

    def _fail(self, reason: str) -> None:
        print(f"\n{reason}")
        if self._state in ("listening", "thinking"):
            self._signal("failed")
        self._worker = None
        self._cancel_hold()
        self._state, self._error = "error", reason

    def _on_line(self, worker: _Worker, line: str | None) -> None:
        with self._lock:
            if worker is not self._worker:  # schon ersetzt
                return
            if line is None:
                self._fail("Die Spracherkennung wurde unerwartet beendet")
                return
            kind, _, rest = line.partition(" ")
            if kind == "MISSING":
                self.missing = frozenset(json.loads(rest))
            elif kind == "READY":
                self._state = "ready"
            elif kind == "OPEN":
                self._signal("open")
            elif kind == "ERROR":
                self._signal("failed")
                self._cancel_hold()
                self._state, self._error = "ready", rest
                print(f"\nMikrofon: {rest}")
            if kind != "TEXT":
                return
            self._error = ""
            if self._state == "thinking":  # sonst ist die Taste schon wieder gedrückt, und das Loslassen ginge ins Leere
                self._state = "ready"
        self._take(json.loads(rest))  # ohne Sperre: antwortet über die Session

    def _take(self, result: dict) -> None:
        if result["silent"]:
            heard: dict = {"text": "", "kind": "silent", "intents": [], "answer": ""}
        else:
            try:
                heard = {"text": result["text"], **self._on_text(result["text"])}
            except Exception as exc:  # eine Frage darf das Zuhören nie beenden
                print(f"\nSpracheingabe: {exc}")
                self._signal("failed")
                return
        if heard["kind"] in ("silent", "unknown") and not heard["answer"]:  # sonst sagt es der Renningenieur
            self._signal("failed")
        with self._lock:
            self._count += 1
            self._heard = {**heard, **({"hint": result["hint"]} if result.get("hint") else {}), "id": self._count}

    # --- Sprachtest ------------------------------------------------------------------

    @property
    def trial(self) -> bool:
        """Sprachtest offen: nur verstehen, nichts ausführen und nicht antworten."""
        return time.monotonic() < self._trial_until

    def set_trial(self, on: bool) -> None:
        self._trial_until = time.monotonic() + TRIAL_S if on else float("-inf")

    # --- Sprechtaste -----------------------------------------------------------------

    def press(self) -> None:
        with self._lock:
            if self._worker is None and self._state == "error" and time.monotonic() - self._started >= RETRY_S:
                self._stop()
                self.sync()
            if self._worker is None or self._state in ("starting", "listening"):
                if self.state() not in ("off", "listening"):  # die Frage würde niemand hören
                    self._signal("failed")
                return
            if self._send("START"):
                self._on_talk(True)
                self._state, self._error = "listening", ""
                self._hold = threading.Timer(HOLD_S, self.release)
                self._hold.daemon = True
                self._hold.start()

    def release(self) -> None:
        with self._lock:
            if self._state == "listening" and self._send(f"STOP {self.keep}" if self.keep and self.trial else "STOP"):
                self._cancel_hold()
                self._state = "thinking"

    def _send(self, command: str) -> bool:
        assert self._worker is not None
        try:
            self._worker.send(command)
            return True
        except (OSError, ValueError) as exc:
            self._fail(f"Spracheingabe antwortet nicht: {exc}")
            return False

    def _cancel_hold(self) -> None:
        self._on_talk(False)
        if self._hold is not None:
            self._hold.cancel()
            self._hold = None

    # --- Sprachmodell ----------------------------------------------------------------

    def download(self) -> None:
        """Sprachmodell der eingestellten Sprache im Hintergrund laden, nur auf Klick."""
        lang = self._wanted()[0]
        with self._lock:
            if self._download is not None:
                return
            self._download, self._download_error = {lang: 0.0}, ""
        threading.Thread(target=self._fetch, args=(lang,), name="listen-model", daemon=True).start()

    def _fetch(self, lang: str) -> None:
        progress = self._download
        assert progress is not None
        error = ""
        try:
            fetch(MODELS[lang], self._folder, lambda part: progress.__setitem__(lang, part))
        except (OSError, ListenError, zipfile.BadZipFile, ValueError) as exc:
            error = str(exc)
            print(f"\nSprachmodell nicht geladen: {exc}")
        with self._lock:
            self._download, self._download_error = None, error
        self.sync()

    def close(self) -> None:
        self._store.unsubscribe(self._on_settings)
        with self._lock:
            self._closed = True
            self._stop()
