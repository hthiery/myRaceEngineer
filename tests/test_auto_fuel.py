"""Automatisch nachtanken beim Einfahren in die Box."""

from dataclasses import replace

import pytest


@pytest.mark.parametrize(("on", "race", "sent"), [(True, True, [("fuel", 13)]), (False, True, []), (True, False, [])])
def test_sets_fuel_once_when_entering_the_pits(buttons_live, on, race, sent):
    session, controller, store, said = buttons_live
    controller.start()
    store.update({"features": {"auto_fuel": on}})
    orders = []
    session.pit_command = lambda name, value: orders.append((name, value)) or True
    session.fuel.status = lambda s: {"level": 5.0, "to_add": 12.2, "laps_left": 2.0}
    session.gaps.race = race
    session.pit.update = lambda *args: []  # nur das Tanken prüfen
    for on_pit_road in (False, True, True):
        session._last = replace(session._last, on_pit_road=on_pit_road)
        session.update_pit({"tank": 100.0})
    assert orders == sent
    assert ("13 Liter nachtanken." in said) == bool(sent)
