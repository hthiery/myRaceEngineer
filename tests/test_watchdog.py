"""Wächter mit echten Prozessen, Selbstprüfung der Anwendung und Hinweis nach dem Neustart."""

import os
import signal
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from myraceengineer import app as app_module
from myraceengineer.app import App
from myraceengineer.devtools import DevError
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, _QueueSpeaker
from myraceengineer.watchdog import ENV, Supervisor

CHILD = """
import os, sys, time, threading
from myraceengineer import watchdog
from myraceengineer.watchdog import Health
Health.INTERVAL = 0.05
reason = os.environ["MRE_WATCHDOG"]
print("Start", reason, sys.argv[1:], flush=True)
done = threading.Event()
state = {"problem": None}
h = Health(lambda: state["problem"], lambda: None, done.set)
"""


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def supervise(tmp_path, monkeypatch):
    monkeypatch.setattr(Supervisor, "POLL", 0.05)
    monkeypatch.setattr(Supervisor, "BEAT_TIMEOUT", 0.6)
    monkeypatch.setattr(Supervisor, "QUIT_TIMEOUT", 1.0)

    def make(code):
        log = tmp_path / "data" / "app.log"
        s = Supervisor(lambda restarted: [sys.executable, "-c", CHILD + code, *(["leise"] if restarted else [])], log)
        return s, lambda: log.read_text(encoding="utf-8")
    return make


FINE = "h.stop(True)\n"


def test_crash_is_logged_and_restarted(supervise):
    s, log = supervise("h.start()\nif reason == 'first': raise ValueError('kaputt')\n" + FINE)
    assert s.run() == 0
    text = log()
    assert "ValueError: kaputt" in text and "ist abgestürzt (Code 1). Neustart 1" in text
    assert "Start first []" in text and "Start crash ['leise']" in text
    assert "\0" not in text and "beat" not in text


def test_silent_process_is_killed_and_restarted(supervise):
    s, log = supervise("h.start()\nif reason == 'first':\n    h.silent = True\n    time.sleep(60)\n" + FINE)
    assert s.run() == 0
    assert "Kein Lebenszeichen" in log() and "hängt. Neustart 1" in log() and "Start hang" in log()
    if os.name == "posix":
        assert "most recent call first" in log()  # wo sie hing


def test_failed_self_check_restarts(supervise):
    s, log = supervise("h.start()\nif reason == 'first':\n    state['problem'] = 'Telemetrie steht'\n    time.sleep(60)\n" + FINE)
    assert s.run() == 0
    assert "Selbstprüfung: Telemetrie steht" in log() and "Start hang" in log()
    assert "most recent call first" in log()


def test_no_restart_when_the_start_fails_or_after_quitting(supervise):
    s, log = supervise("sys.exit(3)")
    assert s.run() == 3 and log().count("Start first") == 1 and "Start fehlgeschlagen" in log()
    s, log = supervise("h.start()\nh.stop(True)\nthreading.Thread(target=time.sleep, args=(60,)).start()")
    began = time.monotonic()
    assert s.run() == 0 and time.monotonic() - began < 5  # hängt beim Beenden: abbrechen, nicht neu starten
    assert "Neustart" not in log()


def test_gives_up_after_repeated_crashes(supervise, monkeypatch):
    monkeypatch.setattr(Supervisor, "MAX_RESTARTS", 1)
    s, log = supervise("h.start()\nos._exit(4)")
    assert s.run() == 4
    assert log().count("Start ") == 2 and "ich gebe auf" in log()


def test_stopping_the_supervisor_ends_the_application(supervise):
    s, log = supervise("h.start()\ndone.wait(30)\nprint('aufgeräumt', flush=True)\nh.stop(True)")
    t = threading.Thread(target=lambda: result.append(s.run()))
    result = []
    t.start()
    assert wait_for(lambda: s._beaten)
    s.stop()
    t.join(5)
    assert result == [0] and "aufgeräumt" in log()


@pytest.mark.skipif(os.name != "posix", reason="Signale")
def test_killed_supervisor_takes_the_application_along(tmp_path):
    import subprocess

    code = CHILD + "h.start()\nopen(sys.argv[1], 'w').write(str(os.getpid()))\ndone.wait(30)\nh.stop(True)"
    pid = tmp_path / "pid"
    outer = subprocess.Popen([sys.executable, "-c", "import sys\nfrom pathlib import Path\n"
                              "from myraceengineer.watchdog import Supervisor\n"
                              f"Supervisor(lambda r: [sys.executable, '-c', {code!r}, {str(pid)!r}], Path({str(tmp_path / 'l')!r})).run()"])
    assert wait_for(lambda: pid.exists() and pid.read_text())
    outer.send_signal(signal.SIGKILL)
    outer.wait(5)

    def gone():
        try:
            os.kill(int(pid.read_text()), 0)
        except ProcessLookupError:
            return True
        return False
    assert wait_for(gone, 5)


def test_log_is_rotated(tmp_path, monkeypatch):
    from myraceengineer import watchdog

    monkeypatch.setattr(watchdog, "LOG_MAX", 50)
    s = Supervisor(lambda r: [], tmp_path / "app.log")
    for i in range(3):
        s.note(f"Zeile {i} " + "x" * 40)
    assert "Zeile 2" in (tmp_path / "app.log").read_text() and "Zeile 1" in (tmp_path / "app.log.1").read_text()


# --- Selbstprüfung -------------------------------------------------------------------


class Waiting(SimulatedSource):
    def connect(self):
        return False


