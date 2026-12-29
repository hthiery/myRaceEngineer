"""Antworten auf gestellte Fragen: Sprit, Platz, letzte Runde, Restzeit, Uhrzeit, Stint; dazu Rückfragen, wenn unklar ist, was gemeint war."""

from __future__ import annotations

from myraceengineer.callouts.base import PRIO_LAP, Announcer
from myraceengineer.discord import sayable_name
from myraceengineer.phrases import num, speak_amount, speak_lap_time


class QuestionCallouts(Announcer):
    def _answer(self, text: str, kind: str = "info") -> str:
        self._say(text, PRIO_LAP, kind, answer=True)
        return text

    def reply(self, key: str) -> str:
        """Fester Satz: nicht verstanden, in Ordnung, geht noch nicht."""
        return self._answer(self._t[key])

    def ask_back(self, intents: tuple[str, ...]) -> str:
        t = self._t
        names = [t[f"it_{intent}"] for intent in intents]
        return self._answer(t["hear_or"].format(a=names[0], b=names[1]) if len(names) > 1 else t["hear_did_you"].format(what=names[0]))

    def answer_fuel(self, fuel: dict | None) -> str:
        t = self._t
        if fuel is None:
            return self.reply("ans_no_data")
        if fuel["laps_left"] is None:
            return self._answer(t["ans_fuel_level"].format(l=num(fuel["level"], 0, self.lang)), "fuel")
        text = t["fuel_laps"].format(laps=num(fuel["laps_left"], 1, self.lang))
        if (short := fuel["to_add"]) is not None:
            text += " " + (t["fuel_ok"] if short <= 0 else t["fuel_short"].format(l=num(short, 1, self.lang)))
        return self._answer(text, "fuel")

    def answer_position(self, position: int | None) -> str:
        return self._answer(self._t["gap_pos"].format(p=position), "gap") if position else self.reply("ans_no_position")

    def answer_last_lap(self, last: float | None, best: float | None) -> str:
        t = self._t
        if not last:
            return self.reply("ans_no_lap")
        text = t["ans_lap"].format(time=speak_lap_time(last, self.lang))
        if best:
            text += " " + (t["ans_lap_best"] if last <= best else t["ans_lap_behind"].format(amount=speak_amount(last - best, self.lang)))
        return self._answer(text, "lap")

    def answer_time_left(self, seconds: float | None, laps: int | None) -> str:
        t = self._t
        if laps is not None:
            return self._answer(t["ans_laps_1"] if laps <= 1 else t["ans_laps"].format(n=laps))
        if seconds is None:
            return self.reply("ans_no_end")
        minutes = round(seconds / 60)
        return self._answer(t["ans_minutes_1"] if minutes <= 1 else t["ans_minutes"].format(n=minutes))

    def answer_clock(self, hour: int, minute: int) -> str:
        t = self._t
        return self._answer((t["ans_clock"] if minute else t["ans_clock_full"]).format(h=t["ans_clock_one"] if hour == 1 else hour, m=minute, mm=f"{minute:02}"))

    def answer_stint(self, plan: dict | None) -> str:
        """plan: Anzeige des Stintplans, siehe StintWatcher.view."""
        t = self._t
        if plan is None:
            return self.reply("ans_no_stint")
        after = next((r for r in plan["rows"] if r["state"] == "next"), None)
        if after is None or plan["next_in"] is None:
            return self.reply("ans_last_stint")
        name = (sayable_name(after.get("nickname", "")) or after["driver"].split()[0]) if after["swap"] and after["driver"] else ""
        what = (t["ans_you"] if after["me"] else t["st_swap"].format(name=name)) if name else t["ans_stop"]
        minutes = round(plan["next_in"] / 60)
        return self._answer((t["ans_stint_now"] if minutes < 1 else t["ans_stint_1"] if minutes == 1 else t["ans_stint"]).format(n=minutes, what=what), "stints")
