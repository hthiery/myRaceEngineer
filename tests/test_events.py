"""Jede Art eines Ereignisses hat ihren Text, und falsche Angaben fallen sofort auf."""

from __future__ import annotations

from typing import get_args

import pytest

from myraceengineer import events
from myraceengineer.phrases import TEXT
from myraceengineer.watchers.damage import WARNINGS


@pytest.mark.parametrize("prefix, kinds", [
    ("pit_", events.PitKind), ("car_", events.DamageKind), ("fr_", events.FriendKind)])
def test_every_kind_has_a_text(prefix, kinds):
    for lang, texts in TEXT.items():
        assert not [k for k in get_args(kinds) if prefix + k not in texts], lang


def test_every_warning_is_a_damage_kind():
    assert {kind for kind, *_ in WARNINGS} == set(get_args(events.DamageKind))


def test_missing_and_unknown_values_are_refused():
    with pytest.raises(TypeError):
        events.PitBox(litres=42, full=False)
    with pytest.raises(TypeError):
        events.PitEvent("stall", meters=50)
    with pytest.raises(AttributeError):
        events.PitEvent("stall", metres=50).metres = 60
