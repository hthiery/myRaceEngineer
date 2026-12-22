"""Renningenieur: entscheidet, was wann angesagt wird, und formuliert es auf Deutsch oder Englisch.

Ansagen:
- Sektoren: an jeder Sektorgrenze Gewinn/Verlust in diesem Sektor, ab dem zweiten auch der
           Gesamtstand ("Sektor 2: 3 Zehntel schneller, insgesamt gleichauf").
- Runde:   Rundenzeit und Abstand zur bisherigen Bestzeit, neue Bestzeit.
- Kurven:  (Coaching) Tipps für die Kurven mit dem größten Zeitverlust gegenüber der Referenz (eigene
           Bestzeit oder Garage61-Runde): später/früher bremsen, mehr Speed am Scheitel,
           früher aufs Gas. Entweder in der nächsten Runde kurz vor der Kurve ("before")
           oder direkt nach der Runde ("after"). Gleich nach einer Kurve mit Tipp folgt das
           Ergebnis: besser oder langsamer als in der vorigen Runde, und ob der Bremspunkt
           gegenüber der Referenz gut, zu früh oder zu spät war. Keine Tipps nach Ausrutschern, in Boxenrunden
           und wenn die laufende Runde schon verloren ist.
"""

from __future__ import annotations

import time
from bisect import bisect_left
from collections import deque

from myraceengineer.analysis import (
    Corner,
    CornerComparison,
    LapTrace,
    brake_point,
    compare_corners,
    detect_corners,
)
from myraceengineer.laps import Lap, ReferenceLap
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.speaker import Speaker

ALL_CALLOUTS = frozenset({"sectors", "laps", "corners", "fuel", "incidents", "gaps", "briefing"})

PRIO_SECTOR = 1
PRIO_CORNER = 2
PRIO_LAP = 3
PRIO_FUEL = 2
PRIO_INCIDENT = 3
PRIO_GAP = 2
PRIO_CLOSE = 3
GAP_TREND_MIN = 0.05  # s pro Runde, darunter keine Trendansage
FUEL_LOW_LAPS = 2.5  # darunter wird gewarnt

