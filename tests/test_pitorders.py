"""Reifen für den nächsten Boxenstopp bestellen."""

import dataclasses
import sys
import time
from types import SimpleNamespace

import pytest

from myraceengineer import pitorders, switches
from myraceengineer.engineer import RaceEngineer
from myraceengineer.feed import feed
from myraceengineer.live import LiveSession, press
from myraceengineer.pitorders import ALL, ASK, ASK_ALL, ASK_FUEL, NONE, NOTHING, SIDES, UNCLEAR_ALL, UNCLEAR, UNCLEAR_FUEL, ClearCheck, Extra, ExtraCheck, Fuel, FuelCheck, Order, OrderCheck, amount, ordered_extra, parse, parse_all, parse_fuel, to_finish
from myraceengineer.telemetry.iracing import IRacingSource
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.understanding import vocabulary, words
from myraceengineer.voice.speaker import CallbackSpeaker
from myraceengineer.watchers.pitstop import TYRES

LEFT, RIGHT, FRONT, REAR = (SIDES[k] for k in ("left", "right", "front", "rear"))
WET, DRY = Order(ALL, "wet"), Order(ALL, "dry")
MENU = {"compounds": ["dry", "wet"], "compound": "dry"}


@pytest.mark.parametrize(("lang", "text", "wanted"), [
    ("de", "Reifen wechseln", ALL), ("de", "Vier neue Reifen bitte", ALL), ("de", "Reifenwechsel", ALL), ("de", "Ich brauche neue Reifen", ALL),
    ("de", "Keine Reifen", NONE), ("de", "Reifen nicht wechseln", NONE), ("de", "Reifen abbestellen", NONE),
    ("de", "nur links", LEFT), ("de", "Nur die linken Reifen", LEFT), ("de", "Reifen rechts wechseln", RIGHT), ("de", "nur vorne", FRONT),
    ("de", "Die Reifen hinten", UNCLEAR), ("de", "Nur Reifen vorne links", {"lf"}), ("de", "nur hinten rechts", {"rr"}), ("de", "Reifen links und rechts wechseln", ALL),
    ("de", "Welche Reifen sind bestellt?", ASK),
    ("de", "Nicht die linken Reifen", UNCLEAR), ("de", "Reifen vorne links und hinten rechts", UNCLEAR), ("de", "Reifen", UNCLEAR),
    ("de", "Wie sind meine Reifen?", UNCLEAR), ("de", "Muss ich Reifen wechseln?", UNCLEAR), ("de", "Die Reifen hinten bauen ab", UNCLEAR),
    ("de", "Ich habe keine Reifen mehr", UNCLEAR), ("de", "Die Reifen sind hinten kaputt", UNCLEAR),
    ("de", "Wer ist vorne?", None), ("de", "Volltanken bitte", None), ("de", "links", None), ("de", "nur", None), ("de", "", None),
    ("de", "Alle Reifen wechseln", ALL), ("de", "Reifen vorne wechseln", FRONT), ("de", "Reifen hinten wechseln", REAR), ("de", "Reifen links wechseln", LEFT),
    ("de", "Reifen vorne links wechseln", {"lf"}), ("de", "Reifen vorne rechts wechseln", {"rf"}), ("de", "Reifen hinten links wechseln", {"lr"}),
    ("de", "Reifen hinten rechts wechseln", {"rr"}), ("de", "Wechsle die vorderen Reifen", FRONT), ("de", "Reifen an der Vorderachse wechseln", FRONT), ("de", "Reifen Hinterachse wechseln", REAR),
    ("de", "Auf Regenreifen wechseln", WET), ("de", "auf regen reifen wechseln", WET), ("de", "Wechsel auf Trockenreifen", DRY), ("de", "auf trocken reifen wechseln", DRY),
    ("de", "auf trocken reifenwechsel", DRY), ("de", "Hinterreifen wechseln", REAR), ("de", "hinter reifenwechsel", REAR), ("de", "vordere reifenwechsel", FRONT),
    ("de", "reifen von links wechseln", {"lf"}), ("de", "reifen von wechseln", FRONT), ("de", "Die Reifen von Max", UNCLEAR),
    ("de", "reifen links", LEFT), ("de", "reifen rechts", RIGHT), ("de", "reifen vorne", FRONT), ("de", "reifen hinten", REAR), ("de", "linke reifen", LEFT),
    ("de", "reifen vorne links", {"lf"}), ("de", "reifen von rechts", {"rf"}), ("de", "reifen hinten rechts", {"rr"}), ("de", "reifen links und rechts", ALL),
    ("de", "auf reden reifenwechsel", WET), ("de", "auf reifenwechsel", UNCLEAR), ("de", "Reifen auf der linken Seite wechseln", LEFT), ("en", "Switch to tyres", UNCLEAR),
    ("de", "Auf Slicks wechseln", DRY), ("de", "Neue Regenreifen", WET),
    ("de", "Regenreifen", UNCLEAR), ("de", "Keine Regenreifen", UNCLEAR), ("de", "Regenreifen vorne", UNCLEAR), ("de", "Brauche ich Regenreifen?", UNCLEAR),
    ("de", "Regenreifen oder Trockenreifen", UNCLEAR), ("de", "Sind Regenreifen erlaubt?", UNCLEAR),
    ("en", "Switch to wet tyres", WET), ("en", "Change to rain tyres", WET), ("en", "Switch to slicks", DRY), ("en", "Change to dry tires", DRY), ("en", "Change left front tyre", {"lf"}),
    ("en", "Are wets allowed?", UNCLEAR), ("en", "Change the tyres", ALL), ("en", "Four new tires please", ALL), ("en", "No tyres", NONE), ("en", "Don't change tyres", NONE), ("en", "Do not change tyres", NONE),
    ("en", "Only left", LEFT), ("en", "Change the rear tyres", REAR), ("en", "Right front tyre", {"rf"}), ("en", "left tyres", LEFT), ("en", "The rear tyres", UNCLEAR), ("en", "Only right front tyre", {"rf"}), ("en", "What tyres are ordered?", ASK),
    ("en", "Do I need new tyres?", UNCLEAR), ("en", "My rear tyres are gone", UNCLEAR), ("en", "Refuel", None)])
