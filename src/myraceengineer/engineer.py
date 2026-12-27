"""Renningenieur: entscheidet, was wann angesagt wird, und formuliert es auf Deutsch oder Englisch.

Ansagen:
- Sektoren: an jeder Sektorgrenze Gewinn/Verlust in diesem Sektor, ab dem zweiten auch der
           Gesamtstand ("Sektor 2: 3 Zehntel schneller, insgesamt gleichauf").
- Runde:   Rundenzeit und Abstand zur bisherigen Bestzeit, neue Bestzeit.
Alles Übrige liegt nach Themen in callouts/.
"""

from __future__ import annotations

from collections.abc import Sequence

from myraceengineer.callouts.base import (
    EVEN_THRESHOLD,
    PRIO_CORNER,
    PRIO_LAP,
    PRIO_SECTOR,
    PRIO_WEATHER,
    address,
    spoken_name,
)
from myraceengineer.callouts.coaching import CORNER_TIMINGS, MIN_CORNER_LOSS, SPEECH_CHARS_PER_S, CoachingCallouts
from myraceengineer.callouts.friends import FriendCallouts
from myraceengineer.callouts.pit import PitCallouts
from myraceengineer.callouts.race import RaceCallouts
from myraceengineer.callouts.incidents import IncidentCallouts
from myraceengineer.callouts.neighbours import NeighbourCallouts
from myraceengineer.laps import Lap, ReferenceLap, sector_cuts
from myraceengineer.phrases import TEXT, Phrases, num, speak_amount, speak_lap_time
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.speaker import Speaker
from myraceengineer.watchers.weather import RAIN_MIN, VERDICTS

ALL_CALLOUTS = frozenset({"sectors", "laps", "corners", "fuel", "incidents", "contact", "gaps", "traffic", "pit", "briefing", "weather",
                          "spotter", "flags", "damage", "progress", "discord", "friends", "rejoin", "asetek", "session", "start"})
LOST_LAP_DELTA = 5.0  # s, ab diesem Rückstand ist die laufende Runde verloren: Ruhe im Funk