class Endless(SimulatedSource):
    """Echte Session in Echtzeit."""

    def __init__(self):
        super().__init__(laps=3, realtime=True)


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "list_voices", lambda d: [])
    monkeypatch.setattr(app_module, "RETRY_S", 0.02)
    monkeypatch.setattr(app_module, "NOTICE_DELAY", 0.05)
    apps, said = [], []

    def make(source=Waiting, restarted=None, settings=None, factory=None):
        store = SettingsStore(tmp_path / "settings.json")
        store.update(settings or {})
        runtime = Runtime(store, factory or (lambda v: CallbackSpeaker(lambda text, prio: said.append(text))),
                          Garage61Service(lambda: ""), tmp_path / "sessions", tmp_path / "voices")
        if restarted:
            runtime.restarted_after(restarted)
        app = App(runtime, source, 0)
        app.said = said
        apps.append(app)
        app.start()
        return app

    yield make
    for app in apps:
        app.close()


def test_health_of_a_working_app(make_app, monkeypatch):
    app = make_app()
    assert app.health() is None
    app._tick -= 100
    monkeypatch.setattr(app, "_source", SimpleNamespace(last_loop=time.monotonic(), stopping=False, close=lambda: None))
    app._stop.wait(0.05)
    assert app.health() is None  # Garage: die Quelle arbeitet, liefert nur keine Messpunkte


def test_health_notices_a_stuck_session(make_app, monkeypatch):
    release = threading.Event()

    class Stuck(SimulatedSource):
        def samples(self):
            yield next(super().samples())
            release.wait(20)

    app = make_app(Stuck)
    try:
        assert wait_for(lambda: app._feeding)
        assert app.health() is None
        monkeypatch.setattr(app_module, "FEED_LIMIT", 0.05)
        time.sleep(0.1)
        assert "Telemetrie steht" in app.health()
        app.forgive()
        monkeypatch.setattr(app_module, "FEED_LIMIT", 20)
        assert app.health() is None
    finally:
        release.set()


def test_health_notices_a_dead_thread_and_a_silent_dashboard(make_app, monkeypatch):
    app = make_app()
    monkeypatch.setattr(app, "_answers", lambda: False)
    assert [app.health() for _ in range(3)] == [None, None, "Das Dashboard antwortet nicht mehr"]
    monkeypatch.undo()
    app._unanswered = 0
    app._thread = SimpleNamespace(is_alive=lambda: False, join=lambda t: None)
    assert "beendet" in app.health()
    app._unavailable = True  # ohne pyirsdk läuft der Thread absichtlich nicht
    assert app.health() is None


def test_dead_voice_is_replaced_without_a_restart(make_app):
    made = []

    class Dying(_QueueSpeaker):
        def __init__(self):
            super().__init__()
            made.append(self)

        def _speak(self, text):
            if len(made) == 1:
                raise OSError("Sprachprozess beendet")

        def close(self):
            self._closed = True

    app = make_app(Endless, factory=lambda v: Dying())
    assert wait_for(lambda: made and made[0].broken)
    assert app.health() is None
    assert wait_for(lambda: len(made) == 2)
    assert app.health() is None and len(made) == 2 and not made[1].broken


def test_restart_is_announced_once(make_app):
    app = make_app(restarted="crash")
    assert wait_for(lambda: app.said)
    time.sleep(0.1)
    assert app.said == ["Ich wurde nach einem Fehler neu verbunden."]
    assert app.runtime.snapshot()["restarted"] == "crash"


def test_engineer_announces_the_restart_instead_of_greeting(make_app, monkeypatch):
    monkeypatch.setattr(app_module, "NOTICE_DELAY", 3)
    app = make_app(Endless, restarted="hang", settings={"voice": {"lang": "en"}})
    assert wait_for(lambda: app.said)
    assert app.said[0] == "I was reconnected after an error." and app.runtime.take_notice() is None


def test_no_announcement_without_voice_or_after_a_normal_start(make_app):
    app = make_app()
    assert app.runtime.notice is None and app.runtime.snapshot()["restarted"] is None
    app.store.update({"voice": {"enabled": False}})
    app.runtime.restarted_after("crash")
    assert app.runtime.notice is None


def test_faults_only_with_a_watchdog_and_outside_a_real_session(make_app):
    app = make_app()
    dev = app.runtime.dev
    with pytest.raises(DevError, match="Kein Wächter"):
        dev.fault("crash")
    app.runtime.health = SimpleNamespace(silent=False)
    assert dev.post("/api/fault", {"kind": "hang"}) == {"ok": True} and app.runtime.health.silent
    app.runtime.info = object()
    with pytest.raises(DevError, match="echten Session"):
        dev.fault("crash")
    app.runtime.info = None


def test_run_becomes_the_supervisor(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setattr(app_module, "_already_running", lambda port: False)
    seen = {}

    class Fake:
        def __init__(self, command, log):
            seen.update(first=command(False), again=command(True), log=log)

        def run(self):
            return 7

    monkeypatch.setattr(app_module.watchdog, "Supervisor", Fake)
    monkeypatch.setattr(app_module.signal, "signal", lambda *a: None)
    args = SimpleNamespace(port=1234, config=str(tmp_path / "s.json"), data_dir=str(tmp_path), no_browser=False, no_watchdog=False)
    assert app_module.run(args) == 7
    assert "--no-browser" not in seen["first"] and seen["again"] == [*seen["first"], "--no-browser"]
    assert seen["log"] == tmp_path / "app.log" and "1234" in seen["first"]
