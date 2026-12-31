"""Ansagen über andere Autos: Abstände, Vorder- und Hintermann, Verkehr und die Wertung nach Bestzeit."""

from __future__ import annotations

from typing import Any

from myraceengineer.callouts.base import PRIO_CLOSE, PRIO_GAP, PRIO_LAP, Announcer, spoken_name
from myraceengineer.discord import sayable_name
from myraceengineer.events import NeighbourPit
from myraceengineer.phrases import num, speak_amount

RANKING_CLEAR_PCT = 0.06  # Rundenanteil: im Coaching muss bis zum nächsten Tipp so viel Zeit sein
GAP_TREND_MIN = 0.05  # s pro Runde, darunter keine Trendansage


class NeighbourCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._ranking_said: tuple | None = None  # zuletzt angesagte Wertung

    def _tip_soon(self, within: float) -> bool:
        """Kommt in diesem Rundenanteil noch ein Kurven-Tipp? Weiß erst der RaceEngineer."""
        return False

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

    def on_ahead_off(self, nickname: str) -> None:
        """Im Rennen: Der Vordermann ist außer Sicht von der Strecke und verliert Zeit. nickname: leer = kein Freund."""
        if "gaps" in self.callouts:
            name = sayable_name(nickname)
            self._say(self._t["ahead_off" + ("" if name else "_nn")].format(name=name), PRIO_GAP, "gap", ttl=8)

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
        if coaching and self._tip_soon(RANKING_CLEAR_PCT):
            return False
        self._ranking_said = now
        t = self._t
        parts = [t["gap_pos"].format(p=r["position"]) if coaching
                 else t["rank_pos"].format(p=r["position"], n=r["count"])]
        parts += [t[f"rank_{'short_' if coaching else ''}{key}"].format(
            name=spoken_name(g["name"]), amount=speak_amount(g["gap"], self.lang)) for key, g in near]
        self._say(" ".join(parts), PRIO_GAP, "gap")
        return True
