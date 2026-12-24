"""Ansage, wenn Vorder- oder Hintermann an die Box geht."""

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.gaps import CarState
from myraceengineer.live import LiveSession
from myraceengineer.voice.speaker import CallbackSpeaker


def _cars(ahead_in, me_in=False):
    # wie in der Demo: der Vordermann hat dieselbe Startnummer wie du
    return [CarState(idx=0, number="7", name="Ich Selbst", lap=3, pct=0.5, on_pit_road=me_in),
            CarState(idx=1, number="7", name="Max Muster", lap=3, pct=0.52, on_pit_road=ahead_in)]


@pytest.mark.parametrize(("on", "expected"), [(True, ["Muster vor dir geht an die Box."]), (False, [])])
def test_neighbour_enters_the_pits_once(on, expected):
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)))
    engineer.configure(callouts=["pit"], varied=False)
    session = LiveSession(engineer=engineer)
    session.neighbour_pit, session.gaps.race = on, True
    session.gaps.status = lambda: {"ahead": {"number": "7"}, "behind": None}
    for cars in (_cars(False), _cars(False, me_in=True), _cars(True), _cars(True)):
        session._watch_neighbour_pits(cars, 0)
    assert said == expected
