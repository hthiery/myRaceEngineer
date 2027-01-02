import json
import os
import socket
import struct
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

import pytest

from myraceengineer import devlog, devtools, phrases
from myraceengineer.devtools import ALERTS, CALLOUTS, DevError
from myraceengineer.garage61 import Garage61Service
from myraceengineer.runtime import Runtime, voice_tester
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.webserver import WebServer


@pytest.fixture
def runtime(tmp_path):
    store = SettingsStore(None)
    said = []
    rt = Runtime(store, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)), Garage61Service(store, tmp_path / "g61"),
                 tmp_path / "sessions", tmp_path / "voices")
    rt.said = said
    yield rt
    rt.close()


def call(url, body=None, **headers):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data, {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, res.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.02)
    assert condition()


def test_page_moves_to_a_free_port_when_the_next_one_is_taken(runtime):
    with socket.socket() as other:  # ein anderes Programm; unter Windows darf der Port nicht doppelt vergeben werden
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # wie jeder Webserver von Python
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        dev = devtools.DevServer(runtime.dev, port)
        try:
            assert dev.httpd.server_address[1] != port
            assert b"Entwickler" in call(dev.url)[1]
        finally:
            dev.stop()


def test_page_only_runs_when_switched_on_and_only_locally(runtime):
    server = runtime.open_dashboard("127.0.0.1", 0)
    assert runtime.dev_server is None
    assert call(server.url + "dev.html")[0] == 404
    runtime.store.update({"app": {"developer": True}})
    dev = runtime.dev_server
    assert dev.url != server.url and dev.httpd.server_address[0] == "127.0.0.1"
    assert json.loads(call(server.url + "api/settings")[1])["dev_url"] == dev.url
    assert b"Entwickler" in call(dev.url)[1]
    assert call(dev.url + "dev.js")[0] == call(dev.url + "barlow-400.woff2")[0] == call(dev.url + "icons.svg")[0] == call(dev.url + "favicon.svg")[0] == 200
    assert call(dev.url + "../settings.py")[0] == 404
    assert call(dev.url + "api/overview", Host="evil.example:80")[0] == 403
    assert call(dev.url + "api/alert", {"kind": None}, Origin="http://evil.example")[0] == 403
    assert call(dev.url + "api/alert", {"kind": "x"})[0] == 409
    assert call(dev.url + "api/alert", {"kind": "fuel", "seconds": 0})[0] == 409
    assert call(dev.url + "api/nix", {})[0] == 404
    runtime.store.update({"app": {"developer": False}})
    assert runtime.dev_server is None
    with pytest.raises(urllib.error.URLError):
        call(dev.url)


def test_alerts_reach_the_live_view_and_end(runtime):
    def shown(state=None):
        return [a["kind"] for a in runtime.dev.apply(state or {}).get("alerts", [])]

    for kind in ALERTS:
        runtime.dev.alert(None, 10)
        runtime.dev.alert(kind, 10)
        assert runtime.snapshot()["alerts"][0] == ALERTS[kind] and runtime.snapshot()["alert_test"]
    real = {"alerts": [ALERTS["fuel"], ALERTS["limit"]]}
    runtime.dev.alert(None, 10)
    assert shown(real) == ["fuel", "limit"]
    runtime.dev.alert("fuel", 10)
    assert shown(real) == ["fuel", "limit"]
    runtime.dev.alert("penalty", 10)
    assert shown(real) == ["penalty", "fuel"]
    runtime.dev.alert("leader", 10)  # die älteste Testmeldung macht Platz
    assert shown() == ["penalty", "leader"]
    runtime.dev.alert("penalty", 0)
    assert shown() == ["leader"]
    runtime.dev.alert(None, 10)
    assert "alert_test" not in runtime.snapshot()


@pytest.mark.parametrize("lang", ["de", "en"])
def test_every_callout_says_something(runtime, lang):
    runtime.store.update({"voice": {"lang": lang}})

    def say(kind):
        end = time.monotonic() + 5
        while True:
            try:
                return runtime.dev.callout(kind, None)["text"]
            except DevError:  # die vorige Ansage läuft noch
                if time.monotonic() > end:
                    raise
                time.sleep(0.01)

    texts = {kind: say(kind) for kind in CALLOUTS}
    assert len(set(texts.values())) == len(texts), texts
    wait_for(lambda: len(runtime.said) == len(texts))
    with pytest.raises(DevError):
        runtime.dev.callout(None, " ")


