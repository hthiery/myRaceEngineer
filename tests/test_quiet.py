"""Funkstille per Knopf."""


def test_only_important_callouts_remain(buttons_live):
    session, controller, _, said = buttons_live
    controller.on_button("quiet")
    session.engineer._say("Unwichtig", 1, "laps")
    session.engineer._say("Auto links", 1, "spotter")
    controller.on_button("quiet")
    session.engineer._say("Runde", 1, "laps")
    assert said == ["Funkstille.", "Auto links", "Ich bin wieder da.", "Runde"]


def test_switching_the_feature_off_ends_it(buttons_live):
    session, controller, store, _ = buttons_live
    controller.start()
    controller.on_button("quiet")
    assert session.engineer.quiet
    store.update({"features": {"quiet": False}})
    assert not session.engineer.quiet
