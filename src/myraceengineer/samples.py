"""Beispielansagen mit erfundenen Werten, formuliert vom echten Renningenieur: zum Anhören und Testen."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.events import (
    DamageEvent,
    DiscordEvent,
    FriendEvent,
    FriendKind,
    FriendLap,
    HalfTime,
    NeighbourPit,
    PitBox,
    PitEvent,
    PitExit,
    PlaceChange,
    ProgressEvent,
    RaceSummary,
    RejoinCar,
    RejoinClear,
    RejoinRole,
    SessionTimeLeft,
    SetupNews,
    Side,
    Remaining,
    StartEvent,
    StintEvent,
)
from myraceengineer.phrases import speak_amount, speak_lap_time
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.contact import Verdict
from myraceengineer.watchers.gaps import Gap, Traffic


def _traffic(side: str, kind: str) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_traffic([(side, Traffic(9, "9", "Kai Sommer", 2.1, kind, laps=2))])


def _weather(event: str, wetness: int, rain: float) -> Callable[[RaceEngineer], object]:
    return lambda e: e.announce_weather([event], {"wetness": wetness, "rain": rain})


def _incident(before: int, after: int) -> Callable[[RaceEngineer], object]:
    def run(e: RaceEngineer) -> None:
        s = replace(next(SimulatedSource().samples()), session_time=0.0, incidents=before)
        e.on_sample(s, None)
        e.set_incident_rules({"first": 20, "every": 10, "kind": "drive_through", "dq": None})
        e.on_sample(replace(s, session_time=60.0, incidents=after), None)
    return run


def _contact(kind: str, count: int, style: str) -> Callable[[RaceEngineer], object]:
    return lambda e: e.comment_contact(Verdict(kind, "", "9", "Kai Sommer", count), style)


def _pit(event: PitEvent | PitBox | PitExit) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_pit([event])


def _rejoin(role: RejoinRole | None, gap: float = 2.0, more: int = 0) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_rejoin([RejoinCar(gap, role, "Tim Keller", 6, more)])


def _gaps(**kwargs) -> Callable[[RaceEngineer], object]:
    def car(name: str, gap: float, trend: float, position: int) -> dict:
        return {"number": str(position), "name": name, "gap": gap, "laps": 0, "trend": trend, "position": position}
    status = {"race": True, "position": 5, "ahead": car("Lena Vogel", 1.2, -0.3, 4), "behind": car("Tim Keller", 2.5, 0.2, 6)}
    return lambda e: e.on_gaps(status, **kwargs)


def _stints(event: StintEvent) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_stints([event])


def _progress(event: ProgressEvent) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_progress([event], 88.3, 0)


def _neighbour_pit(side: Side) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_neighbour_pit([NeighbourPit(side, "Tim Keller")])


def _friend(kind: FriendKind, position: int | None = None) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_friends([FriendEvent(kind, 1, "Max", position)])


def _friend_lap(time: float, best: bool, position: int, gap: float | None) -> Callable[[RaceEngineer], object]:
    return lambda e: e.on_friends([FriendLap(1, "Max", time, best, position, gap, laps=0)])


def _blue_flag(e: RaceEngineer) -> None:
    e.configure(callouts=["flags"])
    e.on_flags(["blue"])


# Beispiele, formuliert vom echten Renningenieur
CALLOUTS: dict[str, Callable[[RaceEngineer], object]] = {
    "sector": lambda e: e._say(e._t["sector_faster"].format(n=2, amount=speak_amount(0.3, e.lang)), 1, "sectors"),
    "lap": lambda e: e._say(e._t["lap"].format(n=5, time=speak_lap_time(88.3, e.lang)) + " "
                            + e._t["new_best"].format(amount=speak_amount(0.2, e.lang)), 1, "laps"),
    "corner": lambda e: e._say(e._t["tip"].format(corner=e._t["corner_number"].format(n=3).capitalize(), tips=e._t["tip_step"].format(tips=e._t["tip_brake_later"].format(m=5))), 1, "corners"),
    "gear": lambda e: e._say(e._t["gear_wrong"].format(corner=e._t["corner_number"].format(n=3).capitalize(), gear=e._t["gear_3"]), 1, "corners"),
    "straight": lambda e: e._say(e._t["straight_faster"].format(where=e._t["straight_any"], v=4), 1, "corners"),
    "leader": _traffic("behind", "leader"), "lapping": _traffic("behind", "lapping"),
    "faster_class": _traffic("behind", "faster_class"), "lapped": _traffic("ahead", "lapped"),
    "slower_class": _traffic("ahead", "slower_class"),
    "pit_in_ahead": _neighbour_pit("ahead"), "pit_in_behind": _neighbour_pit("behind"),
    "ahead_off": lambda e: e.on_ahead_off(""),
    "gaps": _gaps(line=True), "close_behind": _gaps(close_behind=Gap(6, "6", "Tim Keller", 0.6, 0, None, 6)),
    "close_ahead": _gaps(close_ahead=Gap(4, "4", "Lena Vogel", 0.9, 0, None, 4)),
    "incident": _incident(3, 4), "limit": _incident(17, 18), "penalty": _incident(18, 20),
    "contact_hit_dry": _contact("hit", 1, "dry"),
    "contact_hit_strong": _contact("hit", 1, "strong"),
    "contact_again_strong": _contact("hit", 2, "strong"),
    "contact_own_dry": _contact("own", 0, "dry"),
    "contact_own_strong": _contact("own", 0, "strong"),
    "fuel": lambda e: e._fuel_callout({"laps_left": 1.8, "to_add": 4.2}),
    "pit_window": _pit(PitEvent("window")), "pit_next": _pit(PitEvent("next")), "pit_box": _pit(PitBox(litres=42, full=False, position=8)),
    "pit_box_again": _pit(PitEvent("box_again")), "pit_approach": _pit(PitEvent("approach", limit=72, metres=180)), "pit_entry_mark": _pit(PitEvent("entry_mark", metres=500)), "pit_speeding": _pit(PitEvent("speeding", limit=72)),
    "pit_stall": _pit(PitEvent("stall", metres=180)), "pit_stall_mark": _pit(PitEvent("stall_mark", metres=50)),
    "pit_repair": _pit(PitEvent("repair", seconds=40)), "pit_service": _pit(PitEvent("service", seconds=22)), "pit_soon": _pit(PitEvent("soon")),
    "pit_soon_optional": _pit(PitEvent("soon_optional")), "pit_go": _pit(PitEvent("go")), "pit_exit": _pit(PitExit(position=8, short=0)),
    "pit_limiter_off": _pit(PitEvent("limiter_off")), "pit_limiter_late": _pit(PitEvent("limiter_late", seconds=2.3)),
    "rejoin_clear": lambda e: e.on_rejoin([RejoinClear(again=False)]),
    "rejoin_again": lambda e: e.on_rejoin([RejoinClear(again=True)]),
    "rejoin_car": _rejoin(None), "rejoin_beside": _rejoin(None, 0.2, 2), "rejoin_rival": _rejoin("rival", more=1),
    "rejoin_lapping": _rejoin("lapping"), "rejoin_lapped": _rejoin("lapped"), "rejoin_class": _rejoin("class"),
    "rejoin_class_slow": _rejoin("class_slow"),
    **{f"spot_{k}": (lambda e, k=k: e.on_spotter([k])) for k in ("left", "right", "both", "left2", "clear", "still_left")},
    **{f"flag_{k}": (lambda e, k=k: e.on_flags([k]))
       for k in ("green", "yellow", "clear", "white", "checkered", "red", "debris", "black", "furled", "repair", "dq")},
    "flag_yellow_at": lambda e: e.on_flags(["yellow"], {"hazard": "stopped", "metres": 600.0}),
    "flag_hazard": lambda e: e.on_flags(["hazard"], {"hazard": "stopped", "metres": 300.0}),
    "flag_blue": _blue_flag,
    "car_water": lambda e: e.on_damage([DamageEvent("water", 124.0)]),
    "car_oil": lambda e: e.on_damage([DamageEvent("oil", 142.0)]),
    **{f"car_{k}": (lambda e, k=k: e.on_damage([DamageEvent(k)])) for k in ("repair", "repair_opt", "oil_pressure", "fuel_pressure")},
    "prog_minutes": _progress(Remaining("minutes", 10)), "prog_laps": _progress(Remaining("laps", 3)), "prog_half": _progress(HalfTime(minutes=15)),
    "prog_gained": _progress(PlaceChange("gained", 1, 5)), "prog_lost": _progress(PlaceChange("lost", 2, 7)),
    "prog_summary": _progress(RaceSummary(position=5, gained=3)),
    "st_plan": _stints(StintEvent("plan", "Tim Keller", minutes=60, count=3)), "st_soon": _stints(StintEvent("soon", "Tim Keller", laps=3)),
    "st_box": _stints(StintEvent("box", "Tim Keller", laps=1)), "st_late": _stints(StintEvent("late", "Tim Keller")),
    "st_stop": _stints(StintEvent("box", laps=1)), "st_heads_up": _stints(StintEvent("heads_up", minutes=10)), "st_ready": _stints(StintEvent("ready")),
    **{f"se_{k}": (lambda e, k=k: e.on_session_end(k)) for k in ("training", "qualifying", "race")},
    "se_left_training": lambda e: e.on_time_left(SessionTimeLeft("training", 10)),
    "se_left_qualifying": lambda e: e.on_time_left(SessionTimeLeft("qualifying", 5)),
    "tm_box": lambda e: e.on_team("Timmi", "", "box", True), "tm_push": lambda e: e.on_team("Timmi", "", "push", True),
    "as_mismatch": lambda e: e.announce_preset("GT3", "F1"),
    "as_needed": lambda e: e.announce_preset("GT3", ""),
    "dc_joined": lambda e: e.on_discord([DiscordEvent("joined", "Max")]),
    "dc_left": lambda e: e.on_discord([DiscordEvent("left", "Max")]),
    "fr_best": lambda e: e.announce_friend_times([("Max", 87.9), ("Eva", 88.4)], own=88.1),
    "fr_here": _friend("here"), "fr_lap": _friend_lap(88.7, False, 4, 3.2),
    "fr_lap_best": _friend_lap(87.9, True, 3, None),
    "fr_pit_in": _friend("pit_in"), "fr_pit_out": _friend("pit_out"), "fr_off": _friend("off"), "fr_gone": _friend("gone"),
    "fr_back": _friend("back"), "fr_up": _friend("up", position=3), "fr_down": _friend("down", position=6),
    "wrong_dry": _weather("wrong_dry", 4, 0.4), "wrong_wet": _weather("wrong_wet", 1, 0.0),
    "rain_start": _weather("rain_start", 1, 0.3), "rain_stop": _weather("rain_stop", 4, 0.0),
    **{f"start_{k}": (lambda e, k=k, n=n, st=st: e.on_start([StartEvent(k, n, st, 85)])) for k, n, st in (
        ("seconds", 60, True), ("ready", 0, True), ("formation", 0, False), ("pace_car", 0, False), ("soon", 0, False), ("pace_out", 0, False), ("pace_speed", 0, False))},
    **{f"su_{n}": (lambda e, h=h, tip=tip: e.on_setup_news(SetupNews(h, tip))) for n, h, tip in (
        ("tip", None, "front_arb-"), ("better", "better", None), ("same", "same", "rear_arb+"), ("worse", "worse", "wing-"), ("mixed", "mixed", None), ("unclear", "unclear", None))},
    "briefing": lambda e: e.announce_briefing({"grid_position": 5, "field_size": 12, "grid_ahead": {"name": "Max Keller"}, "grid_behind": {"name": "Ana Sommer"},
                                              "fuel_level": 30.0, "fuel_laps": 12, "quali_fuel": True, "laps_total": 14, "to_add": 7,
                                              "weather": {"event": "ok_dry", "wetness": 1, "rain": 0.0},
                                              "brake_bias": 54.5, "tc": 3, "abs": 2, "track_temp": 31, "air_temp": 19}),
}

# Ansageart aus den Einstellungen -> ihre Beispiele; bei "contact" kommt der Ton dazu
KINDS = {
    "sectors": ("sector",), "laps": ("lap",), "corners": ("corner", "gear", "straight"), "fuel": ("fuel",),
    "incidents": ("incident", "limit", "penalty"), "contact": ("contact_hit", "contact_own"), "gaps": ("gaps", "close_ahead", "close_behind", "pit_in_ahead", "pit_in_behind", "ahead_off"),
    "traffic": ("leader", "lapping", "faster_class", "lapped", "slower_class"),
    "pit": ("pit_window", "pit_next", "pit_box", "pit_entry_mark", "pit_approach", "pit_speeding", "pit_stall", "pit_repair", "pit_service", "pit_soon", "pit_go", "pit_limiter_off", "pit_limiter_late", "pit_exit"),
    "rejoin": ("rejoin_clear", "rejoin_car", "rejoin_rival", "rejoin_lapping", "rejoin_lapped", "rejoin_class", "rejoin_again"),
    "briefing": ("briefing",), "weather": ("rain_start", "wrong_dry", "rain_stop", "wrong_wet"),
    "spotter": ("spot_left", "spot_right", "spot_both", "spot_still_left", "spot_clear"),
    "flags": ("flag_green", "flag_yellow_at", "flag_hazard", "flag_yellow", "flag_clear", "flag_blue", "flag_debris", "flag_black", "flag_white", "flag_checkered"),
    "damage": ("car_repair", "car_water", "car_oil", "car_oil_pressure"),
    "progress": ("prog_minutes", "prog_laps", "prog_half", "prog_gained", "prog_lost", "prog_summary"),
    "discord": ("dc_joined", "dc_left"), "asetek": ("as_mismatch", "as_needed"),
    "start": ("start_seconds", "start_ready", "start_formation", "start_pace_out", "start_pace_speed", "start_pace_car", "start_soon"),
    "stints": ("st_plan", "st_soon", "st_box", "st_late", "st_heads_up", "st_ready"),
    "team": ("tm_box", "tm_push"),
    "setup": ("su_tip", "su_better", "su_same", "su_worse", "su_mixed", "su_unclear"),
    "session": ("se_left_training", "se_left_qualifying", "se_training", "se_qualifying", "se_race"),
    "friends": ("fr_lap", "fr_lap_best", "fr_best", "fr_here", "fr_pit_in", "fr_pit_out", "fr_off", "fr_gone", "fr_back", "fr_up", "fr_down"),
}


def sample_text(name: str, settings: dict) -> str:
    """Wortlaut eines Beispiels aus CALLOUTS, in Sprache und Stil der Einstellungen."""
    v, said = settings["voice"], []
    engineer = RaceEngineer(CallbackSpeaker(lambda t, _: said.append(t)), lang=v["lang"], callouts=ALL_CALLOUTS)
    engineer.configure(varied=v["varied"], driver=v["driver"], contact_texts=settings["engineer"]["contact_texts"],
                       briefing_parts=settings["briefing"])
    CALLOUTS[name](engineer)
    return " ".join(said)


def sample_tone(name: str) -> dict[str, Any]:
    """So klingt ein Beispiel; als Argumente für voice_test() und Speaker.say()."""
    mood = {"prog_gained": "happy", "prog_lost": "sad"}.get(name)
    return {"upset": True} if name.endswith("_strong") else {"mood": mood} if mood else {}


def kind_sample(kind: str, step: int, settings: dict) -> tuple[str, dict[str, Any]]:
    """Beispiel Nummer step (reihum) einer Ansageart und sein Klang."""
    name = KINDS[kind][step % len(KINDS[kind])]
    if kind == "contact":
        name += "_" + settings["engineer"]["contact_comments"]
    return sample_text(name, settings), sample_tone(name)