def test_what_is_ordered(lang, text, wanted):
    assert parse(text, lang) == (Order(frozenset(wanted)) if isinstance(wanted, (set, frozenset)) else wanted)


FULL, NO_FUEL, FINISH = Fuel(0, full=True), Fuel(0), Fuel(0, finish=True)
SCREEN, NO_SCREEN, REPAIR, NO_REPAIR = Extra("tearoff"), Extra("tearoff", on=False), Extra("fast_repair"), Extra("fast_repair", on=False)


@pytest.mark.parametrize(("lang", "text", "wanted"), [
    *(("de", f"Ich will {n} tanken", Fuel(n)) for n in (20, 30, 40, 50)), ("de", "Ich will voll tanken", FULL), ("de", "ich will dreißig tanken", Fuel(30)),
    ("de", "vierzig Liter tanken", Fuel(40)), ("de", "Vierzig Liter", Fuel(40)), ("de", "Ich will 40 Liter", Fuel(40)), ("de", "noch 20 Liter nachtanken", Fuel(20)),
    ("de", "fünfundvierzig Liter tanken", Fuel(45)), ("de", "fünf und vierzig liter tanken", Fuel(45)), ("de", "hundert zehn liter tanken", Fuel(110)), ("de", "einhundert tanken", Fuel(100)),
    ("de", "Volltanken bitte", FULL), ("de", "voll auf tanken", FULL), ("de", "Tank voll machen", FULL), ("de", "Nicht tanken", NO_FUEL), ("de", "Keinen Sprit tanken", NO_FUEL),
    ("de", "Box, 40 Liter tanken", Fuel(40)), ("de", "Boxenstopp voll tanken", FULL), ("de", "Wie viel tanken ist bestellt?", ASK_FUEL),
    ("de", "Tanke bis zum Ziel", FINISH), ("de", "Ich will bis ins Ziel tanken", FINISH), ("de", "genug tanken bis zum Schluss", FINISH), ("de", "tanken bis zum Ende des Rennens", FINISH),
    ("de", "tanke bist ziel", FINISH), ("de", "tanken bist im ende", FINISH), ("de", "ich wie vierzig tanken", Fuel(40)), ("de", "wie vierzig tanken", UNCLEAR_FUEL),
    ("de", "40 Liter bis zum Ziel tanken", UNCLEAR_FUEL), ("de", "nicht bis zum Ziel tanken", UNCLEAR_FUEL), ("de", "Reicht der Sprit bis zum Ziel?", None), ("de", "bis zum Ziel", None),
    ("en", "Fuel to the end", FINISH), ("en", "Add fuel until the end of the race", FINISH), ("en", "Will the fuel last to the end?", UNCLEAR_FUEL),
    ("de", "Tanken", UNCLEAR_FUEL), ("de", "drei dreißig liter tanken", UNCLEAR_FUEL), ("de", "zwanzig dreißig tanken", UNCLEAR_FUEL), ("de", "auf 40 Liter auftanken", UNCLEAR_FUEL),
    ("de", "300 Liter tanken", UNCLEAR_FUEL), ("de", "0 tanken", UNCLEAR_FUEL), ("de", "Nicht voll tanken", UNCLEAR_FUEL), ("de", "voll 40 tanken", UNCLEAR_FUEL), ("de", "Muss ich tanken?", UNCLEAR_FUEL),
    ("de", "Reichen 40 Liter?", None), ("de", "Ich habe noch 40 Liter", None), ("de", "Die 40 Liter", None), ("de", "Tank voll", None), ("de", "Reicht der Tank?", None),
    ("de", "Box", None), ("de", "Welche Reifen sind bestellt?", None), ("de", "", None),
    ("en", "Add 40 litres", Fuel(40)), ("en", "I want forty five litres", Fuel(45)), ("en", "one hundred litres of fuel", Fuel(100)), ("en", "add a hundred and ten litres", Fuel(110)),
    ("en", "Refuel 30", Fuel(30)), ("en", "Fill it up", FULL), ("en", "Fill the tank", FULL), ("en", "Full tank please", FULL), ("en", "No fuel", NO_FUEL), ("en", "Don't refuel", NO_FUEL),
    ("en", "How much fuel is ordered?", ASK_FUEL), ("en", "Refuel", UNCLEAR_FUEL), ("en", "Is the tank full?", UNCLEAR_FUEL), ("en", "I have no fuel", UNCLEAR_FUEL)])
def test_how_much_fuel(lang, text, wanted):
    assert parse_fuel(text, lang) == wanted


