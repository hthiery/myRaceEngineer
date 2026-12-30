import json

import pytest

from myraceengineer import cornernames
from myraceengineer.cornernames import corners, next_corner
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession, press
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import NullSpeaker


def test_file_is_complete_and_names_its_source():
    data = json.loads(cornernames.FILE.read_text(encoding="utf-8"))
    assert "Lovely Sim Racing" in data["copyright"] and "CC BY-NC-SA 4.0" in data["license"] and data["changes"]
    for track, rows in data["tracks"].items():
        starts = [at for at, _ in rows]
        assert track == track.lower() and len(rows) >= 3 and starts == sorted(starts) and 0 <= starts[0] and starts[-1] < 1, track
        assert all(label is None or isinstance(label, int) or label.strip() for _, label in rows), track
    assert len(data["tracks"]) == 97  # steht so in der Doku


@pytest.mark.parametrize(("pct", "name"), [(0.0036, "Hatzenbach"), (0.05, "Hoheneichen"), (0.085, "Quiddelbacher Höhe"), (0.99, "Hatzenbach")])
def test_next_corner_on_the_nordschleife(pct, name):
    corner = next_corner(corners("nurburgring nordschleife"), pct)
    assert corner is not None and corner.name == name


def ask(lang, track, pct):
    engineer = RaceEngineer(NullSpeaker(), lang=lang, track_name=track)
    engineer._prev_pct = pct
    engineer.quiet = True  # gefragt wird auch bei Funkstille geantwortet
    text = engineer.ask_corner_name()
    assert engineer.history[-1]["text"] == text
    return text


def test_answers():
    assert ask("de", "Monza Full", 0.1) == "Prima Variante"
    assert ask("de", "longbeach", 0.0) == "Kurve 1." and ask("en", "longbeach", 0.0) == "Turn 1."
    assert ask("de", "lemans full", None) and corners("silverstone 2019 gp")
    unknown = "Für diese Strecke habe ich keine Kurvennamen."
    assert ask("de", None, 0.5) == ask("de", "gibt es nicht", 0.5) == unknown
    engineer = RaceEngineer(NullSpeaker())
    engineer.named_corners = (cornernames.NamedCorner(0.5), cornernames.NamedCorner(0.8, number="8a"))
    engineer._prev_pct = 0.4
    assert engineer.ask_corner_name() == "Die nächste Kurve hat keinen Namen."
    engineer._prev_pct = 0.6
    assert engineer.ask_corner_name() == "Kurve 8a."


def test_button_in_the_simulator_from_the_first_lap():
    source = SimulatedSource(laps=1, seed=1, realtime=False)
    info = source.session_info()
    session = LiveSession(info=info, engineer=RaceEngineer(NullSpeaker(), track_name=info.track_name))
    heard = []
    for s in source.samples():
        session.process(s)
        text = press(session, "corner_name")
        if not heard or heard[-1] != text:
            heard.append(text)
    assert heard[:5] == ["Boxenkurve", "Waldbogen", "Haarnadel", "Kurve 4.", "Zielkurve"]
