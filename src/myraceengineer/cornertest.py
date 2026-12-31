"""Kurvennamen anhören, ohne zu fahren: Strecke wählen und einzelne oder alle Namen sprechen (Entwickler-Seite)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from myraceengineer.cornernames import NamedCorner, corners, known_tracks
from myraceengineer.phrases import TEXT
from myraceengineer.settings import SettingsStore
from myraceengineer.voice.speaker import NullSpeaker

IDLE_S = 30.0  # so lange bleibt die Stimme danach geladen, damit der nächste Klick sofort zu hören ist
PAUSE_S = 0.3  # zwischen zwei Namen
TITLE = -1  # an Stelle der Kurve: der Name der Strecke

# iRacing nennt nur Kürzel; was hier fehlt, heißt wie sein Kürzel
TITLES = {
    "algarve": "Algarve, Portimão", "barber": "Barber Motorsports Park", "belleisle": "Belle Isle", "brandshatch": "Brands Hatch", "cota": "Circuit of the Americas",
    "donington": "Donington Park", "homestead": "Homestead Miami", "lagunaseca": "Laguna Seca", "ledenon": "Lédenon", "lemans": "Le Mans", "limerock": "Lime Rock Park",
    "longbeach": "Long Beach", "magnycours": "Magny-Cours", "mexicocity": "Mexico City", "nurburgring": "Nürburgring", "oran": "Oran Park", "oulton": "Oulton Park",
    "roadamerica": "Road America", "roadatlanta": "Road Atlanta", "spa": "Spa-Francorchamps", "spielberg": "Red Bull Ring", "stpete": "St. Petersburg",
    "summit": "Summit Point", "thebend": "The Bend", "virginia": "Virginia International Raceway", "watkinsglen": "Watkins Glen",
}


def title(track: str) -> tuple[str, str]:
    """Name der Strecke und ihre Variante aus dem Kürzel von iRacing: "spielberg gp" -> ("Red Bull Ring", "gp")."""
    base, _, variant = track.partition(" ")
    return TITLES.get(base, base.capitalize()), variant


def spoken_text(corner: NamedCorner, lang: str) -> str:
    """Wie im Rennen: Name oder "Kurve 3."; leer, wenn die Kurve keinen hat."""
    return corner.name or (str(TEXT[lang]["name_number"]).format(n=corner.number) if corner.number else "")


class CornerTest:
    """Spricht in einem eigenen Thread; ein neuer Auftrag löst den alten nach dem laufenden Namen ab."""

    def __init__(self, store: SettingsStore, factory: Callable[[dict], Any], current: Callable[[], str | None] = lambda: None) -> None:
        """current() nennt die Strecke, auf der gerade gefahren wird."""
        self._store, self._factory, self._current = store, factory, current
        self._wake = threading.Condition()
        self._thread: threading.Thread | None = None
        self._queue: list[tuple[int, str]] = []
        self._closed = False
        self._track: str | None = None
        self._now: int | None = None  # Kurve, die gerade gesprochen wird
        self._error: str | None = None

    def tracks(self) -> dict:
        rows = [{"id": track, "title": title(track)[0], "variant": title(track)[1]} for track in known_tracks()]
        driven = (self._current() or "").strip().lower()
        chosen = self._track or (driven if driven in known_tracks() else None)
        return {"tracks": sorted(rows, key=lambda r: (r["title"].casefold(), r["variant"])), "chosen": chosen}

    def corners(self, track: str) -> dict:
        rows = corners(track)
        if not rows:
            raise ValueError("Unbekannte Strecke")
        lang = self._store.get()["voice"]["lang"]
        return {"track": track, "corners": [{"text": spoken_text(c, lang).rstrip("."), "pct": c.start_pct} for c in rows]}

    def status(self) -> dict:
        with self._wake:
            return {"track": self._track, "now": self._now, "playing": self._now is not None or bool(self._queue), "error": self._error}

    def play(self, track: object, corner: object = None) -> None:
        """corner: Stelle in der Liste, TITLE für den Namen der Strecke, None für die Strecke und alle Kurven."""
        rows = corners(track) if isinstance(track, str) else ()
        if not isinstance(track, str) or not rows:
            raise ValueError("Unbekannte Strecke")
        lang = self._store.get()["voice"]["lang"]
        texts = [(TITLE, title(track)[0]), *((i, spoken_text(c, lang)) for i, c in enumerate(rows))]
        if corner is not None:
            texts = [x for x in texts if x[0] == corner and not isinstance(corner, bool)]
        texts = [x for x in texts if x[1]]
        if not texts:
            raise ValueError("Diese Kurve hat keinen Namen")
        with self._wake:
            if self._closed:
                return
            self._track, self._queue, self._error = track, texts, None
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="corner-test", daemon=True)
                self._thread.start()
            self._wake.notify_all()

    def stop(self) -> None:
        """Der laufende Name wird noch zu Ende gesprochen."""
        with self._wake:
            self._queue = []
            self._wake.notify_all()

    def close(self) -> None:
        with self._wake:
            self._closed, self._queue = True, []
            self._wake.notify_all()

    def _next(self) -> tuple[int, str] | None:
        """Nächster Name; None beendet den Thread."""
        with self._wake:
            self._now = None
            self._wake.wait_for(lambda: self._queue or self._closed, IDLE_S)
            if self._closed or not self._queue:
                self._thread = None
                return None
            self._now, text = self._queue.pop(0)
            return self._now, text

    def _run(self) -> None:
        speaker, voice = None, None
        try:
            while (item := self._next()) is not None:
                wanted = self._store.get()["voice"]
                try:
                    if speaker is None or wanted != voice or getattr(speaker, "broken", False):
                        if speaker is not None:
                            speaker.close()
                        speaker, voice = self._factory(wanted), wanted
                    if isinstance(speaker, NullSpeaker):
                        raise OSError("keine Stimme gefunden")
                    speaker.say(item[1], priority=1)
                    if hasattr(speaker, "wait_idle"):
                        speaker.wait_idle()
                except (OSError, ValueError, RuntimeError) as exc:
                    with self._wake:
                        self._queue, self._error = [], f"Die Stimme spricht nicht: {exc}"
                with self._wake:
                    self._wake.wait_for(lambda: self._closed, PAUSE_S if self._queue else 0)
        finally:
            if speaker is not None:
                speaker.close()
