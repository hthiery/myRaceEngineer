"""Ansagen zum Geschehen: Spotter, Flaggen, Schäden, Rennverlauf, Start und Ende der Session."""

from __future__ import annotations

from typing import Any

from myraceengineer.callouts.base import (
    PRIO_DAMAGE,
    PRIO_FLAG,
    PRIO_LAP,
    PRIO_PROGRESS,
    PRIO_SPOTTER,
    PRIO_START,
    Announcer,
)
from myraceengineer.events import DamageEvent, HalfTime, ProgressEvent, RaceSummary, Remaining, SessionKind, SessionTimeLeft, StartEvent
from myraceengineer.phrases import speak_lap_time

SPOTTER_TTL_S = 1.5  # s: älter stimmt die Lage neben dir nicht mehr


class RaceCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._finish_told = False  # die Zusammenfassung im Ziel sagt schon, dass das Rennen beendet ist

    def on_spotter(self, events: list[str]) -> None:
        """Wer neben dir fährt, siehe spotter.Spotter. Veraltetes wird nicht mehr gesprochen."""
        if "spotter" in self.callouts:
            for e in events:
                self._say(self._t[f"spot_{e}"], PRIO_SPOTTER, "spotter", ttl=SPOTTER_TTL_S)

    def on_flags(self, events: list[str], hazard: dict | None = None) -> None:
        """hazard: Gefahrenstelle bei Gelb, siehe hazard.HazardWatcher.ahead."""
        if "flags" not in self.callouts:
            return
        for e in events:
            if e == "blue" and "traffic" in self.callouts:  # sonst sagt der Verkehr, wer kommt
                continue
            key = f"flag_yellow_{hazard['hazard']}" if e == "yellow" and hazard else f"flag_{e}"
            metres = max(50, round(hazard["metres"] / 50) * 50) if hazard else 0
            self._say(self._t[key].format(m=metres), PRIO_FLAG, "flags")

    def on_damage(self, events: list[DamageEvent]) -> None:
        if "damage" in self.callouts:
            for e in events:
                degrees = self._t["degrees"].format(n=round(e.value)) if e.value is not None else ""
                self._say(self._t[f"car_{e.kind}"].format(v=degrees), PRIO_DAMAGE, "damage")

    def on_progress(self, events: list[ProgressEvent], best: float | None = None, incidents: int | None = None) -> None:
        """Restzeit, Platzwechsel und Zusammenfassung, siehe progress.ProgressWatcher."""
        if "progress" not in self.callouts:
            return
        t = self._t
        for e in events:
            mood = ""
            if isinstance(e, RaceSummary):
                text = self._summary(e, best, incidents)
                self._finish_told = True
            elif isinstance(e, HalfTime):
                left, n = ("laps", e.laps) if e.laps else ("minutes", e.minutes)
                text = t["prog_half"] + (" " + self._left(left, n) if n else "")
            elif isinstance(e, Remaining):
                text = self._left(e.kind, e.n)
            else:
                text = t[f"prog_{e.kind}" + ("_n" if e.n > 1 else "")].format(n=e.n, p=e.position)
                mood = "happy" if e.kind == "gained" else "sad"
            self._say(text, PRIO_LAP if isinstance(e, RaceSummary) else PRIO_PROGRESS, "progress", mood=mood)

    def _left(self, unit: str, n: int) -> str:
        return self._t[f"prog_{unit}" + ("_1" if n == 1 else "")].format(n=n)

    def _summary(self, e: RaceSummary, best: float | None, incidents: int | None) -> str:
        t, parts, gained = self._t, [self._t["sum_finish"]], e.gained
        if e.position:
            parts.append(t["sum_position"].format(p=e.position))
        if gained is not None:
            key = "sum_held" if not gained else f"sum_{'gained' if gained > 0 else 'lost'}" + ("_1" if abs(gained) == 1 else "")
            parts.append(t[key].format(n=abs(gained)))
        if best:
            parts.append(t["sum_best"].format(time=speak_lap_time(best, self.lang)))
        if incidents is not None:
            parts.append(t["sum_incidents"].format(n=incidents, word=self._incident_word(incidents)) if incidents else t["sum_clean"])
        return " ".join(parts)

    def on_start(self, events: list[StartEvent]) -> None:
        """Restzeit bis zum Start, "mach dich bereit" und das Safety-Car, siehe watchers/start.py."""
        if "start" in self.callouts:
            for e in events:
                key = f"start_{e.kind}" + ("_formation" if e.kind == "seconds" and not e.standing else "")
                self._say(self._t[key].format(n=e.seconds, kmh=e.kmh), PRIO_START, "start", ttl=5)

    def on_session_end(self, kind: SessionKind) -> None:
        """Training, Qualifying oder Rennen ist vorbei, siehe session_end.SessionEndWatcher."""
        told, self._finish_told = self._finish_told and kind == "race", False
        if "session" in self.callouts and not told:
            self._say(self._t[f"se_{kind}"], PRIO_LAP, "session", ttl=20)

    def on_time_left(self, e: SessionTimeLeft) -> None:
        """Training oder Qualifying ist bald vorbei, siehe session_end.TimeLeftWatcher."""
        if "session" in self.callouts:
            self._say(self._t[f"se_left_{e.kind}"].format(n=e.minutes), PRIO_LAP, "session", ttl=20)