@pytest.mark.parametrize(("lang", "text", "wanted"), [
    ("de", "Voll tanken und Reifen wechseln", (Order(ALL), FULL)), ("de", "Box, Reifen links und 40 Liter tanken", (Order(LEFT), Fuel(40))),
    ("de", "keine reifen voll tanken", (Order(NONE), FULL)), ("de", "reifen wechseln nicht tanken", (Order(ALL), NO_FUEL)), ("de", "volltanken auf regenreifen wechseln", (WET, FULL)),
    ("de", "Box, nur links", (Order(LEFT),)), ("de", "Box Reifen vorne", (Order(FRONT),)), ("de", "Box 40 Liter tanken", (Fuel(40),)),
    ("de", "Scheibe putzen", (SCREEN,)), ("de", "Mach die Scheibe sauber", (SCREEN,)), ("de", "Neue Scheibe bitte", (SCREEN,)), ("de", "Keine Scheibe", (NO_SCREEN,)), ("de", "Scheibe nicht putzen", (NO_SCREEN,)),
    ("de", "Schnellreparatur", (REPAIR,)), ("de", "Schnelle Reparatur", (REPAIR,)), ("de", "Schaden reparieren", (REPAIR,)), ("de", "Keine Reparatur", (NO_REPAIR,)), ("de", "Box, nicht reparieren", (NO_REPAIR,)),
    ("de", "Box, voll tanken, Reifen wechseln und Scheibe putzen", (Order(ALL), FULL, SCREEN)), ("de", "Schnellreparatur Scheibe putzen 40 Liter tanken und Reifen links", (Order(LEFT), Fuel(40), SCREEN, REPAIR)),
    ("de", "voll tanken keine reifen keine scheibe keine reparatur", (Order(NONE), FULL, NO_SCREEN, NO_REPAIR)), ("de", "Reifen und Scheibe wechseln", (Order(ALL), SCREEN)),
    ("de", "bis zum Ziel tanken und Scheibe putzen", (FINISH, SCREEN)), ("de", "fünf und vierzig liter tanken und scheibe", (Fuel(45), SCREEN)),
    ("de", "scheibe nicht reifen wechseln", UNCLEAR_ALL), ("de", "tanken und reparieren", UNCLEAR_ALL), ("de", "Die Scheibe ist kaputt", UNCLEAR_ALL), ("de", "Scheibe putzen Scheibe nicht putzen", (NO_SCREEN,)),
    ("de", "Was ist bestellt?", ASK_ALL), ("de", "Ist die Reparatur bestellt?", ASK_ALL), ("de", "Welche Reifen und wie viel tanken ist bestellt?", ASK_ALL), ("de", "bestellt", None),
    ("en", "Clean the windscreen", (SCREEN,)), ("en", "No windscreen", (NO_SCREEN,)), ("en", "Fast repair", (REPAIR,)), ("en", "Repair the car", (REPAIR,)), ("en", "No repairs", (NO_REPAIR,)),
    ("en", "Box, fill it up, change tyres and clean the windscreen", (Order(ALL), FULL, SCREEN)), ("en", "What is ordered?", ASK_ALL),
    ("de", "Reifen tanken", UNCLEAR_ALL), ("de", "Welche Reifen sind bestellt?", ASK), ("de", "Tanken", UNCLEAR_FUEL), ("de", "Box", None), ("de", "Wer ist vor mir?", None),
    ("en", "Box, fill it up and change tyres", (Order(ALL), FULL))])
def test_tyres_and_fuel_in_one_sentence(lang, text, wanted):
    assert parse_all(text, lang) == wanted


def test_fuel_never_exceeds_the_tank():
    assert amount(FULL, 109.5) == amount(Fuel(120), 109.5) == Fuel(110, full=True) and amount(Fuel(40), 110.0) == Fuel(40)
    assert amount(FULL, None) is None and amount(Fuel(40), None) == Fuel(40) and amount(NO_FUEL, 110.0) == NO_FUEL


def test_fuel_in_the_menu_is_checked_once():
    check = FuelCheck()

    def menu(litres, box=True):
        return {"work": 0x0F | (0x10 if box else 0), "fuel_add": float(litres)}

    assert check.update(0.0, menu(10), 5.0) is None  # nichts bestellt
    check.expect(Fuel(40), 10.0)
    assert check.update(10.2, menu(10), 5.0) is None and check.update(10.4, menu(39.7), 5.0) is True and check.update(10.6, menu(40), 5.0) is None
    check.expect(Fuel(40), 20.0)
    assert check.update(20.2, menu(40, box=False), 5.0) is None and check.update(22.1, menu(40, box=False), 5.0) is False
    check.expect(NO_FUEL, 30.0)
    assert check.update(30.2, menu(40), 5.0) is None and check.update(30.4, menu(40, box=False), 5.0) is True
    for shown, wanted in ((110, True), (79, True), (77, False), (40, False)):  # iRacing darf "voll" auf den freien Platz kürzen
        check.expect(Fuel(110, full=True), 40.0)
        assert check.update(43.0, {**menu(shown), "tank": 109.5}, 30.0) is wanted
    check.expect(Fuel(40), 50.0)
    assert check.update(53.0, {}, 5.0) is False


