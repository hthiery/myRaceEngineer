"""Ansagen über Freunde: Bestzeiten, was auf der Strecke passiert und der Discord-Sprachkanal."""

from __future__ import annotations

from collections.abc import Sequence

from myraceengineer.callouts.base import PRIO_DISCORD, PRIO_FRIENDS, Announcer
from myraceengineer.discord import sayable_name
from myraceengineer.events import DiscordEvent, FriendEvent, FriendLap
from myraceengineer.phrases import speak_amount, speak_lap_time

MAX_FRIEND_TIMES = 3  # so viele Bestzeiten nennt die Ansage beim Start


class FriendCallouts(Announcer):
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

    def on_friends(self, events: Sequence[FriendEvent | FriendLap]) -> None:
        """Was bei Freunden auf der Strecke passiert, siehe friendwatch.FriendWatcher."""
        if "friends" not in self.callouts or not events:
            return
        t = self._t
        by_car: dict[int, list[str]] = {}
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
