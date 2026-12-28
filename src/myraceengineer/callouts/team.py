"""Nachrichten aus dem Team: Der Fahrer hört sie, wer wartet, liest sie bei den letzten Ansagen."""

from __future__ import annotations

import time
from collections.abc import Mapping

from myraceengineer.callouts.base import PRIO_PIT, Announcer
from myraceengineer.discord import sayable_name
from myraceengineer.voice.speaker import NullSpeaker


def worded(texts: Mapping[str, str], name: str, text: str, hint: str) -> str:
    """hint: einer aus teamlink.HINTS oder leer, dann gilt text."""
    said = texts[f"tm_{hint}"] if hint else text if text[-1] in ".!?" else f"{text}."
    return f"{sayable_name(name) or 'Team'}: {said}"


class TeamCallouts(Announcer):
    def on_team(self, name: str, text: str, hint: str, driving: bool) -> str:
        """Liefert "spoken", wenn der Fahrer sie zu hören bekommt, sonst "shown"."""
        line = worded(self._t, name, text, hint)
        if driving and "team" in self.callouts and not isinstance(self.speaker, NullSpeaker):
            self._say(line, PRIO_PIT, "team", ttl=30)
            return "spoken"
        self.history.append({"time": time.time(), "kind": "team", "text": line})
        return "shown"