def test_menu_is_checked_once():
    check, left = OrderCheck(), Order(LEFT)
    assert check.update(0.0, 0, "dry") is None  # nichts bestellt
    check.expect(left, 10.0)
    assert check.update(10.2, 0x0F, "dry") is None and check.update(10.4, 0x05 | 0x10, "dry") == (True, left) and check.update(10.6, 0x05, "dry") is None
    check.expect(Order(NONE), 20.0)
    assert check.update(21.9, 0x0F, None) is None and check.update(22.1, 0x0F, None) == (False, Order(NONE))
    check.expect(WET, 30.0)
    assert check.update(30.2, 0x0F, "dry") is None and check.update(30.4, 0x0F, "wet") == (True, WET)
    check.expect(WET, 40.0)
    assert check.update(43.0, 0x0F, "dry") == (False, WET)
    check.expect(WET, 50.0)
    assert check.update(53.0, None, None) == (False, WET)


def engineer(lang="de"):
    said = []
    return RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts=frozenset()), said


def bits(*wheels):
    return sum(TYRES[k] for k in wheels)


def test_every_order_has_a_sentence():
    for lang in ("de", "en"):
        eng, said = engineer(lang)
        for wheels in (ALL, NONE, *SIDES.values(), *({k} for k in ALL), {"lf", "rr"}, {"lf", "rf", "lr"}):
            eng.on_tyre_order(True, Order(frozenset(wheels)), {"work": bits(*wheels)})
        for kind in ("wet", "dry"):
            eng.on_tyre_order(True, Order(ALL, kind), {**MENU, "work": 0x0F, "compound": kind})
        assert len(set(said)) == 14 and not any("{" in s for s in said)
    eng, said = engineer()
    eng.set_quiet(True)
    said.clear()
    eng.on_tyre_order(True, Order(ALL), {"work": bits("lf", "rr")})
    eng.on_tyre_order(False, Order(LEFT), {"work": 0x0F})
    eng.on_tyre_order(False, WET, {**MENU, "work": 0x0F, "wet_allowed": False})
    eng.on_tyre_order(False, Order(LEFT), {})
    assert said == ["Reifen bestellt: vorne links und hinten rechts.", "Das hat nicht geklappt. Vier Reifen bestellt.",
                    "Das hat nicht geklappt. Regenreifen sind noch nicht freigegeben. Vier Trockenreifen bestellt.", "Das hat nicht geklappt."]


def drive(steps, enabled=True, **changes):
    """Fährt im Simulator und führt je einen Schritt nach 5 s, 10 s, … aus."""
    source = SimulatedSource(laps=1, seed=1, realtime=False)
    for name, value in changes.items():
        setattr(source, name, value)
    eng, said = engineer()
    session = LiveSession(info=source.session_info(), engineer=eng)
    session.pit_orders = enabled
    todo = list(steps)
    controller = SimpleNamespace(on_enter_car=lambda: None, on_briefing_info=lambda info: None, set_session_type=lambda kind: None, learn_friends=lambda: None)
    answers = []
    for s, _ in feed(source, session, controller):
        if todo and s.session_time >= 5 * (len(steps) - len(todo) + 1):
            answers.append(todo.pop(0)(session))
    return answers, said, source


def test_ordered_by_button_and_voice_and_confirmed_from_the_menu():
    answers, said, source = drive([lambda x: press(x, "tyres"), lambda x: x.on_spoken("nur links")[1], lambda x: x.on_spoken("Welche Reifen sind bestellt?")[1],
                                   lambda x: press(x, "no_tyres")])
    assert said == ["Vier Trockenreifen bestellt.", "Linke Reifen bestellt.", "Linke Reifen bestellt.", "Keine Reifen bestellt."]
    assert answers == ["Reifen angefragt.", "Reifen angefragt.", "Linke Reifen bestellt.", "Reifen angefragt."] and source.pit_info()["work"] == 0


def test_fuel_by_voice():
    answers, said, source = drive([lambda x: x.on_spoken("Ich will 40 tanken")[1], lambda x: x.on_spoken("Box, voll tanken und Reifen wechseln")[1],
                                   lambda x: x.on_spoken("Wie viel tanken ist bestellt?")[1], lambda x: x.on_spoken("Nicht tanken")[1]])
    assert said == ["40 Liter bestellt.", "Vier Trockenreifen bestellt.", "Volltanken bestellt.", "Volltanken bestellt.", "Tanken abbestellt."]
    assert answers == ["Tanken angefragt.", "Reifen angefragt. Tanken angefragt.", "Volltanken bestellt.", "Tanken angefragt."] and not source.pit_info()["work"] & 0x10


def need(add, level=10.0):
    return SimpleNamespace(status=lambda s: {"level": level, "per_lap": 3.0, "to_add": add, "laps_left": 3.0, "laps_to_go": 20.0}, per_lap=3.0, lap_time=90.0, on_lap=lambda lap: None)


def test_how_much_is_missing_to_the_finish():
    def ask(add, tank=60.0, rest=0.5, level=10.0):
        return to_finish({"level": level, "per_lap": 3.0, "to_add": add}, tank, rest)

    assert ask(41.2) == (Fuel(42, finish=True), "ok") and ask(0.0) == (Fuel(0, finish=True), "ok") and ask(41.2, tank=None) == (Fuel(42, finish=True), "ok")
    assert ask(51.4) == (Fuel(52, finish=True), "ok") and ask(51.6) == (Fuel(52, finish=True), "later")  # am Rundenende sind 51,5 l frei
    assert ask(60.5) == ask(80.0) == (Fuel(60, finish=True), "short")
    assert ask(None) is None and to_finish(None, 60.0, 0.5) is None


