"""Ansagen des Setup-Assistenten nach genug Runden."""

from __future__ import annotations

from myraceengineer.callouts.base import PRIO_SECTOR, Announcer
from myraceengineer.events import SetupNews


class SetupCallouts(Announcer):
    def on_setup_news(self, news: SetupNews) -> None:
        """Hat die Änderung geholfen, und was ist der nächste Vorschlag? Siehe setupnews.SetupWatcher."""
        if "setup" not in self.callouts:
            return
        parts = [self._t[f"su_{news.helped}"]] if news.helped else []
        if news.tip and news.helped != "unclear":
            parts.append(self._t["su_next" if news.helped in ("same", "worse") else "su_tip"].format(tip=self._t[f"su_do_{news.tip}"]))
        if parts:
            self._say(" ".join(parts), PRIO_SECTOR, "setup", ttl=30, breaks=True)
