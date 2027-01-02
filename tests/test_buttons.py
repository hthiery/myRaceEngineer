import json
import time
import urllib.error
import urllib.request

import pytest

from myraceengineer.buttons import REPEAT_S, ButtonWatcher, describe, valid_binding
from myraceengineer.dashboard import DashboardServer
from myraceengineer.settings import SettingsError, SettingsStore, validate

WHEEL = "joy:2433:F402:5"
PIT = dict.fromkeys(("refuel", "no_fuel", "tearoff", "fast_repair", "no_service"), "")


class FakeInput:
    def __init__(self, *down):
        self.down = set(down)
        self.reads = 0
        self.after_read = None  # einmal nach dem nächsten pressed(): beim Festlegen, sobald es den Ausgangszustand kennt

    def is_pressed(self, binding):
        self.reads += 1
        return binding in self.down

    def pressed(self):
        seen, hook, self.after_read = set(self.down), self.after_read, None
        if hook is not None:
            hook()
        return seen


def _until(check, timeout=2.0):
    end = time.monotonic() + timeout
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    return check()


def test_bindings_are_checked():
    assert valid_binding("") and valid_binding(WHEEL) and valid_binding("key:120")
    for bad in ("key:65", "joy:2433:F402:33", "joy:2433:F402:0", "x", None, 5):  # 65 = Buchstabe A
        assert not valid_binding(bad)
    assert describe("key:120") == "F9" and describe("") == ""
    assert validate({"engineer": {"ask_button": WHEEL}})["engineer"]["ask_button"] == WHEEL
    with pytest.raises(SettingsError):
        validate({"engineer": {"ask_button": "key:65"}})


def test_press_fires_once_and_errors_do_not_stop_it():
    src, presses = FakeInput(WHEEL), []

    def on_press(action):
        presses.append(1)
        raise RuntimeError("egal")

    watcher = ButtonWatcher(lambda: {"corner": WHEEL}, on_press, src)

    def seen():  # der Zustand ist sicher angekommen: mit dem übernächsten Abfragen ist das nächste verarbeitet
        reads = src.reads
        return _until(lambda: src.reads >= reads + 2, 10)

    watcher.start()
    try:
        assert seen() and presses == []  # war beim Start schon gedrückt
        src.down.clear()
        assert seen()
        src.down.add(WHEEL)
        assert seen() and seen() and len(presses) == 1
        src.down.clear()
        assert seen()
        time.sleep(REPEAT_S + 0.1)
        src.down.add(WHEEL)
        assert seen() and len(presses) == 2
    finally:
        watcher.stop()


def test_learn_ignores_held_switches():
    src = FakeInput("joy:2433:F402:12")
    watcher = ButtonWatcher(dict, lambda action: None, src)
    src.after_read = lambda: src.down.add(WHEEL)
    assert watcher.learn(2) == WHEEL
    assert ButtonWatcher(dict, lambda action: None, FakeInput("key:120")).learn(0.1) is None


def test_button_api(tmp_path):
    src, store = FakeInput(), SettingsStore(None)
    watcher = ButtonWatcher(dict, lambda action: None, src)
    answers = ["Kurve 3: passt, weiter so.", None]
    server = DashboardServer(tmp_path, port=0, settings=store, buttons=watcher, ask_corner=lambda: answers.pop(0))
    server.start()

    def post(path, body=b"{}"):
        req = urllib.request.Request(server.url + "api/" + path, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    try:
        assert post("next-corner") == (200, {"ok": True, "text": "Kurve 3: passt, weiter so."})
        assert post("next-corner")[0] == 409
        assert post("button", b'{"action": ["ahead"]}')[0] == 400
        src.after_read = lambda: src.down.add("key:120")
        status, view = post("button/learn")
        assert status == 200 and view["button_labels"] == {"corner": "F9", "corner_name": "", "coaching": "", "practise": "", "ahead": "", "behind": "", "quiet": "", "tyres": "", "no_tyres": "", **PIT, "talk": ""}
        assert store.get()["engineer"]["ask_button"] == "key:120"
        src.down.clear()
        src.after_read = lambda: src.down.add("key:120")  # derselbe Knopf wandert zur neuen Ansage
        status, view = post("button/learn", b'{"action": "ahead"}')
        assert status == 200 and view["button_labels"] == {"corner": "", "corner_name": "", "coaching": "", "practise": "", "ahead": "F9", "behind": "", "quiet": "", "tyres": "", "no_tyres": "", **PIT, "talk": ""}
        assert post("button/learn", b'{"action": "quatsch"}')[0] == 400
        assert post("button", b'{"action": "ahead"}')[0] == 409  # keine Session
        watcher._on_press = lambda action: f"Ansage {action}"
        assert post("button", b'{"action": "ahead"}') == (200, {"ok": True, "text": "Ansage ahead"})
        src.after_read = lambda: post("button/learn", b'{"cancel": true}')
        begin = time.monotonic()
        assert post("button/learn")[0] == 409 and time.monotonic() - begin < 3  # abgebrochen statt 10 s
        server.buttons = None
        assert post("button/learn")[0] == 404
    finally:
        server.stop()


def test_each_button_triggers_its_own_callout():
    src, presses = FakeInput(), []
    watcher = ButtonWatcher(lambda: {"corner": "", "ahead": WHEEL, "behind": "key:120"}, presses.append, src)
    watcher.start()
    try:
        time.sleep(0.1)
        src.down.add(WHEEL)
        assert _until(lambda: presses == ["ahead"])
        src.down.add("key:120")  # der erste ist noch gedrückt
        assert _until(lambda: presses == ["ahead", "behind"])
        time.sleep(0.1)
        assert presses == ["ahead", "behind"]
    finally:
        watcher.stop()


def test_talk_button_counts_while_it_is_held():
    src, seen, bound = FakeInput(), [], {"talk": WHEEL, "quiet": "key:120"}
    watcher = ButtonWatcher(lambda: dict(bound), lambda a: seen.append(f"+{a}"), src, on_release=lambda a: seen.append(f"-{a}"))
    watcher.start()
    try:
        time.sleep(0.1)
        for n in (1, 2):  # auch schnell hintereinander
            src.down.add(WHEEL)
            assert _until(lambda n=n: seen == ["+talk", "-talk"] * (n - 1) + ["+talk"])
            src.down.discard(WHEEL)
            assert _until(lambda n=n: seen == ["+talk", "-talk"] * n)
        src.down |= {WHEEL, "key:120"}
        assert _until(lambda: {"+quiet"} < set(seen) and len(seen) == 6)
        bound["talk"] = ""  # beim Halten entfernt
        assert _until(lambda: seen[-1] == "-talk")
        src.down.clear()
        time.sleep(0.1)
        assert seen.count("-talk") == 3 and "-quiet" not in seen
    finally:
        watcher.stop()
