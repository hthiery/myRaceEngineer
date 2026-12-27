"""Start-Briefing und Wetter."""

from __future__ import annotations

from typing import Any

from myraceengineer.callouts.base import PRIO_LAP, PRIO_WEATHER, Announcer, address, spoken_name
from myraceengineer.phrases import num
from myraceengineer.watchers.weather import RAIN_MIN, VERDICTS


class BriefingCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.briefing_parts: dict[str, bool] = {}  # abgewählte Teile des Start-Briefings; was fehlt, ist an

    def announce_briefing(self, b: dict, force: bool = False) -> str | None:
        """Start-Briefing ansagen; force = auch wenn die Ansageart abgewählt ist (Knopf im Dashboard)."""
        if not force and "briefing" not in self.callouts:
            return None
        text = self.briefing_text(b)
        if text:
            self._say(text, PRIO_LAP, "briefing", breaks=True)  # der Countdown darf dazwischen
        return text

    def briefing_text(self, b: dict) -> str:
        t, lang = self._t, self.lang
        parts = []

        def on(part: str) -> bool:
            return self.briefing_parts.get(part, True)

        weather = b.get("weather")
        # Falsche Reifen sagt er auch ohne den Wetterteil, solange die Wetteransagen an sind
        if weather and "weather" in self.callouts and (on("weather") or weather["event"].startswith("wrong")):
            parts.append(self.weather_text(weather["event"], weather))
        if b.get("grid_position") and on("position"):
            if b.get("grid_class_position") and b.get("class_size"):
                parts.append(t["brief_grid_class"].format(p=b["grid_position"], cp=b["grid_class_position"],
                                                          cn=b["class_size"]))
            elif b.get("field_size"):
                parts.append(t["brief_grid"].format(p=b["grid_position"], n=b["field_size"]))
        names = {side: d.get("nickname") or spoken_name(d["name"]) for side in ("ahead", "behind")
                 if (d := b.get(f"grid_{side}")) and on("neighbours")}
        names = {side: name for side, name in names.items() if name}
        if names:
            parts.append(t["brief_neighbours" if len(names) == 2 else f"brief_{next(iter(names))}"].format(**names))
        laps = num(b["fuel_laps"], 0, lang) if b.get("fuel_laps") is not None and on("fuel_laps") else None
        if b.get("fuel_level") is not None and on("fuel"):
            text = t["brief_fuel"].format(l=num(b["fuel_level"], 1, lang))
            parts.append(text + (t["brief_fuel_laps"].format(laps=laps) if laps else "") + ".")
        elif laps:
            parts.append(t["brief_fuel_range"].format(laps=laps))
        if b.get("quali_fuel") and on("quali_fuel"):
            parts.append(t["brief_quali_fuel"])
        if b.get("laps_total") and on("race"):
            parts.append(t["brief_race_laps"].format(n=b["laps_total"]))
        elif b.get("time_total") and on("race"):
            minutes = round(b["time_total"] / 60)
            parts.append(t["brief_race_time"].format(m=minutes, n=int(b["race_laps"])) if b.get("race_laps")
                         else t["brief_race_time_only"].format(m=minutes))
        if b.get("to_add") is not None and on("fuel_finish"):
            parts.append(t["brief_fuel_ok"] if b["to_add"] <= 0
                         else t["brief_fuel_short"].format(l=num(b["to_add"], 0, lang)))
        aids = []
        if b.get("brake_bias") is not None:
            aids.append(t["brief_bb"].format(v=num(b["brake_bias"], 1, lang)))
        for key in ("tc", "abs"):
            if b.get(key) is not None:
                aids.append(t[f"brief_{key}"].format(v=num(b[key], 0, lang)))
        if aids and on("aids"):
            parts.append(t["join"].join(aids) + ".")
        if b.get("track_temp") is not None and b.get("air_temp") is not None and on("temps"):
            parts.append(t["brief_temps"].format(t=round(b["track_temp"]), a=round(b["air_temp"])))
        if parts:
            parts.append(address(t["brief_end"], self.driver, end=True))
        return " ".join(parts)

    def weather_text(self, event: str, w: dict) -> str:
        text = self._t[f"weather_{event}"].format(state=self._t["wetness"][w.get("wetness") or 0])
        if event.startswith("wrong"):
            text = address(text, self.driver)
        if event in VERDICTS and (w.get("rain") or 0) >= RAIN_MIN:
            text = f"{self._t['weather_raining']} {text}"
        return text

    def announce_weather(self, events: list[str], w: dict) -> None:
        """Ereignisse aus weather.WeatherWatcher in einer Ansage zusammenfassen."""
        if events and "weather" in self.callouts:
            self._say(" ".join(self.weather_text(e, w) for e in events), PRIO_WEATHER, "weather")
