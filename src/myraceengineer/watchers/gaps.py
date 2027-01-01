"""Abstände zu Vorder- und Hintermann.

Im Rennen zählen die Rennpositionen (in der eigenen Klasse): Vordermann ist P-1, Hintermann
P+1, egal wo sie auf der Strecke sind. Ohne Rennpositionen (Training) zählen die Autos, die
auf der Strecke direkt vor bzw. hinter dir fahren.

Der Abstand in Sekunden ist der Abstand in Runden mal einer Rundenzeit (eigene Bestzeit, sonst die
letzte Runde). Gezählt wird dabei der Anteil an der Rundenzeit, nicht an der Strecke: Auf einer schnellen
Geraden sind 2 s viel mehr Strecke als in einer Kurve, über die Strecke gerechnet käme dort fast 3 s heraus.

Dazu im Rennen der Verkehr: Autos außerhalb des Positionskampfs, die auf der Strecke nah sind –
hinten, wer dich überrundet oder in einer schnelleren Klasse fährt, vorne Überrundete und
langsamere Klassen. Und ob dein Vorder- oder Hintermann gerade in die Boxengasse fährt.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from myraceengineer.events import Side

CLOSE_BEHIND = 0.8  # s: darunter "Auto direkt hinter dir"
CLOSE_RESET = 1.5  # s: erst wenn der Abstand wieder größer ist, wird erneut gewarnt
CLOSE_AHEAD = 1.0  # s: darunter bist du im Rennen am Vordermann dran
AHEAD_RESET = 1.7  # s: erst wenn der Abstand wieder größer war, kommt die Meldung erneut
TRAFFIC_GAP = 3.0  # s: so nah zählt ein Auto als Verkehr (Einstellung engineer.traffic_gap)
TRAFFIC_RESET = 1.5  # s: erst so viel weiter weg wird dasselbe Auto erneut angesagt
TRAFFIC_STEADY = 3  # Meldungen in Folge: Runde und Position springen an der Linie nicht immer gleichzeitig
CLASS_DIFF = 0.01  # so viel müssen sich die typischen Rundenzeiten zweier Klassen unterscheiden
SIDE_BY_SIDE = 0.1  # s: darunter fahrt ihr nebeneinander – keine Ansage nötig
NEARBY_S = 10.0  # s: so nah zeigt die Positionsanzeige auch andere Autos als deine Nachbarn
NEARBY_MAX = 8  # höchstens so viele je Seite


SLOW = 10.0  # m/s: darunter stehst oder rollst du, etwa nach einem Unfall, und alle fahren an dir vorbei
SLOW_HOLD_S = 5.0  # s: so lange gilt das noch, wenn du wieder Fahrt aufnimmst
FREE_S = 5.0  # s: war es hinter dir so lange frei, lohnt sich wieder eine Warnung


@dataclass(frozen=True, slots=True)
class CarState:
    idx: int
    number: str
    name: str
    lap: int  # aktuelle Runde laut Sim (Rundenzähler)
    pct: float  # 0..1 Position auf der Runde
    position: int = 0  # Rennposition gesamt, 0 = unbekannt
    class_position: int = 0  # Position in der Klasse, 0 = unbekannt
    class_id: int = 0
    on_pit_road: bool = False
    class_lap_time: float = 0.0  # s, typische Rundenzeit der Klasse, 0 = unbekannt
    off_track: bool = False
    user_id: int = 0  # iRacing-ID, 0 = unbekannt
    last_lap: float | None = None  # s, letzte Runde
    best_lap: float | None = None  # s, Bestzeit dieser Session
    time_pct: float = -1.0  # 0..1 wie pct, aber Anteil an der Rundenzeit statt an der Strecke, -1 = unbekannt

    @property
    def progress(self) -> float:
        return self.lap + self.pct

    def lead(self, other: CarState) -> float:
        """Vorsprung vor dem anderen in Runden, nach der Zeit; mal Rundenzeit sind das Sekunden. Negativ = dahinter."""
        if self.time_pct < 0 or other.time_pct < 0:
            return self.progress - other.progress  # nach der Strecke: auf Geraden zu viel, in langsamen Kurven zu wenig
        return self.lap - other.lap + self.time_pct - other.time_pct


def time_share(est: float | None, lap_time: float, pct: float) -> float:
    """CarState.time_pct aus der geschätzten Zeit bis hierher und der ganzen Runde; -1, wenn das nicht zum Ort passt."""
    if est is None or est < 0 or lap_time <= 0 or pct < 0:
        return -1.0
    share = min(est / lap_time, 0.999999)
    if pct < 0.05 and share > 0.9:  # an der Linie springen Ort und Zeit nicht immer gleichzeitig
        return 0.0
    if pct > 0.95 and share < 0.1:
        return 0.999999
    return share if abs(share - pct) < 0.25 and (est > 0 or pct < 0.02) else -1.0  # 0: gibt es noch nicht


@dataclass(frozen=True, slots=True)
class Gap:
    idx: int
    number: str
    name: str
    gap: float  # s, immer positiv
    laps: int  # ganze Runden Abstand (überrundet / Überrundung)
    trend: float | None  # s pro Runde: positiv = Abstand wächst
    position: int
    nickname: str = ""  # leer = kein Freund

    def as_dict(self) -> dict:
        return {"number": self.number, "name": self.name, "gap": self.gap, "laps": self.laps,
                "trend": self.trend, "position": self.position}


@dataclass(frozen=True, slots=True)
class Traffic:
    idx: int
    number: str
    name: str
    gap: float  # s
    kind: str  # hinten: "leader", "lapping", "faster_class"; vorne: "lapped", "slower_class"
    laps: int = 0  # so viele Runden liegt ein Überrundeter zurück
    nickname: str = ""  # leer = kein Freund

    def as_dict(self) -> dict:
        return {"number": self.number, "name": self.name, "gap": self.gap, "kind": self.kind}


@dataclass(slots=True)
class GapUpdate:
    """Was sich mit neuen Positionen ergeben hat."""
    line: bool = False  # du bist über die Linie gefahren
    close_behind: Gap | None = None  # der Hintermann ist gerade nah herangekommen
    close_ahead: Gap | None = None  # du bist gerade nah an den Vordermann herangekommen
    traffic: list[tuple[str, Traffic]] = field(default_factory=list)  # Seite und Auto, neu anzusagen
    pit_in: list[tuple[Side, CarState]] = field(default_factory=list)  # Nachbarn, die gerade an die Box fahren


class GapTracker:
    def __init__(self) -> None:
        self.traffic_gap = TRAFFIC_GAP  # s, 0 = aus
        self.told: set[int] = set()  # Autos, die schon bei der Boxenausfahrt angesagt wurden
        self._traffic: dict[str, Traffic | None] | None = None
        self._traffic_seen: dict[tuple[int, str], int] = {}
        self._traffic_said: set[tuple[int, str]] = set()
        self.ahead: Gap | None = None
        self.behind: Gap | None = None
        self.nearby: list[dict] = []  # Autos auf der Strecke um dich, die nicht deine Nachbarn in der Wertung sind
        self.position: int = 0
        self.class_position: int = 0
        self.race: bool = False
        # Abstand beim letzten Überfahren der Linie, je Auto: idx -> s
        self._at_line: dict[int, float] = {}
        self._trend: dict[int, float | None] = {}
        self._close_warned = False
        self._chasing: tuple[int, bool] | None = None  # Vordermann und ob seine Meldung noch aussteht
        self._in_pit: dict[int, bool] = {}  # Auto -> zuletzt in der Boxengasse
        self._last_player_lap: int | None = None
        self._first_lap: int | None = None

    def new_session(self) -> None:
        """Training -> Rennen: Runden zählen neu, Abstände und Warnungen von vorher gelten nicht mehr."""
        traffic_gap = self.traffic_gap
        self.__init__()  # type: ignore[misc]
        self.traffic_gap = traffic_gap

    def opening(self, me: CarState) -> bool:
        """Erste Runde: Im Startgetümmel sind alle nah, und die Runden stimmen noch nicht."""
        return self._first_lap is None or me.lap <= (max(self._first_lap, 1) if self.race else self._first_lap)

    def update(self, cars: list[CarState], player_idx: int, lap_time: float | None) -> GapUpdate:
        """Neue Positionen aller Autos; liefert Ereignisse für den Renningenieur."""
        events = GapUpdate()
        was_in_pit, self._in_pit = self._in_pit, {c.idx: c.on_pit_road for c in cars if c.pct >= 0}
        me = next((c for c in cars if c.idx == player_idx), None)
        if me is None or not lap_time or me.pct < 0:
            self.ahead = self.behind = self._traffic = None
            self.nearby = []
            return events
        others = [c for c in cars if c.idx != player_idx and c.pct >= 0]
        self.position, self.class_position = me.position, me.class_position
        self.race = me.position > 0
        if self.race:
            same = [c for c in others if c.class_id == me.class_id and c.class_position > 0]
            pos_key = (lambda c: c.class_position) if me.class_position > 0 else (lambda c: c.position)
            mine = pos_key(me)
            ahead = next((c for c in same if pos_key(c) == mine - 1), None)
            behind = next((c for c in same if pos_key(c) == mine + 1), None)
        else:
            ahead, behind = _track_neighbours(me, [c for c in others if not c.on_pit_road])

        self.ahead = self._gap(ahead, me, lap_time, ahead=True)
        self.behind = self._gap(behind, me, lap_time, ahead=False)

        if self.race:  # Wechsel von der Strecke in die Boxengasse; wer schon drin war, als er Nachbar wurde, zählt nicht
            sides: tuple[tuple[Side, CarState | None], ...] = (("ahead", ahead), ("behind", behind))
            events.pit_in = [(side, car) for side, car in sides
                             if car is not None and car.on_pit_road and was_in_pit.get(car.idx) is False]

        # Trend: Änderung des Abstands seit der letzten eigenen Linienüberfahrt
        if self._last_player_lap is not None and me.lap > self._last_player_lap:
            events.line = True
            at_line: dict[int, float] = {}
            trend: dict[int, float | None] = {}
            for g in (self.ahead, self.behind):
                if g is None:
                    continue
                prev = self._at_line.get(g.idx)  # nur wenn es in der Vorrunde derselbe Nachbar war
                trend[g.idx] = g.gap - prev if prev is not None else None
                at_line[g.idx] = g.gap
            self._at_line, self._trend = at_line, trend
            # Trendwerte in die aktuellen Abstände übernehmen
            self.ahead = self._with_trend(self.ahead)
            self.behind = self._with_trend(self.behind)
        self._last_player_lap = me.lap
        if self._first_lap is None:
            self._first_lap = me.lap

        b = self.behind
        if b is not None and b.laps == 0 and not self.opening(me) and not me.on_pit_road:
            if SIDE_BY_SIDE <= b.gap < CLOSE_BEHIND and not self._close_warned:
                self._close_warned = True
                events.close_behind = b
            elif b.gap > CLOSE_RESET:
                self._close_warned = False
        if self.race and ahead is not None and not (self.opening(me) or me.on_pit_road or ahead.on_pit_road):
            events.close_ahead = self._caught(lap_time)
        self.nearby = self._nearby(me, others, lap_time)
        events.traffic = self._update_traffic(me, others, lap_time)
        return events

    def _caught(self, lap_time: float) -> Gap | None:
        """Der Vordermann, wenn du ihn gerade eingeholt hast. Wer schon nah ist, wenn er Vordermann wird, hat dich überholt."""
        g = self.ahead
        if g is None or g.laps or g.gap > lap_time / 2:  # auch Sprünge, wenn die Runden an der Linie kurz nicht stimmen
            return None
        if self._chasing is None or self._chasing[0] != g.idx:
            self._chasing = g.idx, g.gap > CLOSE_AHEAD
        elif g.gap > AHEAD_RESET:
            self._chasing = g.idx, True
        if not self._chasing[1] or not SIDE_BY_SIDE <= g.gap < CLOSE_AHEAD:
            return None
        self._chasing = g.idx, False
        return g

    def _nearby(self, me: CarState, others: list[CarState], lap_time: float) -> list[dict]:
        """Weitere Autos bis NEARBY_S vor und hinter dir, nach dem Abstand auf der Strecke. role: "faster" (kommt von hinten und ist
        schneller oder überrundet dich), "slower" (vor dir, überrundet oder langsamere Klasse) oder None."""
        shown = {g.idx for g in (self.ahead, self.behind) if g is not None and not g.laps}
        sides: dict[str, list[dict]] = {"ahead": [], "behind": []}
        for c in others:
            if c.idx in shown or c.on_pit_road:
                continue
            side, _, kind = _traffic_kind(me, c)
            dist = _track_gap(me, c, side)
            if dist * lap_time > NEARBY_S:
                continue
            if not self.race or self.opening(me):
                kind = None
            rival = kind is None and c.class_id == me.class_id  # fährt um eine Position in deiner Klasse
            sides[side].append({"idx": c.idx, "number": c.number, "name": c.name, "side": side, "gap": dist * lap_time,
                                "position": (c.class_position or c.position or None) if rival else None,
                                "role": kind and ("faster" if side == "behind" else "slower")})
        return [car for cars in sides.values() for car in sorted(cars, key=lambda x: x["gap"])[:NEARBY_MAX]]

    def _update_traffic(self, me: CarState, others: list[CarState], lap_time: float) -> list[tuple[str, Traffic]]:
        """Nächstes Auto je Seite, das nicht um deine Position fährt; liefert, was neu anzusagen ist."""
        if not self.traffic_gap:
            self._traffic = None
            return []
        traffic: dict[str, Traffic | None] = {"behind": None, "ahead": None}
        near: dict[tuple[int, str], tuple[str, Traffic]] = {}
        if not self.opening(me):
            for c in others:
                side, dist, kind = _traffic_kind(me, c)
                if not self.race and kind != "faster_class":  # Runden und Plätze sagen dort nichts aus
                    continue
                gap = _track_gap(me, c, side) * lap_time
                if kind and not c.on_pit_road and gap <= self.traffic_gap + TRAFFIC_RESET:
                    laps = round(me.progress - c.progress + dist) if kind == "lapped" else 0
                    near[c.idx, kind] = side, Traffic(c.idx, c.number, c.name, gap, kind, laps)
        self._traffic_seen = {key: self._traffic_seen.get(key, 0) + 1 for key in near}
        self._traffic_said &= near.keys()
        new = []
        for side in traffic:
            cars = [t for key, (s, t) in near.items()
                    if s == side and (t.gap <= self.traffic_gap or key in self._traffic_said)  # am Rand nicht flackern
                    and self._traffic_seen[key] >= TRAFFIC_STEADY]
            nearest = traffic[side] = min(cars, key=lambda t: t.gap, default=None)
            # in der Boxengasse nur anzeigen; wer bei der Ausfahrt noch nah ist, wird dann angesagt
            if nearest is not None and not me.on_pit_road and (nearest.idx, nearest.kind) not in self._traffic_said:
                self._traffic_said.add((nearest.idx, nearest.kind))
                if nearest.idx not in self.told:
                    new.append((side, nearest))
        self._traffic = traffic
        return new if self.race else []

    def traffic(self) -> dict | None:
        """Verkehr hinten und vorne; None außerhalb des Rennens oder wenn abgeschaltet."""
        return self.band_traffic() if self.race else None

    def band_traffic(self) -> dict | None:
        """Wie traffic(), außerhalb des Rennens nur die schnellere Klasse von hinten; fürs Warnband."""
        if self._traffic is None:
            return None
        return {side: t.as_dict() if t else None for side, t in self._traffic.items()}

    def _gap(self, car: CarState | None, me: CarState, lap_time: float, ahead: bool) -> Gap | None:
        if car is None:
            return None
        diff = car.progress - me.progress if ahead else me.progress - car.progress
        away = car.lead(me) if ahead else me.lead(car)
        if not self.race:  # auf der Strecke: nur der Abstand innerhalb einer Runde
            diff, away = diff % 1.0, away % 1.0
        laps = int(diff) if diff >= 1 else 0
        return Gap(car.idx, car.number, car.name, abs(away) * lap_time, laps, self._trend.get(car.idx),
                   car.class_position or car.position)

    def _with_trend(self, g: Gap | None) -> Gap | None:
        if g is None:
            return None
        return Gap(g.idx, g.number, g.name, g.gap, g.laps, self._trend.get(g.idx), g.position)

    def status(self) -> dict | None:
        if self.ahead is None and self.behind is None and not self.position:
            return None
        return {
            "race": self.race,
            "position": self.class_position or self.position or None,
            "ahead": self.ahead.as_dict() if self.ahead else None,
            "behind": self.behind.as_dict() if self.behind else None,
            "nearby": self.nearby,
        }


def _traffic_kind(me: CarState, car: CarState) -> tuple[str, float, str | None]:
    """Seite, Abstand auf der Strecke in Runden und warum das Auto Verkehr ist (None = ist es nicht)."""
    rel = (car.pct - me.pct) % 1.0
    ahead = rel <= 0.5
    dist = rel if ahead else 1.0 - rel
    laps_up = round(car.progress - me.progress - (dist if ahead else -dist))  # ganze Runden vor (+) oder hinter dir
    pace = 0.0  # > 0: Klasse des anderen ist schneller
    if car.class_id != me.class_id and car.class_lap_time > 0 and me.class_lap_time > 0:
        pace = me.class_lap_time / car.class_lap_time - 1
    kind = None
    if ahead:
        if pace < -CLASS_DIFF:
            kind = "slower_class"
        elif laps_up < 0:
            kind = "lapped"
    elif pace > CLASS_DIFF:
        kind = "faster_class"
    elif laps_up > 0:
        kind = "leader" if car.class_id == me.class_id and car.class_position == 1 else "lapping"
    return "ahead" if ahead else "behind", dist, kind


def _track_gap(me: CarState, car: CarState, side: str) -> float:
    """Abstand zum Auto auf dieser Seite, ohne ganze Runden, als Anteil an der Rundenzeit."""
    gap = (car.lead(me) if side == "ahead" else me.lead(car)) % 1.0
    return gap if gap < 0.9 else 0.0  # fast gleichauf: andere Klassen teilen ihre Runde etwas anders ein


def _track_neighbours(me: CarState, others: list[CarState]) -> tuple[CarState | None, CarState | None]:
    """Nächstes Auto vor bzw. hinter dir auf der Strecke (ohne Rundenzähler)."""
    ahead = min(others, key=lambda c: (c.pct - me.pct) % 1.0, default=None)
    behind = min(others, key=lambda c: (me.pct - c.pct) % 1.0, default=None)
    return ahead, behind


def best_lap_ranking(drivers: list[dict]) -> dict | None:
    """Platz nach Bestzeit in der eigenen Klasse und die Nachbarn, mit Abstand der Bestzeiten in s.

    So wertet iRacing Training und Qualifying. None, solange du keine Zeit hast.
    """
    timed = sorted((d for d in drivers if d.get("best") and (d["me"] or d["same_class"])), key=lambda d: d["best"])
    mine = next((i for i, d in enumerate(timed) if d["me"]), None)
    if mine is None:
        return None
    best = timed[mine]["best"]

    def neighbour(i: int) -> dict | None:
        if not 0 <= i < len(timed):
            return None
        return {"idx": timed[i]["idx"], "name": timed[i]["name"], "gap": abs(timed[i]["best"] - best)}

    return {"position": mine + 1, "count": len(timed), "best": best,
            "ahead": neighbour(mine - 1), "behind": neighbour(mine + 1)}


class SlowFilter:
    """Stehst oder rollst du auf der Strecke, wird nicht jedes Auto angesagt, das vorbeifährt, nur das erste einer Gruppe."""

    def __init__(self) -> None:
        self._slow = self._busy = -1e9  # zuletzt langsam; zuletzt ein Auto von hinten nah

    def update(self, now: float, slow: bool, new: list[tuple[str, Traffic]], near: bool) -> list[tuple[str, Traffic]]:
        """new: neu anzusagender Verkehr, near: ist hinter dir gerade jemand nah? Liefert, was übrig bleibt."""
        if now < max(self._slow, self._busy):  # neue Session
            self.__init__()  # type: ignore[misc]
        if slow:
            self._slow = now
        if now - self._slow > SLOW_HOLD_S:
            self._busy = -1e9
            return new
        free = now - self._busy > FREE_S
        if near:
            self._busy = now
        return [(side, t) for side, t in new if side == "behind" and free][:1]  # voraus holst du niemanden ein
