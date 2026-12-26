"""Wer hat wen getroffen? Leitet aus Ruck und Nachbarautos ab, von wo ein Kontakt kam.

iRacing meldet nur, dass es einen Kontakt gab, nicht wer schuld war. Ein Urteil gibt es deshalb nur in klaren
Fällen: ein Ruck nach vorn und ein Auto dicht hinter dir ("hit"), oder ein Ruck nach hinten und eines dicht
vor dir ("own"). Es zählt das nächste Auto auf dieser Seite. Fahren dort zwei fast gleichauf oder ist jemand
neben dir, bleibt es offen, ebenso alles andere. Die Schwellen sind geschätzt; jedes Urteil nennt
seine Messwerte, damit man sie mit echten Kontakten abgleichen kann.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass

from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.watchers.gaps import CarState

HISTORY_S = 4.0
BEFORE_S = 1.5  # so lange vor der Meldung kann der Stoß gewesen sein
AFTER_S = 0.4  # so lange danach noch Messpunkte abwarten
COOLDOWN_S = 5.0  # weitere Meldungen gehören zum selben Unfall
STEP_S = 0.1  # Tempoänderung über diese Zeit
PUSH = 0.8  # m/s nach vorn: mehr als jeder Motor schafft
PUSH_BRAKING = 0.3  # m/s nach vorn, obwohl du bremst
BLOCK = 2.0  # m/s nach hinten, ohne zu bremsen
BLOCK_BRAKING = 3.5  # m/s nach hinten beim Bremsen
NEAR_M = 10.0  # Abstand der Fahrzeugmitten, bei dem ein Auto beteiligt sein kann
BESIDE_M = 2.0  # darunter fahrt ihr nebeneinander; auch zwei andere Autos gelten so als gleichauf
MIN_SPEED = 8.0  # m/s; langsamer stehst du eher im Weg
USUAL_SPEED = 0.6  # Anteil deines üblichen Tempos an dieser Stelle; darunter hast du den anderen überrascht
OFF_S = 3.0  # so lange nach einem Ausritt gilt die Lage als unklar
BUCKETS = 200


@dataclass(frozen=True, slots=True)
class Verdict:
    kind: str | None  # "hit" = du wurdest getroffen, "own" = du bist aufgefahren, None = unklar
    reason: str
    number: str = ""
    name: str = ""
    count: int = 0  # so oft hat dich dieses Auto schon getroffen


class ContactJudge:
    def __init__(self, track_length_m: float | None) -> None:
        self.track_length_m = track_length_m
        self._samples: deque[TelemetrySample] = deque()
        self._cars: deque[tuple[float, list[tuple[CarState, float]]]] = deque(maxlen=int(HISTORY_S * 4))
        self._reported: float | None = None
        self._last: float | None = None
        self._off_at: float | None = None
        self._usual: dict[int, float] = {}  # Streckenabschnitt -> höchstes Tempo früherer Runden
        self._lap_speed: dict[int, float] = {}
        self._hits: Counter[tuple[str, str]] = Counter()

    def on_cars(self, cars: list[CarState], player_idx: int) -> None:
        """Einige Male pro Sekunde: Abstände in Metern, positiv = vor dir."""
        me = next((c for c in cars if c.idx == player_idx), None)
        if me is None or me.pct < 0 or not self.track_length_m or not self._samples:
            return
        near = [(c, ((c.pct - me.pct + 0.5) % 1.0 - 0.5) * self.track_length_m)
                for c in cars if c.idx != player_idx and c.pct >= 0 and not c.on_pit_road]
        self._cars.append((self._samples[-1].session_time, [(c, d) for c, d in near if abs(d) <= 60]))

    def on_sample(self, s: TelemetrySample, contact: bool) -> Verdict | None:
        """contact: iRacing meldet gerade einen Kontakt mit einem Auto. Das Urteil folgt kurz danach."""
        if self._samples and not 0 <= s.session_time - self._samples[-1].session_time <= 1:  # neue Session, Sprung
            self._samples.clear()
            self._cars.clear()
            self._reported = self._last = self._off_at = None
        if self._samples and self._samples[-1].lap_dist_pct - s.lap_dist_pct > 0.5:
            for bucket, speed in self._lap_speed.items():
                self._usual[bucket] = max(speed, self._usual.get(bucket, 0.0))
            self._lap_speed = {}
        self._lap_speed[int(s.lap_dist_pct * BUCKETS)] = s.speed
        self._samples.append(s)
        while s.session_time - self._samples[0].session_time > HISTORY_S:
            self._samples.popleft()
        now = s.session_time
        if s.off_track and self._reported is None:  # nach dem Stoß neben die Strecke zählt nicht gegen dich
            self._off_at = now
        if contact and self._reported is None and (self._last is None or now - self._last > COOLDOWN_S):
            self._reported = self._last = now
        if self._reported is None or now - self._reported < AFTER_S:
            return None
        since, self._reported = self._reported, None
        verdict = self._judge(since)
        if verdict.kind == "hit":
            key = (verdict.number, verdict.name)
            self._hits[key] += 1
            return Verdict("hit", verdict.reason, *key, self._hits[key])
        return verdict

    def _judge(self, since: float) -> Verdict:
        if not self.track_length_m:
            return Verdict(None, "Streckenlänge unbekannt")
        jolts = self._jolts(since - BEFORE_S)
        if not jolts:
            return Verdict(None, "kein klarer Ruck nach vorn oder hinten")
        reason = ""
        for at, before, dv in jolts:
            near = self._near(at)
            text = f"Ruck {dv:+.1f} m/s, " + (", ".join(f"#{c.number} {d:+.1f} m" for c, d, _ in near) or "kein Auto nah")
            reason = reason or text
            side = sorted((x for x in near if (x[1] < 0) == (dv > 0)), key=lambda x: abs(x[1]))
            if not side or any(abs(d) < BESIDE_M for _, d, _ in near):
                continue  # niemand auf dieser Seite, oder jemand neben dir
            car, dist, closing = side[0]
            if len(side) > 1 and abs(side[1][1]) - abs(dist) < BESIDE_M or closing is not None and closing <= 0:
                continue  # zwei kommen in Frage, oder der Abstand wuchs
            if dv < 0:
                return Verdict("own", text, car.number, car.name)
            usual = self._usual.get(int(before.lap_dist_pct * BUCKETS))
            if self._off_at is not None and at - self._off_at <= OFF_S:
                return Verdict(None, text + ", du warst neben der Strecke")
            if before.speed < MIN_SPEED or (usual and before.speed < USUAL_SPEED * usual):
                return Verdict(None, text + ", du warst ungewöhnlich langsam")
            return Verdict("hit", text, car.number, car.name)
        return Verdict(None, reason)

    def _jolts(self, start: float) -> list[tuple[float, TelemetrySample, float]]:
        """Stöße der Reihe nach, einer je Richtung: Zeitpunkt, Messpunkt davor, Tempoänderung."""
        found: dict[bool, tuple[float, TelemetrySample, float]] = {}
        samples, j = list(self._samples), 0
        for s in samples:
            while s.session_time - samples[j].session_time > STEP_S + 1e-6:
                j += 1
            before = samples[j]
            if before.session_time < start:
                continue
            dv, braking = s.speed - before.speed, max(s.brake, before.brake) > 0.2
            if dv >= (PUSH_BRAKING if min(s.brake, before.brake) > 0.2 else PUSH) \
                    or dv <= -(BLOCK_BRAKING if braking else BLOCK):
                first = found.setdefault(dv > 0, (before.session_time, before, dv))
                if s.session_time - first[0] <= 3 * STEP_S and abs(dv) > abs(first[2]):  # stärksten Wert nennen
                    found[dv > 0] = (*first[:2], dv)
        return sorted(found.values(), key=lambda x: x[0])

    def _near(self, at: float) -> list[tuple[CarState, float, float | None]]:
        """Autos dicht um dich beim Stoß: Abstand und wie schnell er schrumpfte (m/s, None = unbekannt)."""
        shots = [x for x in self._cars if x[0] <= at + 0.05 and at - x[0] <= 1.0]
        if not shots:
            return []
        t, cars = shots[-1]
        result = []
        for car, dist in cars:
            if abs(dist) <= NEAR_M:
                old = next((d for c, d in shots[-2][1] if c.idx == car.idx), None) if len(shots) > 1 else None
                closing = (abs(old) - abs(dist)) / (t - shots[-2][0]) if old is not None and t > shots[-2][0] else None
                result.append((car, dist, closing))
        return result