_TEXT = {
    "de": {
        "sector_even": "Sektor {n}: gleichauf.",
        "sector_faster": "Sektor {n}: {amount} schneller.",
        "sector_slower": "Sektor {n}: {amount} langsamer.",
        "sector_total": ", insgesamt {total}.",
        "total_even": "gleichauf",
        "total_same": "{amount}",
        "total_faster": "{amount} schneller",
        "total_slower": "{amount} langsamer",
        "result_better": "Kurve {n}: {amount} besser als vorher{brake}.",
        "result_worse": "Kurve {n}: {amount} langsamer als vorher{brake}.",
        "result_even": "Kurve {n}: so schnell wie vorher{brake}.",
        "result_brake_only": "Kurve {n}{brake}.",
        "brake_good": "Bremspunkt gut",
        "ask_ok": "Kurve {n}: passt, weiter so.",
        "ask_no_data": "Noch kein Vergleich. Fahr erst eine volle Runde.",
        "ask_no_corner": "Zur nächsten Kurve habe ich noch keinen Vergleich.",
        "ask_mode": "Kurven-Tipps gibt es nur im Coaching.",
        "brake_early": "{m} Meter zu früh gebremst",
        "brake_late": "{m} Meter zu spät gebremst",
        "second_1": "1 Sekunde",
        "lap": "Runde {n}: {time}.",
        "first_lap": "Erste gezeitete Runde.",
        "new_best": "Neue Bestzeit, {amount} schneller.",
        "new_best_even": "Neue Bestzeit.",
        "off_best": "{amount} über Bestzeit.",
        "personal_best": "Persönliche Bestzeit, {amount} schneller als je zuvor!",
        "corner": "Kurve {n}: {amount} verloren.",
        "tip": "Kurve {n}: {tips}.",
        "tip_brake_later": "{m} Meter später bremsen",
        "tip_brake_earlier": "{m} Meter früher bremsen",
        "tip_apex_faster": "{v} km/h mehr am Scheitel",
        "tip_fast_faster": "{v} km/h schneller durch die Kurve",
        "tip_fast_slower": "{v} km/h langsamer durch die Kurve",
        "tip_apex_slower": "am Scheitel {v} km/h weniger",
        "tip_apex_faster_big": "deutlich schneller durch die Kurve",
        "tip_apex_slower_big": "deutlich langsamer durch die Kurve",
        "tip_throttle_earlier": "{m} Meter früher aufs Gas",
        "tip_throttle_earlier_big": "deutlich früher aufs Gas",
        "tenths_1": "1 Zehntel",
        "tenths_n": "{n} Zehntel",
        "under_tenth": "knapp ein Zehntel",
        "seconds": "{s} Sekunden",
        "minute_1": "1 Minute",
        "minutes_n": "{n} Minuten",
        "decimal": ",",
        "join": ", ",
        "ready": "Funk steht. Viel Erfolg.",
        "mode_race": "Rennmodus. Ich halte mich kurz.",
        "fuel_laps": "Sprit für {laps} Runden.",
        "incident": "Incident, {n}x. Jetzt {total}x. Runde zählt nicht.",
        "gap_pos": "P{p}.",
        "gap_ahead": "Vorne {gap}",
        "gap_behind": "Hinten {gap}",
        "gap_lapped": "{n} Runden",
        "gap_lapped_1": "1 Runde",
        "gap_ahead_closer": "{amount} aufgeholt",
        "gap_ahead_away": "{amount} verloren",
        "gap_behind_away": "{amount} rausgefahren",
        "gap_behind_closer": "kommt {amount} näher",
        "close_behind_race": "Achtung, hinten dran, {gap}.",
        "close_behind": "Auto direkt hinter dir.",
        "brief_grid": "Startplatz {p} von {n}.",
        "brief_grid_class": "Startplatz {p}, in der Klasse {cp} von {cn}.",
        "brief_fuel": "Getankt {l} Liter",
        "brief_fuel_laps": ", reicht für etwa {laps} Runden",
        "brief_race_laps": "Rennen über {n} Runden.",
        "brief_race_time": "Rennen {m} Minuten, etwa {n} Runden.",
        "brief_race_time_only": "Rennen {m} Minuten.",
        "brief_fuel_ok": "Sprit reicht bis ins Ziel.",
        "brief_fuel_short": "Bis ins Ziel fehlen etwa {l} Liter, Boxenstopp einplanen.",
        "brief_bb": "Bremsbalance {v}",
        "brief_tc": "Traktionskontrolle {v}",
        "brief_abs": "ABS {v}",
        "brief_temps": "Strecke {t} Grad, Luft {a} Grad.",
        "brief_end": "Viel Erfolg!",
        "fuel_ok": "Reicht bis ins Ziel.",
        "fuel_short": "Bis ins Ziel fehlen {l} Liter.",
        "fuel_low": "Achtung, Sprit nur noch für {laps} Runden.",
        "mode_training": "Trainingsmodus. Ich sage dir deine Zeiten.",
        "mode_coaching": "Coaching. Ich vergleiche dich mit der Referenz, Tipps kommen nach der nächsten vollen Runde.",
    },
    "en": {
        "sector_even": "Sector {n}: even.",
        "sector_faster": "Sector {n}: {amount} faster.",
        "sector_slower": "Sector {n}: {amount} slower.",
        "sector_total": ", {total} overall.",
        "total_even": "even",
        "total_same": "{amount}",
        "total_faster": "{amount} faster",
        "total_slower": "{amount} slower",
        "result_better": "Turn {n}: {amount} better than before{brake}.",
        "result_worse": "Turn {n}: {amount} slower than before{brake}.",
        "result_even": "Turn {n}: same as before{brake}.",
        "result_brake_only": "Turn {n}{brake}.",
        "brake_good": "good brake point",
        "ask_ok": "Turn {n}: fine, keep going.",
        "ask_no_data": "Nothing to compare yet. Drive a full lap first.",
        "ask_no_corner": "I have no comparison for the next corner yet.",
        "ask_mode": "Corner tips are only available in coaching.",
        "brake_early": "braked {m} metres too early",
        "brake_late": "braked {m} metres too late",
        "second_1": "1 second",
        "lap": "Lap {n}: {time}.",
        "first_lap": "First timed lap.",
        "new_best": "New best lap, {amount} faster.",
        "new_best_even": "New best lap.",
        "off_best": "{amount} off your best.",
        "personal_best": "Personal best, {amount} faster than ever before!",
        "corner": "Turn {n}: {amount} lost.",
        "tip": "Turn {n}: {tips}.",
        "tip_brake_later": "brake {m} metres later",
        "tip_brake_earlier": "brake {m} metres earlier",
        "tip_apex_faster": "{v} km/h more at the apex",
        "tip_fast_faster": "carry {v} km/h more through the corner",
        "tip_fast_slower": "{v} km/h less through the corner",
        "tip_apex_slower": "{v} km/h less at the apex",
        "tip_apex_faster_big": "much faster through the corner",
        "tip_apex_slower_big": "much slower through the corner",
        "tip_throttle_earlier": "back on throttle {m} metres earlier",
        "tip_throttle_earlier_big": "back on throttle much earlier",
        "tenths_1": "1 tenth",
        "tenths_n": "{n} tenths",
        "under_tenth": "just under a tenth",
        "seconds": "{s} seconds",
        "minute_1": "1 minute",
        "minutes_n": "{n} minutes",
        "decimal": ".",
        "join": ", ",
        "ready": "Radio check. Good luck out there.",
        "mode_race": "Race mode. I'll keep it short.",
        "fuel_laps": "Fuel for {laps} laps.",
        "incident": "Incident, {n}x. Now at {total}x. Lap won't count.",
        "gap_pos": "P{p}.",
        "gap_ahead": "Ahead {gap}",
        "gap_behind": "Behind {gap}",
        "gap_lapped": "{n} laps",
        "gap_lapped_1": "1 lap",
        "gap_ahead_closer": "gained {amount}",
        "gap_ahead_away": "lost {amount}",
        "gap_behind_away": "pulled {amount}",
        "gap_behind_closer": "closing by {amount}",
        "close_behind_race": "Heads up, car right behind, {gap}.",
        "close_behind": "Car right behind you.",
        "brief_grid": "Starting P{p} of {n}.",
        "brief_grid_class": "Starting P{p}, P{cp} of {cn} in class.",
        "brief_fuel": "Fuel on board {l} litres",
        "brief_fuel_laps": ", good for about {laps} laps",
        "brief_race_laps": "Race distance {n} laps.",
        "brief_race_time": "Race {m} minutes, about {n} laps.",
        "brief_race_time_only": "Race {m} minutes.",
        "brief_fuel_ok": "Fuel is enough to the finish.",
        "brief_fuel_short": "About {l} litres short to the finish, plan a pit stop.",
        "brief_bb": "Brake bias {v}",
        "brief_tc": "traction control {v}",
        "brief_abs": "ABS {v}",
        "brief_temps": "Track {t} degrees, air {a} degrees.",
        "brief_end": "Good luck!",
        "fuel_ok": "Enough to the finish.",
        "fuel_short": "{l} litres short to the finish.",
        "fuel_low": "Warning, fuel for {laps} laps only.",
        "mode_training": "Practice mode. I'll give you your times.",
        "mode_coaching": "Coaching. I'll compare you with the reference, tips follow after your next full lap.",
    },
}

