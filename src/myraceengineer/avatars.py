"""Profilbilder aus Discord, nur für Personen aus der Freundesliste und den Fahrer selbst.

Die Bilder kommen von cdn.discordapp.com und liegen danach als <ID>-<Kennung>.png im Ordner, damit sie
auch ohne Discord zu sehen sind. Wer nicht mehr zugeordnet ist, dessen Bild wird gelöscht.
"""

from __future__ import annotations

import re
import threading
import time
import urllib.request
from pathlib import Path

URL = "https://cdn.discordapp.com/avatars/{uid}/{key}.png?size=64"
MAX_BYTES = 512 * 1024
RETRY = 600.0  # s, bis ein fehlgeschlagenes Bild wieder versucht wird
_FILE = re.compile(r"([0-9]{1,20})-((?:a_)?[0-9a-f]{32})\.png")
_PNG = b"\x89PNG\r\n\x1a\n"


def fetch(uid: str, key: str) -> bytes:
    req = urllib.request.Request(URL.format(uid=uid, key=key), headers={"User-Agent": "DiscordRpcClient/1.0"})
    with urllib.request.urlopen(req, timeout=10) as res:
        data = res.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(_PNG):
        raise ValueError("kein brauchbares Bild")
    return data


class Avatars:
    """Hält die Bilder im Speicher; geladen wird im Hintergrund, eines nach dem anderen."""

    def __init__(self, folder: Path | None) -> None:
        self._folder, self._lock = folder, threading.Lock()
        self._images: dict[str, tuple[str, bytes]] = {}  # ID -> Kennung, Bild
        self._allowed: set[str] = set()
        self._queue: dict[str, str] = {}
        self._failed: dict[tuple[str, str], float] = {}
        self._busy = False
        for path in sorted(folder.glob("*.png")) if folder and folder.is_dir() else []:
            if match := _FILE.fullmatch(path.name):
                try:
                    self._images[match[1]] = (match[2], path.read_bytes())
                except OSError:
                    pass

    def url(self, uid: str) -> str | None:
        """Adresse auf dem eigenen Server; ändert sich mit dem Bild."""
        image = self._images.get(uid)
        return f"/avatars/{uid}?v={image[0][-8:]}" if image else None

    def urls(self) -> dict[str, str]:
        with self._lock:
            return {uid: f"/avatars/{uid}?v={key[-8:]}" for uid, (key, _) in self._images.items()}

    def image(self, uid: str) -> bytes | None:
        image = self._images.get(uid)
        return image[1] if image else None

    def keep(self, uids: set[str]) -> None:
        """Nur diese Personen dürfen ein Bild haben."""
        with self._lock:
            self._allowed = set(uids)
            for uid in [u for u in self._images if u not in uids]:
                self._drop(uid)

    def want(self, keys: dict[str, str | None]) -> None:
        """Aktuelle Kennung je Person; None heißt, es gibt kein eigenes Bild."""
        now = time.monotonic()
        with self._lock:
            for uid, key in keys.items():
                have = self._images.get(uid)
                if uid not in self._allowed or (have and have[0] == key):
                    continue
                if not key or not _FILE.fullmatch(f"{uid}-{key}.png"):
                    self._drop(uid)
                elif now >= self._failed.get((uid, key), 0.0):
                    self._queue[uid] = key
            if self._queue and not self._busy:
                self._busy = True
                threading.Thread(target=self._load, name="discord-avatars", daemon=True).start()

    def _drop(self, uid: str) -> None:
        image = self._images.pop(uid, None)
        if image and self._folder:
            self._remove(uid, image[0])

    def _remove(self, uid: str, key: str) -> None:
        if self._folder is None:
            return
        try:
            (self._folder / f"{uid}-{key}.png").unlink(missing_ok=True)
        except OSError:
            pass

    def _load(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._busy = False
                    return
                uid, key = next(iter(self._queue.items()))
            try:
                data = fetch(uid, key)
            except Exception as exc:  # ohne Bild geht alles andere weiter
                print(f"Discord: Profilbild nicht geladen ({type(exc).__name__})")
                data = None
            with self._lock:
                if self._queue.get(uid) == key:
                    del self._queue[uid]
                if data is None:
                    self._failed[(uid, key)] = time.monotonic() + RETRY
                elif uid in self._allowed:  # inzwischen vielleicht entfernt
                    self._drop(uid)
                    self._images[uid] = (key, data)
                    self._save(uid, key, data)

    def _save(self, uid: str, key: str, data: bytes) -> None:
        if self._folder is None:
            return
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            (self._folder / f"{uid}-{key}.png").write_bytes(data)
        except OSError as exc:
            print(f"Discord: Profilbild nicht gespeichert ({exc})")
