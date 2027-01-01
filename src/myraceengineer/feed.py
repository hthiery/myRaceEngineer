"""Verarbeitungsschleife Telemetrie -> LiveSession/LiveController; für echte Sessions und die Demo."""

from __future__ import annotations

import time
from collections.abc import Iterator

from myraceengineer.controller import LiveController
from myraceengineer.engineer import RaceEngineer
from myraceengineer.laps import Lap
from myraceengineer.live import LiveSession
from myraceengineer.settings import callouts_for
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.voice.speaker import NullSpeaker


def make_engineer(settings: dict, info: SessionInfo) -> RaceEngineer:
    """Ingenieur nach den Einstellungen; die Stimme setzt später der LiveController."""
    return RaceEngineer(
        NullSpeaker(),
        lang=settings["voice"]["lang"],
        sectors=settings["engineer"]["sectors"],
        callouts=frozenset(callouts_for("training", settings)),
        track_length_m=info.track_length_m,
        track=info.track,
        track_name=info.track_name,
        min_corner_loss=settings["engineer"]["min_corner_loss"],
        corner_timing=settings["engineer"]["corner_timing"],
        corner_tips=settings["engineer"]["corner_tips"],
    )


ENTER_S = 3.0  # s ohne Messpunkt: der Fahrer war nicht im Auto


def feed(source, session: LiveSession, controller: LiveController) -> Iterator[tuple[TelemetrySample, Lap | None]]:
    """Alle Samples der Quelle verarbeiten; liefert je Sample auch die gerade beendete Runde (oder None)."""
    session_type_fn = getattr(source, "current_session_type", None)
    cars_fn = getattr(source, "cars", None)
    briefing_fn = getattr(source, "briefing_info", None)
    setup_fn = getattr(source, "setup_info", None)
    tyre_fn = getattr(source, "tyre_info", None)
    pit_fn = getattr(source, "pit_info", None)
    track_fn = getattr(source, "track_info", None)
    session.order_tyres, session.order_fuel = getattr(source, "order_tyres", None), getattr(source, "order_fuel", None)
    session.order_extra = getattr(source, "order_extra", None)
    if hasattr(source, "rivals"):
        source.rivals = session.rivals
    if hasattr(source, "idle") and briefing_fn is not None:
        def idle() -> None:
            controller.on_garage(briefing_fn(), cars_fn() if cars_fn is not None else None)
            if setup_fn is not None:
                session.see_setup(setup_fn())

        source.idle = idle
    last_session_check = time.monotonic()
    last_cars = last_briefing = last_setup = last_pit = last_track = -1e9
    last_sample = float("-inf")
    for s in source.samples():
        now = time.monotonic()
        if now - last_sample > ENTER_S:
            controller.on_enter_car()
        last_sample = now
        finished = session.process(s)
        if cars_fn is not None and abs(s.session_time - last_cars) >= 0.25:  # 4× pro Sekunde reicht
            last_cars = s.session_time
            cars = cars_fn()
            if cars is not None:
                session.update_cars(*cars)
        if pit_fn is not None and abs(s.session_time - last_pit) >= 0.2:  # das Tempolimit braucht schnelle Antworten
            last_pit = s.session_time
            session.update_pit(pit_fn())
        if track_fn is not None and abs(s.session_time - last_track) >= 0.1:  # der Spotter muss schnell sein
            last_track = s.session_time
            session.update_track(track_fn())
        if briefing_fn is not None and abs(s.session_time - last_briefing) >= 1.0:
            last_briefing = s.session_time
            info = briefing_fn()
            controller.on_briefing_info(info)
            session.update_car_state(info)
        if setup_fn is not None and abs(s.session_time - last_setup) >= 1.0:
            last_setup = s.session_time
            session.update_setup(setup_fn(), tyre_fn() if tyre_fn is not None and s.on_pit_road else None)
        if session_type_fn is not None and time.monotonic() - last_session_check >= 2.0:
            last_session_check = time.monotonic()
            controller.set_session_type(session_type_fn())
            controller.learn_friends()
        yield s, finished
