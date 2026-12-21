"""Renningenieur: entscheidet, was wann angesagt wird, und formuliert es auf Deutsch oder Englisch.

Ansagen:
- Sektoren: an jeder Sektorgrenze das Delta zur Bestzeit ("Sektor 2: 3 Zehntel schneller").
- Runde:   Rundenzeit und Abstand zur bisherigen Bestzeit, neue Bestzeit.
- Kurven:  nach der Runde die Kurve mit dem größten Zeitverlust gegenüber der bisherigen
           Bestzeit, mit Scheitelgeschwindigkeit und Bremspunkt.
"""

from __future__ import annotations

import time
from collections import deque

from myraceengineer.analysis import Corner, LapTrace, compare_corners, detect_corners
from myraceengineer.laps import Lap, ReferenceLap
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.speaker import Speaker

ALL_CALLOUTS = frozenset({"sectors", "laps", "corners"})

PRIO_SECTOR = 1
PRIO_CORNER = 2
PRIO_LAP = 3

_TEXT = {
    "de": {
        "sector_even": "Sektor {n}: gleichauf.",
        "sector_faster": "Sektor {n}: {amount} schneller.",
        "sector_slower": "Sektor {n}: {amount} langsamer.",
        "lap": "Runde {n}: {time}.",
        "first_lap": "Erste gezeitete Runde.",
        "new_best": "Neue Bestzeit, {amount} schneller.",
        "new_best_even": "Neue Bestzeit.",
        "off_best": "{amount} über Bestzeit.",
        "corner": "Kurve {n}: {amount} verloren.",
        "corner_apex_slower": "Scheitel {v} km/h langsamer",
        "corner_apex_faster": "Scheitel {v} km/h schneller",
        "corner_brake_earlier": "{m} Meter früher gebremst",
        "corner_brake_later": "{m} Meter später gebremst",
        "tenths_1": "1 Zehntel",
        "tenths_n": "{n} Zehntel",
        "under_tenth": "knapp ein Zehntel",
        "seconds": "{s} Sekunden",
        "minute_1": "1 Minute",
        "minutes_n": "{n} Minuten",
        "decimal": ",",
        "join": ", ",
        "ready": "Funk steht. Viel Erfolg.",
    },
    "en": {
        "sector_even": "Sector {n}: even.",
        "sector_faster": "Sector {n}: {amount} faster.",
        "sector_slower": "Sector {n}: {amount} slower.",
        "lap": "Lap {n}: {time}.",
        "first_lap": "First timed lap.",
        "new_best": "New best lap, {amount} faster.",
        "new_best_even": "New best lap.",
        "off_best": "{amount} off your best.",
        "corner": "Turn {n}: {amount} lost.",
        "corner_apex_slower": "apex {v} km/h slower",
        "corner_apex_faster": "apex {v} km/h faster",
        "corner_brake_earlier": "braked {m} metres earlier",
        "corner_brake_later": "braked {m} metres later",
        "tenths_1": "1 tenth",
        "tenths_n": "{n} tenths",
        "under_tenth": "just under a tenth",
        "seconds": "{s} seconds",
        "minute_1": "1 minute",
        "minutes_n": "{n} minutes",
        "decimal": ".",
        "join": ", ",
        "ready": "Radio check. Good luck out there.",
    },
}

# Schwellen: darunter wird nichts angesagt bzw. ein Detail weggelassen
EVEN_THRESHOLD = 0.05  # s
MIN_CORNER_LOSS = 0.1  # s
MIN_APEX_DIFF = 2.0  # km/h
MIN_BRAKE_DIFF = 5.0  # m


def _num(value: float, decimals: int, lang: str) -> str:
    text = f"{value:.{decimals}f}"
    return text.replace(".", _TEXT[lang]["decimal"])


def speak_amount(seconds: float, lang: str) -> str:
    """Zeitabstand sprechbar: '3 Zehntel', '1,4 Sekunden'."""
    t = _TEXT[lang]
    s = abs(seconds)
    if s < 0.05:
        return t["under_tenth"]
    tenths = round(s * 10)
    if tenths < 10:
        return t["tenths_1"] if tenths == 1 else t["tenths_n"].format(n=tenths)
    return t["seconds"].format(s=_num(s, 1, lang))


def speak_lap_time(seconds: float, lang: str) -> str:
    """Rundenzeit sprechbar: '1 Minute 28,3' / '1 minute 28.3'."""
    t = _TEXT[lang]
    tenths = round(seconds * 10)
    minutes, rest = divmod(tenths, 600)
    sec = _num(rest / 10, 1, lang)
    if minutes == 0:
        return t["seconds"].format(s=sec)
    head = t["minute_1"] if minutes == 1 else t["minutes_n"].format(n=minutes)
    return f"{head} {sec}"


