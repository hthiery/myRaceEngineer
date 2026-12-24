"""Boxenbefehle per Knopf (commands.PIT)."""

from myraceengineer import commands
from myraceengineer.telemetry.simulated import SimulatedSource


def test_only_in_the_car(buttons_live):
    _, controller, _, _ = buttons_live
    assert controller.on_button("pit_tyres") == "Das geht nur, wenn du im Auto sitzt."


def test_orders_reach_the_source(buttons_live):
    session, controller, _, said = buttons_live
    source = SimulatedSource(laps=1, realtime=False, seed=1)
    session.pit_command = source.pit_command
    for action in (*commands.PIT, "pit_fuel"):
        assert controller.on_button(action) == said[-1]
    assert [name for name, _ in source.pit_commands] == ["lf", "rf", "lr", "rr", "clear_tires", "clear_fuel", "fr", "ws", "clear", "fuel"]


def test_refuel_with_enough_fuel_adds_none(buttons_live):
    session, controller, _, said = buttons_live
    source = SimulatedSource(laps=1, realtime=False, seed=1)
    session.pit_command = source.pit_command
    session.fuel.status = lambda s: {"level": 40.0, "to_add": 0.0, "laps_left": 10.0}
    controller.on_button("pit_fuel")
    assert source.pit_commands == [("clear_fuel", 0)]  # nicht ("fuel", 0): das wäre die alte Menge
    assert said == ["Der Sprit reicht bis ins Ziel, kein Nachtanken."]


def test_fuel_litres():
    assert commands.fuel_litres({"to_add": 12.2, "level": 5.0}, 100.0) == 13
    assert commands.fuel_litres({"to_add": None, "level": 40.0}, 100.0) == 60
    assert commands.fuel_litres(None, None) == 0
