"""Abfragen per Knopf (commands.py)."""

from myraceengineer import commands
from myraceengineer.settings import DEFAULTS


def test_every_action_has_a_switch():
    assert set(commands.ACTIONS.values()) <= set(DEFAULTS["features"])


def test_queries(buttons_live):
    session, controller, store, said = buttons_live
    session.gaps.class_position = 4
    assert controller.on_button("position") == "Du bist auf Platz 4."
    assert controller.on_button("last_lap") == "Dazu habe ich noch nichts."
    session.fuel.status = lambda s: {"level": 20.0, "laps_left": 6.5, "to_add": 3.2}
    assert controller.on_button("fuel_status") == "20,0 Liter im Tank. Reicht für 6,5 Runden. Bis ins Ziel fehlen 4 Liter."
    assert len(said) == 3


def test_switched_off_a_button_does_nothing(buttons_live):
    _, controller, store, said = buttons_live
    for action, feature in commands.ACTIONS.items():
        store.update({"features": {feature: False}})
        assert controller.on_button(action) == ""
    assert said == []