class RaceEngineer:
    def __init__(
        self,
        speaker: Speaker,
        lang: str = "de",
        sectors: int = 3,
        callouts: frozenset[str] | set[str] = ALL_CALLOUTS,
        track_length_m: float | None = None,
        history: int = 12,
    ) -> None:
        if lang not in _TEXT:
            raise ValueError(f"Sprache nicht unterstützt: {lang}")
        unknown = set(callouts) - ALL_CALLOUTS
        if unknown:
            raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
        self.speaker = speaker
        self.lang = lang
        self.sectors = sectors
        self.callouts = frozenset(callouts)
        self.track_length_m = track_length_m
        self.history: deque[dict] = deque(maxlen=history)
        self._t = _TEXT[lang]
        self._prev_pct: float | None = None
        self._prev_lap: int | None = None
        self._corner_cache: tuple[ReferenceLap, LapTrace, list[Corner]] | None = None

    # --- Ereignisse aus der LiveSession ------------------------------------------

    def greet(self) -> None:
        self._say(self._t["ready"], PRIO_LAP, "info")

    def on_sample(self, s: TelemetrySample, delta: float | None) -> None:
        prev_pct, prev_lap = self._prev_pct, self._prev_lap
        self._prev_pct, self._prev_lap = s.lap_dist_pct, s.lap
        if "sectors" not in self.callouts or prev_pct is None or delta is None or s.on_pit_road:
            return
        if s.lap_dist_pct <= prev_pct or s.lap_dist_pct - prev_pct > 0.05:
            return  # Linie überfahren, Reset oder Sprung
        for k in range(1, self.sectors):
            boundary = k / self.sectors
            if prev_pct < boundary <= s.lap_dist_pct:
                self._sector_callout(k, delta)

    def on_lap(self, lap: Lap, previous_best: ReferenceLap | None) -> None:
        """Aufruf nach jeder abgeschlossenen Runde, mit der Bestzeit *vor* dieser Runde."""
        if not lap.valid:
            return
        if "laps" in self.callouts:
            self._lap_callout(lap, previous_best)
        if "corners" in self.callouts and previous_best is not None:
            self._corner_callout(lap, previous_best)

    # --- Ansagen --------------------------------------------------------------------

    def _sector_callout(self, k: int, delta: float) -> None:
        t = self._t
        if abs(delta) < EVEN_THRESHOLD:
            text = t["sector_even"].format(n=k)
        elif delta < 0:
            text = t["sector_faster"].format(n=k, amount=speak_amount(delta, self.lang))
        else:
            text = t["sector_slower"].format(n=k, amount=speak_amount(delta, self.lang))
        self._say(text, PRIO_SECTOR, "sector")

    def _lap_callout(self, lap: Lap, previous_best: ReferenceLap | None) -> None:
        t = self._t
        parts = [t["lap"].format(n=lap.number, time=speak_lap_time(lap.lap_time, self.lang))]
        if previous_best is None:
            parts.append(t["first_lap"])
        else:
            gap = lap.lap_time - previous_best.lap_time
            if gap < 0:
                parts.append(
                    t["new_best_even"] if -gap < EVEN_THRESHOLD
                    else t["new_best"].format(amount=speak_amount(gap, self.lang))
                )
            else:
                parts.append(t["off_best"].format(amount=speak_amount(gap, self.lang)))
        self._say(" ".join(parts), PRIO_LAP, "lap")

    def _corner_callout(self, lap: Lap, previous_best: ReferenceLap) -> None:
        ref_trace, corners = self._reference_corners(previous_best)
        if not corners:
            return
        results = compare_corners(ref_trace, LapTrace.from_lap(lap), corners, self.track_length_m)
        worst = max(results, key=lambda r: r.time_loss)
        if worst.time_loss < MIN_CORNER_LOSS:
            return
        t = self._t
        details = []
        if abs(worst.min_speed_diff) >= MIN_APEX_DIFF:
            key = "corner_apex_slower" if worst.min_speed_diff < 0 else "corner_apex_faster"
            details.append(t[key].format(v=round(abs(worst.min_speed_diff))))
        if worst.brake_diff_m is not None and abs(worst.brake_diff_m) >= MIN_BRAKE_DIFF:
            key = "corner_brake_earlier" if worst.brake_diff_m < 0 else "corner_brake_later"
            details.append(t[key].format(m=round(abs(worst.brake_diff_m))))
        text = t["corner"].format(n=worst.corner.number, amount=speak_amount(worst.time_loss, self.lang))
        if details:
            detail = t["join"].join(details)
            text += " " + detail[0].upper() + detail[1:] + "."
        self._say(text, PRIO_CORNER, "corner")

    def _reference_corners(self, ref: ReferenceLap) -> tuple[LapTrace, list[Corner]]:
        if self._corner_cache is None or self._corner_cache[0] is not ref:
            trace = LapTrace.from_lap(ref.lap)
            self._corner_cache = (ref, trace, detect_corners(trace))
        return self._corner_cache[1], self._corner_cache[2]

    def _say(self, text: str, priority: int, kind: str) -> None:
        self.history.append({"time": time.time(), "kind": kind, "text": text})
        self.speaker.say(text, priority)
