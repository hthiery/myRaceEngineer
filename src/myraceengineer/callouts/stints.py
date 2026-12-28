"""Ansagen zum Stintplan: Boxenstopp und Fahrerwechsel für den Fahrer, „du bist gleich dran“ für den Wartenden."""

from __future__ import annotations

from myraceengineer.callouts.base import PRIO_PIT, Announcer
from myraceengineer.discord import sayable_name
from myraceengineer.events import StintEvent


class StintCallouts(Announcer):
    def on_stints(self, events: list[StintEvent]) -> None:
        """Fällige Erinnerungen, siehe stints.StintWatcher."""
        if "stints" not in self.callouts:
            return
        t = self._t
        for e in events:
            name = (sayable_name(e.nickname) or e.driver.split()[0]) if e.driver else ""
            if e.kind == "plan":
                key = ("st_plan" if name else "st_plan_stops") + ("_1" if e.count == 1 else "")
            elif e.kind == "soon" and e.laps == 1:
                key = "st_soon_1"
            else:
                key = f"st_{e.kind}"
            what = t["st_swap"].format(name=name) if name else t["st_stop"]
            self._say(t[key].format(n=e.count, m=e.minutes, laps=e.laps, name=name, what=what), PRIO_PIT, "stints", ttl=30)