def fuel_to_finish(add):
    """Bestellt im Simulator bis zum Ziel und liefert Session, Ansagen und Quelle."""
    kept = []

    def order(session):
        kept.append(session)
        session.fuel = need(add)
        return session.on_spoken("Tanke bis zum Ziel")[1]

    _, said, source = drive([order])
    return kept[0], said, source


def test_fuel_to_the_finish():
    assert fuel_to_finish(20.4)[1] == ["21 Liter bestellt. Das reicht bis ins Ziel."]
    assert fuel_to_finish(0.0)[1] == ["Tanken abbestellt. Das reicht bis ins Ziel."]
    assert fuel_to_finish(500.0)[1] == ["Volltanken bestellt. Bis ins Ziel brauchst du noch einen Stopp."]
    assert drive([lambda x: x.on_spoken("Tanke bis zum Ziel")])[1] == ["Deinen Verbrauch kenne ich noch nicht. Fahr erst eine ganze Runde."]
    assert fuel_to_finish(None)[1] == ["Ich weiß nicht, wie lange es noch geht."]


@pytest.mark.parametrize(("add", "by_hand", "sent", "spoken"), [
    (24.6, None, [25], ["25 Liter bestellt. Das reicht bis ins Ziel."]), (20.6, None, [], []), (21.3, None, [22], []),  # ein Liter mehr: ohne Ansage
    (24.6, 30, [], []), (24.6, 0, [], [])])
def test_amount_is_checked_again_at_the_pit_entry(add, by_hand, sent, spoken):
    session, said, source = fuel_to_finish(20.4)
    said.clear()
    if by_hand is not None:
        source.order_fuel(by_hand)  # im Boxenmenü selbst geändert
    ordered, session.fuel, last = [], need(add), session._last
    session.order_fuel = lambda litres: ordered.append(litres) or source.order_fuel(litres)
    info = {"tank": 100.0, "work": 0x10}
    for road in (False, True, True, False, True):  # nur bei der ersten Einfahrt
        session._last = dataclasses.replace(last, on_pit_road=road)
        session.update_pit({**info, "work": source.pit_info()["work"], "fuel_add": source.pit_info()["fuel_add"]})
    assert ordered == sent and [text for text in said if "bestellt" in text] == spoken


def test_a_new_order_replaces_the_one_to_the_finish():
    session, _, source = fuel_to_finish(20.4)
    assert session._to_finish == Fuel(21, finish=True)
    session.last_seen = time.monotonic()
    session.on_spoken("30 Liter tanken")
    assert session._to_finish is None and session._reach == "" and source._fuel_order == 30


def test_fuel_that_cannot_be_ordered(monkeypatch):
    sent = []
    assert drive([lambda x: x.on_spoken("Tanken")[1]], order_fuel=sent.append)[1][0].startswith("Wie viel tanken?")
    assert "sind aus" in drive([lambda x: x.on_spoken("Voll tanken")], enabled=False, order_fuel=sent.append)[1][0] and not sent
    assert drive([lambda x: x.on_spoken("40 Liter tanken")], order_fuel=lambda litres: False)[1] == ["Dafür musst du im Auto sitzen."]
    monkeypatch.setattr(pitorders, "WAIT_S", 0.0)
    assert drive([lambda x: x.on_spoken("40 Liter tanken")], order_fuel=lambda litres: True)[1] == ["Das hat nicht geklappt. Tanken abbestellt."]
    plain = SimulatedSource.pit_info
    monkeypatch.setattr(SimulatedSource, "pit_info", lambda self: {**plain(self), "tank": None})
    assert drive([lambda x: x.on_spoken("Voll tanken")], order_fuel=sent.append)[1] and not sent


def test_fuel_sentences_in_both_languages():
    for reach in ("ok", "later", "short"):
        for lang in ("de", "en"):
            eng, said = engineer(lang)
            eng.on_fuel_order(True, {"work": 0x10, "fuel_add": 40.0, "tank": 100.0}, reach)
            eng.on_fuel_order(False, {"work": 0x10, "fuel_add": 40.0, "tank": 100.0}, reach)
            assert said[0].startswith("40 ") and said[0].count(".") == 2 and eng._t[f"refuel_{reach}"] not in said[1]
    for lang, wanted in (("de", ["40 Liter bestellt.", "Volltanken bestellt.", "Tanken abbestellt."]), ("en", ["40 litres ordered.", "Full tank ordered.", "No fuel ordered."])):
        eng, said = engineer(lang)
        for work, add in ((0x10, 40.0), (0x10, 100.0), (0, 40.0)):
            eng.on_fuel_order(True, {"work": work, "fuel_add": add, "tank": 100.0})
        assert said == wanted


def test_questions_about_fuel_stay_questions():
    eng, _ = engineer()
    session = LiveSession(engineer=eng)
    for text in ("Wie viel muss ich noch tanken?", "Muss ich bis zum Ziel tanken?", "Muss ich tanken?", "Muss ich noch tanken?", "Reicht der Sprit?"):
        assert session.on_spoken(text)[0].intents == ("fuel",)