def test_token_is_never_shown(runtime):
    runtime.store.update({"garage61": {"token": "geheim-123"}})
    assert "geheim-123" not in json.dumps(runtime.dev.overview(), default=str)
    assert next(r for r in runtime.dev.overview()["settings"] if r["key"] == "token")["value"] == "gesetzt …-123"


def test_all_saved_values_are_listed(runtime):
    runtime.store.update({"engineer": {"contact_texts": ["Aua."]}})
    rows = {(r["section"], r["key"]): r for r in runtime.dev.overview()["settings"]}
    saved = {(section, key) for section, values in runtime.store.get().items() for key in values}
    assert rows.keys() == saved
    assert rows["engineer", "contact_texts"] == {"section": "engineer", "key": "contact_texts", "value": ["Aua."], "default": []}
    assert rows["engineer", "sectors"]["value"] == rows["engineer", "sectors"]["default"] == 3


def test_demo_can_be_influenced(runtime):
    with pytest.raises(DevError):
        runtime.dev.simulate("incidents", 1)
    runtime.dev.demo(True)
    wait_for(lambda: runtime.current is not None and runtime.current[0].last_sample is not None)
    before = runtime.current[0].last_sample.incidents or 0
    runtime.dev.simulate("incidents", 4)
    runtime.dev.simulate("fuel", 1.5)
    wait_for(lambda: runtime.current[0].last_sample.incidents == before + 4)
    d = runtime.dev.overview()
    assert d["source"] == "demo" and d["samples"] > 0 and d["session"]["Strecke"]
    assert runtime.dev.button("ahead")["text"]
    for bad in (("incidents", 3), ("weather", "snow"), ("car", None), ("x", 1), ("fuel", True)):
        with pytest.raises(ValueError):
            runtime.dev.simulate(*bad)
    runtime.dev.demo(False)
    wait_for(lambda: runtime.current is None)


@pytest.mark.parametrize("kind", ["leader", "faster_class"])
def test_injected_car_catches_up(kind):
    source = SimulatedSource(realtime=False)
    samples = source.samples()
    for _ in range(100):
        next(samples)
    count = len(source._opponents)
    source.inject("car", kind)
    assert len(source._opponents) == count + 1


def test_typed_question_is_answered(runtime):
    runtime.demo.start()
    wait_for(lambda: runtime.current is not None and runtime.current[0].last_sample is not None)
    got = runtime.dev.post("/api/hear", {"text": "Wie viel Sprit hab ich noch?"})
    assert not got["example"] and got["heard"]["intents"] == ("fuel",) and got["heard"]["kind"] == "sure" and "{" not in got["text"]
    wait_for(lambda: got["text"] in runtime.said)
    for bad in (None, 5, " ", "x" * 201):
        with pytest.raises(DevError):
            runtime.dev.hear(bad)


@pytest.mark.parametrize(("lang", "questions", "gone"), [
    ("de", ("Wie viel Sprit?", "Welcher Platz?", "Wie war die letzte Runde?", "Wie lange noch?", "Wer ist vor mir?", "Wer ist hinter mir?", "Tipp für die nächste Kurve", "Wann ist Fahrerwechsel?"),
     ("ans_fuel_level", "ans_no_data", "ans_no_position", "ans_no_lap", "ans_no_end", "ask_no_time", "ask_no_data", "ans_no_stint")),
    ("en", ("How much fuel?", "What position?", "How was my last lap?"), ("ans_no_data", "ans_no_position", "ans_no_lap"))])
def test_questions_and_buttons_work_without_a_demo(runtime, lang, questions, gone):
    runtime.store.update({"voice": {"lang": lang}})
    answers = [runtime.dev.hear(q) for q in questions]
    assert all(a["example"] and a["heard"]["kind"] == "sure" for a in answers)
    assert not {a["text"] for a in answers} & {phrases.TEXT[lang][key] for key in gone}, answers  # echte Werte
    wait_for(lambda: answers[0]["text"] in runtime.said)
    assert all(runtime.dev.button(action)["text"] for action in ("corner", "corner_name", "coaching", "practise", "ahead", "behind", "quiet", "tyres", "no_tyres", "refuel", "no_fuel", "tearoff", "fast_repair", "no_service"))
    assert runtime.press_button("ahead") is None and runtime.current is None and not runtime.snapshot()["connected"]  # am Lenkrad und im Dashboard bleibt es still