class RaceEngineer(CoachingCallouts, NeighbourCallouts, FriendCallouts, PitCallouts, RaceCallouts, IncidentCallouts):
    def __init__(
        self,
        speaker: Speaker,
        lang: str = "de",
        sectors: int | Sequence[float] = 3,
        callouts: frozenset[str] | set[str] = ALL_CALLOUTS,
        track_length_m: float | None = None,
        track: str | None = None,
        history: int = 12,
        min_corner_loss: float = MIN_CORNER_LOSS,
        corner_timing: str = "before",
        corner_tips: int = 2,
    ) -> None:
        unknown = set(callouts) - ALL_CALLOUTS
        if unknown:
            raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
        super().__init__(speaker, lang, callouts, history, track_length_m)
        self.sectors = sector_cuts(sectors)
        self.track = track
        self.min_corner_loss = min_corner_loss
        self.corner_timing = corner_timing
        self.corner_tips = corner_tips
        self._pit_lap = False  # laufende Runde mit Boxengasse (z. B. Outlap)
        self._sector_delta: tuple[int, float] | None = (0, 0.0)  # letzte Sektorgrenze und Delta dort
        self.briefing_parts: dict[str, bool] = {}  # abgewählte Teile des Start-Briefings; was fehlt, ist an
        self._prev_lap: int | None = None

    def configure(
        self,
        lang: str | None = None,
        sectors: int | Sequence[float] | None = None,
        callouts=None,
        min_corner_loss: float | None = None,
        speaker: Speaker | None = None,
        corner_timing: str | None = None,
        corner_tips: int | None = None,
        speech_rate: int | None = None,
        varied: bool | None = None,
        mode: str | None = None,
        driver: str | None = None,
        brake_lead: float | None = None,
        brake_feedback: bool | None = None,
        gear_feedback: bool | None = None,
        contact_comments: str | None = None,
        contact_texts: list[str] | None = None,
        briefing_parts: dict[str, bool] | None = None,
    ) -> None:
        """Einstellungen während der Fahrt ändern."""
        if corner_timing is not None:
            if corner_timing not in CORNER_TIMINGS:
                raise ValueError(f"Unbekannter Zeitpunkt: {corner_timing}")
            if corner_timing != self.corner_timing:
                self.pending_tips = []
            self.corner_timing = corner_timing
        if speech_rate is not None:  # SAPI: Tempo 10 ist dreimal so schnell wie 0
            self._chars_per_s = SPEECH_CHARS_PER_S * 3 ** ((speech_rate - 1) / 10)
        if corner_tips is not None:
            self.corner_tips = corner_tips
        if lang is not None:
            if lang not in TEXT:
                raise ValueError(f"Sprache nicht unterstützt: {lang}")
            self.lang = lang
        if lang is not None or varied is not None:
            self._varied = self._varied if varied is None else varied
            self._t = Phrases(self.lang, self._varied)
        if sectors is not None and sector_cuts(sectors) != self.sectors:
            self.sectors = sector_cuts(sectors)
            self._sector_delta = None  # alte Grenzen passen nicht mehr
        if callouts is not None:
            unknown = set(callouts) - ALL_CALLOUTS
            if unknown:
                raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
            self.callouts = frozenset(callouts)
            if "corners" not in self.callouts:  # beim Zurückschalten nichts Altes ansagen
                self._forget_tips()
        if mode is not None and mode != self.mode:
            self.mode, self._ranking_said = mode, None
        if min_corner_loss is not None:
            self.min_corner_loss = min_corner_loss
        if brake_lead is not None:
            self.brake_lead = brake_lead
        if brake_feedback is not None:
            self.brake_feedback = brake_feedback
        if gear_feedback is not None:
            self.gear_feedback = gear_feedback
        if briefing_parts is not None:
            self.briefing_parts = dict(briefing_parts)
        if contact_comments is not None:
            self.contact_comments = contact_comments
        if contact_texts is not None:
            self.contact_texts = list(contact_texts)
        if driver is not None:
            self.driver = driver
        if speaker is not None:
            self.speaker = speaker

    # --- Ereignisse aus der LiveSession ------------------------------------------

    def greet(self) -> None:
        self._say(address(self._t["ready"], self.driver), PRIO_LAP, "info")

    def announce(self, text: str) -> None:
        self._say(text, PRIO_LAP, "info")

    def announce_preset(self, preset: str, loaded: str) -> None:
        """Lenkrad-Preset passt nicht zum Auto (loaded leer = noch nie bestätigt), siehe asetek.py."""
        if "asetek" not in self.callouts:
            return
        text = self._t["as_mismatch" if loaded else "as_needed"].format(preset=preset, loaded=loaded)
        self._say(text, PRIO_LAP, "asetek", ttl=30)

    def announce_mode(self, mode: str) -> None:
        self._say(self._t[f"mode_{mode}"], PRIO_LAP, "info")

    def on_sample(self, s: TelemetrySample, delta: float | None, reference: ReferenceLap | None = None) -> None:
        prev_pct = self._prev_pct
        self._prev_pct, self._prev_lap = s.lap_dist_pct, s.lap
        self._track_lap(s, prev_pct)
        if self._watch_incidents(s):
            self._now_incidents.append(s.lap_dist_pct)
        pct = s.lap_dist_pct
        if prev_pct is not None and prev_pct - pct > 0.5:
            self._pit_lap = False
            self._sector_delta = (0, 0.0)
        self._pit_lap |= s.on_pit_road
        if prev_pct is None or s.on_pit_road:
            return
        if pct < prev_pct and prev_pct - pct > 0.5:
            self._arm_tips()
            prev_pct -= 1.0
        if pct <= prev_pct or pct - prev_pct > 0.05:
            return  # Reset oder Sprung
        if self.mode == "coaching" and reference is not None and not self._pit_lap:
            self._coach_brake(s, reference)
        quiet = self._pit_lap or (delta is not None and delta > LOST_LAP_DELTA)
        if "corners" in self.callouts and not self._pit_lap:
            self._coach_corners(prev_pct, pct, quiet)
        if quiet or "sectors" not in self.callouts or delta is None:
            return
        for k, boundary in enumerate(self.sectors, 1):
            if prev_pct < boundary <= pct:
                self._sector_callout(k, delta)

    def on_lap(
        self, lap: Lap, previous_best: ReferenceLap | None, reference: ReferenceLap | None = None,
        personal_best: float | None = None,
        fuel: dict | None = None,
    ) -> None:
        """Aufruf nach jeder abgeschlossenen Runde.

        previous_best: eigene Bestzeit *vor* dieser Runde (für die Rundenansage).
        reference:     Vergleichsrunde für Kurven (z. B. Garage61); Standard = previous_best.
        """
        given, results = self._end_corners(lap)
        if results and not (lap.valid and "laps" in self.callouts):
            self._say(results, PRIO_CORNER, "result")
        if not lap.valid:
            self._tips_after_incident(lap, previous_best, reference or previous_best, given)
            return
        if "laps" in self.callouts:
            self._lap_callout(lap, previous_best, personal_best, results)
        self._tips_after_lap(lap, previous_best, reference or previous_best, given)
        if fuel:
            self.on_fuel(lap.number, fuel)

    # --- Ansagen --------------------------------------------------------------------

    def _sector_callout(self, k: int, delta: float) -> None:
        """delta ist der Gesamtstand an der Grenze; der Sektor selbst ist die Differenz zur vorigen."""
        t = self._t
        last, self._sector_delta = self._sector_delta, (k, delta)
        if last is None or last[0] != k - 1:
            return  # mitten in der Runde dazugekommen: Sektoranteil unbekannt
        own = delta - last[1]
        word = "even" if abs(own) < EVEN_THRESHOLD else "faster" if own < 0 else "slower"
        text = t[f"sector_{word}"].format(n=k, amount=speak_amount(own, self.lang))
        if k > 1:
            word = "even" if abs(delta) < EVEN_THRESHOLD else "faster" if delta < 0 else "slower"
            if delta * own > 0 and abs(own) >= EVEN_THRESHOLD and word != "even":
                word = "same"  # gleiche Richtung: "3 Zehntel langsamer, insgesamt 5 Zehntel"
            total = t[f"total_{word}"].format(amount=speak_amount(delta, self.lang))
            text = text[:-1] + t["sector_total"].format(total=total)
        self._say(text, PRIO_SECTOR, "sector")

    def _lap_callout(self, lap: Lap, previous_best: ReferenceLap | None, personal_best: float | None = None,
                     results: str = "") -> None:
        t = self._t
        parts = [t["lap"].format(n=lap.number, time=speak_lap_time(lap.lap_time, self.lang))]
        if personal_best is not None and lap.lap_time < personal_best:
            parts.append(address(t["personal_best"].format(amount=speak_amount(lap.lap_time - personal_best, self.lang)),
                                 self.driver, end=True))
        elif previous_best is None:
            parts.append(t["first_lap"])
        else:
            gap = lap.lap_time - previous_best.lap_time
            if gap < 0:
                text = (t["new_best_even"] if -gap < EVEN_THRESHOLD
                        else t["new_best"].format(amount=speak_amount(gap, self.lang)))
                parts.append(address(text, self.driver, end=True))
            else:
                parts.append(t["off_best"].format(amount=speak_amount(gap, self.lang)))
        if results:
            parts.append(results)
        self._say(" ".join(parts), PRIO_LAP, "lap")

    def announce_briefing(self, b: dict, force: bool = False) -> str | None:
        """Start-Briefing ansagen; force = auch wenn die Ansageart abgewählt ist (Knopf im Dashboard)."""
        if not force and "briefing" not in self.callouts:
            return None
        text = self.briefing_text(b)
        if text:
            self._say(text, PRIO_LAP, "briefing", breaks=True)  # der Countdown darf dazwischen
        return text

    def briefing_text(self, b: dict) -> str:
        t, lang = self._t, self.lang
        parts = []

        def on(part: str) -> bool:
            return self.briefing_parts.get(part, True)

        weather = b.get("weather")
        # Falsche Reifen sagt er auch ohne den Wetterteil, solange die Wetteransagen an sind
        if weather and "weather" in self.callouts and (on("weather") or weather["event"].startswith("wrong")):
            parts.append(self.weather_text(weather["event"], weather))
        if b.get("grid_position") and on("position"):
            if b.get("grid_class_position") and b.get("class_size"):
                parts.append(t["brief_grid_class"].format(p=b["grid_position"], cp=b["grid_class_position"],
                                                          cn=b["class_size"]))
            elif b.get("field_size"):
                parts.append(t["brief_grid"].format(p=b["grid_position"], n=b["field_size"]))
        names = {side: d.get("nickname") or spoken_name(d["name"]) for side in ("ahead", "behind")
                 if (d := b.get(f"grid_{side}")) and on("neighbours")}
        names = {side: name for side, name in names.items() if name}
        if names:
            parts.append(t["brief_neighbours" if len(names) == 2 else f"brief_{next(iter(names))}"].format(**names))
        laps = num(b["fuel_laps"], 0, lang) if b.get("fuel_laps") is not None and on("fuel_laps") else None
        if b.get("fuel_level") is not None and on("fuel"):
            text = t["brief_fuel"].format(l=num(b["fuel_level"], 1, lang))
            parts.append(text + (t["brief_fuel_laps"].format(laps=laps) if laps else "") + ".")
        elif laps:
            parts.append(t["brief_fuel_range"].format(laps=laps))
        if b.get("quali_fuel") and on("quali_fuel"):
            parts.append(t["brief_quali_fuel"])
        if b.get("laps_total") and on("race"):
            parts.append(t["brief_race_laps"].format(n=b["laps_total"]))
        elif b.get("time_total") and on("race"):
            minutes = round(b["time_total"] / 60)
            parts.append(t["brief_race_time"].format(m=minutes, n=int(b["race_laps"])) if b.get("race_laps")
                         else t["brief_race_time_only"].format(m=minutes))
        if b.get("to_add") is not None and on("fuel_finish"):
            parts.append(t["brief_fuel_ok"] if b["to_add"] <= 0
                         else t["brief_fuel_short"].format(l=num(b["to_add"], 0, lang)))
        aids = []
        if b.get("brake_bias") is not None:
            aids.append(t["brief_bb"].format(v=num(b["brake_bias"], 1, lang)))
        for key in ("tc", "abs"):
            if b.get(key) is not None:
                aids.append(t[f"brief_{key}"].format(v=num(b[key], 0, lang)))
        if aids and on("aids"):
            parts.append(t["join"].join(aids) + ".")
        if b.get("track_temp") is not None and b.get("air_temp") is not None and on("temps"):
            parts.append(t["brief_temps"].format(t=round(b["track_temp"]), a=round(b["air_temp"])))
        if parts:
            parts.append(address(t["brief_end"], self.driver, end=True))
        return " ".join(parts)

    def weather_text(self, event: str, w: dict) -> str:
        text = self._t[f"weather_{event}"].format(state=self._t["wetness"][w.get("wetness") or 0])
        if event.startswith("wrong"):
            text = address(text, self.driver)
        if event in VERDICTS and (w.get("rain") or 0) >= RAIN_MIN:
            text = f"{self._t['weather_raining']} {text}"
        return text

    def announce_weather(self, events: list[str], w: dict) -> None:
        """Ereignisse aus weather.WeatherWatcher in einer Ansage zusammenfassen."""
        if events and "weather" in self.callouts:
            self._say(" ".join(self.weather_text(e, w) for e in events), PRIO_WEATHER, "weather")
