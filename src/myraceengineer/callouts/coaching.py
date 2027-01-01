"""Coaching: Tipps zu den Kurven, Ergebnis danach, Bremssignal und Urteil über Bremsen und Gang.

Tipps gibt es für die Kurven mit dem größten Zeitverlust gegenüber der Referenz (eigene Bestzeit oder
Garage61-Runde): später/früher bremsen, mehr Speed am Scheitel, früher aufs Gas. Entweder in der nächsten
Runde kurz vor der Kurve ("before") oder direkt nach der Runde ("after"). Gleich nach einer Kurve mit Tipp
folgt das Ergebnis: besser oder langsamer als in der vorigen Runde, und ob der Bremspunkt gegenüber der
Referenz gut, zu früh oder zu spät war. War es der falsche Gang, kommt der richtige. Keine Tipps nach
Ausrutschern, in Boxenrunden und wenn die laufende Runde schon verloren ist.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from typing import Any, Protocol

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
from myraceengineer.callouts.base import EVEN_THRESHOLD, PRIO_CORNER, PRIO_LAP, PRIO_SECTOR, Announcer
from myraceengineer.cornernames import NamedCorner, corner_at, next_corner
from myraceengineer.laps import Lap, ReferenceLap
from myraceengineer.phrases import TEXT, speak_amount
from myraceengineer.telemetry.models import TelemetrySample

NAME_LEAD_S = 3.0  # s vor dem Anfang der Kurve kommt ihr Name
NAME_TTL_S = 2.0  # s: später wäre es schon die falsche Kurve
# Schwellen: darunter wird nichts angesagt bzw. ein Detail weggelassen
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


class Cue(Protocol):
    """Klang am Bremspunkt, siehe voice/cue.py."""

    @property
    def lead(self) -> float: ...

    def play(self) -> None: ...

    def close(self) -> None: ...


class CoachingCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.track: str | None = None
        self.min_corner_loss = MIN_CORNER_LOSS
        self.corner_timing = "before"
        self.corner_tips = 2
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
        self.brake_cue: Cue | None = None  # Klang am Bremspunkt der Referenz (voice/cue.py), nur im Coaching
        self.brake_lead = 0.3
        self._brake_ref: ReferenceLap | None = None  # Runde, zu der _brake_points gehört
        self._brake_trace: LapTrace | None = None
        self._brake_points: list[tuple[float, float, float]] = []  # Position, Zeit und Tempo der Referenz
        self._brake_checks: list[tuple[Corner, float]] = []  # Kurve und Stelle für das Urteil
        self._gear_checks: list[tuple[Corner, float]] = []  # ebenso für Kurven ohne Bremspunkt: dort zählt nur der Gang
        self._brake_judged: set[int] = set()
        self._gear_verdicts: dict[int, int] = {}  # Kurve -> richtiger Gang, kommt mit dem Ergebnis zum Tipp
        self.gear_feedback = True
        self._brake_verdicts: dict[int, tuple[str, int]] = {}
        self.brake_feedback = True
        self._brake_done: float | None = None  # zuletzt erledigter Bremspunkt
        self._prev_pct: float | None = None
        self.named_corners: tuple[NamedCorner, ...] = ()
        self.naming = False  # Kurvennamen ansagen, Einstellung engineer.corner_names
        self._named: NamedCorner | None = None  # zuletzt angesagt
        self._corner_cache: tuple[ReferenceLap, LapTrace, list[Corner]] | None = None

    # --- Ablauf: Messpunkt und Rundenende -----------------------------------------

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

    def _coach_corners(self, prev_pct: float, pct: float, quiet: bool) -> None:
        """Ergebnis zu angesagten Kurven und fällige Tipps; quiet = keine neuen Tipps."""
        if self._given or self._results:
            self._judge_corners(pct)
        if quiet or self.corner_timing != "before":
            return
        for tip in self.pending_tips:
            trigger = tip[0]
            if self._already_told(tip[2]):
                continue  # gerade per Knopf abgefragt
            if not tip[3] and (prev_pct < trigger <= pct or prev_pct < trigger - 1.0 <= pct):
                self._speak_tip(tip, pct)

    def _arm_tips(self) -> None:
        """Linie überfahren: Tipps für die neue Runde scharf schalten."""
        for tip in self.pending_tips:
            tip[3] = False

    def _forget_tips(self) -> None:
        self.pending_tips = []
        self._given, self._given_next, self._repeats, self._results = {}, {}, {}, []

    def _end_corners(self, lap: Lap) -> tuple[dict[int, Corner], str]:
        """Runde zu Ende: die darin angesagten Tipps und Ergebnisse, die noch gesagt werden müssen."""
        given, self._given, self._given_next = self._given, self._given_next, {}
        self._judged = set()
        results, self._results = " ".join(self._results), []
        whole = lap.complete and not lap.pit and lap.lap_time is not None
        coaching = "corners" in self.callouts
        self._last_trace = LapTrace.from_lap(lap, allow_incidents=True) if whole and coaching else None
        return given, results

    def _tips_after_lap(self, lap: Lap, own_best: ReferenceLap | None, ref: ReferenceLap | None,
                        given: dict[int, Corner]) -> None:
        if ref is None or lap.lap_time is None:
            return
        # auch ohne Tipps von selbst: der Knopf braucht den Vergleich
        self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
        if own_best is not None and lap.lap_time > own_best.lap_time * BOTCHED_LAP:
            self.pending_tips = []
        else:
            self._corner_callout(lap, ref, own_best)

    def _tips_after_incident(self, lap: Lap, own_best: ReferenceLap | None, ref: ReferenceLap | None,
                             given: dict[int, Corner]) -> None:
        """Ein Incident (z. B. 1x fürs Abkürzen) entwertet die Runde, aber nicht jede Kurve darin."""
        self.pending_tips = []  # nach Box oder Incident nichts Altes wiederholen
        if ref is None or lap.lap_time is None or not lap.complete or lap.pit:
            return
        limit = own_best.lap_time * BOTCHED_LAP if own_best else ref.lap_time * BOTCHED_LAP_REF
        if lap.lap_time > limit:
            return
        self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
        self._corner_callout(lap, ref, own_best)

    # --- Wie eine Kurve heißt ----------------------------------------------------

    def corner_label(self, c: Corner) -> str:
        """Name oder offizielle Nummer wie bei den Kurvennamen; ohne sie die selbst gezählte Nummer.

        Hat ein benannter Abschnitt mehrere Kurven (Hatzenbach), sagt "Teil 2", welche gemeint ist."""
        t = self._t
        named = corner_at(self.named_corners, c.apex_pct)
        if named is None and self.named_corners:
            return t["corner_after_line"]  # eine Nummer gehörte hier nach der offiziellen Zählung schon zu einer anderen Kurve
        if named is None or not (named.name or named.number):
            return t["corner_number"].format(n=c.number)
        text = named.name or t["corner_number"].format(n=named.number)
        found = self._corner_cache[2] if self._corner_cache is not None else []
        part = 1 + sum(named.start_pct <= x.apex_pct < c.apex_pct for x in found if x.number != c.number)
        return text if part == 1 else t["corner_part"].format(corner=text, part=part)

    def _about(self, key: str, c: Corner, **values: str) -> str:
        """Satz über eine Kurve; am Satzanfang groß."""
        text = self._t[key].format(corner=self.corner_label(c), **values)
        return text[0].upper() + text[1:]

    # --- Tipps vor oder nach der Kurve --------------------------------------------

    def _corner_callout(self, lap: Lap, reference: ReferenceLap, own_best: ReferenceLap | None = None) -> None:
        tips = self.corner_tips_for(lap, reference, own_best)
        if "corners" not in self.callouts:
            return
        t = self._t
        if self.corner_timing == "after":
            for r, parts in tips:
                text = self._about("corner", r.corner, amount=speak_amount(r.time_loss, self.lang))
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
            text = self._about("tip", r.corner, tips=t["join"].join(parts))
            trigger = _tip_trigger(self._reference_corners(reference)[0], start, text, self._chars_per_s)
            pending.append([trigger, text, r.corner.number, False, r.corner])
        # Tipps gelten für die nächste Runde; ohne neuen Zeitverlust bleibt es still
        self.pending_tips = sorted(pending, key=lambda tip: tip[0])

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

    def _reference_corners(self, ref: ReferenceLap, own: LapTrace | None = None) -> tuple[LapTrace, list[Corner]]:
        """own: eigene Runde; ihre Seitenkraft zeigt schnelle Kurven, wenn die Referenz keine enthält."""
        if self._corner_cache is None or self._corner_cache[0] is not ref:
            trace = LapTrace.from_lap(ref.lap)
            if own is not None and not any(trace.lat_accel):
                trace.lat_accel = own.lat_accel_at(trace.pct)
            self._corner_cache = (ref, trace, detect_corners(trace, track=self.track, track_length_m=self.track_length_m))
        return self._corner_cache[1], self._corner_cache[2]

    def _tip_soon(self, within: float) -> bool:
        return self._prev_pct is not None and any(not tip[3] and (tip[0] - self._prev_pct) % 1.0 < within for tip in self.pending_tips)

    def _already_told(self, number: int) -> bool:
        """Tipp ist gesagt, die Kurve kommt noch."""
        return number in self._given_next or (number in self._given and number not in self._judged)

    def _speak_tip(self, tip: list, pct: float) -> None:
        tip[3] = True
        (self._given if pct <= tip[4].apex_pct else self._given_next)[tip[2]] = tip[4]
        self._say(tip[1], PRIO_CORNER, "corner")

    def _pull_tips(self, pct: float, text: str) -> None:
        """Ein Tipp, der noch während des Ergebnisses fällig würde, kommt gleich hinterher, damit er nicht zu spät ist."""
        before = self._last_trace
        if before is None:
            return
        until = before.time_at(pct) + len(text) / self._chars_per_s
        for tip in self.pending_tips:
            if not tip[3] and not self._already_told(tip[2]) and tip[0] > pct and before.time_at(tip[0]) < until:
                self._speak_tip(tip, pct)

    def ask_next_corner(self) -> str:
        """Auf Knopfdruck, in jedem Modus: Tipp für die nächste Kurve, auch wenn sie nicht zu den schlimmsten gehört."""
        text = self._next_corner_text()
        self._say(text, PRIO_LAP, "corner", answer=True)
        return text

    def toggle_corner_names(self) -> str:
        """Auf Knopfdruck, in jedem Modus und ohne Vergleichsrunde: vor jeder Kurve ihren Namen ansagen, an oder aus."""
        if self.named_corners:
            self.naming, self._named = not self.naming, None
        text = self._t["names_unknown" if not self.named_corners else "names_on" if self.naming else "names_off"]
        self._say(text, PRIO_LAP, "info", answer=True)
        return text

    def _name_corner(self, s: TelemetrySample) -> None:
        """Kurz vor der Kurve ihren Namen; hat jemand Wichtigeres zu sagen, entfällt er."""
        corner = next_corner(self.named_corners, s.lap_dist_pct)
        if not self.naming or corner is None or corner == self._named or not self.track_length_m:
            return
        if (corner.start_pct - s.lap_dist_pct) % 1.0 * self.track_length_m > s.speed * NAME_LEAD_S:
            return
        self._named = corner
        due = [c for n, c in [*self._given.items(), *self._given_next.items()] if self._already_told(n)]
        if any(corner_at(self.named_corners, c.apex_pct) == corner for c in due):
            return  # der Tipp zu dieser Kurve hat sie gerade schon genannt
        if text := corner.name or (self._t["name_number"].format(n=corner.number) if corner.number else ""):
            self._say(text, PRIO_SECTOR, "corner_name", ttl=NAME_TTL_S)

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
            return self._about("tip", corner, tips=t["join"].join(parts))
        if r.time_loss >= self.min_corner_loss:
            return self._about("corner", corner, amount=speak_amount(r.time_loss, self.lang))
        return self._about("ask_ok", corner)

    # --- Ergebnis zu einer Kurve mit Tipp -----------------------------------------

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
                    self._results.append(self._about("result_brake_only", c, brake=": " + brake))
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
            self._results.append(self._about(
                f"result_{word}", c, amount=speak_amount(gain, self.lang), brake=self._t["join"] + brake if brake else ""))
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

    # --- Bremssignal und Urteil am Kurvenende -------------------------------------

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
        ref_trace = self._brake_trace
        if ref_trace is None or not self._brake_points:
            return
        now = ref_trace.time_at(s.lap_dist_pct)
        waits = [(t - now) % ref_trace.lap_time for _, t, _ in self._brake_points]
        k = min(range(len(waits)), key=waits.__getitem__)
        if self.brake_cue is not None and not self.behind():
            self._cue_brake(s, self.brake_cue, k, waits[k])
        if self.brake_feedback or self.gear_feedback:
            self._judge_driving(ref_trace, s.lap_dist_pct, now, waits[k])

    def _verdict_pct(self, trace: LapTrace, c: Corner) -> float:
        """Stelle für das Urteil: Kurvenende, früher nur, wenn es sonst ins nächste Bremssignal liefe."""
        apex = trace.time_at(c.apex_pct)
        until_brake = min((t - apex) % trace.lap_time for _, t, _ in self._brake_points)
        speech = len(self._t.plain("braked_much")) / self._chars_per_s + 0.6
        latest = apex + until_brake - self.brake_lead - speech
        at = max(apex + VERDICT_AFTER_APEX_S, min(trace.time_at(corner_exit(trace, c)), latest))
        return trace.pct_at(min(at, trace.time_at(min(c.end_pct, 0.995))))

    def _cue_brake(self, s: TelemetrySample, cue: Cue, k: int, wait: float) -> None:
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
        if wait > cue.lead + self.brake_lead:
            return
        self._brake_done = point
        if not self.quiet and s.brake < CUE_BRAKING and s.speed_kmh >= CUE_MIN_SPEED * ref_speed:
            cue.play()

    def _judge_driving(self, ref: LapTrace, pct: float, now: float, until_brake: float) -> None:
        """Am Ende der Kurve: richtig, zu viel oder zu wenig gebremst? Und war es der richtige Gang?"""
        for c, check in self._brake_checks + self._gear_checks:
            if pct < check or c.number in self._brake_judged:
                continue
            self._brake_judged.add(c.number)
            verdict = self._brake_verdict(ref, c, check)
            if verdict is None:
                continue
            gear = self._right_gear(ref, c, check) if self.gear_feedback else None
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
                text = self._about("gear_wrong", c, gear=self._t[f"gear_{gear}"])
                both = [f"{texts[0]} {text}"] if texts and key != "braked_ok" else []
                texts = [*both, text, *texts]
            # Nie in das nächste Signal oder einen Tipp hinein: dann das Kürzere oder gar nichts
            tips = [(ref.time_at(tip[0]) - now) % ref.lap_time for tip in self.pending_tips if not tip[3]]
            left = min([until_brake - self.brake_lead, *tips])
            spoken = next((t for t in texts if len(t) / self._chars_per_s + 0.5 < left), None)
            if spoken:
                self._say(spoken, PRIO_SECTOR, "result")

    def _right_gear(self, ref: LapTrace, c: Corner, check: float) -> int | None:
        """Gang der Referenz am Scheitel, wenn es deiner nicht war. None auch, wenn du in der Kurve schneller warst als sie."""
        start = c.start_pct
        begin, end = self._time_now(start), self._time_now(check)
        if begin is None or end is None or end - begin <= ref.time_at(check) - ref.time_at(start):
            return None
        a, b = (ref.pct_at(ref.time_at(c.apex_pct) + s) for s in GEAR_WINDOW_S)
        want = _main_gear(ref.channels["gear"][bisect_left(ref.pct, a):bisect_left(ref.pct, b) + 1])
        mine = _main_gear(self._now_gear[bisect_left(self._now_pct, a):bisect_left(self._now_pct, b) + 1])
        return want if want and mine and want != mine and f"gear_{want}" in TEXT[self.lang] else None

    def _brake_verdict(self, ref: LapTrace, c: Corner, check: float) -> tuple[str, int] | None:
        """Maßstab ist das Tempo am Scheitel: Dafür wird gebremst, und es hängt nicht vom Pedal ab."""
        start = c.start_pct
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