def test_example_remembers_its_question(runtime):
    assert runtime.dev.hear("Wie ist der Abstand?")["heard"]["kind"] == "ask"
    assert runtime.dev.hear("hinten")["heard"] == {"kind": "sure", "intents": ("behind",), "confidence": 1.0}


def test_page_names_every_intent():
    import re
    from importlib import resources

    from myraceengineer.understanding import INTENTS

    script = resources.files("myraceengineer.dashboard").joinpath("static", "dev.js").read_text(encoding="utf-8")
    assert set(re.findall(r'(\w+): "', script[script.index("const INTENTS"):script.index("const SIMULATE")])) == set(INTENTS["de"])


def test_examples_on_the_page_are_understood():
    import re
    from importlib import resources

    from myraceengineer.understanding import INTENTS, understand

    script = resources.files("myraceengineer.dashboard").joinpath("static", "dev.js").read_text(encoding="utf-8")
    examples = dict(re.findall(r'(\w+): \["([^"]+)", "', script[script.index("const EXAMPLES"):script.index("// Icons aus")]))
    assert set(examples) == set(INTENTS["de"])
    for intent, text in examples.items():
        heard = understand(text, "de")
        assert (heard.kind, heard.intents) == ("sure", (intent,)), text


def test_own_words_work_at_once_and_are_kept(runtime):
    dev = runtime.dev
    row = lambda: next(x for x in dev.speech()["intents"] if x["intent"] == "damage")  # noqa: E731
    assert dev.speech()["lang"] == "de" and not dev.speech()["checked"] and row()["own"] == []
    assert any(p["text"] == "kaputt" for h in row()["hints"] for p in h["phrases"])
    question = "Wie sieht die Karre aus?"
    assert dev.hear(question)["heard"]["kind"] == "unknown"
    assert dev.post("/api/phrase", {"intent": "damage", "text": " Karre! "}) == {"ok": True, "added": "karre", "others": []}
    assert dev.hear(question)["heard"]["intents"] == ("damage",)
    assert runtime.store.get()["listen"]["phrases"] == {"de": {"damage": ["karre"]}, "en": {}}
    runtime.listener.missing = frozenset(("karre",))
    assert row()["own"] == [{"text": "karre", "missing": ["karre"]}]
    assert dev.phrase("fuel", "wie steht es um den platz", False)["others"] == ["position"]
    for bad in (("damage", "karre", False), ("damage", "Was ist kaputt", False), ("damage", " mal ", False), ("damage", None, False), ("damage", "x" * 61, False),
                ("nix", "karre", False), (None, "karre", False), ("damage", "gibt es nicht", True)):
        with pytest.raises(ValueError):
            dev.phrase(*bad)
    dev.post("/api/phrase", {"intent": "damage", "text": "karre", "remove": True})
    assert dev.hear(question)["heard"]["kind"] == "unknown" and "damage" not in runtime.store.get()["listen"]["phrases"]["de"]


def test_log_keeps_whole_lines(capsys):
    devlog.LINES.clear()
    with devlog.captured():
        print("eins", "zwei")
        print("offen", end="")
    assert [x["text"] for x in devlog.LINES] == ["eins zwei"]
    assert capsys.readouterr().out == "eins zwei\noffen"


def test_page_offers_every_trigger_and_tabs_match_their_panels():
    import re
    from importlib import resources

    static = resources.files("myraceengineer.dashboard").joinpath("static")
    page, script = (static.joinpath(n).read_text(encoding="utf-8") for n in ("dev.html", "dev.js"))
    assert re.findall(r'aria-controls="([^"]+)"', page) == re.findall(r'role="tabpanel" id="([^"]+)"', page)
    callouts = script[script.index("const CALLOUTS"):script.index("const BUTTONS")]
    assert sorted(re.findall(r'(\w+): "', callouts)) == sorted(devtools.CALLOUTS)
    alerts = script[script.index("const ALERTS"):script.index("const CALLOUTS")]
    assert sorted(re.findall(r'(\w+): "', alerts)) == sorted(devtools.ALERTS)
    assert all(f'id="{i}"' in page for i in re.findall(r'\$\("([\w-]+)"\)', script))