def test_windscreen_and_fast_repair():
    answers, said, source = drive([lambda x: x.on_spoken("Box, voll tanken, Reifen wechseln, Scheibe putzen und Schnellreparatur")[1], lambda x: x.on_spoken("Was ist bestellt?")[1],
                                   lambda x: x.on_spoken("Keine Reparatur")[1], lambda x: x.on_spoken("Was ist bestellt?")[1]])
    everything = ["Vier Trockenreifen bestellt.", "Volltanken bestellt.", "Neue Scheibe bestellt.", "Schnellreparatur bestellt."]
    assert said == [*everything, " ".join(everything), "Schnellreparatur abbestellt.", " ".join(everything[:3])]
    assert answers[0] == "Reifen angefragt. Tanken angefragt. Angefragt." and answers[2] == "Angefragt." and source.pit_info()["work"] == 0x3F


def test_fast_repair_only_if_there_is_one(monkeypatch):
    plain, sent = SimulatedSource.pit_info, []
    monkeypatch.setattr(SimulatedSource, "pit_info", lambda self: {**plain(self), "fast_repairs": 0, "work": plain(self)["work"] | 0x40})  # iRacing setzt das Häkchen trotzdem
    _, said, _ = drive([lambda x: x.on_spoken("Reifen links und Schnellreparatur"), lambda x: x.on_spoken("Was ist bestellt?"), lambda x: x.on_spoken("Keine Reparatur")], order_tyres=lambda order: sent.append(order))
    assert said[0].startswith("Eine Schnellreparatur hast du nicht mehr") and "reparatur" not in said[1] and said[2] == "Schnellreparatur abbestellt." and not sent


def test_fuel_windscreen_and_repair_by_button():
    def refuel(session):
        session.fuel = need(20.4)
        return press(session, "refuel")

    _, said, source = drive([refuel, lambda x: press(x, "no_fuel"), lambda x: press(x, "tearoff"), lambda x: press(x, "fast_repair"), lambda x: press(x, "tearoff"), lambda x: press(x, "fast_repair")])
    assert said == ["21 Liter bestellt. Das reicht bis ins Ziel.", "Tanken abbestellt.", "Neue Scheibe bestellt.", "Schnellreparatur bestellt.", "Scheibe abbestellt.", "Schnellreparatur abbestellt."]
    assert drive([lambda x: press(x, "refuel")])[1] == ["Deinen Verbrauch kenne ich noch nicht. Fahr erst eine ganze Runde."]


def test_second_press_counts_before_the_menu_shows_the_first():
    check = ExtraCheck()
    assert check.toggled("tearoff", {}) == check.toggled("tearoff", {"work": 0}) == SCREEN and check.toggled("tearoff", {"work": 0x20}) == Extra("tearoff", on=False)
    check.expect(SCREEN, 10.0)
    assert check.toggled("tearoff", {"work": 0}) == Extra("tearoff", on=False)


@pytest.mark.parametrize("clear", [lambda x: press(x, "no_service"), lambda x: x.on_spoken("Alles abbestellen")[1]], ids=["Knopf", "Sprache"])
def test_cancel_everything_says_one_sentence(clear):
    answers, said, source = drive([lambda x: x.on_spoken("Box, voll tanken, Reifen wechseln, Scheibe putzen und Schnellreparatur")[1], clear])
    assert said[4:] == ["Alles abbestellt."] and answers[1] == "Angefragt." and source.pit_info()["work"] == 0


def test_cancel_everything_replaces_what_is_still_pending():
    """Direkt nach einer Bestellung gedrückt: Die erste wird nicht mehr als misslungen gemeldet, und umgekehrt."""
    def both(first, second):
        def step(session):
            press(session, first)
            return press(session, second)
        return step

    assert drive([both("tyres", "no_service")])[1] == ["Alles abbestellt."]
    assert drive([both("no_service", "tyres")])[1] == ["Vier Trockenreifen bestellt."]


def test_cancel_everything_that_did_not_work():
    check = ClearCheck()
    check.expect(10.0)
    assert check.update(10.2, {"work": 0x10, "fuel_add": 40.0}) is None and check.update(12.1, {"work": 0x10, "fuel_add": 40.0}) is False and check.update(12.3, {"work": 0}) is None
    for lang, failed in (("de", "Das hat nicht geklappt. Keine Reifen bestellt. 40 Liter bestellt."), ("en", "That did not work. No tyres ordered. 40 litres ordered.")):
        eng, said = engineer(lang)
        eng.on_clear_order(False, {"work": 0x10, "fuel_add": 40.0, "tank": 100.0})
        assert said == [failed]


def test_fast_repair_that_is_gone_does_not_keep_the_stop_ordered():
    check = ClearCheck()
    check.expect(10.0)
    assert check.update(10.2, {"work": 0x40, "fast_repairs": 0}) is True  # iRacing lässt das Häkchen stehen


@pytest.mark.parametrize(("lang", "text"), [("de", "Alles abbestellen"), ("de", "Box, bitte alles abwählen"), ("de", "Bestell alles ab"), ("de", "bestellt alles ab"), ("de", "Alles für den nächsten Stopp abbestellen"),
                                            ("en", "Cancel everything"), ("en", "Please clear everything for the next stop")])
def test_sentences_that_cancel_everything(lang, text):
    assert parse_all(text, lang) == NOTHING and switches.parse(words(text), lang) is None


@pytest.mark.parametrize(("lang", "text"), [("de", "Nicht alles abbestellen"), ("de", "Ist alles abbestellt?"), ("de", "Alles klar"), ("de", "Alles gut"), ("en", "Everything is fine"), ("en", "Is everything clear?")])
def test_sentences_that_do_not(lang, text):
    assert parse_all(text, lang) != NOTHING


