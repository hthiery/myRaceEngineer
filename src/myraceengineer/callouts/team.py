"""Nachrichten aus dem Team: Der Fahrer hört sie, wer wartet, liest sie bei den letzten Ansagen."""

from __future__ import annotations

import time

from myraceengineer.callouts.base import PRIO_PIT, Announcer
from myraceengineer.discord import sayable_name
from myraceengineer.voice.speaker import NullSpeaker


class TeamCallouts(Announcer):
    def on_team(self, name: str, text: str, hint: str, driving: bool) -> str:
        """hint: einer aus teamlink.HINTS oder leer, dann gilt text. "spoken", wenn der Fahrer sie zu hören bekommt, sonst "shown"."""
        said = self._t[f"tm_{hint}"] if hint else text if text[-1] in ".!?" else f"{text}."
        line = f"{sayable_name(name) or 'Team'}: {said}"
        if driving and "team" in self.callouts and not isinstance(self.speaker, NullSpeaker):
            self._say(line, PRIO_PIT, "team", ttl=30)
            return "spoken"
        self.history.append({"time": time.time(), "kind": "team", "text": line})
        return "shown"
