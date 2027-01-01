"""Ablauf vor dem Rennstart: Restzeit, stehender und fliegender Start."""

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.events import StartEvent
from myraceengineer.live import LiveSession
from myraceengineer.settings import DEFAULTS, SettingsError, validate
from myraceengineer.telemetry.iracing import IRacingSource
from myraceengineer.voice.speaker import CallbackSpeaker, _QueueSpeaker, _split
from myraceengineer.watchers.start import CAUTION, GREEN_HELD, PaceCarWatcher, StartWatcher, grid_remain

CFG = DEFAULTS["start"]


def raw(state, remain=None, standing=True, **kw):
    return {"session_type": "Race", "state": state, "grid_remain": remain, "standing_start": standing, "flags": 0, "pace_car": None, **kw}


def run(steps, cfg=CFG):
    w = StartWatcher()
    return [(e.kind, e.seconds) if e.seconds else e.kind for step in steps for e in w.update(step, cfg)], w


def test_standing_start():
    said, w = run([raw(1, 67.1 - i) for i in range(68)] + [raw(2)] * 9)
    assert said == [("seconds", 60), ("seconds", 30), "ready"] and w.view == {"phase": "ready", "seconds": None, "standing": True}
    assert w.update(raw(4), CFG) == [] and w.view is None


def test_rolling_start():
    steps = [raw(1, 31.0, False), raw(1, 30.0, False), raw(2, None, False), raw(2, None, False), raw(3, None, False, pace_car="pits"),
             raw(3, None, False, pace_car="track"), raw(3, None, False, pace_car="pits"), raw(3, None, False, pace_car="pits"),
             raw(3, None, False, flags=GREEN_HELD), raw(3, None, False, flags=GREEN_HELD)]
    said, w = run(steps)
    assert said == [("seconds", 30), "formation", "soon"] and w.view["phase"] == "soon"
    assert run(steps, {**CFG, "seconds": [], "ready": False})[0] == ["formation"]


def drive(parts, cfg=CFG, state=4, length=4000.0, pct=0.9):
    """Safety-Car: parts = (Sekunden, "track" oder "pits", km/h, Flaggen); liefert (Sekunde, Ansage)."""
    w, now, said = PaceCarWatcher(), 100.0, []
    for seconds, where, kmh, flags in parts:
        for _ in range(seconds):
            now, pct = now + 1.0, (pct + kmh / 3.6 / (length or 4000.0)) % 1.0
            said += [(now - 100, e.kmh or e.kind) for e in w.update(raw(state, time=now, pace_car=where, pace_pct=pct, flags=flags), length, cfg)]
    return said


def test_safety_car_under_yellow():
    parts = [(5, "pits", 0, 0), (3, "pits", 0, CAUTION), (5, "track", 40, CAUTION), (60, "track", 92, CAUTION), (20, "pits", 60, CAUTION), (30, "pits", 0, 0)]
    said = drive(parts)
    assert [x for _, x in said] == ["pace_out", 90, "pace_car"] and said[0][0] == 9 and said[1][0] < 35 and said[2][0] == 74  # über die Linie hinweg
    assert drive(parts * 2)[3:] == [(t + 123, x) for t, x in said]  # beim nächsten Gelb wieder alles
    for option, gone in (("pace_out", 0), ("pace_speed", 1), ("pace_car", 2)):
        assert drive(parts, {**CFG, option: False}) == [x for i, x in enumerate(said) if i != gone]


def test_safety_car_changes_its_speed():
    said = [x for _, x in drive([(40, "track", 90, CAUTION), (40, "track", 100, CAUTION), (40, "track", 60, CAUTION)])]
    assert said[:2] == ["pace_out", 90] and len(said) == 3 and said[2] in (60, 65)  # Mittel über 10 s
    curves = [(4, "track", kmh, CAUTION) for kmh in (95, 80, 90, 85, 100, 75) * 6]
    said = [x for _, x in drive(curves)]  # im Mittel 87,5; das Auf und Ab in den Kurven ist keine Änderung
    assert said in (["pace_out", 85], ["pace_out", 90])


def test_safety_car_in_the_formation_lap():
    assert [x for _, x in drive([(3, "pits", 0, 0), (40, "track", 80, 0), (5, "pits", 60, 0)], state=3)] == [80, "pace_car"]


def test_no_safety_car_talk_without_reason():
    assert drive([(30, "track", 90, 0), (30, None, 0, 0)]) == []  # nach Grün noch auf dem Weg
    assert drive([(30, "pits", 0, CAUTION)]) == []
    assert [x for _, x in drive([(40, "track", 90, CAUTION)], length=None)] == ["pace_out"]  # Streckenlänge unbekannt
    assert drive([(30, "track", 90, CAUTION)], state=5) == []
    w = PaceCarWatcher()
    assert w.update(None, 4000.0, CFG) == [] and w.update({**raw(4, pace_car="track", flags=CAUTION), "session_type": "Practice"}, 4000.0, CFG) == []
    assert [e.kind for e in w.update(raw(4, pace_car="track", flags=CAUTION), 4000.0, CFG)] == ["pace_out"]  # Zeit und Position fehlen


