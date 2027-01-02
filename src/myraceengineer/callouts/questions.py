"""Antworten auf gestellte Fragen: Sprit, Platz, letzte Runde, Restzeit, Uhrzeit, Schäden, Incidents, Wetter, Force Feedback, Stint; Wiederholen; dazu Rückfragen, wenn unklar ist, was gemeint war."""

from __future__ import annotations

import math

from myraceengineer import pitorders
from myraceengineer.callouts.base import PRIO_LAP, PRIO_PIT, Announcer
from myraceengineer.discord import sayable_name
from myraceengineer.briefing import STATE_GET_IN_CAR, STATE_RACING, is_race
from myraceengineer.phrases import num, speak_amount, speak_clock, speak_ffb, speak_lap_time, speak_small_talk, speak_start


class QuestionCallouts(Announcer):
    def _answer(self, text: str, kind: str = "info") -> str:
        self._say(text, PRIO_LAP, kind, answer=True)
        return text

    def reply(self, key: str) -> str:
        """Fester Satz: nicht verstanden, in Ordnung, geht noch nicht."""
        before = self.last_text
        text = self._answer(self._t[key])
        if key.startswith("hear_"):  # wiederholt wird die Ansage davor
            self.last_text = before
        return text

    def repeat_last(self) -> str:
        last = self.last_text
        if not last:
            return self.reply("ans_nothing_said")
        text = self._answer(self._t["ans_repeat"].format(text=last))
        self.last_text = last
        return text

    def answer_incidents(self, count: int | None, status: dict | None) -> str:
        """count: eigene Punkte; status: Stand gegen die nächste Grenze, im Team mit den Punkten aller Fahrer."""
        t = self._t
        if status is not None:
            count = status["count"]
        if count is None:
            return self.reply("ans_no_data")
        text = t["ans_incidents"].format(n=count, word=self._incident_word(count)) if count else t["sum_clean"]
        if status is not None and status["left"]:
            text += " " + t["ans_incidents_dq" if status["kind"] == "dq" else "ans_incidents_limit"].format(left=status["left"])
        return self._answer(text, "incident")

    def ask_back(self, intents: tuple[str, ...]) -> str:
        t = self._t
        names = [t[f"it_{intent}"] for intent in intents]
        return self._answer(t["hear_or"].format(a=names[0], b=names[1]) if len(names) > 1 else t["hear_did_you"].format(what=names[0]))

    def _tyres(self, info: dict) -> str:
        """Was laut Boxenmenü jetzt bestellt ist; leer = unbekannt. Die Mischung nennt er nur, wenn das Auto Regenreifen hat."""
        t, wheels = self._t, pitorders.ordered(info.get("work"))
        if wheels is None:
            return ""
        if wheels == pitorders.ALL and "wet" in info.get("compounds", ()) and info.get("compound"):
            return t[f"tyres_all_{info['compound']}"]
        if name := pitorders.key(wheels):
            return t[f"tyres_{name}"]
        return t["tyres_mixed"].format(which=t["dc_and"].join(t[f"wheel_{k}"] for k in pitorders.TYRES if k in wheels))

    def answer_tyres(self, info: dict) -> str:
        return self._answer(text) if (text := self._tyres(info)) else self.reply("ans_no_data")

    def _refuel(self, info: dict) -> str:
        """Was laut Boxenmenü getankt wird; leer = unbekannt."""
        t, add, tank = self._t, pitorders.ordered_fuel(info), info.get("tank")
        if add is None:
            return ""
        if add <= 0:
            return t["refuel_none"]
        return t["refuel_full"] if tank and add >= tank - 1 else t["refuel_amount"].format(l=num(add, 0, self.lang))

    def answer_refuel(self, info: dict) -> str:
        return self._answer(text) if (text := self._refuel(info)) else self.reply("ans_no_data")

    def _extra(self, kind: str, info: dict) -> str:
        on = pitorders.ordered_extra(info, kind)
        return "" if on is None else self._t[f"{kind}_{'on' if on else 'off'}"]

    def answer_service(self, info: dict) -> str:
        return self._answer(text) if (text := self._service(info)) else self.reply("ans_no_data")

    def _service(self, info: dict) -> str:
        """Alles, was im Boxenmenü steht; Scheibe und Schnellreparatur nur, wenn sie bestellt sind."""
        extras = [self._extra(kind, info) for kind in pitorders.EXTRAS if pitorders.ordered_extra(info, kind)]
        return " ".join(filter(None, [self._tyres(info), self._refuel(info), *extras]))

    def order_sent(self, tyres: bool = True, fuel: bool = False, extras: bool = False) -> str:
        """Nur zum Lesen: gesprochen wird erst, was das Boxenmenü zeigt."""
        return " ".join(self._t[key] for key, sent in (("order_sent", tyres), ("refuel_sent", fuel), ("extra_sent", extras)) if sent)

    def on_extra_order(self, done: bool, kind: str, info: dict) -> None:
        """Wie on_tyre_order, für Scheibe ("tearoff") und Schnellreparatur ("fast_repair")."""
        self._say(" ".join(filter(None, ["" if done else self._t["order_failed"], self._extra(kind, info)])), PRIO_PIT, "info", answer=True)

    def on_clear_order(self, done: bool, info: dict) -> None:
        """Wie on_tyre_order, wenn alles abbestellt wurde; sonst, was noch bestellt ist."""
        self._say(self._t["service_none"] if done else f"{self._t['order_failed']} {self._service(info)}".strip(), PRIO_PIT, "info", answer=True)

    def on_fuel_order(self, done: bool, info: dict, reach: str = "") -> None:
        """Wie on_tyre_order, nur fürs Tanken. reach: Reicht es bis zum Ziel? "ok", "later" oder "short", siehe pitorders.to_finish()."""
        self._say(" ".join(filter(None, ["" if done else self._t["order_failed"], self._refuel(info), self._t[f"refuel_{reach}"] if done and reach else ""])), PRIO_PIT, "info", answer=True)

    def on_tyre_order(self, done: bool, order: pitorders.Order, info: dict) -> None:
        """Das Boxenmenü zeigt die Bestellung, oder sie kam nicht an; info: Boxendaten von jetzt."""
        parts = [] if done else [self._t["order_failed"]]
        if not done and order.compound == "wet" and info.get("wet_allowed") is False:
            parts.append(self._t["order_wet_closed"])
        self._say(" ".join(filter(None, [*parts, self._tyres(info)])), PRIO_PIT, "info", answer=True)

    def answer_switch(self, key: str, topic: str) -> str:
        """Bestätigung oder Rückfrage zum Umschalten; topic aus switches.TOPICS."""
        return self._answer(self._t[key].format(what=self._t[f"sw_{topic}"]), "info")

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

    def friend_says(self, key: str, name: str, **values: object) -> str:
        """Antwort zu einem Freund: "absent", "open", "yours", "away", "pit", "track" …, siehe ans_friend_* in phrases.py."""
        return self._answer(self._t[f"ans_friend_{key}"].format(name=sayable_name(name) or self._t["dc_someone"], **values), "friends")

    def answer_friend_place(self, name: str, position: int | None, same_class: bool) -> str:
        return self.friend_says("place" if same_class else "class", name, p=position) if position else self.friend_says("open", name)

    def answer_friend_lap(self, name: str, last: float | None, best: float | None) -> str:
        if not last and not best:
            return self.friend_says("no_time", name)
        if not last or not best:
            return self.friend_says("last" if last else "best", name, time=speak_lap_time(last or best or 0.0, self.lang))
        if last <= best:
            return self.friend_says("last_best", name, time=speak_lap_time(last, self.lang))
        return self.friend_says("laps", name, time=speak_lap_time(last, self.lang), best=speak_lap_time(best, self.lang))

    def answer_friend_best(self, name: str, best: float | None, own: float | None) -> str:
        """Abstand der Bestzeiten im Training."""
        if not best:
            return self.friend_says("no_time", name)
        if not own:
            return self.reply("ans_no_lap")
        return self.friend_says("faster" if best <= own else "slower", name, gap=speak_amount(best - own, self.lang))

    def answer_friend_gap(self, name: str, gap: float | None, laps: int) -> str:
        """Abstand im Rennen: Sekunden, positiv = vor dir, dazu ganze Runden."""
        if gap is None:
            return self.reply("ans_no_data")
        side = "ahead" if gap > 0 else "behind"
        return self.friend_says(f"laps_{side}", name) if laps else self.friend_says(side, name, gap=speak_amount(gap, self.lang))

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

    def answer_small_talk(self, intent: str) -> str:
        return self._answer(speak_small_talk(intent, self.name, self.lang))

    def answer_ffb(self, intent: str, status: dict) -> str:
        return self._answer(speak_ffb(intent, status, self.lang))

    def answer_start(self, raw: dict | None, planned: tuple[int, int] | None) -> str:
        """raw wie von briefing_info(); planned: Uhrzeit aus dem Stintplan, falls er für dieses Rennen gilt."""
        t, raw = self._t, raw or {}
        if not is_race(raw.get("session_type")):
            until = raw.get("until_race")
            if until is None:
                return self._answer(speak_start(planned, self.lang))
            minutes = round(until / 60)
            return self._answer(t["ans_start_in_1"] if minutes <= 1 else t["ans_start_in"].format(n=minutes))
        state, remain = raw.get("state"), raw.get("grid_remain")
        if state is None or state >= STATE_RACING:
            return self._answer(t["ans_start_running" if state in (None, STATE_RACING) else "ans_start_over"])
        if state != STATE_GET_IN_CAR or remain is not None and remain < 1:
            return self._answer(t["ans_start_now"])
        if remain is None:
            return self._answer(t["ans_start_open"])
        if remain > 90:
            return self._answer(t["ans_start_in"].format(n=round(remain / 60)))
        return self._answer(t["start_seconds" if raw.get("standing_start") is not False else "start_seconds_formation"].format(n=round(remain)))

    def answer_clock(self, hour: int, minute: int) -> str:
        return self._answer(speak_clock(hour, minute, self.lang))

    def answer_damage(self, damage: list[tuple[str, float | None]] | None, repair: float, optional: float) -> str:
        """damage: anstehende Warnungen mit Temperatur, siehe DamageWatcher.report(); dazu die Sekunden der nötigen und der freiwilligen Reparatur."""
        t = self._t
        if damage is None:
            return self.reply("ans_no_data")
        parts = [t[f"car_{kind}"].format(v=t["degrees"].format(n=round(value)) if value is not None else "") for kind, value in damage]
        times = [t[key].format(n=math.ceil(seconds)) for key, seconds in (("pit_repair", repair), ("pit_repair_opt", optional)) if seconds > 0]
        if not times and any(kind in ("repair", "repair_opt") for kind, _ in damage):
            times = [t["ans_repair_open"]]
        return self._answer(" ".join(parts + times) or t["ans_no_damage"], "damage")

    def answer_weather(self, weather: dict | None) -> str:
        """weather: WeatherWatcher.status(). Eine Vorhersage liefert iRacing nicht."""
        t = self._t
        if weather is None:
            return self.reply("ans_no_data")
        parts = [t["weather_raining"] if weather["rain"] else t["ans_no_rain"]]
        state = t["wetness"][weather["wetness"] or 0]
        if weather["verdict"] is not None:
            parts.append(t[f"weather_{weather['verdict']}"].format(state=state))
        elif state:
            parts.append(t["ans_track"].format(state=state))
        if weather["track_temp"] is not None:
            parts.append(t["ans_track_temp"].format(n=round(weather["track_temp"])))
        return self._answer(" ".join(parts), "weather")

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