# Schwellen: darunter wird nichts angesagt bzw. ein Detail weggelassen
EVEN_THRESHOLD = 0.05  # s
MIN_CORNER_LOSS = 0.1  # s
MIN_APEX_DIFF = 2.0  # km/h
MIN_BRAKE_DIFF = 5.0  # m
MIN_THROTTLE_DIFF = 10.0  # m
MAX_BRAKE_DIFF = 60.0  # m, darüber ist der Bremspunkt falsch erkannt (z. B. kurz angetippt)
MAX_TIP_PARTS = 2  # mehr kann man sich vor einer Kurve nicht merken
MISTAKE_LOSS = 1.0  # s in einer Kurve gegenüber der eigenen Bestzeit: Fehler, keine Fahrtechnik
BOTCHED_LAP = 1.05  # ab 5 % über der eigenen Bestzeit ist die Runde kein Maßstab
BOTCHED_LAP_REF = 1.1  # dasselbe gegenüber einer fremden Referenz, solange es keine eigene Bestzeit gibt
BIG_APEX_DIFF = 20.0  # km/h, darüber ist die genaue Zahl kein brauchbares Ziel für die nächste Runde
BIG_THROTTLE_DIFF = 60.0  # m, ebenso
LOST_LAP_DELTA = 5.0  # s, ab diesem Rückstand ist die laufende Runde verloren: Ruhe im Funk
ASK_LEAD_S = 1.0  # Abfrage: ist der Bremspunkt näher, geht es schon um die Kurve danach
RESULT_AFTER_APEX_S = 3.0  # s nach dem Scheitel kommt das Ergebnis zu einer Kurve mit Tipp
MAX_REPEATS = 2  # so viele Runden hintereinander derselbe Kurven-Tipp, dann eine Runde Pause
# Ein Tipp soll etwa eine Sekunde vor dem Bremspunkt der Referenz fertig gesprochen sein
SPEECH_CHARS_PER_S = 10.0  # gemessen mit der Windows-Stimme bei Sprechtempo 1
TIP_MARGIN_S = 1.5
TIP_LEAD_MAX_S = 12.0
CORNER_TIMINGS = ("before", "after")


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
    if tenths == 10:
        return t["second_1"]
    return t["seconds"].format(s=_num(s, 0 if tenths % 10 == 0 else 1, lang))


def _round5(meters: float) -> int:
    """Meter auf 5 gerundet – genauer kann man beim Fahren nicht zielen."""
    return max(5, 5 * round(abs(meters) / 5))


