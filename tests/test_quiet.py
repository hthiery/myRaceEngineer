"""Funkstille auf Knopfdruck."""

import threading
import time

from myraceengineer.callouts.base import PRIO_LAP, PRIO_PIT, PRIO_SPOTTER
from myraceengineer.engineer import ALL_CALLOUTS, RaceEngineer
from myraceengineer.voice.speaker import CallbackSpeaker, _Item, _QueueSpeaker


def engineer(lang="de"):
    said = []
    return RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts=ALL_CALLOUTS), said


def test_only_what_matters_remains():
    eng, said = engineer()
    assert eng.toggle_quiet() == "Funkstille."
    for kind in ("lap", "sector", "gap", "corner", "result", "fuel", "incident", "progress", "weather", "friends", "discord", "asetek", "info",
                 "briefing", "laps"):
        eng._say(kind, 1, kind)
    for kind in ("spotter", "flags", "damage", "pit", "rejoin"):
        eng._say(kind, 1, kind)
    assert said == ["Funkstille.", "spotter", "flags", "damage", "pit", "rejoin"]
    assert [h["text"] for h in eng.history] == said  # auch die Liste im Dashboard zeigt nur Gesprochenes
    said.clear()
    assert eng.toggle_quiet() == "Ich bin wieder da."
    eng._say("Runde", 1, "lap")
    assert said == ["Ich bin wieder da.", "Runde"]
    assert engineer("en")[0].toggle_quiet() == "Radio silence."


def test_answers_still_come():
    eng, said = engineer()
    eng.toggle_quiet()
    said.clear()
    answers = [eng.ask_neighbour("ahead", None, None), eng.ask_neighbour("behind", None, None), eng.ask_next_corner()]
    assert said == answers and all(answers)


def test_shown_before_telemetry_arrives(tmp_path):
    from myraceengineer.garage61 import Garage61Service
    from myraceengineer.runtime import Runtime
    from myraceengineer.settings import SettingsStore
    from myraceengineer.telemetry.simulated import SimulatedSource
    from myraceengineer.voice.speaker import NullSpeaker

    rt = Runtime(SettingsStore(None), lambda v: NullSpeaker(), Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices", record=False)
    source = SimulatedSource(laps=1, seed=1)
    source.connect()
    try:
        assert not rt.snapshot().get("quiet")
        rt.begin(source)
        rt.press_button("quiet")
        state = rt.snapshot()
        assert state["quiet"] is True and not state["connected"]  # in der Box; die Seite richtet sich nur nach "quiet"
    finally:
        rt.close()


def test_waiting_callouts_are_dropped():
    said, busy, go = [], threading.Event(), threading.Event()

    class Slow(_QueueSpeaker):
        def _speak(self, text):
            said.append(text)
            busy.set()
            go.wait(5)

        def close(self):
            self._closed = True
            self._queue.put(_Item((0, 0), "", time.monotonic()))  # weckt den Thread

    speaker = Slow()
    eng = RaceEngineer(speaker, callouts=ALL_CALLOUTS)
    try:
        eng._say("läuft schon", PRIO_LAP, "lap")
        assert busy.wait(5)
        eng._say("Rundenzeit", PRIO_LAP, "lap")
        eng._say("Auto links", PRIO_SPOTTER, "spotter")
        eng._say("Einfahrt", PRIO_PIT, "pit")
        eng.toggle_quiet()
        eng.toggle_quiet()
        eng._say("neue Runde", PRIO_LAP, "lap")
        go.set()
        assert speaker.wait_idle(5)
        assert said == ["läuft schon", "Auto links", "Einfahrt", "Funkstille.", "Ich bin wieder da.", "neue Runde"]
    finally:
        speaker.close()


def test_button_state_and_new_session(tmp_path):
    from myraceengineer.garage61 import Garage61Service
    from myraceengineer.runtime import Runtime
    from myraceengineer.settings import SettingsStore

    said = []
    rt = Runtime(SettingsStore(None), lambda v: CallbackSpeaker(lambda text, prio: said.append(text)), Garage61Service(lambda: ""),
                 tmp_path / "sessions", tmp_path / "voices")

    def running():
        end = time.monotonic() + 10
        while (rt.controller is None or not rt.snapshot().get("connected")) and time.monotonic() < end:
            time.sleep(0.02)
        return rt.snapshot()

    try:
        assert rt.press_button("quiet") is None  # keine Session
        rt.demo.start(None)
        assert running()["quiet"] is False
        assert rt.press_button("quiet") == "Funkstille." and rt.snapshot()["quiet"] is True
        rt.store.update({"mode": {"active": "training"}})
        assert rt.snapshot()["quiet"] is True  # ein Moduswechsel beendet sie nicht
        rt.demo.stop()
        rt.demo.start(None)
        assert running()["quiet"] is False
    finally:
        rt.close()