def test_who_joins_late_hears_only_what_is_ahead():
    assert run([raw(1, 45.0), raw(1, 44.0)])[0] == []
    assert run([raw(1, 62.0), raw(1, 50.0)])[0] == []  # Sprung: 60 stimmt nicht mehr
    assert run([raw(4), raw(4)])[0] == []
    assert run([{**raw(1, 61.0 - i), "session_type": "Practice"} for i in range(5)])[0] == []


def test_two_races_in_one_session():
    race = [raw(1, 31.0), raw(1, 30.0), raw(2), raw(4)]
    assert run(race * 2)[0] == [("seconds", 30), "ready"] * 2


def test_grid_remain():
    assert grid_remain(1, 67.1, 51.9) == 67.1 and grid_remain(2, -1.0, 115.4) is None and grid_remain(4, 800.0, 300.0) is None
    # Rennen über Runden: 604800 s heißt unbegrenzt; 60 oder 120 s Aufstellung
    assert grid_remain(1, 604800.0, 40.0) is None and grid_remain(1, 604800.0, 90.0) == 30.0 and grid_remain(1, None, 125.0) is None


def test_words_in_both_languages():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda t, p: said.append(t)), callouts={"start"})
    events = [StartEvent("seconds", 60), StartEvent("seconds", 30, False), StartEvent("ready"), StartEvent("pace_car"), StartEvent("soon"), StartEvent("pace_out"), StartEvent("pace_speed", kmh=85)]
    eng.on_start(events)
    assert said == ["Noch 60 Sekunden bis zum Start.", "Noch 30 Sekunden bis zur Einführungsrunde.", "Mach dich bereit, gleich geht es los!",
                    "Das Safety-Car fährt in die Box.", "Mach dich bereit, gleich kommt Grün!",
                    "Das Safety-Car ist auf der Strecke.", "Das Safety-Car fährt etwa 85 km/h."]
    eng.configure(lang="en")
    eng.on_start(events[:1])
    assert said[-1] == "60 seconds to the start."
    eng.configure(callouts={"laps"})
    eng.on_start(events)
    assert len(said) == 8


def test_shown_only_when_wanted_and_not_after_leaving_the_car():
    live = LiveSession()
    live.update_car_state(raw(1, 42.0))
    assert live.snapshot()["start"] == {"phase": "grid", "seconds": 42.0, "standing": True}
    live.watch_cfg = {**live.watch_cfg, "start": {**CFG, "display": False}}
    assert live.snapshot()["start"] is None
    live.watch_cfg = {**live.watch_cfg, "start": CFG}
    live.update_remaining(40.0, None)
    assert live.snapshot()["start"] is None


def test_settings():
    assert validate({"start": {"seconds": [30, 90, 30]}})["start"]["seconds"] == [90, 30]
    for bad in ({"seconds": [0]}, {"seconds": "30"}, {"ready": 1}, {"seconds": [5, 6, 7, 8, 9, 10, 11]}):
        with pytest.raises(SettingsError):
            validate({"start": bad})


@pytest.mark.parametrize("surface, pit, expected", [(3, False, "track"), (3, True, "pits"), (2, False, "pits"), (1, True, "pits"), (-1, False, None)])
def test_pace_car_of_iracing(surface, pit, expected):
    source = IRacingSource.__new__(IRacingSource)
    source._ir = {"CarIdxTrackSurface": [surface, 3], "CarIdxOnPitRoad": [pit, False], "WeekendInfo": {"WeekendOptions": {"StandingStart": 0}}}
    assert source._pace_car({"Drivers": [{"CarIdx": 0, "CarIsPaceCar": 1}, {"CarIdx": 1}]}) == expected
    assert source._pace_car({"Drivers": [{"CarIdx": 1}]}) is None
    assert source._standing_start() is False


def test_position_of_the_pace_car_of_iracing():
    source = IRacingSource.__new__(IRacingSource)
    source._ir = {"CarIdxLapDistPct": [0.25, -1.0]}
    drivers = [{"CarIdx": 0, "CarIsPaceCar": 1}, {"CarIdx": 1}]
    assert source._pace_pct({"Drivers": drivers}) == 0.25 and source._pace_pct({"Drivers": drivers[1:]}) is None
    assert source._pace_pct({"Drivers": [{"CarIdx": 1, "CarIsPaceCar": 1}]}) is None  # nicht zu sehen


def test_countdown_gets_between_the_sentences_of_the_briefing():
    text = ("Strecke trocken, Trockenreifen sind die richtige Wahl. Startplatz 5 von 12. Getankt 45,0 Liter, reicht für etwa 26 Runden. "
            "Rennen 15 Minuten, etwa 9 Runden. Viel Erfolg!")
    assert " ".join(_split(text)) == text and len(_split(text)) >= 3
    spoken = []

    class Slow(_QueueSpeaker):
        def _speak(self, part):
            spoken.append(part)
            if len(spoken) == 1:
                self.say("Noch 30 Sekunden bis zum Start.", 5, ttl=5)

    speaker = Slow()
    speaker.say(text, 3, breaks=True)
    assert speaker.wait_idle(5)
    speaker._closed = True
    assert spoken[1] == "Noch 30 Sekunden bis zum Start." and " ".join(spoken[:1] + spoken[2:]) == text