def _tip_trigger(ref: LapTrace, start_pct: float, text: str, chars_per_s: float = SPEECH_CHARS_PER_S) -> float:
    """Rundenanteil, an dem der Tipp beginnen muss, um vor start_pct fertig gesprochen zu sein."""
    lead = min(TIP_LEAD_MAX_S, len(text) / chars_per_s + TIP_MARGIN_S)
    at = (ref.time_at(start_pct) - lead) % ref.lap_time  # negativ: noch vor der Ziellinie
    i = bisect_left(ref.time, at)
    return ref.pct[min(i, len(ref.pct) - 1)]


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
        track: str | None = None,
        history: int = 12,
        min_corner_loss: float = MIN_CORNER_LOSS,
        corner_timing: str = "before",
        corner_tips: int = 2,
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
        self.track = track
        self.min_corner_loss = min_corner_loss
        self.corner_timing = corner_timing
        self.corner_tips = corner_tips
        # Tipps für die laufende Runde: [Auslöse-Anteil, Text, Kurvennummer, schon gesagt, Kurve]
        self.pending_tips: list[list] = []
        self._given: dict[int, Corner] = {}  # in der laufenden Runde angesagte Tipps
        self._given_next: dict[int, Corner] = {}  # schon angesagt, Kurve kommt erst nach der Linie
        self._repeats: dict[int, int] = {}  # Kurvennummer -> Runden hintereinander angesagt
        self._last_trace: LapTrace | None = None  # vorige vollständige Runde, für das Ergebnis
        self._judged: set[int] = set()  # Kurven dieser Runde, deren Ergebnis feststeht
        self._results: list[str] = []  # Ergebnisse, die noch gesagt werden müssen
        self._now_pct: list[float] = []  # laufende Runde: Position und Zeitpunkt
        self._now_time: list[float] = []
        self._now_brake: list[float] = []  # %
        # Letzter brauchbarer Vergleich je Kurve (für die Abfrage), gilt für eine Referenz
        self._compared: dict[int, CornerComparison] = {}
        self._compared_ref: ReferenceLap | None = None
        self._now_incidents: list[float] = []  # Position der Incidents in dieser Runde
        self._prev_time: float | None = None
        self._chars_per_s = SPEECH_CHARS_PER_S
        self._pit_lap = False  # laufende Runde mit Boxengasse (z. B. Outlap)
        self._sector_delta: tuple[int, float] | None = (0, 0.0)  # letzte Sektorgrenze und Delta dort
        self.history: deque[dict] = deque(maxlen=history)
        self._t = _TEXT[lang]
        self._prev_pct: float | None = None
        self._prev_incidents: int | None = None
        self._prev_lap: int | None = None
        self._corner_cache: tuple[ReferenceLap, LapTrace, list[Corner]] | None = None

    def configure(
        self,
        lang: str | None = None,
        sectors: int | None = None,
        callouts=None,
        min_corner_loss: float | None = None,
        speaker: Speaker | None = None,
        corner_timing: str | None = None,
        corner_tips: int | None = None,
        speech_rate: int | None = None,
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
            if lang not in _TEXT:
                raise ValueError(f"Sprache nicht unterstützt: {lang}")
            self.lang = lang
            self._t = _TEXT[lang]
        if sectors is not None and sectors != self.sectors:
            self.sectors = sectors
            self._sector_delta = None  # alte Grenzen passen nicht mehr
        if callouts is not None:
            unknown = set(callouts) - ALL_CALLOUTS
            if unknown:
                raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
            self.callouts = frozenset(callouts)
            if "corners" not in self.callouts:  # beim Zurückschalten nichts Altes ansagen
                self.pending_tips = []
                self._given, self._given_next, self._repeats, self._results = {}, {}, {}, []
        if min_corner_loss is not None:
            self.min_corner_loss = min_corner_loss
        if speaker is not None:
            self.speaker = speaker

    # --- Ereignisse aus der LiveSession ------------------------------------------

    def greet(self) -> None:
        self._say(self._t["ready"], PRIO_LAP, "info")

    def announce_mode(self, mode: str) -> None:
        self._say(self._t[f"mode_{mode}"], PRIO_LAP, "info")

    def on_sample(self, s: TelemetrySample, delta: float | None) -> None:
        prev_pct, prev_lap = self._prev_pct, self._prev_lap
        self._prev_pct, self._prev_lap = s.lap_dist_pct, s.lap
        self._track_lap(s, prev_pct)
        if s.incidents is not None:
            prev_inc, self._prev_incidents = self._prev_incidents, s.incidents
            if prev_inc is not None and s.incidents > prev_inc:
                self._now_incidents.append(s.lap_dist_pct)
                if "incidents" in self.callouts:
                    self._say(self._t["incident"].format(n=s.incidents - prev_inc, total=s.incidents),
                              PRIO_INCIDENT, "incident")
        pct = s.lap_dist_pct
        if prev_pct is not None and prev_pct - pct > 0.5:
            self._pit_lap = False
            self._sector_delta = (0, 0.0)
        self._pit_lap |= s.on_pit_road
        if prev_pct is None or s.on_pit_road:
            return
        if pct < prev_pct and prev_pct - pct > 0.5:
            # Linie überfahren: Tipps für die neue Runde scharf schalten
            for tip in self.pending_tips:
                tip[3] = False
            prev_pct -= 1.0
        if pct <= prev_pct or pct - prev_pct > 0.05:
            return  # Reset oder Sprung
        quiet = self._pit_lap or (delta is not None and delta > LOST_LAP_DELTA)
        if "corners" in self.callouts and not self._pit_lap and (self._given or self._results):
            self._judge_corners(pct)
        if not quiet and "corners" in self.callouts and self.corner_timing == "before":
            for tip in self.pending_tips:
                trigger = tip[0]
                if self._already_told(tip[2]):
                    continue  # gerade per Knopf abgefragt
                if not tip[3] and (prev_pct < trigger <= pct or prev_pct < trigger - 1.0 <= pct):
                    self._speak_tip(tip, pct)
        if quiet or "sectors" not in self.callouts or delta is None:
            return
        for k in range(1, self.sectors):
            boundary = k / self.sectors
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
        given, self._given, self._given_next = self._given, self._given_next, {}
        self._judged = set()
        results, self._results = " ".join(self._results), []
        whole = lap.complete and not lap.pit and lap.lap_time is not None
        coaching = "corners" in self.callouts
        self._last_trace = LapTrace.from_lap(lap, allow_incidents=True) if whole and coaching else None
        if results and not (lap.valid and "laps" in self.callouts):
            self._say(results, PRIO_CORNER, "result")
        if not lap.valid:
            self.pending_tips = []  # nach Box oder Incident nichts Altes wiederholen
            if whole and coaching:
                self._tips_after_incident(lap, previous_best, reference or previous_best, given)
            return
        if "laps" in self.callouts:
            self._lap_callout(lap, previous_best, personal_best, results)
        corner_ref = reference or previous_best
        if "corners" in self.callouts and corner_ref is not None:
            self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
            if previous_best is not None and lap.lap_time > previous_best.lap_time * BOTCHED_LAP:
                self.pending_tips = []
            else:
                self._corner_callout(lap, corner_ref, previous_best)
        if "fuel" in self.callouts and fuel:
            self._fuel_callout(fuel)

    def _tips_after_incident(self, lap: Lap, own_best: ReferenceLap | None, ref: ReferenceLap | None,
                             given: dict[int, Corner]) -> None:
        """Ein Incident (z. B. 1x fürs Abkürzen) entwertet die Runde, aber nicht jede Kurve darin."""
        if ref is None:
            return
        limit = own_best.lap_time * BOTCHED_LAP if own_best else ref.lap_time * BOTCHED_LAP_REF
        if lap.lap_time > limit:
            return
        self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
        self._corner_callout(lap, ref, own_best)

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

    def _track_lap(self, s: TelemetrySample, prev_pct: float | None) -> None:
        """Zeiten der laufenden Runde mitschreiben, um eine Kurve sofort danach zu bewerten."""
        pct, prev_time, self._prev_time = s.lap_dist_pct, self._prev_time, s.session_time
        if prev_pct is None or prev_time is None:
            return
        if prev_pct - pct > 0.5:  # Linie überfahren
            self._now_pct, self._now_time, self._now_incidents = [prev_pct - 1.0], [prev_time], []
            self._now_brake = [0.0]
        elif pct - prev_pct > 0.05 or prev_pct - pct > 0.001:  # Sprung oder zurückgesetzt
            self._now_pct, self._now_time, self._now_brake = [], [], []
        if not self._now_pct or pct > self._now_pct[-1]:
            self._now_pct.append(pct)
            self._now_time.append(s.session_time)
            self._now_brake.append(s.brake * 100)

    def _time_now(self, pct: float) -> float | None:
        """Zeitpunkt, zu dem in der laufenden Runde pct erreicht wurde."""
        p, t = self._now_pct, self._now_time
        i = bisect_left(p, pct)
        if i == 0 or i >= len(p):
            return None  # diese Stelle wurde in der Runde nicht (durchgehend) gemessen
        return t[i - 1] + (t[i] - t[i - 1]) * (pct - p[i - 1]) / (p[i] - p[i - 1])

    def _judge_corners(self, pct: float) -> None:
        """Direkt nach einer Kurve mit Tipp: besser oder schlechter als in der vorigen Runde?"""
        before = self._last_trace
        for n, c in self._given.items():
            if n in self._judged:
                continue
            check = self._check_pct(c, before)
            if pct < check:
                continue
            self._judged.add(n)
            start, end = self._time_now(c.start_pct), self._time_now(check)
            if before is None or start is None or end is None:
                continue
            if any(c.start_pct <= p <= check for p in self._now_incidents):
                # mit Incident (Abkürzen, Ausrutscher) sagt die Zeit nichts, ein falscher Bremspunkt schon
                brake = self._judge_brake(c, None)
                if brake and brake != self._t["brake_good"]:
                    self._results.append(self._t["result_brake_only"].format(n=n, brake=": " + brake))
                continue
            brake = self._judge_brake(c, (check, end - start))
            gain = (before.time_at(check) - before.time_at(c.start_pct)) - (end - start)
            word = "even" if abs(gain) < EVEN_THRESHOLD else "better" if gain > 0 else "worse"
            self._results.append(self._t[f"result_{word}"].format(
                n=n, amount=speak_amount(gain, self.lang), brake=self._t["join"] + brake if brake else ""))
        waiting = self._given_next or any(n not in self._judged for n in self._given)
        if self._results and not waiting:  # sonst steht gerade die nächste angesagte Kurve an
            text = " ".join(self._results)
            self._results = []
            self._say(text, PRIO_CORNER, "result")
            self._pull_tips(pct, text)

    def _judge_brake(self, c: Corner, driven: tuple[float, float] | None) -> str | None:
        """Bremspunkt gegenüber der Referenz; driven = (Messstelle, gefahrene Zeit seit Kurvenbeginn)."""
        if self._corner_cache is None or not self.track_length_m:
            return None
        ref = self._corner_cache[1]
        want = brake_point(ref.pct, ref.channels["brake"], c.start_pct, c.apex_pct)
        got = brake_point(self._now_pct, self._now_brake, c.start_pct, c.apex_pct)
        if want is None or got is None:
            return None
        diff = (got - want) * self.track_length_m
        if abs(diff) > MAX_BRAKE_DIFF:
            return None  # falsch erkannt, wie bei den Tipps
        fast = driven is not None and driven[1] <= ref.time_at(driven[0]) - ref.time_at(c.start_pct)
        if abs(diff) < MIN_BRAKE_DIFF or fast:  # schneller als die Referenz: dann war er richtig
            return self._t["brake_good"]
        return self._t["brake_late" if diff > 0 else "brake_early"].format(m=_round5(diff))

    @staticmethod
    def _check_pct(c: Corner, before: LapTrace | None) -> float:
        """Stelle kurz nach dem Scheitel, an der auch das Herausbeschleunigen schon zählt."""
        if before is None:
            return c.end_pct
        i = bisect_left(before.time, before.time_at(c.apex_pct) + RESULT_AFTER_APEX_S)
        check = before.pct[min(i, len(before.pct) - 1)]
        return min(c.end_pct, 0.995, max(check, c.span[1] if c.span is not None else 0.0))

    def _pull_tips(self, pct: float, text: str) -> None:
        """Ein Tipp, der noch während des Ergebnisses fällig würde, kommt gleich hinterher, damit er nicht zu spät ist."""
        before = self._last_trace
        if before is None:
            return
        until = before.time_at(pct) + len(text) / self._chars_per_s
        for tip in self.pending_tips:
            if not tip[3] and not self._already_told(tip[2]) and tip[0] > pct and before.time_at(tip[0]) < until:
                self._speak_tip(tip, pct)

    def _already_told(self, number: int) -> bool:
        """Tipp ist gesagt, die Kurve kommt noch."""
        return number in self._given_next or (number in self._given and number not in self._judged)

    def ask_next_corner(self) -> str:
        """Auf Knopfdruck: Tipp für die nächste Kurve, auch wenn sie nicht zu den schlimmsten gehört."""
        text = self._next_corner_text()
        self._say(text, PRIO_LAP, "corner")
        return text

    def _next_corner_text(self) -> str:
        t, pct = self._t, self._prev_pct
        if "corners" not in self.callouts:
            return t["ask_mode"]
        if self._corner_cache is None or pct is None or not self._compared:
            return t["ask_no_data"]
        _, ref, corners = self._corner_cache
        now = ref.time_at(pct)

        def wait(c: Corner) -> float:  # Zeit bis zum Bremspunkt der Referenz, auch über die Linie
            brake = brake_point(ref.pct, ref.channels["brake"], c.start_pct, c.apex_pct)
            entry = c.span[0] if c.span is not None else c.apex_pct  # ohne Bremsen: Kurveneingang
            return (ref.time_at(brake if brake is not None else entry) - now - ASK_LEAD_S) % ref.lap_time

        corner = min(corners, key=wait)
        r = self._compared.get(corner.number)
        if r is None:
            return t["ask_no_corner"]
        (self._given if pct <= corner.apex_pct else self._given_next)[corner.number] = corner  # Ergebnis folgt
        self._judged -= {corner.number} if pct <= corner.apex_pct else set()
        parts = self._tip_parts(r) if r.time_loss >= EVEN_THRESHOLD else []
        if parts:
            return t["tip"].format(n=corner.number, tips=t["join"].join(parts))
        if r.time_loss >= self.min_corner_loss:
            return t["corner"].format(n=corner.number, amount=speak_amount(r.time_loss, self.lang))
        return t["ask_ok"].format(n=corner.number)

    def _speak_tip(self, tip: list, pct: float) -> None:
        tip[3] = True
        (self._given if pct <= tip[4].apex_pct else self._given_next)[tip[2]] = tip[4]
        self._say(tip[1], PRIO_CORNER, "corner")

    def _lap_callout(self, lap: Lap, previous_best: ReferenceLap | None, personal_best: float | None = None,
                     results: str = "") -> None:
        t = self._t
        parts = [t["lap"].format(n=lap.number, time=speak_lap_time(lap.lap_time, self.lang))]
        if personal_best is not None and lap.lap_time < personal_best:
            parts.append(t["personal_best"].format(amount=speak_amount(lap.lap_time - personal_best, self.lang)))
        elif previous_best is None:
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
        if results:
            parts.append(results)
        self._say(" ".join(parts), PRIO_LAP, "lap")

    def announce_briefing(self, b: dict, force: bool = False) -> str | None:
        """Start-Briefing ansagen; force = auch wenn die Ansageart abgewählt ist (Knopf im Dashboard)."""
        if not force and "briefing" not in self.callouts:
            return None
        text = self.briefing_text(b)
        if text:
            self._say(text, PRIO_LAP, "briefing")
        return text

    def briefing_text(self, b: dict) -> str:
        t, lang = self._t, self.lang
        parts = []
        if b.get("grid_position"):
            if b.get("grid_class_position") and b.get("class_size"):
                parts.append(t["brief_grid_class"].format(p=b["grid_position"], cp=b["grid_class_position"],
                                                          cn=b["class_size"]))
            elif b.get("field_size"):
                parts.append(t["brief_grid"].format(p=b["grid_position"], n=b["field_size"]))
        if b.get("fuel_level") is not None:
            text = t["brief_fuel"].format(l=_num(b["fuel_level"], 1, lang))
            if b.get("fuel_laps") is not None:
                text += t["brief_fuel_laps"].format(laps=_num(b["fuel_laps"], 0, lang))
            parts.append(text + ".")
        if b.get("laps_total"):
            parts.append(t["brief_race_laps"].format(n=b["laps_total"]))
        elif b.get("time_total"):
            minutes = round(b["time_total"] / 60)
            parts.append(t["brief_race_time"].format(m=minutes, n=int(b["race_laps"])) if b.get("race_laps")
                         else t["brief_race_time_only"].format(m=minutes))
        if b.get("to_add") is not None:
            parts.append(t["brief_fuel_ok"] if b["to_add"] <= 0
                         else t["brief_fuel_short"].format(l=_num(b["to_add"], 0, lang)))
        aids = []
        if b.get("brake_bias") is not None:
            aids.append(t["brief_bb"].format(v=_num(b["brake_bias"], 1, lang)))
        for key in ("tc", "abs"):
            if b.get(key) is not None:
                aids.append(t[f"brief_{key}"].format(v=_num(b[key], 0, lang)))
        if aids:
            parts.append(t["join"].join(aids) + ".")
        if b.get("track_temp") is not None and b.get("air_temp") is not None:
            parts.append(t["brief_temps"].format(t=round(b["track_temp"]), a=round(b["air_temp"])))
        if parts:
            parts.append(t["brief_end"])
        return " ".join(parts)

    def on_gaps(self, status: dict | None, line: bool = False, close_behind=None) -> None:
        """Abstände: nach jeder eigenen Linienüberfahrt im Rennen, und wenn jemand dicht auffährt."""
        if "gaps" not in self.callouts or status is None:
            return
        t = self._t
        if close_behind is not None:
            text = (t["close_behind_race"].format(gap=_num(close_behind.gap, 1, self.lang))
                    if status["race"] else t["close_behind"])
            self._say(text, PRIO_CLOSE, "gap")
        if not (line and status["race"]):
            return
        parts = [t["gap_pos"].format(p=status["position"])] if status.get("position") else []
        for key, closer, away in (("ahead", "gap_ahead_closer", "gap_ahead_away"),
                                  ("behind", "gap_behind_closer", "gap_behind_away")):
            g = status.get(key)
            if not g:
                continue
            if g["laps"]:
                gap = t["gap_lapped_1"] if g["laps"] == 1 else t["gap_lapped"].format(n=g["laps"])
            else:
                gap = _num(g["gap"], 1, self.lang)
            text = t[f"gap_{key}"].format(gap=gap)
            trend = g.get("trend")
            if trend is not None and abs(trend) >= GAP_TREND_MIN and not g["laps"]:
                # vorne: kleiner werdender Abstand ist gut; hinten: größer werdender
                good = trend < 0 if key == "ahead" else trend > 0
                word = (closer if key == "ahead" else away) if good else (away if key == "ahead" else closer)
                text += t["join"] + t[word].format(amount=speak_amount(trend, self.lang))
            parts.append(text + ".")
        if len(parts) > 1 or (parts and not status.get("position")):
            self._say(" ".join(parts), PRIO_GAP, "gap")

    def _fuel_callout(self, fuel: dict) -> None:
        t = self._t
        if fuel.get("laps_left") is None:
            return  # noch keine gemessene Runde
        laps = _num(fuel["laps_left"], 1, self.lang)
        low = fuel["laps_left"] < FUEL_LOW_LAPS
        text = t["fuel_low" if low else "fuel_laps"].format(laps=laps)
        to_add = fuel.get("to_add")
        if to_add is not None and (to_add > 0 or not low):
            text += " " + (t["fuel_ok"] if to_add <= 0 else t["fuel_short"].format(l=_num(to_add, 1, self.lang)))
        self._say(text, PRIO_FUEL, "fuel")

    def corner_tips_for(self, lap: Lap, reference: ReferenceLap,
                        own_best: ReferenceLap | None = None) -> list[tuple[CornerComparison, list[str]]]:
        """Kurven mit dem größten Zeitverlust und was dort zu ändern ist (schlimmste zuerst).

        own_best: eigene Bestzeit; Kurven mit einem Fahrfehler ihr gegenüber fallen weg.
        Der Vergleich läuft bewusst nicht gegen eine Garage61-Runde – dort ist viel Rückstand normal.
        """
        trace = LapTrace.from_lap(lap, allow_incidents=True)
        ref_trace, corners = self._reference_corners(reference, trace)
        if not corners:
            return []
        results = compare_corners(ref_trace, trace, corners, self.track_length_m)
        own = None
        if own_best is not None:
            own = ref_trace if own_best is reference else LapTrace.from_lap(own_best.lap)

        incidents = [b.lap_dist_pct for a, b in zip(lap.samples, lap.samples[1:])
                     if a.incidents is not None and b.incidents is not None and b.incidents > a.incidents]

        def mistake(c: Corner) -> bool:
            if any(c.start_pct <= pct <= c.end_pct for pct in incidents):
                return True
            return own is not None and (
                (trace.time_at(c.end_pct) - trace.time_at(c.start_pct))
                - (own.time_at(c.end_pct) - own.time_at(c.start_pct)) > MISTAKE_LOSS)

        if self._compared_ref is not reference:
            self._compared, self._compared_ref = {}, reference
        self._compared |= {r.corner.number: r for r in results if not mistake(r.corner)}
        lossy = sorted((r for r in results if r.time_loss >= self.min_corner_loss and not mistake(r.corner)),
                       key=lambda r: -r.time_loss)
        tips = [(r, self._tip_parts(r)) for r in lossy]
        if self.corner_timing == "before":
            # Vor der Kurve hilft nur, was man umsetzen kann; und nicht ewig dasselbe
            tips = [(r, parts) for r, parts in tips
                    if parts and self._repeats.get(r.corner.number, 0) < MAX_REPEATS]
        return tips[: self.corner_tips]

    def _tip_parts(self, r: CornerComparison) -> list[str]:
        t = self._t
        parts = []
        # Reihenfolge wie in der Kurve: Bremsen, Scheitel, Gas
        if r.brake_diff_m is not None and MIN_BRAKE_DIFF <= abs(r.brake_diff_m) <= MAX_BRAKE_DIFF:
            key = "tip_brake_later" if r.brake_diff_m < 0 else "tip_brake_earlier"
            parts.append(t[key].format(m=_round5(r.brake_diff_m)))
        if abs(r.min_speed_diff) >= MIN_APEX_DIFF:
            way = "faster" if r.min_speed_diff < 0 else "slower"
            key = f"tip_apex_{way}"
            if abs(r.min_speed_diff) > BIG_APEX_DIFF:
                key += "_big"
            elif r.corner.span is not None:
                key = f"tip_fast_{way}"
            parts.append(t[key].format(v=round(abs(r.min_speed_diff))))
        if r.throttle_diff_m is not None and r.throttle_diff_m >= MIN_THROTTLE_DIFF:
            key = "tip_throttle_earlier" + ("_big" if r.throttle_diff_m > BIG_THROTTLE_DIFF else "")
            parts.append(t[key].format(m=_round5(r.throttle_diff_m)))
        return parts[:MAX_TIP_PARTS]

    def _corner_callout(self, lap: Lap, reference: ReferenceLap, own_best: ReferenceLap | None = None) -> None:
        tips = self.corner_tips_for(lap, reference, own_best)
        t = self._t
        if self.corner_timing == "after":
            for r, parts in tips:
                text = t["corner"].format(n=r.corner.number, amount=speak_amount(r.time_loss, self.lang))
                if parts:
                    detail = t["join"].join(parts)
                    text += " " + detail[0].upper() + detail[1:] + "."
                self._say(text, PRIO_CORNER, "corner")
            return
        pending = []
        for r, parts in tips:
            start = r.ref_brake_pct
            if start is None:
                start = r.corner.span[0] if r.corner.span is not None else r.corner.start_pct
            text = t["tip"].format(n=r.corner.number, tips=t["join"].join(parts))
            trigger = _tip_trigger(self._reference_corners(reference)[0], start, text, self._chars_per_s)
            pending.append([trigger, text, r.corner.number, False, r.corner])
        # Tipps gelten für die nächste Runde; ohne neuen Zeitverlust bleibt es still
        self.pending_tips = sorted(pending, key=lambda tip: tip[0])

    def _reference_corners(self, ref: ReferenceLap, own: LapTrace | None = None) -> tuple[LapTrace, list[Corner]]:
        """own: eigene Runde; ihre Seitenkraft zeigt schnelle Kurven, wenn die Referenz keine enthält."""
        if self._corner_cache is None or self._corner_cache[0] is not ref:
            trace = LapTrace.from_lap(ref.lap)
            if own is not None and not any(trace.lat_accel):
                trace.lat_accel = own.lat_accel_at(trace.pct)
            self._corner_cache = (ref, trace, detect_corners(trace, track=self.track, track_length_m=self.track_length_m))
        return self._corner_cache[1], self._corner_cache[2]

    def _say(self, text: str, priority: int, kind: str) -> None:
        self.history.append({"time": time.time(), "kind": kind, "text": text})
        self.speaker.say(text, priority)
