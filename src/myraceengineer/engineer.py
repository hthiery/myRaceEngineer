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
    address,
)
from myraceengineer.callouts.coaching import CORNER_TIMINGS, MIN_CORNER_LOSS, SPEECH_CHARS_PER_S
from myraceengineer.callouts.debrief import DebriefCallouts
from myraceengineer.callouts.friends import FriendCallouts
from myraceengineer.callouts.pit import PitCallouts
from myraceengineer.callouts.questions import QuestionCallouts
from myraceengineer.callouts.race import RaceCallouts
from myraceengineer.callouts.setup import SetupCallouts
from myraceengineer.callouts.stints import StintCallouts
from myraceengineer.callouts.team import TeamCallouts
from myraceengineer.callouts.incidents import IncidentCallouts
from myraceengineer.callouts.briefing import BriefingCallouts
from myraceengineer.callouts.neighbours import NeighbourCallouts
from myraceengineer.cornernames import corners
from myraceengineer.laps import Lap, ReferenceLap, sector_cuts
from myraceengineer.phrases import TEXT, Phrases, speak_amount, speak_lap_time
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.speaker import Speaker

ALL_CALLOUTS = frozenset({"sectors", "laps", "corners", "fuel", "incidents", "contact", "gaps", "traffic", "pit", "briefing", "weather",
                          "spotter", "flags", "damage", "progress", "discord", "friends", "rejoin", "asetek", "session", "start", "stints", "team", "setup"})
LOST_LAP_DELTA = 5.0  # s, ab diesem Rückstand ist die laufende Runde verloren: Ruhe im Funk
FAR_BEHIND = 0.1  # um diesen Anteil schneller: Die Bestzeit davor war gebummelt, der Unterschied sagt nichts


class RaceEngineer(DebriefCallouts, NeighbourCallouts, FriendCallouts, PitCallouts, StintCallouts, RaceCallouts, IncidentCallouts, BriefingCallouts,
                   TeamCallouts, SetupCallouts, QuestionCallouts):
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
        track_name: str | None = None,
    ) -> None:
        unknown = set(callouts) - ALL_CALLOUTS
        if unknown:
            raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
        super().__init__(speaker, lang, callouts, history, track_length_m)
        self.sectors = sector_cuts(sectors)
        self.track = track
        self.named_corners = corners(track_name)
        self.min_corner_loss = min_corner_loss
        self.corner_timing = corner_timing
        self.corner_tips = corner_tips
        self._pit_lap = False  # laufende Runde mit Boxengasse (z. B. Outlap)
        self._sector_delta: tuple[int, float] | None = (0, 0.0)  # letzte Sektorgrenze und Delta dort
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
        engineer_name: str | None = None,
        brake_lead: float | None = None,
        brake_feedback: bool | None = None,
        gear_feedback: bool | None = None,
        straight_feedback: bool | None = None,
        straight_min_diff: float | None = None,
        fair_reference: bool | None = None,
        corner_names: bool | None = None,
        debrief: bool | None = None,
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
        if fair_reference is not None:
            self.fair_reference = fair_reference
        if min_corner_loss is not None:
            self.min_corner_loss = min_corner_loss
        if brake_lead is not None:
            self.brake_lead = brake_lead
        if brake_feedback is not None:
            self.brake_feedback = brake_feedback
        if gear_feedback is not None:
            self.gear_feedback = gear_feedback
        if straight_feedback is not None:
            self.straight_feedback = straight_feedback
        if straight_min_diff is not None:
            self.straight_min_diff = straight_min_diff
        if corner_names is not None:
            self.naming = corner_names
        if debrief is not None:
            self.debrief_spoken = debrief
        if briefing_parts is not None:
            self.briefing_parts = dict(briefing_parts)
        if contact_comments is not None:
            self.contact_comments = contact_comments
        if contact_texts is not None:
            self.contact_texts = list(contact_texts)
        if driver is not None:
            self.driver = driver
        if engineer_name is not None:
            self.name = engineer_name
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
            if prev_pct - pct > 0.001:
                self._rewind(pct)
            return  # Reset oder Sprung
        self._name_corner(s)
        if self.mode == "coaching" and reference is not None and not self._pit_lap:
            self._coach_brake(s, reference)
        quiet = self._pit_lap or (delta is not None and delta > LOST_LAP_DELTA)
        if "corners" in self.callouts and not self._pit_lap:
            self._coach_corners(prev_pct, pct, quiet)
        self._coach_straight(s, quiet)
        if quiet or "sectors" not in self.callouts or delta is None:
            return
        for k, boundary in enumerate(self.sectors, 1):
            if prev_pct < boundary <= pct:
                self._sector_callout(k, delta)

    def on_lap(
        self, lap: Lap, previous_best: ReferenceLap | None, reference: ReferenceLap | None = None,
        personal_best: float | None = None,
        fuel: dict | None = None, other_weather: bool = False, own_best: ReferenceLap | None = None,
    ) -> None:
        """Aufruf nach jeder abgeschlossenen Runde.

        previous_best: eigene Bestzeit *vor* dieser Runde (für die Rundenansage).
        reference:     Vergleichsrunde für Kurven (z. B. Garage61); Standard = previous_best.
        other_weather: previous_best passt nicht zur Nässe von jetzt; für die Kurven zählt dann own_best (None = noch keine).
        """
        mine = own_best if other_weather else previous_best
        given, results = self._end_corners(lap)
        if results and not (lap.valid and "laps" in self.callouts):
            self._say(results, PRIO_CORNER, "result")
        if not lap.valid:
            self._tips_after_incident(lap, mine, reference or mine, given)
            return
        if "laps" in self.callouts:
            self._lap_callout(lap, previous_best, personal_best, results)
        self._tips_after_lap(lap, mine, reference or mine, given)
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
        t, lap_time = self._t, lap.lap_time
        if lap_time is None:
            return
        parts = [t["lap"].format(n=lap.number, time=speak_lap_time(lap_time, self.lang))]
        if personal_best is not None and lap_time < personal_best:
            parts.append(address(t["personal_best"].format(amount=speak_amount(lap_time - personal_best, self.lang)),
                                 self.driver, end=True))
        elif previous_best is None:
            parts.append(t["first_lap"])
        else:
            gap = lap_time - previous_best.lap_time
            if gap < 0:
                text = (t["new_best_far"] if -gap > FAR_BEHIND * previous_best.lap_time else t["new_best_even"] if -gap < EVEN_THRESHOLD
                        else t["new_best"].format(amount=speak_amount(gap, self.lang)))
                parts.append(address(text, self.driver, end=True))
            else:
                parts.append(t["off_best"].format(amount=speak_amount(gap, self.lang)))
        if results:
            parts.append(results)
        self._say(" ".join(p[0].upper() + p[1:] for p in parts), PRIO_LAP, "lap")
