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
           gegenüber der Referenz gut, zu früh oder zu spät war. War es der falsche Gang, kommt der richtige. Keine Tipps nach Ausrutschern, in Boxenrunden
           und wenn die laufende Runde schon verloren ist.
"""

from __future__ import annotations

import random
import time
from bisect import bisect_left
from collections import Counter, deque
from collections.abc import Sequence

from myraceengineer import penalties
from myraceengineer.discord import sayable_name
from myraceengineer.analysis import (
    Corner,
    CornerComparison,
    LapTrace,
    brake_point,
    brake_zones,
    compare_corners,
    corner_exit,
    detect_corners,
)
from myraceengineer.events import (
    DamageEvent,
    DiscordEvent,
    FriendEvent,
    FriendLap,
    HalfTime,
    NeighbourPit,
    PitBox,
    PitEvent,
    PitExit,
    ProgressEvent,
    RaceSummary,
    RejoinCar,
    RejoinClear,
    Remaining,
    SessionKind,
    StartEvent,
)
from myraceengineer.laps import Lap, ReferenceLap, sector_cuts
from myraceengineer.phrases import TEXT, Phrases, num, speak_amount, speak_lap_time
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.speaker import Speaker
from myraceengineer.watchers.contact import ContactJudge, Verdict
from myraceengineer.watchers.fuel import FUEL_LOW_LAPS
from myraceengineer.watchers.pit import stage as pit_stage
from myraceengineer.watchers.weather import RAIN_MIN, VERDICTS

ALL_CALLOUTS = frozenset({"sectors", "laps", "corners", "fuel", "incidents", "contact", "gaps", "traffic", "pit", "briefing", "weather",
                          "spotter", "flags", "damage", "progress", "discord", "friends", "rejoin", "asetek", "session", "start"})

# Das kommt auch bei Funkstille; Antworten auf Knopfdruck ebenso
QUIET_KINDS = frozenset({"spotter", "flags", "damage", "pit", "rejoin"})

PRIO_DISCORD = 0
PRIO_FRIENDS = 1
MAX_FRIEND_TIMES = 3  # so viele Bestzeiten nennt die Ansage beim Start
PRIO_SECTOR = 1
PRIO_CORNER = 2
PRIO_LAP = 3
PRIO_FUEL = 2
PRIO_INCIDENT = 3
PRIO_GAP = 2
PRIO_CLOSE = 3
PRIO_WEATHER = 3
PRIO_PIT = 4  # vor allem anderen: Tempolimit und Einfahrt dulden keinen Aufschub
PRIO_SPOTTER = 6
PRIO_FLAG = 5
PRIO_START = 5
PRIO_DAMAGE = 4
PRIO_PROGRESS = 2
PIT_SOON_TTL_S = 2.5  # danach steht die Ampel schon auf Grün
PRIO_REJOIN = 5  # vor dem Boxenstopp: gleich bist du auf der Strecke
REJOIN_TTL_S = 3.0  # s
SPOTTER_TTL_S = 1.5  # s: älter stimmt die Lage neben dir nicht mehr
RANKING_CLEAR_PCT = 0.06  # Rundenanteil: im Coaching muss bis zum nächsten Tipp so viel Zeit sein
GAP_TREND_MIN = 0.05  # s pro Runde, darunter keine Trendansage
INCIDENT_RUN_S = 3.0  # s, so lange gehören Punkte zum selben Vorfall
REPORT_WAIT_S = 0.5  # s, so lange auf den Grund von iRacing warten, falls er nach den Punkten kommt
REPORT_AGE_S = 1.0  # s, so alt darf er sein, falls er vor den Punkten kam
# irsdk_IncidentFlags: unteres Byte = Grund, oberes = Strafe (1 = 0x, also ohne Punkte)
_REPORTED = {1: "control", 2: "off", 3: "off", 5: "object", 6: "object", 8: "contact"}
_CAR_CONTACT = (7, 8)  # Berührung und Zusammenstoß mit einem Auto, mit und ohne Punkte
COMMENT_AFTER_S = 2.5  # s nach dem Kontakt: erst das Auto wieder im Griff haben
OWN_TEXT_SHARE = 0.5  # so oft kommt ein eigener Text statt eines eingebauten
COMMENT_UNTIL_S = 8.0  # danach nicht mehr
OFF_TRACK_S = 3.0  # s, so lange nach dem Verlassen der Strecke gilt sie als Grund
FUEL_EVERY_LAPS = 5  # solange der Sprit nicht knapp ist: nur bei Neuem und spätestens nach so vielen Runden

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
VERDICT_AFTER_APEX_S = 1.0  # s nach dem Scheitel kommt das Urteil über die Bremsung frühestens
VERDICT_MIN_DIFF = 4.0  # km/h am Scheitel, darunter war die Bremsung richtig
VERDICT_MAX_DIFF = 35.0
GEAR_WINDOW_S = (-0.3, 0.7)  # um den Scheitel: Hier zählt der Gang, zurückgeschaltet ist dann schon
GEAR_SHARE = 0.75  # so eindeutig muss er dort anliegen, sonst wird gerade geschaltet
CUE_REARM_S = 5.0  # s vor dem Bremspunkt wird das Bremssignal vorbereitet
CUE_BRAKING = 0.1  # wer schon bremst, braucht kein Signal mehr
CUE_MIN_SPEED = 0.75  # deutlich langsamer als die Referenz: ihr Bremspunkt passt nicht
LOST_LAP_DELTA = 5.0  # s, ab diesem Rückstand ist die laufende Runde verloren: Ruhe im Funk
ASK_LEAD_S = 1.0  # Abfrage: ist der Bremspunkt näher, geht es schon um die Kurve danach
RESULT_AFTER_APEX_S = 3.0  # s nach dem Scheitel kommt das Ergebnis zu einer Kurve mit Tipp
MAX_REPEATS = 2  # so viele Runden hintereinander derselbe Kurven-Tipp, dann eine Runde Pause
# Ein Tipp soll etwa eine Sekunde vor dem Bremspunkt der Referenz fertig gesprochen sein
SPEECH_CHARS_PER_S = 10.0  # gemessen mit der Windows-Stimme bei Sprechtempo 1
TIP_MARGIN_S = 1.5
TIP_LEAD_MAX_S = 12.0
CORNER_TIMINGS = ("before", "after")


def _round5(meters: float) -> int:
    """Meter auf 5 gerundet – genauer kann man beim Fahren nicht zielen."""
    return max(5, 5 * round(abs(meters) / 5))


def _tip_trigger(ref: LapTrace, start_pct: float, text: str, chars_per_s: float = SPEECH_CHARS_PER_S) -> float:
    """Rundenanteil, an dem der Tipp beginnen muss, um vor start_pct fertig gesprochen zu sein."""
    lead = min(TIP_LEAD_MAX_S, len(text) / chars_per_s + TIP_MARGIN_S)
    at = (ref.time_at(start_pct) - lead) % ref.lap_time  # negativ: noch vor der Ziellinie
    i = bisect_left(ref.time, at)
    return ref.pct[min(i, len(ref.pct) - 1)]


def spoken_name(name: str) -> str:
    """Nachname zum Ansagen; iRacing hängt bei gleichen Namen Ziffern an ("Max Muster2")."""
    words = [w for w in (word.rstrip("0123456789") for word in name.split())
             if w and w.lower().rstrip(".") not in ("jr", "sr", "ii", "iii", "iv")]
    return words[-1] if words else ""


def _effort(time_s: list[float], brake: list[float], a: int, b: int) -> float:
    """Bremsdruck mal Zeit zwischen zwei Messpunkten."""
    return sum(brake[i] * (time_s[i + 1] - time_s[i]) for i in range(a, min(b, len(time_s) - 1)))


def _main_gear(gears: list[float]) -> int | None:
    """Der Gang, der fast durchgehend eingelegt ist; Leerlauf beim Schalten und unbekannte Gänge (0) zählen nicht."""
    known = Counter(int(g) for g in gears if g > 0)
    if not known:
        return None
    gear, n = known.most_common(1)[0]
    return gear if n >= GEAR_SHARE * known.total() else None


def _fuel_enough(fuel: dict) -> bool | None:
    """Reicht der Sprit bis ins Ziel? None ohne bekanntes Ziel."""
    return None if fuel.get("to_add") is None else fuel["to_add"] <= 0


def _fuel_low(fuel: dict) -> bool:
    return fuel["laps_left"] < FUEL_LOW_LAPS and not _fuel_enough(fuel)  # kurz vor dem Ziel ist wenig Sprit richtig


def address(text: str, driver: str, end: bool = False) -> str:
    """Fahrer mit Namen ansprechen, vor dem Satz oder am Ende vor dem Satzzeichen; ohne Namen unverändert.

    Am Ende steht nach dem Komma ein geschütztes Leerzeichen: daran erkennt spoken() die Anrede und lässt die Sprechpause weg."""
    if not driver:
        return text
    return f"{text[:-1]},\u00a0{driver}{text[-1]}" if end else f"{driver}, {text}"


def _reported_cause(flags: int) -> str | None:
    """Grund aus der iRacing-Meldung; Berührungen ohne Strafpunkte zählen nicht."""
    return _REPORTED.get(flags & 0xFF) if flags >> 8 != 1 else None


class RaceEngineer:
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
        if lang not in TEXT:
            raise ValueError(f"Sprache nicht unterstützt: {lang}")
        unknown = set(callouts) - ALL_CALLOUTS
        if unknown:
            raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
        self.speaker = speaker
        self.lang = lang
        self.sectors = sector_cuts(sectors)
        self.callouts = frozenset(callouts)
        self.track_length_m = track_length_m
        self.track = track
        self.min_corner_loss = min_corner_loss
        self.corner_timing = corner_timing
        self.corner_tips = corner_tips
        self._finish_told = False  # die Zusammenfassung im Ziel sagt schon, dass das Rennen beendet ist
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
        self._now_speed: list[float] = []  # km/h
        self._now_gear: list[float] = []
        # Letzter brauchbarer Vergleich je Kurve (für die Abfrage), gilt für eine Referenz
        self._compared: dict[int, CornerComparison] = {}
        self._compared_ref: ReferenceLap | None = None
        self._now_incidents: list[float] = []  # Position der Incidents in dieser Runde
        self._prev_time: float | None = None
        self._chars_per_s = SPEECH_CHARS_PER_S
        self._pit_lap = False  # laufende Runde mit Boxengasse (z. B. Outlap)
        self._sector_delta: tuple[int, float] | None = (0, 0.0)  # letzte Sektorgrenze und Delta dort
        self.history: deque[dict] = deque(maxlen=history)
        self.quiet = False  # Funkstille: nur noch QUIET_KINDS und Antworten
        self._fuel_said: tuple[int, bool | None, float] | None = None  # letzte Spritansage: Runde, reicht es, Reichweite
        self.brake_cue = None  # Klang am Bremspunkt der Referenz (voice/cue.py), nur im Coaching
        self.brake_lead = 0.3
        self._brake_ref: ReferenceLap | None = None  # Runde, zu der _brake_points gehört
        self._brake_trace: LapTrace | None = None
        self._brake_points: list[tuple[float, float, float]] = []  # Position, Zeit und Tempo der Referenz
        self._brake_checks: list[tuple[Corner, float]] = []  # Kurve und Stelle für das Urteil
        self._gear_checks: list[tuple[Corner, float]] = []  # ebenso für Kurven ohne Bremspunkt: dort zählt nur der Gang
        self._brake_judged: set[int] = set()
        self._gear_verdicts: dict[int, int] = {}  # Kurve -> richtiger Gang, kommt mit dem Ergebnis zum Tipp
        self.gear_feedback = True
        self.briefing_parts: dict[str, bool] = {}  # abgewählte Teile des Start-Briefings; was fehlt, ist an
        self._brake_verdicts: dict[int, tuple[str, int]] = {}
        self.brake_feedback = True
        self._brake_done: float | None = None  # zuletzt erledigter Bremspunkt
        self.driver = ""  # Name für die Anrede
        self._varied = False
        self._t = Phrases(lang, self._varied)
        self._prev_pct: float | None = None
        self._prev_incidents: int | None = None
        self._incident_rules: dict | None = None  # Grenzen für Strafen, siehe penalties.py
        self._team_extra = 0  # Punkte der Teamkollegen
        self._penalties_said: int | None = None  # so viele Strafen sind schon bekannt
        self._off_track_at: float | None = None  # zuletzt neben der Strecke
        self._report: tuple[float, str] | None = None  # von iRacing gemeldeter Grund, noch nicht angesagt
        self._report_flags = 0  # Meldung im vorigen Messpunkt
        self.contact_comments = "dry"  # Ton der Kommentare nach Kontakten: "dry" oder "strong"
        self.contact_texts: list[str] = []  # eigene Texte, wenn dich jemand getroffen hat
        self._contact_text = ""  # zuletzt gesagter eigener Text
        self.contacts = ContactJudge(track_length_m)
        self.last_contact: Verdict | None = None
        self._comment: tuple[float, Verdict] | None = None  # noch nicht gesagt: Zeitpunkt, Urteil
        self._incident_wait: tuple[float, str] | None = None  # Punkte da, Grund noch nicht: Zeit, abgeleiteter Grund
        self._incident_run: tuple[float, int] | None = None  # letzter Vorfall: Zeitpunkt, Punkte
        self._prev_lap: int | None = None
        self.mode = "training"
        self._ranking_said: tuple | None = None  # zuletzt angesagte Wertung
        self._corner_cache: tuple[ReferenceLap, LapTrace, list[Corner]] | None = None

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
                self.pending_tips = []
                self._given, self._given_next, self._repeats, self._results = {}, {}, {}, []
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
        if s.incidents is not None:
            if s.off_track:
                self._off_track_at = s.session_time
            flags = s.incident_report or 0
            contact = flags != self._report_flags and flags & 0xFF in _CAR_CONTACT
            if flags != self._report_flags and (reported := _reported_cause(flags)):
                self._report = (s.session_time, reported)
            self._report_flags = flags
            prev_inc, self._prev_incidents = self._prev_incidents, s.incidents
            if prev_inc is not None and s.incidents > prev_inc:
                self._now_incidents.append(s.lap_dist_pct)
                self._incident_wait = (s.session_time, self._incident_cause(s, s.incidents - prev_inc))
                contact |= s.incident_report is None and self._incident_wait[1] == "contact"
            if self._incident_wait is not None:
                self._announce_incident(s)
            self._judge_contact(s, contact)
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
        if self.mode == "coaching" and reference is not None and not self._pit_lap:
            self._coach_brake(s, reference)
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
            if whole:
                self._tips_after_incident(lap, previous_best, reference or previous_best, given)
            return
        if "laps" in self.callouts:
            self._lap_callout(lap, previous_best, personal_best, results)
        corner_ref = reference or previous_best
        if corner_ref is not None:  # auch ohne Tipps von selbst: der Knopf braucht den Vergleich
            self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
            if previous_best is not None and lap.lap_time > previous_best.lap_time * BOTCHED_LAP:
                self.pending_tips = []
            else:
                self._corner_callout(lap, corner_ref, previous_best)
        if "fuel" in self.callouts and fuel and not self.quiet and self._fuel_news(lap.number, fuel) and self._fuel_callout(fuel):
            self._fuel_said = lap.number, _fuel_enough(fuel), fuel["laps_left"]

    def _coach_brake(self, s: TelemetrySample, ref: ReferenceLap) -> None:
        """Im Coaching: Signal am Bremspunkt der Referenz und nach der Kurve ein Urteil über die Bremsung."""
        if ref is not self._brake_ref:
            trace = LapTrace.from_lap(ref.lap)
            corners = detect_corners(trace, track=self.track, track_length_m=self.track_length_m)
            zones = brake_zones(trace, corners)
            self._brake_ref, self._brake_trace, self._brake_done = ref, trace, None
            self._brake_points = [(z, trace.time_at(z), trace.channel_at("speed_kmh", z)) for z, _ in zones]
            self._brake_checks = [(c, self._verdict_pct(trace, c)) for _, c in zones]
            braked = {c.number for _, c in zones}
            self._gear_checks = [(c, self._verdict_pct(trace, c)) for c in corners if zones and c.number not in braked]
            self._brake_judged = {c.number for c, check in self._brake_checks + self._gear_checks if s.lap_dist_pct >= check}
        if not self._brake_points:
            return
        trace = self._brake_trace
        now = trace.time_at(s.lap_dist_pct)
        waits = [(t - now) % trace.lap_time for _, t, _ in self._brake_points]
        k = min(range(len(waits)), key=waits.__getitem__)
        if self.brake_cue is not None:
            self._cue_brake(s, k, waits[k])
        if self.brake_feedback or self.gear_feedback:
            self._judge_driving(s.lap_dist_pct, now, waits[k])

    def _verdict_pct(self, trace: LapTrace, c: Corner) -> float:
        """Stelle für das Urteil: Kurvenende, früher nur, wenn es sonst ins nächste Bremssignal liefe."""
        apex = trace.time_at(c.apex_pct)
        until_brake = min((t - apex) % trace.lap_time for _, t, _ in self._brake_points)
        speech = len(self._t.plain("braked_much")) / self._chars_per_s + 0.6
        latest = apex + until_brake - self.brake_lead - speech
        at = max(apex + VERDICT_AFTER_APEX_S, min(trace.time_at(corner_exit(trace, c)), latest))
        return trace.pct_at(min(at, trace.time_at(min(c.end_pct, 0.995))))

    def _cue_brake(self, s: TelemetrySample, k: int, wait: float) -> None:
        point, _, ref_speed = self._brake_points[k]
        if wait > CUE_REARM_S:
            if point == self._brake_done:
                self._brake_done = None  # eine Runde weiter (Strecke mit nur einem Bremspunkt)
            return
        if point == self._brake_done or s.speed_kmh <= 0:
            return
        meters = ((point - s.lap_dist_pct) % 1.0) * (self.track_length_m or 0)
        if meters:  # schneller als die Referenz: der Punkt ist früher erreicht
            wait = min(wait, meters / (s.speed_kmh / 3.6))
        if wait > self.brake_cue.lead + self.brake_lead:
            return
        self._brake_done = point
        if not self.quiet and s.brake < CUE_BRAKING and s.speed_kmh >= CUE_MIN_SPEED * ref_speed:
            self.brake_cue.play()

    def _judge_driving(self, pct: float, now: float, until_brake: float) -> None:
        """Am Ende der Kurve: richtig, zu viel oder zu wenig gebremst? Und war es der richtige Gang?"""
        for c, check in self._brake_checks + self._gear_checks:
            if pct < check or c.number in self._brake_judged:
                continue
            self._brake_judged.add(c.number)
            verdict = self._brake_verdict(c, check)
            if verdict is None:
                continue
            gear = self._right_gear(c, check) if self.gear_feedback else None
            braked = self.brake_feedback and any(c is x for x, _ in self._brake_checks)
            if c.number in self._given and c.number not in self._judged:  # kommt mit dem Ergebnis zum Tipp
                if braked:
                    self._brake_verdicts[c.number] = verdict
                if gear:
                    self._gear_verdicts[c.number] = gear
                continue
            key, speed = verdict
            texts = [self._t[key].format(v=speed)] if braked else []
            if gear:
                text = self._t["gear_wrong"].format(n=c.number, gear=self._t[f"gear_{gear}"])
                both = [f"{texts[0]} {text}"] if texts and key != "braked_ok" else []
                texts = [*both, text, *texts]
            # Nie in das nächste Signal oder einen Tipp hinein: dann das Kürzere oder gar nichts
            tips = [(self._brake_trace.time_at(tip[0]) - now) % self._brake_trace.lap_time
                    for tip in self.pending_tips if not tip[3]]
            left = min([until_brake - self.brake_lead, *tips])
            text = next((t for t in texts if len(t) / self._chars_per_s + 0.5 < left), None)
            if text:
                self._say(text, PRIO_SECTOR, "result")

    def _right_gear(self, c: Corner, check: float) -> int | None:
        """Gang der Referenz am Scheitel, wenn es deiner nicht war. None auch, wenn du in der Kurve schneller warst als sie."""
        ref, start = self._brake_trace, c.start_pct
        if self._time_now(check) - self._time_now(start) <= ref.time_at(check) - ref.time_at(start):
            return None
        a, b = (ref.pct_at(ref.time_at(c.apex_pct) + s) for s in GEAR_WINDOW_S)
        want = _main_gear(ref.channels["gear"][bisect_left(ref.pct, a):bisect_left(ref.pct, b) + 1])
        mine = _main_gear(self._now_gear[bisect_left(self._now_pct, a):bisect_left(self._now_pct, b) + 1])
        return want if want and mine and want != mine and f"gear_{want}" in TEXT[self.lang] else None

    def _brake_verdict(self, c: Corner, check: float) -> tuple[str, int] | None:
        """Maßstab ist das Tempo am Scheitel: Dafür wird gebremst, und es hängt nicht vom Pedal ab."""
        ref, start = self._brake_trace, c.start_pct
        begin, end = self._time_now(start), self._time_now(check)
        if begin is None or end is None or any(start <= p <= check for p in self._now_incidents):
            return None
        a, b = bisect_left(self._now_pct, start), bisect_left(self._now_pct, check)
        if b - a < 2:
            return None
        ra, rb = bisect_left(ref.pct, start), bisect_left(ref.pct, check)
        want = min(ref.channels["speed_kmh"][ra:rb + 1])
        diff = min(self._now_speed[a:b + 1]) - want
        if abs(diff) > VERDICT_MAX_DIFF:
            return None  # Fehler oder Verkehr, keine Frage der Bremsung
        gained = end - begin <= ref.time_at(check) - ref.time_at(start)
        if abs(diff) < max(VERDICT_MIN_DIFF, 0.04 * want) or gained:
            return "braked_ok", 0
        mine = _effort(self._now_time, self._now_brake, a, b)
        theirs = _effort(ref.time, ref.channels["brake"], ra, rb)
        if diff < 0:
            return "braked_much" if mine >= theirs else "apex_slow", round(-diff)
        return "braked_little" if mine <= theirs else "apex_fast", round(diff)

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
            self._now_brake, self._now_speed, self._now_gear = [0.0], [s.speed_kmh], [s.gear]
            self._brake_judged, self._brake_verdicts, self._gear_verdicts = set(), {}, {}
        elif pct - prev_pct > 0.05 or prev_pct - pct > 0.001:  # Sprung oder zurückgesetzt
            self._now_pct, self._now_time, self._now_brake, self._now_speed, self._now_gear = [], [], [], [], []
        if not self._now_pct or pct > self._now_pct[-1]:
            self._now_pct.append(pct)
            self._now_time.append(s.session_time)
            self._now_brake.append(s.brake * 100)
            self._now_speed.append(s.speed_kmh)
            self._now_gear.append(s.gear)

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
            verdict = self._brake_verdicts.pop(n, None)
            if verdict is not None and not (brake and verdict[0] == "braked_ok"):
                text = self._t.plain(verdict[0]).format(v=verdict[1]).rstrip(".")
                text = text[0].lower() + text[1:]
                brake = brake + self._t["join"] + text if brake else text
            gear = self._gear_verdicts.pop(n, None)
            if gear:
                text = self._t["result_gear"].format(gear=self._t[f"gear_{gear}"])
                brake = brake + self._t["join"] + text if brake else text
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

    def _announce_incident(self, s: TelemetrySample) -> None:
        """Sagt den gemeldeten Grund an; kommt keiner, den aus den Punkten abgeleiteten."""
        since, cause = self._incident_wait
        waited = s.session_time - since
        if self._report is not None and -REPORT_WAIT_S <= since - self._report[0] <= REPORT_AGE_S:
            cause = self._report[1]
        elif s.incident_report is not None and 0 <= waited < REPORT_WAIT_S:
            return
        else:
            cause = _reported_cause(s.incident_report or 0) or cause
        self._incident_wait = self._report = None
        if "incidents" in self.callouts:
            text = self._t["incident"].format(cause=self._t[f"cause_{cause}"], total=s.incidents,
                                              word=self._incident_word(s.incidents))
            self._say(" ".join(filter(None, [text, self._penalty_text()])), PRIO_INCIDENT, "incident")

    def _judge_contact(self, s: TelemetrySample, contact: bool) -> None:
        verdict = self.contacts.on_sample(s, contact)
        if verdict is not None:
            self.last_contact = verdict
            print(f"\nKontakt: {verdict.kind or 'unklar'} ({verdict.reason})")  # zum Abgleich der Schwellen
            self._comment = (s.session_time, verdict) if verdict.kind else None
        if self._comment is None:
            return
        waited = s.session_time - self._comment[0]
        if not 0 <= waited <= COMMENT_UNTIL_S:
            self._comment = None
        elif waited >= COMMENT_AFTER_S and not s.off_track:
            verdict, self._comment = self._comment[1], None
            if "contact" in self.callouts:
                self.comment_contact(verdict, self.contact_comments)

    def comment_contact(self, verdict: Verdict, style: str) -> None:
        kind = "again" if verdict.count > 1 and verdict.number else verdict.kind
        text = self._t[f"contact_{kind}_{style}"].format(number=verdict.number)
        if verdict.kind == "hit" and self.contact_texts and random.random() < OWN_TEXT_SHARE:
            own = [x for x in self.contact_texts if x != self._contact_text] or self.contact_texts
            text = self._contact_text = random.choice(own)
            for key, value in (("{nummer}", verdict.number), ("{number}", verdict.number), ("{name}", spoken_name(verdict.name))):
                text = text.replace(key, value)
        self._say(text, PRIO_LAP, "incident", upset=style == "strong")

    def _incident_word(self, n: int) -> str:
        return self._t["incident_1" if n == 1 else "incidents_n"]

    def set_incident_rules(self, rules: dict | None, team: int | None = None) -> None:
        """Grenzen (penalties.rules) und Punktestand des Teams; einmal pro Sekunde."""
        own = self._prev_incidents
        self._team_extra = max(0, team - own) if team is not None and own is not None else 0
        if rules != self._incident_rules:
            self._incident_rules = rules
            now = self.incident_status()
            self._penalties_said = now["given"] if now else None  # frühere Strafen nicht nachträglich ansagen

    @property
    def incident_rules(self) -> dict | None:
        return self._incident_rules

    def incident_status(self) -> dict | None:
        """Punktestand gegen die nächste Grenze, siehe penalties.status."""
        if self._prev_incidents is None:
            return None
        return penalties.status(self._prev_incidents + self._team_extra, self._incident_rules)

    def _penalty_text(self) -> str:
        now = self.incident_status()
        if now is None:
            return ""
        due = now["given"] > (self._penalties_said or 0)
        self._penalties_said = now["given"]
        if now["kind"] == "dq" and now["left"] == 0:
            return self._t["penalty_dq"]
        if due:
            return self._t["penalty_due"].format(what=self._t[f"penalty_{self._incident_rules['kind']}"])
        if now["left"] is None or now["left"] > penalties.WARN_LEFT:
            return ""
        key = "penalty_left_dq" if now["kind"] == "dq" else "penalty_left"
        what = "" if now["kind"] == "dq" else self._t[f"penalty_{now['kind']}"]
        return self._t[key].format(n=now["left"], word=self._incident_word(now["left"]), what=what)

    def _incident_cause(self, s: TelemetrySample, points: int) -> str:
        """Vermutlicher Grund, falls iRacing keinen meldet.

        1 = Strecke verlassen, 4 = harter Kontakt mit einem Auto. 2 kann ein Dreher oder eine Berührung
        sein und bleibt offen. Folgt auf einen Vorfall gleich ein schwererer, zählt iRacing nur die
        Differenz dazu, deshalb werden kurz aufeinanderfolgende Punkte zusammengerechnet.
        """
        run = self._incident_run
        if run is not None and 0 <= s.session_time - run[0] <= INCIDENT_RUN_S:
            points += run[1]
        self._incident_run = (s.session_time, points)
        if points == 4:
            return "contact"
        recently_off = self._off_track_at is not None and 0 <= s.session_time - self._off_track_at <= OFF_TRACK_S
        if points == 1 and (recently_off or s.off_track is None):
            return "off"
        return "unknown"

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
        """Auf Knopfdruck, in jedem Modus: Tipp für die nächste Kurve, auch wenn sie nicht zu den schlimmsten gehört."""
        text = self._next_corner_text()
        self._say(text, PRIO_LAP, "corner", answer=True)
        return text

    def _next_corner_text(self) -> str:
        t, pct = self._t, self._prev_pct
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
        if "corners" in self.callouts:  # nur im Coaching folgt das Ergebnis von selbst
            (self._given if pct <= corner.apex_pct else self._given_next)[corner.number] = corner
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

    def on_gaps(self, status: dict | None, line: bool = False, close_behind=None, close_ahead=None) -> None:
        """Abstände: nach jeder eigenen Linienüberfahrt im Rennen, wenn jemand dicht auffährt und wenn du den Vordermann einholst."""
        if "gaps" not in self.callouts or status is None:
            return
        t = self._t
        coaching = self.mode == "coaching"
        if close_behind is not None and (status["race"] or not coaching):
            text = (t["close_behind_race"].format(gap=num(close_behind.gap, 1, self.lang))
                    if status["race"] else t["close_behind"])
            self._say(text, PRIO_CLOSE, "gap")
        if close_ahead is not None and status["race"] and not line:  # an der Linie kommt der Abstand ohnehin
            name = sayable_name(close_ahead.nickname) or spoken_name(close_ahead.name)
            self._say(t["close_ahead" + ("" if name else "_nn")].format(name=name, gap=num(close_ahead.gap, 1, self.lang)),
                      PRIO_GAP, "gap", ttl=5)
        if not (line and status["race"]):
            return
        parts = [t["gap_pos"].format(p=status["position"])] if status.get("position") else []
        parts += [self._race_gap(key, status[key], with_trend=not coaching)  # im Coaching kurz: die Tipps gehen vor
                  for key in ("ahead", "behind") if status.get(key)]
        if len(parts) > 1 or (parts and not status.get("position")):
            self._say(" ".join(parts), PRIO_GAP, "gap")

    def on_neighbour_pit(self, events: list[NeighbourPit]) -> bool:
        """Im Rennen: Vorder- oder Hintermann fährt an die Box. True = angesagt."""
        if "gaps" not in self.callouts or not events:
            return False
        parts = []
        for e in events:
            name = sayable_name(e.nickname) or spoken_name(e.name)
            parts.append(self._t[f"pit_in_{e.side}" + ("" if name else "_nn")].format(name=name))
        self._say(" ".join(parts), PRIO_GAP, "gap", ttl=15)
        return True

    def on_traffic(self, events: list) -> None:
        """Autos außerhalb des Positionskampfs, siehe gaps.Traffic; von hinten ist es dringender."""
        if "traffic" not in self.callouts:
            return
        t = self._t
        for side, car in events:
            if car.kind == "lapped":  # wer es ist und wie weit zurück; nah ist er ohnehin
                name = sayable_name(car.nickname) or spoken_name(car.name)
                laps = t["traffic_laps_1"] if car.laps == 1 else t["traffic_laps"].format(n=car.laps)
                text = t["traffic_lapped" + ("" if name else "_nn")].format(name=name, laps=laps)
            else:
                text = t[f"traffic_{car.kind}"].format(gap=speak_amount(car.gap, self.lang))
            self._say(text, PRIO_CLOSE if side == "behind" else PRIO_GAP, "gap")

    def on_spotter(self, events: list[str]) -> None:
        """Wer neben dir fährt, siehe spotter.Spotter. Veraltetes wird nicht mehr gesprochen."""
        if "spotter" in self.callouts:
            for e in events:
                self._say(self._t[f"spot_{e}"], PRIO_SPOTTER, "spotter", ttl=SPOTTER_TTL_S)

    def on_flags(self, events: list[str], hazard: dict | None = None) -> None:
        """hazard: Gefahrenstelle bei Gelb, siehe hazard.HazardWatcher.ahead."""
        if "flags" not in self.callouts:
            return
        for e in events:
            if e == "blue" and "traffic" in self.callouts:  # sonst sagt der Verkehr, wer kommt
                continue
            key = f"flag_yellow_{hazard['hazard']}" if e == "yellow" and hazard else f"flag_{e}"
            metres = max(50, round(hazard["metres"] / 50) * 50) if hazard else 0
            self._say(self._t[key].format(m=metres), PRIO_FLAG, "flags")

    def on_damage(self, events: list[DamageEvent]) -> None:
        if "damage" in self.callouts:
            for e in events:
                degrees = self._t["degrees"].format(n=round(e.value)) if e.value is not None else ""
                self._say(self._t[f"car_{e.kind}"].format(v=degrees), PRIO_DAMAGE, "damage")

    def on_progress(self, events: list[ProgressEvent], best: float | None = None, incidents: int | None = None) -> None:
        """Restzeit, Platzwechsel und Zusammenfassung, siehe progress.ProgressWatcher."""
        if "progress" not in self.callouts:
            return
        t = self._t
        for e in events:
            if isinstance(e, RaceSummary):
                text = self._summary(e, best, incidents)
                self._finish_told = True
            elif isinstance(e, HalfTime):
                left, n = ("laps", e.laps) if e.laps else ("minutes", e.minutes)
                text = t["prog_half"] + (" " + self._left(left, n) if n else "")
            elif isinstance(e, Remaining):
                text = self._left(e.kind, e.n)
            else:
                text = t[f"prog_{e.kind}" + ("_n" if e.n > 1 else "")].format(n=e.n, p=e.position)
            self._say(text, PRIO_LAP if isinstance(e, RaceSummary) else PRIO_PROGRESS, "progress")

    def on_start(self, events: list[StartEvent]) -> None:
        """Restzeit bis zum Start, "mach dich bereit" und das Safety-Car, siehe start.StartWatcher."""
        if "start" in self.callouts:
            for e in events:
                key = f"start_{e.kind}" + ("_formation" if e.kind == "seconds" and not e.standing else "")
                self._say(self._t[key].format(n=e.seconds), PRIO_START, "start", ttl=5)

    def on_session_end(self, kind: SessionKind) -> None:
        """Training, Qualifying oder Rennen ist vorbei, siehe session_end.SessionEndWatcher."""
        told, self._finish_told = self._finish_told and kind == "race", False
        if "session" in self.callouts and not told:
            self._say(self._t[f"se_{kind}"], PRIO_LAP, "session", ttl=20)

    def on_discord(self, events: list[DiscordEvent]) -> None:
        """Wer den Sprachkanal betreten oder verlassen hat, siehe discord.DiscordLink."""
        if "discord" not in self.callouts:
            return
        t = self._t
        for kind in ("joined", "left"):
            names = [sayable_name(e.name) or t["dc_someone"] for e in events if e.kind == kind]
            if names:
                self._say(t[f"dc_{kind}" + ("_n" if len(names) > 1 else "")].format(names=self._listed(names)), PRIO_DISCORD, "discord", ttl=15)

    def _listed(self, names: list[str]) -> str:
        return ", ".join(names[:-1]) + self._t["dc_and"] + names[-1] if len(names) > 1 else names[0]

    def announce_friend_times(self, times: list[tuple[str, float]], own: float | None = None) -> None:
        """Bestzeiten der Freunde (Name, Sekunden), die schnellste zuerst, danach die eigene; ohne Freunde nur diese."""
        t = self._t
        if "friends" not in self.callouts or not times:
            if own is not None and "laps" in self.callouts:
                self._say(t["own_best"].format(time=speak_lap_time(own, self.lang)), PRIO_FRIENDS, "laps", ttl=30)
            return
        said = [(sayable_name(name) or t["dc_someone"], speak_lap_time(s, self.lang)) for name, s in times[:MAX_FRIEND_TIMES]]
        if len(said) == 1:
            text = t["fr_best"].format(name=said[0][0], time=said[0][1])
        else:
            text = " ".join([t["fr_best_n"], *(f"{name} {time}." for name, time in said)])
        if own is not None:
            text += " " + t["own_best_too"].format(time=speak_lap_time(own, self.lang))
        self._say(text, PRIO_FRIENDS, "friends", ttl=30)

    def on_friends(self, events: list[FriendEvent | FriendLap]) -> None:
        """Was bei Freunden auf der Strecke passiert, siehe friendwatch.FriendWatcher."""
        if "friends" not in self.callouts or not events:
            return
        t, by_car = self._t, {}
        here = [sayable_name(e.name) or t["dc_someone"] for e in events if e.kind == "here"]
        if here:
            self._say(t["fr_here_n" if len(here) > 1 else "fr_here"].format(names=self._listed(here)), PRIO_FRIENDS, "friends", ttl=20)
        for e in events:
            if e.kind == "here":
                continue
            name, parts = sayable_name(e.name) or t["dc_someone"], by_car.setdefault(e.idx, [])
            if isinstance(e, FriendEvent):
                parts.append(t[f"fr_{e.kind}"].format(name=name, p=e.position))
                continue
            parts.append(t["fr_lap_best" if e.best else "fr_lap"].format(name=name, time=speak_lap_time(e.time, self.lang)))
            if e.position:
                parts.append(t["fr_position"].format(p=e.position))
            if e.gap is not None:
                side = "ahead" if e.gap > 0 else "behind"
                parts.append(t[f"fr_laps_{side}"] if e.laps else t[f"fr_{side}"].format(gap=speak_amount(e.gap, self.lang)))
        for parts in by_car.values():
            self._say(" ".join(parts), PRIO_FRIENDS, "friends", ttl=15)

    def _left(self, unit: str, n: int) -> str:
        return self._t[f"prog_{unit}" + ("_1" if n == 1 else "")].format(n=n)

    def _summary(self, e: RaceSummary, best: float | None, incidents: int | None) -> str:
        t, parts, gained = self._t, [self._t["sum_finish"]], e.gained
        if e.position:
            parts.append(t["sum_position"].format(p=e.position))
        if gained is not None:
            key = "sum_held" if not gained else f"sum_{'gained' if gained > 0 else 'lost'}" + ("_1" if abs(gained) == 1 else "")
            parts.append(t[key].format(n=abs(gained)))
        if best:
            parts.append(t["sum_best"].format(time=speak_lap_time(best, self.lang)))
        if incidents is not None:
            parts.append(t["sum_incidents"].format(n=incidents, word=self._incident_word(incidents)) if incidents else t["sum_clean"])
        return " ".join(parts)

    def on_pit(self, events: list[PitEvent | PitBox | PitExit]) -> None:
        """Boxenstrategie und Boxengasse, siehe pit.PitWatcher."""
        if "pit" not in self.callouts:
            return
        t = self._t
        for e in events:
            if isinstance(e, PitExit):
                parts = [t["pit_position"].format(p=e.position)] if e.position else []
                if e.short is not None:
                    parts.append(t["fuel_short"].format(l=e.short) if e.short else t["fuel_ok"])
            elif isinstance(e, PitBox):
                parts = [t["pit_box"], t["pit_full"] if e.full else t["pit_litres"].format(l=e.litres)]
                if e.position:
                    parts.append(t["pit_rejoin"].format(p=e.position))
            else:
                key = f"pit_{e.kind}_m" if e.kind in ("approach", "box_again") and e.metres else f"pit_{e.kind}"
                late = speak_amount(e.seconds, self.lang) if e.kind == "limiter_late" else None
                parts = [t[key].format(v=e.limit, n=e.seconds, m=e.metres, late=late)]
            if parts:
                soon = e.kind.startswith("soon") or e.kind in ("entry_mark", "limiter_off")
                self._say(" ".join(parts), PRIO_PIT, "pit", ttl=PIT_SOON_TTL_S if soon else None)

    def on_rejoin(self, events: list[RejoinClear | RejoinCar]) -> None:
        """Boxenausfahrt frei oder wer kommt, siehe rejoin.RejoinWatcher. Veraltetes wird nicht mehr gesprochen."""
        if "rejoin" not in self.callouts:
            return
        t = self._t
        for e in events:
            if isinstance(e, RejoinClear):
                parts = [t["rejoin_clear_again" if e.again else "rejoin_clear"]]
            else:
                parts = [t["rejoin_beside"] if e.gap < 0.5 else t["rejoin_car"].format(gap=speak_amount(e.gap, self.lang))]
                if e.role:  # nur im Rennen
                    key = "rejoin_rival_p" if e.role == "rival" and e.position else f"rejoin_{e.role}"
                    parts.append(t[key].format(name=spoken_name(e.name), p=e.position))
                if e.more:
                    parts.append(t["rejoin_more_1"] if e.more == 1 else t["rejoin_more"].format(n=e.more))
            self._say(" ".join(parts), PRIO_REJOIN, "rejoin", ttl=REJOIN_TTL_S)

    def _race_gap(self, key: str, g: dict, with_trend: bool) -> str:
        t = self._t
        if g["laps"]:
            gap = t["gap_lapped_1"] if g["laps"] == 1 else t["gap_lapped"].format(n=g["laps"])
        else:
            gap = num(g["gap"], 1, self.lang)
        text = t[f"gap_{key}"].format(gap=gap, name=f"{name} " if (name := spoken_name(g["name"])) else "")
        trend = g.get("trend")
        if with_trend and trend is not None and abs(trend) >= GAP_TREND_MIN and not g["laps"]:
            word = f"gap_{key}_{'closer' if trend < 0 else 'away'}"
            text += t["join"] + t[word].format(amount=speak_amount(trend, self.lang))
        return text + "."

    def ask_neighbour(self, key: str, status: dict | None, ranking: dict | None) -> str:
        """Auf Knopfdruck, in jedem Modus: Vordermann ("ahead") oder Hintermann ("behind") in der Wertung."""
        t = self._t
        race = bool(status and status["race"])
        source = status if race else ranking
        if source is None:
            text = t["ask_no_time"]
        elif source[key]:
            g = source[key]
            text = self._race_gap(key, g, with_trend=True) if race else t[f"rank_{key}"].format(
                name=spoken_name(g["name"]), amount=speak_amount(g["gap"], self.lang))
        else:  # im Rennen kann der Nachbar auch nur ausgestiegen sein
            text = t[f"unseen_{key}" if race and not (key == "ahead" and source["position"] == 1) else f"nobody_{key}"]
        if source is not None and source.get("position"):
            text = t["gap_pos"].format(p=source["position"]) + " " + text
        self._say(text, PRIO_LAP, "gap", answer=True)
        return text

    def on_ranking(self, r: dict | None) -> bool:
        """Wertung nach Bestzeit (Training, Qualifying). False = gerade kein Platz dafür, später noch einmal.

        Im Training nach jeder Runde, in der sich etwas geändert hat. Im Coaching kürzer und nur bei neuem
        Platz oder neuer Bestzeit, und nicht kurz vor einem Kurven-Tipp.
        """
        if "gaps" not in self.callouts or r is None:
            return True
        coaching = self.mode == "coaching"
        near = [(key, r[key]) for key in ("ahead", "behind") if r[key]]
        now = (r["position"], round(r["best"], 3))
        if not coaching:
            now += tuple((g["idx"], round(g["gap"], 1)) for _, g in near)
        if now == self._ranking_said or not near:
            return True
        if coaching and self._prev_pct is not None and any(
                not tip[3] and (tip[0] - self._prev_pct) % 1.0 < RANKING_CLEAR_PCT for tip in self.pending_tips):
            return False
        self._ranking_said = now
        t = self._t
        parts = [t["gap_pos"].format(p=r["position"]) if coaching
                 else t["rank_pos"].format(p=r["position"], n=r["count"])]
        parts += [t[f"rank_{'short_' if coaching else ''}{key}"].format(
            name=spoken_name(g["name"]), amount=speak_amount(g["gap"], self.lang)) for key, g in near]
        self._say(" ".join(parts), PRIO_GAP, "gap")
        return True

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

    def _fuel_news(self, lap: int, fuel: dict) -> bool:
        """Lohnt sich eine Spritansage? Beim ersten Wert, wenn es knapp ist, nach dem Tanken und wenn sich "reicht" ändert, sonst ab und zu."""
        if self._fuel_said is None or fuel.get("laps_left") is None:
            return True
        said_lap, enough, left = self._fuel_said
        return (_fuel_low(fuel) or _fuel_enough(fuel) != enough or fuel["laps_left"] > left + 1
                or not 0 <= lap - said_lap < FUEL_EVERY_LAPS)  # kleinere Rundenzahl: neue Session

    def _fuel_callout(self, fuel: dict) -> bool:
        """Sprit ansagen; False, wenn es nichts zu sagen gab."""
        t = self._t
        if fuel.get("laps_left") is None:
            return False  # noch keine gemessene Runde
        if "pit" in self.callouts and pit_stage(fuel, 1.0) is not None:
            return False  # gleich kommt die Ansage zur Box, mit der Spritmenge
        laps = num(fuel["laps_left"], 1, self.lang)
        low = _fuel_low(fuel)
        text = t["fuel_low" if low else "fuel_laps"].format(laps=laps)
        if low:
            text = address(text, self.driver)
        to_add = fuel.get("to_add")
        if to_add is not None and (to_add > 0 or not low):
            text += " " + (t["fuel_ok"] if to_add <= 0 else t["fuel_short"].format(l=num(to_add, 1, self.lang)))
        self._say(text, PRIO_FUEL, "fuel")
        return True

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
        if "corners" not in self.callouts:
            return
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

    def toggle_quiet(self) -> str:
        """Funkstille an oder aus; gilt bis zum Ende der Session."""
        self.quiet = not self.quiet
        if self.quiet and (drop := getattr(self.speaker, "drop_below", None)):
            drop(PRIO_PIT)  # was noch wartet, käme sonst danach
        text = self._t["quiet_on" if self.quiet else "quiet_off"]
        self._say(text, PRIO_PIT, "info", answer=True)
        return text

    def _say(self, text: str, priority: int, kind: str, upset: bool = False, ttl: float | None = None, answer: bool = False,
             breaks: bool = False) -> None:
        """answer: vom Fahrer verlangt, kommt auch bei Funkstille. breaks: Wichtigeres darf zwischen die Sätze."""
        if self.quiet and not answer and kind not in QUIET_KINDS:
            return
        self.history.append({"time": time.time(), "kind": kind, "text": text})
        self.speaker.say(text, priority, upset=upset, **({} if ttl is None else {"ttl": ttl}), **({"breaks": True} if breaks else {}))