def test_speech_recognition_knows_the_words_for_cancelling():
    """Ohne sie hörte sie „Reifen bestellen“ statt „Reifen abbestellen“."""
    assert {"abbestellen", "abwählen", "alles", "ab"} <= set(vocabulary("de")) and {"cancel", "clear", "everything"} <= set(vocabulary("en"))


def test_extras_are_checked_once():
    check = ExtraCheck()
    check.expect(SCREEN, 10.0)
    check.expect(NO_REPAIR, 10.0)
    assert check.update(10.2, {"work": 0x40}) == [] and check.update(10.4, {"work": 0x60}) == [(True, "tearoff")]
    assert check.update(12.1, {"work": 0x60}) == [(False, "fast_repair")] and check.update(12.3, {"work": 0}) == []
    assert ordered_extra({}, "tearoff") is None and ordered_extra({"work": 0x40, "fast_repairs": None}, "fast_repair") and not ordered_extra({"work": 0x40, "fast_repairs": 0}, "fast_repair")
    for lang in ("de", "en"):
        eng, said = engineer(lang)
        for kind, bit in (("tearoff", 0x20), ("fast_repair", 0x40)):
            eng.on_extra_order(True, kind, {"work": bit})
            eng.on_extra_order(True, kind, {"work": 0})
            eng.on_extra_order(False, kind, {"work": 0})
        assert len(set(said)) == 6


def test_unclear_extras_ask_and_questions_stay_questions():
    _, said, _ = drive([lambda x: x.on_spoken("Die Scheibe ist kaputt")], order_extra=lambda kind, on: pytest.fail("bestellt"))
    assert said[0].startswith("Was soll die Crew machen?")
    session = LiveSession(engineer=engineer()[0])
    assert session.on_spoken("Wie lange dauert die Reparatur?")[0].intents == session.on_spoken("Muss ich reparieren?")[0].intents == ("damage",)


def test_wet_and_dry_tyres():
    _, said, _ = drive([lambda x: x.on_spoken("Auf Regenreifen wechseln"), lambda x: x.on_spoken("Reifen vorne wechseln"), lambda x: press(x, "tyres"), lambda x: x.on_spoken("Auf Trockenreifen wechseln")])
    assert said == ["Vier Regenreifen bestellt.", "Vordere Reifen bestellt.", "Vier Regenreifen bestellt.", "Vier Trockenreifen bestellt."]


def test_car_without_wet_tyres(monkeypatch):
    plain = SimulatedSource.pit_info
    monkeypatch.setattr(SimulatedSource, "pit_info", lambda self: {**plain(self), "compounds": ["dry"]})
    sent = []
    assert drive([lambda x: x.on_spoken("Auf Regenreifen wechseln")[1]], order_tyres=sent.append)[1] == ["Für dieses Auto gibt es keine Regenreifen."] and not sent
    assert drive([lambda x: press(x, "tyres")])[1] == ["Vier Reifen bestellt."]  # ohne Regenreifen nennt er die Mischung nicht


def test_nothing_is_sent_when_off_or_unclear():
    sent = []
    off = drive([lambda x: press(x, "tyres"), lambda x: x.on_spoken("Reifen wechseln")[1]], enabled=False, order_tyres=sent.append)
    unclear = drive([lambda x: x.on_spoken("Wie sind die Reifen?")[1], lambda x: x.on_spoken("Die Reifen hinten bauen ab")[1]], order_tyres=sent.append)
    assert sent == [] and all("sind aus" in text for text in off[1]) and all(text.startswith("Welche Reifen?") for text in unclear[1])


def test_menu_that_does_not_react_is_reported(monkeypatch):
    monkeypatch.setattr(pitorders, "WAIT_S", 0.0)
    assert drive([lambda x: press(x, "tyres")], order_tyres=lambda order: True)[1] == ["Das hat nicht geklappt. Keine Reifen bestellt."]
    assert drive([lambda x: press(x, "tyres")], order_tyres=lambda order: False)[1] == ["Dafür musst du im Auto sitzen."]


def test_only_while_driving():
    eng, said = engineer()
    session = LiveSession(engineer=eng)
    session.pit_orders, session.order_tyres = True, lambda order: pytest.fail("bestellt")
    press(session, "tyres")
    session.last_seen = time.monotonic() - 10
    press(session, "no_tyres")
    assert said == ["Dafür musst du im Auto sitzen."] * 2


def test_weather_questions_stay_weather():
    eng, _ = engineer()
    session = LiveSession(engineer=eng)
    assert session.on_spoken("Brauche ich Regenreifen?")[0].intents == ("weather",)