def test_every_used_icon_exists(runtime):
    import re
    from importlib import resources

    static = resources.files("myraceengineer.dashboard").joinpath("static")
    icons, page, script, dev, dev_script = (static.joinpath(n).read_text(encoding="utf-8")
                                            for n in ("icons.svg", "index.html", "app.js", "dev.html", "dev.js"))
    symbols = re.findall(r'<symbol id="i-([^"]+)"', icons)
    used = set(re.findall(r'/icons\.svg#i-([\w-]+)"', page + script + dev))
    for text in (script, dev_script):
        renamed = dict(re.findall(r'(\w+): "(\w+)"', text[text.index("const ALERT_ICONS = {"):].split("};", 1)[0]))
        used |= {renamed.get(kind, kind) for kind in devtools.ALERTS}
    for name in ("GROUP_ICONS", "SIM_ICONS"):
        used |= set(re.findall(r': "([\w-]+)"', dev_script[dev_script.index(f"const {name} = {{"):].split("};", 1)[0]))
    assert len(symbols) == len(set(symbols)) and used == set(symbols)
    assert "MIT" in static.joinpath("phosphor-LICENSE.txt").read_text(encoding="utf-8")
    server = runtime.open_dashboard("127.0.0.1", 0)
    assert call(server.url + "icons.svg")[0] == 200


def test_stored_data_can_be_deleted_kind_by_kind(tmp_path):
    from myraceengineer.imports import PREFIX, ImportStore
    from myraceengineer.storage import KINDS

    store = SettingsStore(tmp_path / "settings.json")
    store.update({"voice": {"driver": "Ada", "enabled": False}, "app": {"developer": True},
                  "garage61": {"token": "geheim-1234", "lap_id": PREFIX + "0" * 16, "lap_time": 90.0}})
    imports = ImportStore(tmp_path / "imports")
    rt = Runtime(store, lambda v: CallbackSpeaker(lambda text, prio: None),
                 Garage61Service(lambda: "", tmp_path / "garage61", imports=imports), tmp_path / "sessions", tmp_path / "voices")
    files = ["sessions/a/session.json", "sessions/a/lap_001.csv", "sessions/fremd/notiz.txt", f"imports/{PREFIX}1.json",
             f"imports/{PREFIX}1.csv", "imports/fremd.txt", "garage61/x.csv", "app.log", "app.log.1", "voices/a.onnx"]
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x" * 10)
    outside = tmp_path / "woanders"
    outside.mkdir()
    (outside / "session.json").write_text("{}")
    try:
        (tmp_path / "sessions/link").symlink_to(outside)
    except OSError:
        if os.name != "nt":  # Windows erlaubt Verknüpfungen nur mit Sonderrecht; der Rest wird trotzdem geprüft
            raise
    left = lambda: {n for n in files if (tmp_path / n).exists()}  # noqa: E731
    try:
        rt.open_dashboard("127.0.0.1", 0)
        url = rt.dev_server.url
        shown = {x["kind"]: (x["count"], x["bytes"]) for x in json.loads(call(url + "api/overview")[1])["storage"]}
        assert set(shown) == set(KINDS) and shown["sessions"] == (1, 20) and shown["imports"] == (1, 20) and shown["log"][0] == 2
        assert call(url + "api/delete", {"kind": "sessions"})[0] == 409  # ohne Bestätigung
        assert call(url + "api/delete", {"kind": "voices", "confirm": True})[0] == 409
        rt.info = object()  # echte Session
        assert call(url + "api/delete", {"kind": "sessions", "confirm": True})[0] == 409
        rt.info = None
        assert left() == set(files)

        assert call(url + "api/delete", {"kind": "sessions", "confirm": True})[0] == 200
        assert left() == set(files) - set(files[:2]) and (outside / "session.json").exists()
        for kind in ("imports", "garage61", "log"):
            assert call(url + "api/delete", {"kind": kind, "confirm": True})[0] == 200
        assert left() == {"sessions/fremd/notiz.txt", "imports/fremd.txt", "app.log", "voices/a.onnx"}
        assert (tmp_path / "app.log").read_text() == "" and store.get()["garage61"]["lap_id"] == ""
        assert store.get()["voice"]["driver"] == "Ada"

        (tmp_path / "settings.v9.json").write_text("{}")
        assert call(url + "api/delete", {"kind": "settings", "confirm": True})[0] == 200
        assert store.backups() == []
        assert store.get()["voice"]["driver"] == "" and store.get()["garage61"]["token"] == ""
        assert store.get()["app"]["developer"] and rt.dev_server is not None
    finally:
        rt.close()


