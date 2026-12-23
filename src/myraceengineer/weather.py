"""Wetter und Reifenwahl: Regen und Streckennässe beobachten, vor falschen Reifen warnen.

Die Quelle liefert in ``briefing_info()["weather"]``: wetness (irsdk_TrackWetness), rain (Niederschlag),
declared_wet (Regenreifen freigegeben), tyre ("dry", "wet" oder None = unbekannt) und wets (Auto hat Regenreifen).
``WeatherWatcher`` macht daraus Ereignisse, die der Renningenieur ansagt.
"""

from __future__ import annotations

from myraceengineer.briefing import GRID_STATES, is_race

# irsdk_TrackWetness: 1 trocken, 2 fast trocken, 3 leicht feucht, 4 leicht nass, 5 nass, 6 sehr nass, 7 extrem nass
DRY_MAX = 2  # bis hier gehören Trockenreifen drauf
WET_MIN = 4  # ab hier Regenreifen; dazwischen ist beides vertretbar
RAIN_MIN = 0.01
HOLD_S = 5.0  # so lange muss ein neuer Zustand bestehen
RAIN_STOP_S = 60.0  # Regenpausen nicht gleich melden
REPEAT_S = 180.0  # Abstand zwischen gleichen Warnungen
MAX_WARNINGS = 3  # danach fährt der Fahrer wohl mit Absicht so weiter
CHANGE_EVERY_S = 300.0  # Hinweis auf Feuchtwerden/Abtrocknen höchstens so oft

VERDICTS = ("ok_dry", "ok_wet", "damp", "not_allowed", "wrong_dry", "wrong_wet")


def zone(wetness: int | None) -> str | None:
    if not wetness:
        return None
    return "dry" if wetness <= DRY_MAX else "wet" if wetness >= WET_MIN else "damp"


def verdict(w: dict, track: str | None = None) -> str | None:
    """Urteil über die montierten Reifen; None, wenn es nichts zu entscheiden gibt oder Daten fehlen."""
    track = track or zone(w.get("wetness"))
    tyre = w.get("tyre")
    if track is None or tyre is None:
        return None
    if track == "dry":
        return "ok_dry" if tyre == "dry" else "wrong_wet"
    if track == "wet" and tyre == "wet":
        return "ok_wet"
    if not w.get("wets"):
        return None  # dieses Auto hat keine Regenreifen
    if track == "damp":
        return "damp"
    return "not_allowed" if w.get("declared_wet") is False else "wrong_dry"


class _Held:
    """Übernimmt einen neuen Wert erst, wenn er eine Weile besteht."""

    def __init__(self) -> None:
        self.value = None
        self._candidate = None
        self._since = 0.0

    def update(self, value, now: float, hold: float) -> bool:
        """True, wenn sich der übernommene Wert geändert hat."""
        if value is None or value == self.value:
            self._candidate = None
            return False
        if value != self._candidate:
            self._candidate, self._since = value, now
        if now - self._since < hold:
            return False
        self.value, self._candidate = value, None
        return True


class WeatherWatcher:
    def __init__(self) -> None:
        self._session = None
        self._last = None
        self._reset()

    def _reset(self) -> None:
        self._rain, self._track = _Held(), _Held()
        self._grid_done = False
        self._warned: dict[str, tuple[float, int]] = {}  # Warnung -> zuletzt, wie oft
        self._changed: dict[str, float] = {}

    def status(self, raw: dict | None) -> dict | None:
        """Zustand für das Dashboard; verdict gilt wie bei den Ansagen erst auf beständiger Strecke."""
        w = (raw or {}).get("weather")
        if not w:
            return None
        return {"wetness": w.get("wetness"), "rain": (w.get("rain") or 0) >= RAIN_MIN,
                "verdict": verdict(w, self._track.value),
                "track_temp": raw.get("track_temp"), "air_temp": raw.get("air_temp")}

    def update(self, raw: dict | None) -> list[str]:
        """Einmal pro Sekunde aufrufen; liefert die neuen Ereignisse."""
        w, now = (raw or {}).get("weather"), (raw or {}).get("time")
        if not w or now is None:
            return []
        if raw.get("session_num") != self._session or (self._last is not None and now < self._last - 1.0):
            self._session = raw.get("session_num")
            self._reset()
        self._last = now
        events = []

        rain = None if w.get("rain") is None else w["rain"] >= RAIN_MIN
        rained = self._rain.value
        if self._rain.update(rain, now, HOLD_S if rain else RAIN_STOP_S if rained else 0.0) and rained is not None:
            events.append("rain_start" if rain else "rain_stop")

        before = self._track.value
        if self._track.update(zone(w.get("wetness")), now, HOLD_S) and self._track.value == "damp" and w.get("wets"):
            change = {("dry", "dry"): "damp_up", ("wet", "wet"): "damp_down"}.get((before, w.get("tyre")))
            if change and now - self._changed.get(change, -CHANGE_EVERY_S) >= CHANGE_EVERY_S:
                self._changed[change] = now
                events.append(change)

        if not self._grid_done and is_race(raw.get("session_type")) and raw.get("state") in GRID_STATES:
            found = verdict(w)  # am Start sofort, ohne abzuwarten
            if found is not None:
                self._grid_done = True
                if found.startswith("wrong"):
                    self._warned[found] = (now, 1)
                return [found]

        wrong = verdict(w, self._track.value) if self._track.value else None
        if wrong and wrong.startswith("wrong") and not w.get("on_pit_road"):
            last, count = self._warned.get(wrong, (-REPEAT_S, 0))
            if count < MAX_WARNINGS and now - last >= REPEAT_S:
                self._warned[wrong] = (now, count + 1)
                events.append(wrong)
        for key in [k for k in self._warned if verdict(w) in ("ok_dry", "ok_wet")]:
            self._warned[key] = (self._warned[key][0], 0)  # richtige Reifen drauf: später wieder warnen
        return events
