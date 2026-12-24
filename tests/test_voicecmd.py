"""Sprachbefehle: Zuordnung der Wendungen, ohne Mikrofon."""

import pytest

from myraceengineer import voicecmd
from myraceengineer.buttons import ACTIONS


def test_every_phrase_finds_its_action():
    for lang, phrases in voicecmd.PHRASES.items():
        assert {"fuel_status", "position", "last_lap", "time_left"} <= set(phrases)
        for action, words in phrases.items():
            assert all(voicecmd.parse(w, lang, phrases) == action for w in words)
    everything = voicecmd.PHRASES["de"]
    assert voicecmd.parse("bitte nicht tanken", "de", everything) == "pit_no_fuel"
    assert voicecmd.parse("bitte nicht tanken", "de", {"pit_fuel"}) is None  # nie das Gegenteil ausführen
    assert voicecmd.parse("[unk]", "de", everything) is None


@pytest.mark.parametrize(("features", "answers"), [
    ({"voice_commands": True}, ["Du bist auf Platz 4."]),
    ({"voice_commands": True, "queries": False}, ["Nicht verstanden."]),
    ({"voice_commands": False}, []),
])
def test_spoken_query(buttons_live, features, answers):
    session, controller, store, said = buttons_live
    assert "talk_on" in ACTIONS
    session.gaps.class_position = 4
    store.update({"features": features})

    class Listener:
        def listen(self, lang, on_text):
            on_text("welcher platz")

    controller.listener = Listener()
    controller.on_button("talk_on")
    assert said == answers


def test_missing_model_is_explained(tmp_path):
    assert voicecmd.Listener(tmp_path, lambda: "").problem("de")