def test_on_air_reaches_the_live_view(runtime):
    assert runtime.fast_snapshot() == {} and runtime.snapshot()["on_air"] is False
    runtime.store.update({"voice": {"enabled": True}})
    runtime.demo.start(scenario="battle")
    wait_for(lambda: runtime.fast_snapshot())
    assert runtime.fast_snapshot()["on_air"] is False  # nicht jede Sprachausgabe kennt den Wert
    runtime.controller.speaker.on_air = True
    assert runtime.fast_snapshot()["on_air"] is runtime.snapshot()["on_air"] is True


def test_radio_check_without_a_session_is_on_air(runtime):
    playing, done, said = threading.Event(), threading.Event(), []

    class Voice:
        on_air = False

        def say(self, text, priority=1, upset=False):
            said.append(text)
            self.on_air = True
            playing.set()

        def wait_idle(self):
            done.wait(5)

        def close(self):
            self.on_air = False

    voice_test = voice_tester(runtime.store, lambda voice: Voice())
    runtime.voice_test = voice_test
    assert runtime.snapshot()["on_air"] is False
    voice_test()
    assert playing.wait(5) and runtime.snapshot()["on_air"] is True
    done.set()
    wait_for(lambda: not runtime.snapshot()["on_air"])
    assert len(said) == 1 and said[0] in (phrases.TEXT["de"]["radio_check"], *phrases.VARIANTS["de"]["radio_check"])


def test_only_one_test_callout_at_a_time(runtime):
    done, said = threading.Event(), []

    class Voice:
        busy = False

        def say(self, text, priority=1, upset=False):
            said.append(text)

        def wait_idle(self):
            done.wait(5)

        def close(self):
            pass

    voice_test = voice_tester(runtime.store, lambda voice: Voice())
    assert voice_test("eins") is True
    assert voice_test("zwei") is False and voice_test("drei", queue=True) is False
    done.set()
    wait_for(lambda: len(said) > 1 or voice_test("vier") and False)
    assert said == ["eins", "vier"]

    def broken(voice):
        raise OSError("keine Stimme")
    voice_test = voice_tester(runtime.store, broken)
    threading.excepthook, hook = lambda args: None, threading.excepthook
    try:
        assert voice_test("fünf")
        tries = []
        wait_for(lambda: any(tries) or tries.append(voice_test("sechs")))  # eine Stimme, die nicht startet, sperrt nicht für immer
    finally:
        time.sleep(0.1)
        threading.excepthook = hook

    live = Voice()
    voice_test = voice_tester(runtime.store, None, lambda: live)
    live.busy = True
    assert voice_test("sieben") is False and voice_test("acht", queue=True) is True
    assert said[-1] == "acht"


def test_radio_check_varies_and_leaves_out_the_name(runtime):
    said = []

    class Voice:
        def say(self, text, priority=1, upset=False):
            said.append(text)

    runtime.store.update({"voice": {"driver": "Max", "lang": "en"}})
    voice_test = voice_tester(runtime.store, None, lambda: Voice())
    for _ in range(6):
        voice_test()
    assert not any("Max" in text for text in said)
    assert all(a != b for a, b in zip(said, said[1:]))
    runtime.store.update({"voice": {"driver": "", "varied": False}})
    voice_test()
    assert said[-1] == phrases.TEXT["en"]["radio_check"]


def test_live_view_knows_whether_voice_is_enabled(runtime):
    for enabled in (True, False):
        runtime.store.update({"voice": {"enabled": enabled}})
        assert runtime.snapshot()["voice"] is enabled


def test_a_closed_browser_leaves_no_error(runtime, capfd):
    """Wer die Seite schließt oder neu lädt, bevor die Antwort da ist, soll das Protokoll nicht füllen."""
    server = runtime.open_dashboard("127.0.0.1", 0)
    try:
        for _ in range(5):
            with socket.create_connection(("127.0.0.1", server.port)) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii" if os.name == "posix" else "hh", 1, 0))
                s.sendall(b"GET /app.js HTTP/1.1\r\nHost: x\r\n\r\n" * 20)
        time.sleep(0.3)
    finally:
        runtime.close_dashboard()
    assert "Traceback" not in capfd.readouterr().err


def test_other_server_errors_are_still_logged(capfd):
    server = WebServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        for error in (ConnectionResetError("weg"), ValueError("echter Fehler")):
            try:
                raise error
            except type(error):
                server.handle_error(None, ("127.0.0.1", 1))
    finally:
        server.server_close()
    err = capfd.readouterr().err
    assert "echter Fehler" in err and "ConnectionResetError" not in err