def test_commands_for_iracing(monkeypatch):
    class Modes:
        clear_tires, lf, rf, lr, rr, tc, fuel, clear_fuel, ws, clear_ws, fr, clear_fr = 7, 3, 4, 5, 6, 12, 2, 11, 1, 9, 8, 10

    monkeypatch.setitem(sys.modules, "irsdk", SimpleNamespace(PitCommandMode=Modes))
    sent = []
    source = object.__new__(IRacingSource)
    kinds = [{"TireIndex": 0, "TireCompoundType": "Hard"}, {"TireIndex": 1, "TireCompoundType": "Soft"}, {"TireIndex": 2, "TireCompoundType": "Wet"}]

    class Menu(dict):
        is_initialized = is_connected = True

        def pit_command(self, mode, var=0):
            sent.append((mode, var))

    source._ir = Menu(DriverInfo={"DriverTires": kinds}, PitSvTireCompound=2, PlayerTireCompound=1)
    assert source.order_tyres(Order(LEFT)) and source.order_tyres(Order(NONE))
    assert sent == [(7, 0), (3, 0), (5, 0), (7, 0)]  # erst alles abwählen; 0 = eingestellter Luftdruck
    source._ir.is_connected = False
    assert not source.order_tyres(Order(ALL)) and len(sent) == 4
    source._ir.is_connected = True
    sent.clear()
    assert source.order_tyres(WET) and source.order_tyres(DRY)
    assert [s for s in sent if s[0] == 12] == [(12, 2), (12, 1)] and len(sent) == 12  # trocken: die Mischung, die gerade drauf ist
    source._ir["DriverInfo"] = {"DriverTires": kinds[:2]}
    assert not source.order_tyres(WET)
    sent.clear()
    assert source.order_fuel(40) and source.order_fuel(0) and sent == [(2, 40), (11, 0)]  # (2, 0) hieße "wie zuvor"
    sent.clear()
    assert all(source.order_extra(o.kind, o.on) for o in (SCREEN, NO_SCREEN, REPAIR, NO_REPAIR)) and [mode for mode, _ in sent] == [1, 9, 8, 10]
    source._ir.is_connected = False
    assert not source.order_fuel(40) and not source.order_extra("tearoff", True)


def test_pit_stop_fills_what_was_ordered():
    source = SimulatedSource(laps=1, seed=1, realtime=False)
    source.order_fuel(12)
    assert source.pit_info()["work"] == 0x10 and source.pit_info()["fuel_add"] == 12.0
    source._pit = "in"
    source._pit_step(0.0, 0.999, 10.0, 5.0, 0.1)
    assert source._pit == "stall" and source.pit_info()["fuel_add"] == 12.0 and source._fuel_order is None


def test_fast_repair_in_the_simulator_saves_the_repair():
    source = SimulatedSource(laps=1, seed=1, realtime=False, repair=40.0)
    source.order_extra("fast_repair", True)
    source.order_extra("tearoff", True)
    assert source.pit_info()["work"] == 0x60 and source.pit_info()["fast_repairs"] == 1
    source._pit = "in"
    source._pit_step(0.0, 0.999, 10.0, 5.0, 0.1)
    assert source.pit_info()["repair"] == 0.0 and source.pit_info()["fast_repairs"] == 0


def test_pit_stop_changes_only_what_was_ordered():
    source = SimulatedSource(laps=1, seed=1, realtime=False)
    source._pit_fuel, source._pit_at, source._pit_until = 5.0, 0.0, 100.0
    source._state = (1.0, 1, 0.0)
    assert source.pit_info()["work"] == 0x1F
    source.order_tyres(Order(LEFT))
    assert source.pit_info()["work"] == 0x15
    source._state = (95.0, 1, 0.0)
    assert source.pit_info()["work"] == 0x10 and source._tyres == NONE


@pytest.mark.parametrize("text, litres", [("tanke elf liter", 11), ("tanke zwölf liter", 12), ("dreizehn liter tanken", 13), ("tanke einunddreißig liter", 31), ("tanke neuen liter", 9), ("tanke einen liter", 1),
                                          ("tanke einhundert zwei liter", 102), ("tanke hundert zehn liter", 110), ("tanke einhundert liter", 100)])
def test_amounts_as_the_recognition_hears_them(text, litres):
    assert parse_fuel(text, "de") == Fuel(litres)
    assert parse_fuel("neuen tanken", "de") == UNCLEAR_FUEL  # ohne Liter ist es keine Neun


@pytest.mark.parametrize("lang, text, expected", [
    ("de", "Reifen nicht abbestellen", "unclear"), ("de", "Tanken nicht abbestellen", "unclear_fuel"), ("de", "Scheibe nicht abwählen", "unclear_all"),
    ("de", "Nicht alles abbestellen", None), ("en", "Don't cancel tyres", "unclear"), ("en", "Don't cancel fuel", "unclear_fuel"), ("en", "Don't cancel the repair", "unclear_all"),
])
def test_not_cancelling_cancels_nothing(lang, text, expected):
    assert pitorders.parse_all(text, lang) == expected


def test_two_different_noes_are_still_two_orders():
    assert pitorders.parse_all("Keine Reifen und Tanken abbestellen", "de") == (pitorders.Order(pitorders.NONE), pitorders.Fuel(0))


@pytest.mark.parametrize("lang, text", [
    ("de", "Beide linken Reifen wechseln"), ("de", "Beide Vorderreifen wechseln"), ("de", "Die beiden Hinterreifen wechseln"), ("de", "Keinen Reifen wechseln"),
    ("de", "Reifen auf der linken Seite wechseln"), ("de", "Tanke bis zum Rennende"), ("en", "Change both front tyres"), ("en", "Change left side tyres"),
])
def test_recognition_knows_every_word_of_an_order(lang, text):
    """Fehlt der Erkennung ein Wort, hört sie ein ähnliches: "bald Vorderreifen wechseln"."""
    assert isinstance(pitorders.parse_all(text, lang), tuple)
    assert set(words(text)) <= set(vocabulary(lang))
