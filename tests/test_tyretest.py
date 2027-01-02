"""Testseite für die Reifenbestellung per Sprache."""

import json

import pytest
from test_devtools import call, runtime, wait_for  # noqa: F401
from test_persontest import make  # noqa: F401

from myraceengineer.pitorders import ALL, Order
from myraceengineer.tyretest import EXAMPLES, meaning


@pytest.mark.parametrize("lang", ["de", "en"])
def test_examples_mean_what_they_say(lang):
    found = [meaning(text, lang) for text in EXAMPLES[lang]]
    orders = [(tuple(m["wheels"]), m["compound"]) for m in found if m["kind"] == "order"]
    assert [m["kind"] for m in found] == ["order"] * 14 + ["ask"] + ["order"] * 7 + ["ask_fuel"] + ["order"] * 4 + ["ask_all", "order", "none", "none", "none", "order"]
    fuel = [(m["litres"], m["full"]) for m in found if m["litres"] is not None]
    assert fuel == [(20, False), (30, False), (40, False), (50, False), (0, True), (0, False), (0, False), (0, True), (0, False)] and found[28]["tyres"] and [m["extras"] for m in found if m["extras"]] == [{"tearoff": True}, {"tearoff": False}, {"fast_repair": True}, {"fast_repair": False}, {"tearoff": True}, {"tearoff": False, "fast_repair": False}] and [m["finish"] for m in found].index(True) == 20
    assert len(set(orders[:14])) == 12 and orders[10:12] == [(("lf", "rf", "lr", "rr"), "wet"), (("lf", "rf", "lr", "rr"), "dry")] and orders[13] == ((), "")


def typed(test, text):
    test.text(text)
    status = test.status()
    return status["result"], status["menu"]


def test_typed_orders_fill_only_the_rebuilt_menu(make):  # noqa: F811
    rt = make()
    test = rt.dev.tyre_test
    said = []
    test._speak = said.append
    result, menu = typed(test, "Reifen vorne wechseln")
    assert result["done"] and result["answer"] == "Vordere Reifen bestellt." and menu == {"wheels": ["lf", "rf"], "compound": "dry", "litres": 0, "full": False, "extras": []}
    result, menu = typed(test, "Welche Reifen sind bestellt?")
    assert result["answer"] == "Vordere Reifen bestellt." and result["kind"] == "ask" and menu["wheels"] == ["lf", "rf"]
    assert typed(test, "Auf Regenreifen wechseln")[1] == {"wheels": ["lf", "rf", "lr", "rr"], "compound": "wet", "litres": 0, "full": False, "extras": []}
    for text in ("Die Reifen bauen hinten ab", "Wer ist vor mir?", "Apfelmus"):
        result, menu = typed(test, text)
        assert not result["done"] and result["kind"] == "none" and len(menu["wheels"]) == 4
    test.reset(wets=False)
    result, menu = typed(test, "Auf Regenreifen wechseln")
    assert not result["done"] and result["answer"] == "Für dieses Auto gibt es keine Regenreifen." and menu == {"wheels": [], "compound": "dry", "litres": 0, "full": False, "extras": []}
    result, menu = typed(test, "Ich will 40 tanken")
    assert result["done"] and result["answer"] == "40 Liter bestellt." and menu["litres"] == 40 and menu["wheels"] == []
    result, menu = typed(test, "Box, voll tanken und Reifen links wechseln")
    assert result["answer"] == "Linke Reifen bestellt. Volltanken bestellt." and menu == {"wheels": ["lf", "lr"], "compound": "dry", "litres": 100, "full": True, "extras": []}
    assert typed(test, "Wie viel tanken ist bestellt?")[0]["answer"] == "Volltanken bestellt."
    result, menu = typed(test, "Tanke bis zum Ziel")
    assert result["finish"] and result["answer"] == "62 Liter bestellt. Das reicht bis ins Ziel." and menu["litres"] == 62
    result, menu = typed(test, "Voll tanken, Scheibe putzen und Schnellreparatur")
    assert result["done"] and result["answer"] == "Volltanken bestellt. Neue Scheibe bestellt. Schnellreparatur bestellt." and menu["extras"] == ["fast_repair", "tearoff"]
    assert "Neue Scheibe bestellt." in typed(test, "Was ist bestellt?")[0]["answer"] and typed(test, "Keine Scheibe")[1]["extras"] == ["fast_repair"]
    assert typed(test, "Nicht tanken")[1]["litres"] == 0
    rt.store.update({"voice": {"enabled": False}})
    count = len(said)
    typed(test, "Keine Reifen")
    assert len(said) == count and said[0] == "Vordere Reifen bestellt."
    for bad in ("", None, "x" * 201):
        with pytest.raises(ValueError):
            test.text(bad)


def speak(test):
    test.press()
    test.release()


def test_spoken_orders_stay_a_trial(make):  # noqa: F811
    rt = make("auf trocken reifenwechsel", "", "reifen links wechseln", "reifen rechts wechseln")
    test, real = rt.dev.tyre_test, []
    rt._answer_idle = lambda *a: real.append(a) or ""
    speak(test)
    wait_for(lambda: test.status()["result"] is not None)
    assert test.status()["result"]["compound"] == "dry" and test._menu == Order(ALL, "dry") and not real
    speak(test)
    wait_for(lambda: test.status()["result"]["kind"] == "silent")
    test.status()  # ohne Session gilt auch die Sprechtaste am Lenkrad hier
    rt.press_button("talk")
    rt.release_button("talk")
    wait_for(lambda: test.status()["menu"]["wheels"] == ["lf", "lr"])
    test._driving = lambda: True  # in einer Session bestellt sie dort, und die Seite hält sich heraus
    test.status()
    assert not rt.listener.trial
    rt.press_button("talk")
    rt.release_button("talk")
    wait_for(lambda: real)
    assert test.status()["menu"]["wheels"] == ["lf", "lr"]


def test_needs_the_voice_input(make):  # noqa: F811
    rt = make()
    test = rt.dev.tyre_test
    test._busy = lambda: True
    with pytest.raises(ValueError, match="Personentest"):
        test.press()
    test._busy = lambda: False
    rt.store.update({"listen": {"enabled": False}})
    with pytest.raises(ValueError, match="ist aus"):
        test.press()
    test.release()


def test_page_talks_to_the_server(runtime):  # noqa: F811
    runtime.store.update({"app": {"developer": True}})
    runtime.open_dashboard("127.0.0.1", 0)
    url = runtime.dev_server.url
    assert call(url + "dev-tyres.js")[0] == 200 and len(json.loads(call(url + "api/tyres")[1])["examples"]) == 33
    assert call(url + "api/tyres", {"action": "text", "text": "Nur links"})[0] == call(url + "api/tyres", {"action": "release"})[0] == 200
    assert json.loads(call(url + "api/tyres")[1])["menu"]["wheels"] == ["lf", "lr"]
    assert call(url + "api/tyres", {"action": "reset", "wets": False})[0] == 200 and json.loads(call(url + "api/tyres")[1])["wets"] is False
    assert call(url + "api/tyres", {"action": "x"})[0] == call(url + "api/tyres", {"action": "press"})[0] == 409
