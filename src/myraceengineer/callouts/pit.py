"""Ansagen zu Sprit, Boxenstopp und Boxenausfahrt."""

from __future__ import annotations

from typing import Any

from myraceengineer.callouts.base import PRIO_FUEL, PRIO_PIT, PRIO_REJOIN, Announcer, address, spoken_name
from myraceengineer.events import PitBox, PitEvent, PitExit, RejoinCar, RejoinClear
from myraceengineer.phrases import num, speak_amount
from myraceengineer.watchers.fuel import FUEL_LOW_LAPS
from myraceengineer.watchers.pit import stage as pit_stage

PIT_SOON_TTL_S = 2.5  # danach steht die Ampel schon auf Grün
REJOIN_TTL_S = 3.0  # s
FUEL_EVERY_LAPS = 5  # solange der Sprit nicht knapp ist: nur bei Neuem und spätestens nach so vielen Runden


def _fuel_enough(fuel: dict) -> bool | None:
    """Reicht der Sprit bis ins Ziel? None ohne bekanntes Ziel."""
    return None if fuel.get("to_add") is None else fuel["to_add"] <= 0


def _fuel_low(fuel: dict) -> bool:
    return fuel["laps_left"] < FUEL_LOW_LAPS and not _fuel_enough(fuel)  # kurz vor dem Ziel ist wenig Sprit richtig


class PitCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._fuel_said: tuple[int, bool | None, float] | None = None  # letzte Spritansage: Runde, reicht es, Reichweite

    def on_fuel(self, lap: int, fuel: dict) -> None:
        """Nach einer gültigen Runde: Sprit ansagen, wenn es etwas Neues gibt."""
        if "fuel" in self.callouts and not self.quiet and self._fuel_news(lap, fuel) and self._fuel_callout(fuel):
            self._fuel_said = lap, _fuel_enough(fuel), fuel["laps_left"]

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
                late = speak_amount(e.seconds, self.lang) if e.kind == "limiter_late" and e.seconds is not None else None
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
