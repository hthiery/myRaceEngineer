"""Kurve zum Üben per Sprache und Knopf wählen."""

import pytest
from test_engineer import run_laps

from myraceengineer import pitorders, switches
from myraceengineer.cornernames import NamedCorner
from myraceengineer.engineer import RaceEngineer
from myraceengineer.laps import ReferenceLap
from myraceengineer.live import LiveSession, press
from myraceengineer.phrases import TEXT
from myraceengineer.practice import ALL, LAST, NEXT, parse
from myraceengineer.understanding import words
from myraceengineer.voice.speaker import NullSpeaker


@pytest.mark.parametrize("lang, text, wish", [
    ("de", "Diese Kurve üben", LAST), ("de", "Kurve üben", LAST), ("de", "Ich will die letzte Kurve üben", LAST), ("de", "Nächste Kurve üben", NEXT),
    ("de", "Übe Kurve fünf", 5), ("de", "Kurve 12 üben", 12), ("de", "Kurve eins trainieren", 1), ("de", "Übe Kurve einundzwanzig", 21),
    ("de", "Alle Kurven", ALL), ("de", "Wieder alle Kurven üben", ALL), ("de", "Nicht mehr üben", ALL), ("de", "Üben aus", ALL), ("de", "Diese Kurve nicht mehr üben", ALL),
    ("en", "Practise this corner", LAST), ("en", "Practice the next corner", NEXT), ("en", "Let's work on turn three", 3), ("en", "All corners please", ALL),
    ("en", "Stop practising", ALL), ("en", "practice turn 7", 7)])
def test_wishes(lang, text, wish):
    assert parse(words(text), lang) == wish
    assert switches.parse(words(text), lang) is None and not isinstance(pitorders.parse_all(text, lang), tuple)


@pytest.mark.parametrize("lang, text", [
    ("de", "Tipp für die nächste Kurve"), ("de", "Welche Kurve üben wir?"), ("de", "Kurvennamen aus"), ("de", "Wie war die Zeit in allen Kurven"), ("de", "Üben"),
    ("de", "Funkstille aus"), ("de", "Alle Reifen"), ("de", "Runde üben"),
    ("en", "Any tip for the next corner?"), ("en", "Does this turn work"), ("en", "Is it my turn"), ("en", "How long is practice"), ("en", "practice")])
def test_everything_else_is_no_wish(lang, text):
    assert parse(words(text), lang) is None


@pytest.fixture
def coached():
    lap = run_laps(1, 4)[0]
    engineer = RaceEngineer(NullSpeaker(), callouts={"corners"}, track_length_m=4000.0)
    engineer.configure(mode="coaching")
    session = LiveSession(engineer=engineer)

    def at(pct):
        engineer._prev_pct = pct
    return session, engineer, at, lambda: engineer.on_lap(lap, ReferenceLap(lap))


def chosen(engineer):
    practice = engineer.coach_view()["practice"]
    return next(c["corner"] for c in engineer.coach_view()["corners"] if c["at"] == practice["at"]) if practice else None


def test_picks_the_corner_that_is_meant(coached):
    session, engineer, at, compare = coached
    at(0.5)
    assert session.on_spoken("Diese Kurve üben")[1] == TEXT["de"]["ask_no_data"]  # noch keine Kurven bekannt
    compare()
    corners = engineer._known_corners()
    first, second, last = corners[0], corners[1], corners[-1]
    at(first.apex_pct + 0.01)
    heard, answer = session.on_spoken("Diese Kurve üben")
    assert (heard.kind, heard.intents) == ("sure", ("practise",)) and answer.startswith("Wir üben") and chosen(engineer) == "Kurve 1"
    session.on_spoken("Nächste Kurve üben")
    assert chosen(engineer) == "Kurve 2"
    at(second.apex_pct - 0.001)  # noch vor dem Scheitel, aber schon auf der Bremse
    session.on_spoken("Kurve üben")
    assert chosen(engineer) == "Kurve 2"
    at(0.0)  # über die Linie: die letzte der vorigen Runde
    session.on_spoken("Kurve üben")
    assert chosen(engineer) == engineer._about("corner_only", last)
    session.on_spoken("Übe Kurve zwei")
    assert chosen(engineer) == "Kurve 2"
    assert session.on_spoken("Übe Kurve neunzig")[1] == TEXT["de"]["practice_unknown"] and chosen(engineer) == "Kurve 2"
    assert session.on_spoken("Alle Kurven")[1] == TEXT["de"]["practice_off"] and chosen(engineer) is None


def test_numbers_are_the_official_ones(coached):
    session, engineer, at, compare = coached
    compare()
    corners = engineer._known_corners()
    engineer.named_corners = tuple(NamedCorner(max(0.0, c.apex_pct - 0.02), **label) for c, label in zip(corners, ({"name": "Haarnadel"}, {"number": "5"}, {"number": "8a"}, {"number": "8b"})))
    at(0.0)
    session.on_spoken("Übe Kurve fünf")
    assert engineer._practice.apex == corners[1].apex_pct
    session.on_spoken("Übe Kurve acht")
    assert engineer._practice.apex == corners[2].apex_pct
    assert session.on_spoken("Übe Kurve eins")[1] == TEXT["de"]["practice_unknown"]  # sie hat hier einen Namen, geraten wird nicht


def test_button_practises_and_goes_back(coached):
    session, engineer, at, compare = coached
    compare()
    at(engineer._known_corners()[0].apex_pct + 0.01)
    assert press(session, "practise").startswith("Wir üben Kurve 1") and press(session, "practise") == TEXT["de"]["practice_off"] and chosen(engineer) is None
    engineer.configure(mode="training")
    assert press(session, "practise") == TEXT["de"]["practice_coaching"] == session.on_spoken("Diese Kurve üben")[1]


def test_own_phrases_come_first(coached):
    session, engineer, _, _ = coached
    session.phrases = {"de": {"corner": ["kurve üben"]}}
    assert session.on_spoken("Kurve üben")[0].intents == ("corner",) and session.on_spoken("Diese Kurve üben")[0].intents == ("practise",)
