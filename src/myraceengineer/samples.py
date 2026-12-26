"""Beispielansagen mit erfundenen Werten, formuliert vom echten Renningenieur: zum Anhören und Testen."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from myraceengineer.contact import Verdict
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.gaps import Gap, Traffic
from myraceengineer.phrases import speak_amount, speak_lap_time
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker


def _traffic(side: str, kind: str) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_traffic([(side, Traffic(9, "9", "Kai Sommer", 2.1, kind))])


def _weather(event: str, wetness: int, rain: float) -> Callable[[RaceEngineer], None]:
    return lambda e: e.announce_weather([event], {"wetness": wetness, "rain": rain})


def _incident(before: int, after: int) -> Callable[[RaceEngineer], None]:
    def run(e: RaceEngineer) -> None:
        s = replace(next(SimulatedSource().samples()), session_time=0.0, incidents=before)
        e.on_sample(s, None)
        e.set_incident_rules({"first": 20, "every": 10, "kind": "drive_through", "dq": None})
        e.on_sample(replace(s, session_time=60.0, incidents=after), None)
    return run


def _contact(kind: str, count: int, style: str) -> Callable[[RaceEngineer], None]:
    return lambda e: e.comment_contact(Verdict(kind, "", "9", "Kai Sommer", count), style)


def _pit(kind: str, **values) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_pit([{"kind": kind, **values}])


def _rejoin(role: str | None, gap: float = 2.0, more: int = 0) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_rejoin([{"kind": "car", "gap": gap, "role": role, "name": "Tim Keller", "position": 6, "more": more}])


def _gaps(**kwargs) -> Callable[[RaceEngineer], None]:
    def car(name: str, gap: float, trend: float, position: int) -> dict:
        return {"number": str(position), "name": name, "gap": gap, "laps": 0, "trend": trend, "position": position}
    status = {"race": True, "position": 5, "ahead": car("Lena Vogel", 1.2, -0.3, 4), "behind": car("Tim Keller", 2.5, 0.2, 6)}
    return lambda e: e.on_gaps(status, **kwargs)


def _progress(kind: str, **values) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_progress([{"kind": kind, **values}], 88.3, 0)


def _neighbour_pit(side: str) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_neighbour_pit([{"side": side, "name": "Tim Keller", "nickname": ""}])


def _friend(kind: str, **values) -> Callable[[RaceEngineer], None]:
    return lambda e: e.on_friends([{"kind": kind, "name": "Max", "idx": 1, **values}])


# Beispiele, formuliert vom echten Renningenieur
CALLOUTS: dict[str, Callable[[RaceEngineer], None]] = {
    "sector": lambda e: e._say(e._t["sector_faster"].format(n=2, amount=speak_amount(0.3, e.lang)), 1, "sectors"),
    "lap": lambda e: e._say(e._t["lap"].format(n=5, time=speak_lap_time(88.3, e.lang)) + " "
                            + e._t["new_best"].format(amount=speak_amount(0.2, e.lang)), 1, "laps"),
    "corner": lambda e: e._say(e._t["tip"].format(n=3, tips=e._t["tip_brake_later"].format(m=10)), 1, "corners"),
    "leader": _traffic("behind", "leader"), "lapping": _traffic("behind", "lapping"),
    "faster_class": _traffic("behind", "faster_class"), "lapped": _traffic("ahead", "lapped"),
    "slower_class": _traffic("ahead", "slower_class"),
    "pit_in_ahead": _neighbour_pit("ahead"), "pit_in_behind": _neighbour_pit("behind"),
    "gaps": _gaps(line=True), "close_behind": _gaps(close_behind=Gap(6, "6", "Tim Keller", 0.6, 0, None, 6)),
    "incident": _incident(3, 4), "limit": _incident(17, 18), "penalty": _incident(18, 20),
    "contact_hit_dry": _contact("hit", 1, "dry"),
    "contact_hit_strong": _contact("hit", 1, "strong"),
    "contact_again_strong": _contact("hit", 2, "strong"),
    "contact_own_dry": _contact("own", 0, "dry"),
    "contact_own_strong": _contact("own", 0, "strong"),
    "fuel": lambda e: e._fuel_callout({"laps_left": 1.8, "to_add": 4.2}),
    "pit_window": _pit("window"), "pit_next": _pit("next"), "pit_box": _pit("box", litres=42, full=False, position=8),
    "pit_box_again": _pit("box_again"), "pit_approach": _pit("approach", limit=72, metres=180), "pit_entry_mark": _pit("entry_mark", metres=500), "pit_speeding": _pit("speeding", limit=72),
    "pit_stall": _pit("stall", metres=180), "pit_stall_mark": _pit("stall_mark", metres=50),
    "pit_repair": _pit("repair", seconds=40), "pit_service": _pit("service", seconds=22), "pit_soon": _pit("soon"),
    "pit_soon_optional": _pit("soon_optional"), "pit_go": _pit("go"), "pit_exit": _pit("exit", position=8, short=0),
    "pit_limiter_off": _pit("limiter_off"), "pit_limiter_late": _pit("limiter_late", seconds=2.3),
    "rejoin_clear": lambda e: e.on_rejoin([{"kind": "clear", "again": False}]),
    "rejoin_again": lambda e: e.on_rejoin([{"kind": "clear", "again": True}]),
    "rejoin_car": _rejoin(None), "rejoin_beside": _rejoin(None, 0.2, 2), "rejoin_rival": _rejoin("rival", more=1),
    "rejoin_lapping": _rejoin("lapping"), "rejoin_lapped": _rejoin("lapped"), "rejoin_class": _rejoin("class"),
    "rejoin_class_slow": _rejoin("class_slow"),
    **{f"spot_{k}": (lambda e, k=k: e.on_spotter([k])) for k in ("left", "right", "both", "left2", "clear", "still_left")},
    **{f"flag_{k}": (lambda e, k=k: e.on_flags([k]))
       for k in ("green", "yellow", "clear", "white", "checkered", "red", "debris", "black", "furled", "repair", "dq")},
    "flag_yellow_at": lambda e: e.on_flags(["yellow"], {"hazard": "stopped", "metres": 600.0}),
    "flag_hazard": lambda e: e.on_flags(["hazard"], {"hazard": "stopped", "metres": 300.0}),
    "flag_blue": lambda e: (e.configure(callouts=["flags"]), e.on_flags(["blue"]))[0],
    "car_water": lambda e: e.on_damage([{"kind": "water", "value": 124.0}]),
    "car_oil": lambda e: e.on_damage([{"kind": "oil", "value": 142.0}]),
    **{f"car_{k}": (lambda e, k=k: e.on_damage([{"kind": k}])) for k in ("repair", "repair_opt", "oil_pressure", "fuel_pressure")},
    "prog_minutes": _progress("minutes", n=10), "prog_laps": _progress("laps", n=3), "prog_half": _progress("half", minutes=15, laps=None),
    "prog_gained": _progress("gained", n=1, position=5), "prog_lost": _progress("lost", n=2, position=7),
    "prog_summary": _progress("summary", position=5, gained=3),
    "as_mismatch": lambda e: e.announce_preset("GT3", "F1"),
    "as_needed": lambda e: e.announce_preset("GT3", ""),
    "dc_joined": lambda e: e.on_discord([{"kind": "joined", "name": "Max"}]),
    "dc_left": lambda e: e.on_discord([{"kind": "left", "name": "Max"}]),
    "fr_best": lambda e: e.announce_friend_times([("Max", 87.9), ("Eva", 88.4)], own=88.1),
    "fr_here": _friend("here"), "fr_lap": _friend("lap", time=88.7, best=False, position=4, gap=3.2, laps=0),
    "fr_lap_best": _friend("lap", time=87.9, best=True, position=3, gap=None, laps=0),
    "fr_pit_in": _friend("pit_in"), "fr_pit_out": _friend("pit_out"), "fr_off": _friend("off"), "fr_gone": _friend("gone"),
    "fr_back": _friend("back"), "fr_up": _friend("up", position=3), "fr_down": _friend("down", position=6),
    "wrong_dry": _weather("wrong_dry", 4, 0.4), "wrong_wet": _weather("wrong_wet", 1, 0.0),
    "rain_start": _weather("rain_start", 1, 0.3), "rain_stop": _weather("rain_stop", 4, 0.0),
    "briefing": lambda e: e.announce_briefing({"grid_position": 5, "field_size": 12, "fuel_level": 30.0, "laps_total": 14,
                                              "brake_bias": 54.5, "tc": 3, "abs": 2, "track_temp": 31, "air_temp": 19}),
}

# Ansageart aus den Einstellungen -> ihre Beispiele; bei "contact" kommt der Ton dazu
KINDS = {
    "sectors": ("sector",), "laps": ("lap",), "corners": ("corner",), "fuel": ("fuel",),
    "incidents": ("incident", "limit", "penalty"), "contact": ("contact_hit", "contact_own"), "gaps": ("gaps", "close_behind", "pit_in_ahead", "pit_in_behind"),
    "traffic": ("leader", "lapping", "faster_class", "lapped", "slower_class"),
    "pit": ("pit_window", "pit_next", "pit_box", "pit_entry_mark", "pit_approach", "pit_speeding", "pit_stall", "pit_repair", "pit_service", "pit_soon", "pit_go", "pit_limiter_off", "pit_limiter_late", "pit_exit"),
    "rejoin": ("rejoin_clear", "rejoin_car", "rejoin_rival", "rejoin_lapping", "rejoin_lapped", "rejoin_class", "rejoin_again"),
    "briefing": ("briefing",), "weather": ("rain_start", "wrong_dry", "rain_stop", "wrong_wet"),
    "spotter": ("spot_left", "spot_right", "spot_both", "spot_still_left", "spot_clear"),
    "flags": ("flag_green", "flag_yellow_at", "flag_hazard", "flag_yellow", "flag_clear", "flag_blue", "flag_debris", "flag_black", "flag_white", "flag_checkered"),
    "damage": ("car_repair", "car_water", "car_oil", "car_oil_pressure"),
    "progress": ("prog_minutes", "prog_laps", "prog_half", "prog_gained", "prog_lost", "prog_summary"),
    "discord": ("dc_joined", "dc_left"), "asetek": ("as_mismatch", "as_needed"),
    "friends": ("fr_lap", "fr_lap_best", "fr_best", "fr_here", "fr_pit_in", "fr_pit_out", "fr_off", "fr_gone", "fr_back", "fr_up", "fr_down"),
}


def sample_text(name: str, settings: dict) -> str:
    """Wortlaut eines Beispiels aus CALLOUTS, in Sprache und Stil der Einstellungen."""
    v, said = settings["voice"], []
    engineer = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=v["lang"], callouts=ALL_CALLOUTS)
    engineer.configure(varied=v["varied"], driver=v["driver"], contact_texts=settings["engineer"]["contact_texts"])
    CALLOUTS[name](engineer)
    return " ".join(said)


def kind_sample(kind: str, step: int, settings: dict) -> tuple[str, bool]:
    """Beispiel Nummer step (reihum) einer Ansageart und ob es aufgebracht klingt."""
    name = KINDS[kind][step % len(KINDS[kind])]
    if kind == "contact":
        name += "_" + settings["engineer"]["contact_comments"]
    return sample_text(name, settings), name.endswith("_strong")
