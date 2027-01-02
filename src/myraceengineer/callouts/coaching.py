"""Coaching: Tipps zu den Kurven, Ergebnis danach, Bremssignal und Urteil über Bremsen und Gang.

Tipps gibt es für die Kurven mit dem größten Zeitverlust gegenüber der Referenz (eigene Bestzeit oder
Garage61-Runde): später/früher bremsen, mehr Speed am Scheitel, früher aufs Gas. Ein Tipp kommt nur, wenn du
dort in mindestens zwei der letzten drei Runden Zeit verloren hast, und was riskant ist (später bremsen,
schneller, früher aufs Gas), in kleinen Schritten; das Bremssignal zieht dabei mit. Entweder in der nächsten
Runde kurz vor der Kurve ("before") oder direkt nach der Runde ("after"). Gleich nach einer Kurve mit Tipp
folgt das Ergebnis: besser oder langsamer als sonst (anfangs: als in der vorigen Runde), und ob der Bremspunkt
gegenüber der Referenz gut, zu früh oder zu spät war. War es der falsche Gang, kommt der richtige. Keine Tipps nach
Ausrutschern, in Boxenrunden und wenn die laufende Runde schon verloren ist.
Nach einer längeren Geraden kommt, wie viel schneller oder langsamer du dort warst als in der Runde davor, sobald du
aus der Kurve danach wieder Vollgas gibst und bis zum nächsten Bremspunkt Zeit dafür ist.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from statistics import median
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
from myraceengineer import practice
from myraceengineer.cornernames import NamedCorner, corner_at, next_corner
from myraceengineer.events import StraightSpeed
from myraceengineer.conditions import Conditions, difference, other_weather, slower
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
MIN_EXIT_DIFF = 3.0  # km/h
BRAKE_TOLERANCE_S = 0.15  # so genau trifft niemand jedes Mal: erst darüber heißt es zu früh oder zu spät
MAX_BRAKE_DIFF = 60.0  # m, darüber ist der Bremspunkt falsch erkannt (z. B. kurz angetippt)
MAX_TIP_PARTS = 2  # mehr kann man sich vor einer Kurve nicht merken
MISTAKE_LOSS = 1.0  # s in einer Kurve gegenüber der eigenen Bestzeit: Fehler, keine Fahrtechnik
BOTCHED_LAP = 1.05  # ab 5 % über der eigenen Bestzeit ist die Runde kein Maßstab
BOTCHED_LAP_REF = 1.1  # dasselbe gegenüber einer fremden Referenz, solange es keine eigene Bestzeit gibt
BIG_APEX_DIFF = 20.0  # km/h, darüber ist die genaue Zahl kein brauchbares Ziel für die nächste Runde
RECENT_LAPS = 5  # so viele Runden zählen für die übliche Zeit in einer Kurve
TREND_LAPS = 3  # so viele davon entscheiden über einen Tipp
MIN_REPEATED = 2  # in so vielen muss die Kurve Zeit gekostet haben, einmal ist ein Patzer
MIN_USUAL = 3  # ab so vielen Runden gibt es eine übliche Zeit
# Schritte in Richtung Risiko: (Schritt, größerer Schritt, ab diesem Unterschied der größere)
BRAKE_STEP = (5, 10, 30)  # m
APEX_STEP = (3, 5, 10)  # km/h
THROTTLE_STEP = (10, 20, 40)  # m
VERDICT_AFTER_APEX_S = 1.0  # s nach dem Scheitel kommt das Urteil über die Bremsung frühestens
VERDICT_MIN_DIFF = 4.0  # km/h am Scheitel, darunter war die Bremsung richtig
VERDICT_MAX_DIFF = 35.0
GEAR_WINDOW_S = (-0.3, 0.7)  # um den Scheitel: Hier zählt der Gang, zurückgeschaltet ist dann schon
GEAR_SHARE = 0.75  # so eindeutig muss er dort anliegen, sonst wird gerade geschaltet
CUE_REARM_S = 5.0  # s vor dem Bremspunkt wird das Bremssignal vorbereitet
CUE_ANTICIPATED_S = 0.2  # so viel weniger Reaktionszeit braucht der hohe Ton: Man hört ihn durch die beiden davor kommen
CUE_BRAKING = 0.1  # wer schon bremst, braucht kein Signal mehr
CUE_MIN_SPEED = 0.75  # deutlich langsamer als die Referenz: ihr Bremspunkt passt nicht
ASK_LEAD_S = 1.0  # Abfrage: ist der Bremspunkt näher, geht es schon um die Kurve danach
RESULT_AFTER_APEX_S = 3.0  # s nach dem Scheitel kommt das Ergebnis zu einer Kurve mit Tipp
RESULT_MAX_S = 7.0  # länger hört auf dem Weg zur nächsten Kurve niemand zu; dann fallen Einzelheiten weg
COSTLY_SHOWN = 3  # so viele Kurven zeigt die Live-Ansicht
MAX_REPEATS = 2  # so viele Runden hintereinander derselbe Kurven-Tipp, dann eine Runde Pause
# Ein Tipp soll etwa eine Sekunde vor dem Bremspunkt der Referenz fertig gesprochen sein
SPEECH_CHARS_PER_S = 10.0  # gemessen mit der Windows-Stimme bei Sprechtempo 1
TIP_MARGIN_S = 1.5
TIP_LEAD_MAX_S = 12.0
CORNER_TIMINGS = ("before", "after")
PRACTICE_NEAR = 0.01  # Rundenanteil: Liegt der Scheitel in der neuen Referenz so nah, ist es dieselbe Kurve
PASSES_SHOWN = 6  # so viele Durchfahrten der geübten Kurve zeigt die Live-Ansicht
STRAIGHT_MIN_DIFF = 3.0  # km/h
STRAIGHT_TTL_S = 20.0  # s nach der Geraden: danach weiß niemand mehr, welche gemeint ist
STRAIGHT_LIFTED = 0.5
STRAIGHT_SAY_TTL_S = 3.0  # s, so lange darf der Satz auf andere Ansagen warten
STRAIGHT_THROTTLE = 0.9  # so viel Gas heißt: aus der Kurve heraus


def _round5(meters: float) -> int:
    """Meter auf 5 gerundet – genauer kann man beim Fahren nicht zielen."""
    return max(5, 5 * round(abs(meters) / 5))


def _step(diff: int, steps: tuple[int, int, int]) -> int:
    """Erreichbares Ziel für die nächste Runde; ist es nicht mehr weit, gleich der ganze Unterschied."""
    small, big, far = steps
    return diff if diff <= small * 1.5 else big if diff >= far else small


def _common(values: list[float | None], limit: float = float("inf")) -> float | None:
    """Typischer Wert mehrerer Runden, wenn die meisten in dieselbe Richtung zeigen. Sonst None."""
    known = [v for v in values if v is not None and abs(v) <= limit]
    up, down = [v for v in known if v > 0], [v for v in known if v < 0]
    group = max(up, down, key=len)
    if len(up) == len(down) or len(group) < min(MIN_REPEATED, len(values)):
        return None
    return median(group)


def _typical(laps: list[CornerComparison]) -> CornerComparison:
    """Mehrere Runden durch dieselbe Kurve zu einem Vergleich zusammengefasst."""
    return replace(
        laps[-1], time_loss=median(r.time_loss for r in laps),
        min_speed_diff=_common([r.min_speed_diff for r in laps]) or 0.0,
        brake_diff_m=_common([r.brake_diff_m for r in laps], MAX_BRAKE_DIFF),
        throttle_diff_m=_common([r.throttle_diff_m for r in laps]),
        exit_speed_diff=_common([r.exit_speed_diff for r in laps]),
        lifted=sum(r.lifted for r in laps) >= min(MIN_REPEATED, len(laps)))


@dataclass
class _Driven:
    """Eine der letzten Runden, für Muster und übliche Zeiten."""

    trace: LapTrace
    lap_time: float
    incidents: list[float]  # Position
    compared: dict[int, CornerComparison] = field(default_factory=dict)  # Kurvennummer -> Vergleich mit compared_ref
    compared_ref: ReferenceLap | None = None
    conditions: Conditions | None = None

    def incident_in(self, start: float, end: float) -> bool:
        return any(start <= pct <= end for pct in self.incidents)

    def seconds(self, start: float, end: float) -> float:
        return self.trace.time_at(end) - self.trace.time_at(start)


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


@dataclass
class _Practice:
    """Die eine Kurve, die gerade geübt wird."""

    apex: float
    ref: ReferenceLap | None = None  # wozu gaps gehört
    gaps: list[float] = field(default_factory=list)  # je Durchfahrt der Rückstand auf die Referenz in s


def _apart(a: float, b: float) -> float:
    """Abstand zweier Stellen auf der Runde, auch über die Linie."""
    return abs((a - b + 0.5) % 1.0 - 0.5)


class CoachingCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.track: str | None = None
        self.min_corner_loss = MIN_CORNER_LOSS
        self.corner_timing = "before"
        self.corner_tips = 2
        # Tipps für die laufende Runde: [Auslöse-Anteil, Text, Kurvennummer, schon gesagt, Kurve, Text ohne Kurve]
        self.pending_tips: list[list] = []
        self._given: dict[int, Corner] = {}  # in der laufenden Runde angesagte Tipps
        self._given_next: dict[int, Corner] = {}  # schon angesagt, Kurve kommt erst nach der Linie
        self._repeats: dict[int, int] = {}  # Kurvennummer -> Runden hintereinander angesagt
        self._recent: deque[_Driven] = deque(maxlen=RECENT_LAPS)
        # Kurvennummer -> (Scheitel, so weit vor dem Bremspunkt der Referenz liegt das Ziel des Tipps, Rundenanteil)
        self._targets: dict[int, tuple[float, float]] = {}
        self._last_trace: LapTrace | None = None  # vorige vollständige Runde, für das Ergebnis
        self._last_result: dict | None = None  # zuletzt bewertete Kurve, für die Anzeige
        self._judged: set[int] = set()  # Kurven dieser Runde, deren Ergebnis feststeht
        self._results: list[tuple[str, ...]] = []  # Ergebnisse, die noch gesagt werden müssen, je von ausführlich bis knapp
        self._braked_wrong: set[int] = set()  # Kurven, in denen die Bremsung zuletzt nicht stimmte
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
        self.fair_reference = True  # was Hitze und Sprit gegenüber der Referenz kosten, ist kein Fehler
        self._reference_told: tuple[ReferenceLap, set[str]] | None = None  # welche Unterschiede zu welcher Referenz schon gesagt sind
        self.straight_feedback = True
        self.straight_min_diff = STRAIGHT_MIN_DIFF
        self._straight: tuple[StraightSpeed, float] | None = None  # noch nicht gesagt, und seit wann (Sitzungszeit)
        self._lifted = False  # seitdem vom Gas gegangen, also in der Kurve gewesen
        self._practice: _Practice | None = None  # nur diese Kurve üben, siehe practise(); gilt bis zum Ende der Session
        self._labels: tuple[tuple, list[dict]] | None = None  # Auswahl der Kurven für die Live-Ansicht
        self._talking = 0.0  # Sitzungszeit, bis zu der das Urteil über die Kurve noch dauert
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
        if prev_time is not None and s.session_time < prev_time:
            self._talking = 0.0  # neue Session, die Uhr fängt von vorn an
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
        focus = self._focus()
        if focus is not None and not quiet and prev_pct < focus.apex_pct <= pct:
            self._given.setdefault(focus.number, focus)  # beim Üben gibt es nach jeder Durchfahrt ein Ergebnis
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
        self._given, self._given_next, self._repeats, self._results, self._targets = {}, {}, {}, [], {}
        self._last_result = self._practice = None

    def _no_tips(self) -> None:
        """Keine Tipps für die neue Runde; was schon vor der Linie angesagt ist, gilt weiter."""
        self.pending_tips = []
        self._targets = {n: target for n, target in self._targets.items() if n in self._given}

    def _remember(self, lap: Lap) -> None:
        if lap.complete and not lap.pit and lap.lap_time is not None:
            incidents = [b.lap_dist_pct for a, b in zip(lap.samples, lap.samples[1:])
                         if a.incidents is not None and b.incidents is not None and b.incidents > a.incidents]
            self._recent.append(_Driven(LapTrace.from_lap(lap, allow_incidents=True), lap.lap_time, incidents, conditions=lap.conditions))

    def _end_corners(self, lap: Lap) -> tuple[dict[int, Corner], str]:
        """Runde zu Ende: die darin angesagten Tipps und Ergebnisse, die noch gesagt werden müssen."""
        given, self._given, self._given_next = self._given, self._given_next, {}
        self._judged = set()
        results, self._results = self._result_text(), []
        whole = lap.complete and not lap.pit and lap.lap_time is not None
        coaching = "corners" in self.callouts
        self._last_trace = LapTrace.from_lap(lap, allow_incidents=True) if whole and coaching else None
        if self._last_trace is None and self._practising and self._recent:
            self._last_trace = self._recent[-1].trace  # nach einem Zurücksetzen geht das Üben gleich weiter
        return given, results

    def _tips_after_lap(self, lap: Lap, own_best: ReferenceLap | None, ref: ReferenceLap | None,
                        given: dict[int, Corner]) -> None:
        self._remember(lap)
        if ref is None or lap.lap_time is None:
            return
        # auch ohne Tipps von selbst: der Knopf braucht den Vergleich
        self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
        if own_best is not None and lap.lap_time > own_best.lap_time * BOTCHED_LAP and not self._practising:
            self._no_tips()
        else:
            self._corner_callout(ref, own_best)

    def _tips_after_incident(self, lap: Lap, own_best: ReferenceLap | None, ref: ReferenceLap | None,
                             given: dict[int, Corner]) -> None:
        """Ein Incident (z. B. 1x fürs Abkürzen) entwertet die Runde, aber nicht jede Kurve darin."""
        if not self._practising:
            self._no_tips()  # nach Box oder Incident nichts Altes wiederholen
        self._remember(lap)
        if ref is None or lap.lap_time is None or not lap.complete or lap.pit:
            return
        limit = own_best.lap_time * BOTCHED_LAP if own_best else ref.lap_time * BOTCHED_LAP_REF
        if lap.lap_time > limit and not self._practising:
            return
        self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
        self._corner_callout(ref, own_best)

    def on_reference(self, reference: ReferenceLap, now: Conditions) -> None:
        """Rundenende mit fremder Referenz: im Coaching je Unterschied einmal sagen, dass er mitzählt."""
        if self.mode != "coaching" or "corners" not in self.callouts:
            return
        if self._reference_told is None or self._reference_told[0] is not reference:
            self._reference_told = reference, set()
        told, was, t = self._reference_told[1], reference.lap.conditions, self._t
        if was is not None and other_weather(was, now):
            if "wet" not in told:
                self._say(t["ref_was_wet" if was.wet else "ref_was_dry"], PRIO_LAP, "info")
            told.add("wet")
            return
        told.discard("wet")  # wechselt es noch einmal, ist das wieder eine Nachricht wert
        harder = {k: v for k, v in difference(was, now).items() if v > 0}  # leichter als bei der Referenz: nichts zu entschuldigen
        if slower(was, now) <= 0 or not harder.keys() - told:
            return
        told.update(harder)
        self._say(t["ref_" + "_".join(k for k in ("temp", "fuel") if k in harder)].format(n=harder.get("temp"), l=harder.get("fuel")), PRIO_LAP, "info")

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
        found = self._known_corners()
        part = 1 + sum(named.start_pct <= x.apex_pct < c.apex_pct for x in found if x.number != c.number)
        return text if part == 1 else t["corner_part"].format(corner=text, part=part)

    def _about(self, key: str, c: Corner, **values: str) -> str:
        """Satz über eine Kurve; am Satzanfang groß."""
        text = self._t[key].format(corner=self.corner_label(c), **values)
        return text[0].upper() + text[1:]

    # --- Eine Kurve üben -----------------------------------------------------------

    def practise(self, apex: float | None) -> str:
        """Nur diese Kurve üben: Tipp, Bremssignal und Urteil kommen nur noch dort, das Ergebnis nach jeder Durchfahrt. None = wieder alle."""
        corner = None
        if apex is not None:
            if self.mode != "coaching" or "corners" not in self.callouts:
                raise ValueError("Eine Kurve üben geht nur im Coaching")
            corner = self._corner_near(apex, self._known_corners())
            if corner is None:
                raise ValueError("Diese Kurve gibt es hier nicht")
        self._forget_tips()
        if corner is not None:
            self._practice = _Practice(corner.apex_pct)
            if (focus := self._focus()) is not None and (r := self._compared.get(focus.number)) is not None and self._corner_cache is not None:
                self._plan_tips(self._corner_cache[0], self._focused_tips(r))
        text = self._about("practice_on", corner) if corner is not None else self._t["practice_off"]
        self._say(text, PRIO_LAP, "info", answer=True)
        return text

    def practise_wish(self, wish: practice.Wish) -> str:
        """Kurve zum Üben beim Fahren wählen, per Sprache oder Knopf; antwortet auch, wenn es nicht geht."""
        corners, pct = self._known_corners(), self._prev_pct
        if wish == practice.ALL:
            return self.practise(None)
        if self.mode != "coaching" or "corners" not in self.callouts:
            key = "practice_coaching"
        elif not corners or pct is None:
            key = "ask_no_data"
        elif (corner := self._wished(wish, corners, pct)) is None:
            key = "practice_unknown"
        else:
            return self.practise(corner.apex_pct)
        self._say(self._t[key], PRIO_LAP, "info", answer=True)
        return self._t[key]

    def toggle_practice(self) -> str:
        """Auf Knopfdruck: die Kurve üben, die man gerade gefahren ist; beim nächsten Druck wieder alle."""
        return self.practise_wish(practice.ALL if self._practising else practice.LAST)

    def _wished(self, wish: practice.Wish, corners: list[Corner], pct: float) -> Corner | None:
        if isinstance(wish, int):  # dieselbe Nummer, die auch die Tipps nennen; bei Kurven mit Namen gibt es keine
            numbers = [(named.number if (named := corner_at(self.named_corners, c.apex_pct)) else "") if self.named_corners else str(c.number) for c in corners]
            wanted = str(wish)
            at = next((i for i, n in enumerate(numbers) if n == wanted), None)
            return corners[at] if at is not None else next((c for c, n in zip(corners, numbers) if n.rstrip("abcd") == wanted), None)
        ahead = min(corners, key=lambda c: (c.apex_pct - pct) % 1.0)
        if wish == practice.NEXT:
            return ahead
        # "Diese": ab dem Bremspunkt die, in der man steckt, sonst die letzte
        if self._corner_cache is not None:
            ref = self._corner_cache[1]
            entry = ahead.span[0] if ahead.span is not None else brake_point(ref.pct, ref.channels["brake"], ahead.start_pct, ahead.apex_pct)
            if entry is not None and entry <= pct <= ahead.apex_pct:
                return ahead
        return min(corners, key=lambda c: (pct - c.apex_pct) % 1.0)

    @property
    def _practising(self) -> bool:
        return self._practice is not None and self.mode == "coaching"

    def _in_focus(self, c: Corner) -> bool:
        """Geht es gerade um diese Kurve? Ohne Üben immer."""
        return self._practice is None or not self._practising or _apart(c.apex_pct, self._practice.apex) <= PRACTICE_NEAR

    @staticmethod
    def _corner_near(apex: float, corners: list[Corner]) -> Corner | None:
        """Nach dem Scheitel gesucht, denn die Nummern hängen von der Referenz ab."""
        found = min(corners, key=lambda c: _apart(c.apex_pct, apex), default=None)
        return found if found is not None and _apart(found.apex_pct, apex) <= PRACTICE_NEAR else None

    def _known_corners(self) -> list[Corner]:
        """Kurven der Strecke; vor der ersten Runde aus der Referenz, soweit es eine gibt."""
        if self._corner_cache is not None:
            return self._corner_cache[2]
        return sorted((c for c, _ in self._brake_checks + self._gear_checks), key=lambda c: c.apex_pct)

    def _focus(self) -> Corner | None:
        """Die geübte Kurve, sobald es eine Vergleichsrunde gibt."""
        if self._practice is None or not self._practising or self._corner_cache is None:
            return None
        return self._corner_near(self._practice.apex, self._corner_cache[2])

    def _focused_tips(self, r: CornerComparison) -> list[tuple[CornerComparison, list[str]]]:
        """Beim Üben gibt es den Tipp, solange überhaupt etwas fehlt, und so oft wie nötig."""
        parts = self._tip_parts(r) if r.time_loss >= EVEN_THRESHOLD else []
        return [(r, parts)] if parts else []

    def _rewind(self, pct: float) -> None:
        """Auf der Strecke zurückgesetzt: Die geübte Kurve zählt noch einmal."""
        focus = self._focus()
        if focus is None or pct > focus.apex_pct:
            return
        self._given.pop(focus.number, None)
        self._judged.discard(focus.number)
        self._brake_judged -= {c.number for c, _ in self._brake_checks + self._gear_checks if self._in_focus(c)}
        self._now_incidents, self._results = [], []
        self._arm_tips()

    def _note_pass(self, c: Corner, check: float, seconds: float) -> None:
        if self._practice is None or not self._in_focus(c) or self._corner_cache is None:
            return
        reference, ref, _ = self._corner_cache
        if self._practice.ref is not reference:
            self._practice.ref, self._practice.gaps = reference, []
        now = self._recent[-1].conditions if self._recent else None
        share = max(0.0, slower(reference.lap.conditions, now)) if self.fair_reference else 0.0
        self._practice.gaps.append(seconds - (ref.time_at(check) - ref.time_at(c.start_pct)) * (1 + share))
        del self._practice.gaps[:-PASSES_SHOWN]

    def _choices(self) -> list[dict]:
        """Alle Kurven zum Auswählen; neu nur mit einer anderen Referenz oder Sprache."""
        corners = self._known_corners()
        key = (self.lang, [c.apex_pct for c in corners])
        if self._labels is None or self._labels[0] != key:
            self._labels = key, [{"at": round(c.apex_pct, 4), "corner": self._about("corner_only", c)} for c in corners]
        return self._labels[1]

    # --- Tipps vor oder nach der Kurve --------------------------------------------

    def _corner_callout(self, reference: ReferenceLap, own_best: ReferenceLap | None = None) -> None:
        tips = self.corner_tips_for(reference, own_best)
        self._no_tips()
        if "corners" not in self.callouts:
            return
        for r, _ in tips:
            if r.corner.number not in self._given:
                self._aim(r)
        if self.corner_timing == "after":
            for r, parts in tips:
                text = self._about("corner", r.corner, amount=speak_amount(r.time_loss, self.lang))
                if parts:
                    detail = self._tip_text(r)
                    text += " " + detail[0].upper() + detail[1:] + "."
                self._say(text, PRIO_CORNER, "corner")
            return
        self._plan_tips(reference, tips)

    def _plan_tips(self, reference: ReferenceLap, tips: list[tuple[CornerComparison, list[str]]]) -> None:
        """Tipps, die vor der Kurve gesagt werden."""
        pending = []
        for r, _ in tips:
            start = r.ref_brake_pct
            if start is not None and r.corner.number in self._targets:
                start = (start - self._targets[r.corner.number][1]) % 1.0
            if start is None:
                start = r.corner.span[0] if r.corner.span is not None else r.corner.start_pct
            text = self._about("tip", r.corner, tips=self._tip_text(r))
            trigger = _tip_trigger(self._reference_corners(reference)[0], start, text, self._chars_per_s)
            pending.append([trigger, text, r.corner.number, False, r.corner, self._tip_text(r)])
        # Tipps gelten für die nächste Runde; ohne neuen Zeitverlust bleibt es still
        self.pending_tips = sorted(pending, key=lambda tip: tip[0])

    def corner_tips_for(self, reference: ReferenceLap,
                        own_best: ReferenceLap | None = None) -> list[tuple[CornerComparison, list[str]]]:
        """Kurven, die in den letzten Runden wiederholt Zeit gekostet haben, und was dort zu ändern ist (schlimmste zuerst).

        own_best: eigene Bestzeit; Kurven mit einem Fahrfehler ihr gegenüber fallen weg.
        Der Vergleich läuft bewusst nicht gegen eine Garage61-Runde – dort ist viel Rückstand normal.
        """
        if not self._recent:
            return []
        ref_trace, corners = self._reference_corners(reference, self._recent[-1].trace)
        if not corners:
            return []
        own = None
        if own_best is not None:
            own = ref_trace if own_best is reference else LapTrace.from_lap(own_best.lap)

        def mistake(lap: _Driven, c: Corner) -> bool:
            return lap.incident_in(c.start_pct, c.end_pct) or (own is not None and (
                lap.seconds(c.start_pct, c.end_pct) - (own.time_at(c.end_pct) - own.time_at(c.start_pct)) > MISTAKE_LOSS))

        limit = own_best.lap_time * BOTCHED_LAP if own_best is not None and not self._practising else float("inf")
        now = self._recent[-1].conditions
        laps = [lap for lap in self._recent if lap.lap_time <= limit and not (self.fair_reference and other_weather(lap.conditions, now))]
        for lap in laps:
            if lap.compared_ref is not reference:
                share = max(0.0, slower(reference.lap.conditions, lap.conditions)) if self.fair_reference else 0.0
                compared = compare_corners(ref_trace, lap.trace, corners, self.track_length_m, share)
                lap.compared, lap.compared_ref = {r.corner.number: r for r in compared}, reference

        if self._compared_ref is not reference:
            self._compared, self._compared_ref = {}, reference
        found = []
        for c in corners:
            last = [lap.compared[c.number] for lap in laps if not mistake(lap, c)][-TREND_LAPS:]
            if not last:
                continue
            self._compared[c.number] = _typical(last)
            lossy = [r for r in last if r.time_loss >= self.min_corner_loss]
            # auch die letzte Runde muss dabei sein: Was gerade besser wurde, braucht keinen Tipp
            if len(lossy) >= MIN_REPEATED and lossy[-1] is laps[-1].compared[c.number]:
                found.append((_typical(lossy), lossy[-1].time_loss))
        if self._practising:
            focus = self._focus()
            return self._focused_tips(self._compared[focus.number]) if focus is not None and focus.number in self._compared else []
        found.sort(key=lambda f: -f[0].time_loss)
        if self.corner_timing == "after":  # dort heißt es, was die Runde gekostet hat
            found = [(replace(r, time_loss=loss), loss) for r, loss in found]
        tips = [(r, self._tip_parts(r)) for r, _ in found]
        if self.corner_timing == "before":
            # Vor der Kurve hilft nur, was man umsetzen kann; und nicht ewig dasselbe
            tips = [(r, parts) for r, parts in tips
                    if parts and self._repeats.get(r.corner.number, 0) < MAX_REPEATS]
        return tips[: self.corner_tips]

    def _tip_parts(self, r: CornerComparison) -> list[str]:
        return [text for text, _ in self._tip_steps(r)]

    def _tip_text(self, r: CornerComparison) -> str:
        """Alle Hinweise zu einer Kurve; „erst mal“, wenn zur Referenz danach noch etwas fehlt."""
        steps = self._tip_steps(r)
        text = self._t["join"].join(text for text, _ in steps)
        return self._t["tip_step"].format(tips=text) if any(more for _, more in steps) else text

    @staticmethod
    def _brake_later(r: CornerComparison) -> tuple[int, int]:
        """(Schritt, ganzer Abstand) in Metern, wenn später gebremst werden soll; sonst (0, 0)."""
        if r.brake_diff_m is None or not -MAX_BRAKE_DIFF <= r.brake_diff_m <= -MIN_BRAKE_DIFF:
            return 0, 0
        whole = _round5(r.brake_diff_m)
        return _step(whole, BRAKE_STEP), whole

    def _aim(self, r: CornerComparison) -> None:
        """Ziel des Tipps merken: Bremssignal und Urteil dürfen ihm nicht widersprechen."""
        step, whole = self._brake_later(r)
        self._targets.pop(r.corner.number, None)
        if step < whole and self.track_length_m:
            self._targets[r.corner.number] = (r.corner.apex_pct, (whole - step) / self.track_length_m)

    def _tip_steps(self, r: CornerComparison) -> list[tuple[str, bool]]:
        """Hinweis und ob es erst ein Schritt ist. Früher bremsen und langsamer geht sofort ganz, das ist kein Risiko."""
        t = self._t
        parts: list[tuple[str, bool]] = []
        # Reihenfolge wie in der Kurve: Bremsen, Scheitel, Gas
        if r.brake_diff_m is not None and MIN_BRAKE_DIFF <= abs(r.brake_diff_m) <= MAX_BRAKE_DIFF:
            step, whole = self._brake_later(r)
            if step:
                parts.append((t["tip_brake_later"].format(m=step), step < whole))
            else:
                parts.append((t["tip_brake_earlier"].format(m=_round5(r.brake_diff_m)), False))
        if abs(r.min_speed_diff) >= MIN_APEX_DIFF:
            way = "faster" if r.min_speed_diff < 0 else "slower"
            whole = round(abs(r.min_speed_diff))
            step = _step(whole, APEX_STEP) if way == "faster" else whole
            key = f"tip_{'apex' if r.corner.span is None else 'fast'}_{way}"
            if way == "slower" and whole > BIG_APEX_DIFF:
                key = "tip_apex_slower_big"
            parts.append((t[key].format(v=step), step < whole))
        out = r.exit_speed_diff or 0.0
        if r.lifted and out <= -MIN_APEX_DIFF:
            # Volles Gas kommt dann auch später, aber „früher aufs Gas“ machte es nur schlimmer
            parts.append((t["tip_throttle_wait"], False))
        elif r.throttle_diff_m is not None and r.throttle_diff_m >= MIN_THROTTLE_DIFF:
            whole = _round5(r.throttle_diff_m)
            step = _step(whole, THROTTLE_STEP)
            parts.append((t["tip_throttle_earlier"].format(m=step), step < whole))
        if not parts and out <= -MIN_EXIT_DIFF:  # nur ein Ziel, keine Anleitung: lieber als gar nichts
            whole = round(-out)
            step = _step(whole, APEX_STEP)
            parts.append((t["tip_exit_faster"].format(v=step), step < whole))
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
        self._talking = (self._prev_time or 0.0) + len(tip[1]) / self._chars_per_s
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

    def coach_view(self) -> dict | None:
        """Für die Live-Ansicht im Coaching: nächster Tipp, letztes Ergebnis und die teuersten Kurven; None = kein Coaching."""
        if self.mode != "coaching" or "corners" not in self.callouts:
            return None
        pct = self._prev_pct or 0.0
        tip = min(self.pending_tips, key=lambda p: (p[4].apex_pct - pct) % 1.0, default=None)
        costly = sorted((r for r in self._compared.values() if r.time_loss >= self.min_corner_loss), key=lambda r: -r.time_loss)
        return {
            "ready": bool(self._compared),  # False: noch keine Runde mit der Referenz verglichen
            "next": {"corner": self._about("corner_only", tip[4]), "tip": tip[5]} if tip else None,
            "result": self._last_result,
            "costly": [{"corner": self._about("corner_only", r.corner), "loss": r.time_loss} for r in costly[:COSTLY_SHOWN]],
            "corners": self._choices(),
            "practice": self._practice_view(),
        }

    def _practice_view(self) -> dict | None:
        if self._practice is None:
            return None
        corner = self._corner_near(self._practice.apex, self._known_corners())
        return {"at": round(corner.apex_pct, 4) if corner is not None else None, "gaps": self._practice.gaps[:]}

    def _next_corner_text(self) -> str:
        t, pct = self._t, self._prev_pct
        if self._corner_cache is None or pct is None or not self._compared:
            return t["ask_no_data"]
        _, ref, corners = self._corner_cache
        if not corners:
            return t["ask_no_data"]  # die neue Referenz hat keine erkennbare Kurve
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
            self._aim(r)
            return self._about("tip", corner, tips=self._tip_text(r))
        if r.time_loss >= self.min_corner_loss:
            return self._about("corner", corner, amount=speak_amount(r.time_loss, self.lang))
        return self._about("ask_ok", corner)

    # --- Ergebnis zu einer Kurve mit Tipp -----------------------------------------

    def _judge_corners(self, pct: float) -> None:
        """Direkt nach einer Kurve mit Tipp: besser oder schlechter als sonst? Anfangs zählt die vorige Runde."""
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
                    self._results.append((self._about("result_brake_only", c, brake=": " + brake),))
                continue
            brake = self._judge_brake(c, (check, end - start))
            details = [brake] if brake else []
            verdict = self._brake_verdicts.pop(n, None)
            if verdict is not None and not (brake and verdict[0] == "braked_ok"):
                if brake == self._t["brake_good"]:
                    details = []  # „Bremspunkt gut, zu viel gebremst“ klingt wie ein Widerspruch
                text = self._t.plain(verdict[0]).format(v=verdict[1]).rstrip(".")
                details.append(text[0].lower() + text[1:])
            gear = self._gear_verdicts.pop(n, None)
            if gear:
                details.append(self._t["result_gear"].format(gear=self._t[f"gear_{gear}"]))
            usual = self._usual_time(c.start_pct, check)
            gain = (before.time_at(check) - before.time_at(c.start_pct) if usual is None else usual) - (end - start)
            word = "even" if abs(gain) < EVEN_THRESHOLD else "better" if gain > 0 else "worse"
            self._note_pass(c, check, end - start)
            self._last_result = {"corner": self._about("corner_only", c), "word": word, "gain": gain}
            sentence = self._t[f"result_{'usual_' if usual is not None else ''}{word}"]
            texts = [sentence.format(corner=self.corner_label(c), amount=speak_amount(gain, self.lang), brake="".join(self._t["join"] + d for d in kept))
                     for kept in (details, details[-1:] if gear else details[:1], [])]  # der richtige Gang hilft am meisten
            self._results.append(tuple(text[0].upper() + text[1:] for text in texts))
        waiting = self._given_next or any(n not in self._judged for n in self._given)
        if self._results and not waiting:  # sonst steht gerade die nächste angesagte Kurve an
            text, self._results = self._result_text(), []
            self._say(text, PRIO_CORNER, "result")
            self._talking = (self._prev_time or 0.0) + len(text) / self._chars_per_s
            self._pull_tips(pct, text)

    def _result_text(self) -> str:
        """Alle wartenden Ergebnisse, so ausführlich, wie es in RESULT_MAX_S passt."""
        levels = [" ".join(r[min(k, len(r) - 1)] for r in self._results) for k in range(3)]
        return next((text for text in levels if len(text) / self._chars_per_s <= RESULT_MAX_S), levels[-1])

    def _usual_time(self, start: float, end: float) -> float | None:
        """Übliche Zeit für diesen Abschnitt aus den letzten Runden, ohne Fehler; None, solange es zu wenige sind."""
        times = [lap.seconds(start, end) for lap in self._recent if not lap.incident_in(start, end)]
        times = [x for x in times if x <= min(times) + MISTAKE_LOSS]
        return median(times) if len(times) >= MIN_USUAL else None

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
        near = max(MIN_BRAKE_DIFF, BRAKE_TOLERANCE_S * ref.channel_at("speed_kmh", want) / 3.6)
        if abs(diff) < near or fast:  # schneller als die Referenz: dann war er richtig
            return self._t["brake_good"]
        apex, ahead = self._targets.get(c.number, (-1.0, 0.0))
        if diff < 0 and apex == c.apex_pct and ahead:  # das Signal kam am Ziel des Tipps, also zählt der Abstand dazu
            diff += ahead * self.track_length_m
            if diff >= -MIN_BRAKE_DIFF / 2:
                return self._t["brake_closer"]  # Ziel erreicht, bis zur Referenz fehlt noch etwas
            if diff > -near:
                return None  # nah am Signal, aber noch kein Fortschritt: weder Lob noch Tadel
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
        """Im Coaching: Signal am Bremspunkt der Referenz (oder am Ziel des Tipps davor) und nach der Kurve ein Urteil über die Bremsung."""
        if ref is not self._brake_ref:
            trace = LapTrace.from_lap(ref.lap)
            corners = detect_corners(trace, track=self.track, track_length_m=self.track_length_m)
            zones = brake_zones(trace, corners)
            self._brake_ref, self._brake_trace, self._brake_done = ref, trace, None
            self._braked_wrong = set()
            self._brake_points = [(z, trace.time_at(z), trace.channel_at("speed_kmh", z)) for z, _ in zones]
            self._brake_checks = [(c, self._verdict_pct(trace, c)) for _, c in zones]
            braked = {c.number for _, c in zones}
            self._gear_checks = [(c, self._verdict_pct(trace, c)) for c in corners if zones and c.number not in braked]
            self._brake_judged = {c.number for c, check in self._brake_checks + self._gear_checks if s.lap_dist_pct >= check}
        ref_trace = self._brake_trace
        if ref_trace is None or not self._brake_points:
            return
        now = ref_trace.time_at(s.lap_dist_pct)
        points = [self._aimed(ref_trace, point, c) for point, (c, _) in zip(self._brake_points, self._brake_checks)]
        waits = [(t - now) % ref_trace.lap_time for _, t, _ in points]
        k = min(range(len(waits)), key=waits.__getitem__)
        if self.brake_cue is not None and not self.behind() and self._in_focus(self._brake_checks[k][0]):
            pace = ref_trace.channel_at("speed_kmh", s.lap_dist_pct) / max(s.speed_kmh, 1.0)
            self._cue_brake(s, self.brake_cue, points[k], waits[k], pace)
        if self.brake_feedback or self.gear_feedback:
            self._judge_driving(ref_trace, s.lap_dist_pct, now, waits[k])

    def _aimed(self, ref: LapTrace, point: tuple[float, float, float], c: Corner) -> tuple[float, float, float]:
        """Bremspunkt für das Signal: nach einem Tipp „erst mal 5 Meter später“ dessen Ziel, nicht schon die Referenz."""
        # nach dem Scheitel suchen: _reference_corners() kann mehr schnelle Kurven kennen und anders zählen
        ahead = next((ahead for n, (apex, ahead) in self._targets.items() if abs(apex - c.apex_pct) < 1e-6
                      and (self.corner_timing == "after" or self._already_told(n))), 0.0)
        if not ahead:
            return point
        pct = (point[0] - ahead) % 1.0
        return pct, ref.time_at(pct), ref.channel_at("speed_kmh", pct)

    def _verdict_pct(self, trace: LapTrace, c: Corner) -> float:
        """Stelle für das Urteil: Kurvenende, früher nur, wenn es sonst ins nächste Bremssignal liefe."""
        apex = trace.time_at(c.apex_pct)
        until_brake = min((t - apex) % trace.lap_time for _, t, _ in self._brake_points)
        speech = len(self._t.plain("braked_much")) / self._chars_per_s + 0.6
        latest = apex + until_brake - self.brake_lead - speech
        at = max(apex + VERDICT_AFTER_APEX_S, min(trace.time_at(corner_exit(trace, c)), latest))
        return trace.pct_at(min(at, trace.time_at(min(c.end_pct, 0.995))))

    def _cue_brake(self, s: TelemetrySample, cue: Cue, target: tuple[float, float, float], wait: float,
                   pace: float) -> None:
        """wait = Zeit der Referenz bis zum Punkt, pace = ihr Tempo hier im Verhältnis zu deinem."""
        point, _, ref_speed = target
        if wait > CUE_REARM_S:
            if point == self._brake_done:
                self._brake_done = None  # eine Runde weiter (Strecke mit nur einem Bremspunkt)
            return
        if point == self._brake_done or s.speed_kmh <= 0:
            return
        # Mit deinem Tempo gerechnet: schneller als die Referenz bist du früher da, langsamer später
        early = max(0.0, self.brake_lead - CUE_ANTICIPATED_S) if cue.lead else self.brake_lead
        if wait * pace > cue.lead + early:
            return
        self._brake_done = point
        if not self.quiet and s.brake < CUE_BRAKING and s.speed_kmh >= CUE_MIN_SPEED * ref_speed:
            cue.play()

    def _judge_driving(self, ref: LapTrace, pct: float, now: float, until_brake: float) -> None:
        """Am Ende der Kurve: richtig, zu viel oder zu wenig gebremst? Und war es der richtige Gang?"""
        now_s = self._prev_time or 0.0
        for c, check in self._brake_checks + self._gear_checks:
            if pct < check or c.number in self._brake_judged:
                continue
            self._brake_judged.add(c.number)
            if not self._in_focus(c):
                continue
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
            # „Richtig gebremst“ in jeder Kurve und jeder Runde wäre mehr als die Hälfte aller Ansagen: nur, wenn es dort vorher nicht stimmte
            news = key != "braked_ok" or c.number in self._braked_wrong
            (self._braked_wrong.discard if key == "braked_ok" else self._braked_wrong.add)(c.number)
            if now_s < self._talking:
                continue  # gerade läuft schon der Tipp zur nächsten Kurve, das Urteil klänge wie eines dazu
            texts = [self._t[key].format(v=speed)] if braked and news else []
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
                self._talking = (self._prev_time or 0.0) + len(spoken) / self._chars_per_s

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

    # --- Tempo auf den Geraden ------------------------------------------------------

    def on_straight(self, straight: StraightSpeed, now: float) -> None:
        """Ende einer längeren Geraden. Gesagt wird es erst nach der Kurve, siehe _coach_straight()."""
        wanted = self.mode == "coaching" and self.straight_feedback and not self._practising and abs(straight.diff) >= self.straight_min_diff
        self._straight, self._lifted = (straight, now) if wanted else None, False

    def _coach_straight(self, s: TelemetrySample, quiet: bool) -> None:
        if self._straight is None:
            return
        straight, since = self._straight
        if quiet or self.mode != "coaching" or not 0 <= s.session_time - since <= STRAIGHT_TTL_S:
            self._straight = None
            return
        self._lifted |= s.throttle < STRAIGHT_LIFTED
        if not self._lifted or s.throttle < STRAIGHT_THROTTLE or s.brake >= CUE_BRAKING or s.session_time < self._talking or self._corner_open(s.lap_dist_pct):
            return
        left = self._free_time(s.lap_dist_pct)
        text = next((t for t in self._straight_texts(straight) if len(t) / self._chars_per_s + 0.5 < left), None)
        if text:
            self._straight = None
            self._say(text, PRIO_SECTOR, "result", ttl=STRAIGHT_SAY_TTL_S)

    def _corner_open(self, pct: float) -> bool:
        """Zu dieser Kurve kommt noch ein Urteil oder ein Ergebnis; das geht vor."""
        if any(n not in self._judged for n in self._given):
            return True
        return any(c.apex_pct <= pct < check for c, check in self._verdicts())

    def _verdicts(self) -> list[tuple[Corner, float]]:
        return self._brake_checks + self._gear_checks if self.brake_feedback or self.gear_feedback else []

    def _free_time(self, pct: float) -> float:
        """Sekunden bis zum nächsten Bremspunkt der Referenz, Tipp oder Urteil; ohne Referenz unbegrenzt."""
        ref = self._brake_trace
        if ref is None:
            return float("inf")
        now = ref.time_at(pct)
        brakes = [(t - now) % ref.lap_time - self.brake_lead for _, t, _ in self._brake_points]
        tips = [(ref.time_at(tip[0]) - now) % ref.lap_time for tip in self.pending_tips if not tip[3]]
        checks = [(ref.time_at(check) - now) % ref.lap_time for _, check in self._verdicts()]
        return min([*brakes, *tips, *checks], default=float("inf"))

    def _straight_texts(self, straight: StraightSpeed) -> list[str]:
        """Der Satz und, wenn die Zeit dafür nicht reicht, ein kürzerer."""
        t = self._t
        way = "faster" if straight.diff > 0 else "slower"
        tow = ""
        if straight.tow and not straight.tow_before and way == "faster":
            tow = t["straight_tow"]
        elif straight.tow_before and not straight.tow and way == "slower":
            tow = t["straight_no_tow"]
        name, v = "line" if straight.line else "any", round(abs(straight.diff))
        return [t[f"straight_{'tow_' if tow else ''}{way}"].format(where=t[f"straight_{name}"], v=v, tow=tow),
                t[f"straight_short_{way}"].format(where=t[f"straight_short_{name}"], v=v)]
