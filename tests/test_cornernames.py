import json

import pytest

from myraceengineer import cornernames
from myraceengineer.analysis import Corner
from myraceengineer.controller import LiveController
from myraceengineer.cornernames import corners, next_corner
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession, press
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.cornerspeech import SOUNDS_DE
from myraceengineer.voice.piper_worker import spoken
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker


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


def drive(track="monza full", lang="de", length=5750.0, speed=60.0, laps=1.0, start=0.0, before=lambda e: None, pits=False):
    """Mit festem Tempo fahren; liefert (Position, Name) der angesagten Kurven."""
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts=frozenset(), track_length_m=length, track_name=track)
    before(engineer)
    said.clear()
    heard, step = [], speed / 10 / length
    for i in range(int(laps / step)):
        at = start + i * step
        engineer.on_sample(TelemetrySample(session_time=i / 10, lap=1 + int(at), lap_dist_pct=at % 1.0, speed=speed, throttle=1.0, brake=0.0, clutch=1.0,
                                           steering=0.0, gear=4, rpm=6000, lat_accel=0.0, long_accel=0.0, on_pit_road=pits), None)
        heard += [(at, text) for text in said]
        said.clear()
    return heard


def test_each_corner_is_named_once_shortly_before_it():
    heard = drive(before=lambda e: e.toggle_corner_names(), laps=2)
    names = [text for _, text in heard]
    assert names[:3] == ["Prima Variante", "Curva Biassono", "Seconda Variante"] and len(names) == 16 and names[:8] == names[8:]
    assert heard[0][0] == pytest.approx(0.143 - 3 * 60 / 5750, abs=0.002)
    slow = drive(before=lambda e: e.toggle_corner_names(), speed=30)
    assert slow[0][0] > heard[0][0]  # nach Zeit, nicht nach Strecke
    assert drive("longbeach", "en", before=lambda e: e.toggle_corner_names())[0][1] == "Turn 1."


def test_off_until_the_button_and_after_the_second_press():
    assert drive() == []
    assert drive(before=lambda e: (e.toggle_corner_names(), e.toggle_corner_names())) == []
    assert drive(before=lambda e: e.toggle_corner_names(), pits=True) == []
    assert drive(before=lambda e: (e.toggle_corner_names(), e.set_quiet(True))) == []


def test_answers_of_the_button():
    engineer = RaceEngineer(NullSpeaker(), track_name="Monza Full")
    engineer.quiet = True  # die Antwort kommt auch bei Funkstille
    assert [engineer.toggle_corner_names() for _ in range(3)] == ["Kurvennamen an.", "Kurvennamen aus.", "Kurvennamen an."]
    assert engineer.history[-1]["text"] == "Kurvennamen an."
    unknown = RaceEngineer(NullSpeaker(), lang="en", track_name="gibt es nicht")
    assert unknown.toggle_corner_names() == unknown.toggle_corner_names() == "I have no corner names for this track." and not unknown.naming


def test_corner_without_a_name_is_skipped():
    def two(engineer):
        engineer.named_corners = (cornernames.NamedCorner(0.3), cornernames.NamedCorner(0.6, number="8a"))
        engineer.toggle_corner_names()
    assert [text for _, text in drive(before=two)] == ["Kurve 8a."]


def test_button_in_the_simulator_from_the_first_lap():
    source = SimulatedSource(laps=1, seed=1, realtime=False)
    info, said = source.session_info(), []
    session = LiveSession(info=info, engineer=RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts=frozenset(),
                                                           track_length_m=info.track_length_m, track_name=info.track_name))
    assert press(session, "corner_name") == "Kurvennamen an."
    for s in source.samples():
        session.process(s)
    assert [x for x in said if x in ("Boxenkurve", "Waldbogen", "Haarnadel", "Kurve 4.", "Zielkurve")][:5] == ["Boxenkurve", "Waldbogen", "Haarnadel", "Kurve 4.", "Zielkurve"]


def test_spelled_out_names_exist_and_use_only_sounds_the_voice_knows():
    data = json.loads(cornernames.FILE.read_text(encoding="utf-8"))["tracks"]
    names = {label for rows in data.values() for _, label in rows}
    assert set(SOUNDS_DE) <= names  # sonst griffe die Lautschrift nie
    assert set("".join(SOUNDS_DE.values())) <= set("abdefhijklmnoprstuvxyz ŋçøœɐɑɔəɛɜɡɪɾʃʊʏʒˈˌː")
    assert spoken("Mutkurve", "de") == "[[ mˈuːtkʊɐvə ]]" and spoken("Mutkurve", "en") == "Mutkurve"
    assert spoken("Hatzenbach", "de") == "Hatzenbach"


def test_names_are_spelled_out_inside_a_tip_but_not_in_ordinary_text():
    assert spoken("Raidillon, Teil 2: passt, weiter so.", "de") == "[[ rˌɛdiːjˈɔŋ, ]] Teil 2: passt, weiter so."
    assert spoken("Sauber, Eau Rouge: 2 Zehntel schneller. The Kink: gleich schnell.", "de") == (
        "Sauber, [[ oː rˈuːʃ: ]] 2 Zehntel schneller. [[ zə kˈɪŋk: ]] gleich schnell.")
    for text in ("Im Club ist Platz.", "Der Club, und mehr.", "Noble Runde."):
        assert spoken(text, "de") == text
    assert spoken("The Kink: fine.", "en") == "The Kink: fine."


def corner(number, apex):
    return Corner(number=number, apex_pct=apex, start_pct=apex - 0.01, end_pct=apex + 0.01, min_speed_kmh=100)


def test_tips_call_a_corner_like_the_names_do():
    engineer = RaceEngineer(NullSpeaker(), track_name="longbeach")
    assert engineer.corner_label(corner(8, 0.799)) == "Kurve 9"  # selbst gezählt wäre es die 8
    assert engineer._about("tip", corner(8, 0.799), tips="später bremsen") == "Kurve 9: später bremsen."
    assert engineer.corner_label(corner(1, 0.059)) == "Kurve nach Start und Ziel"
    english = RaceEngineer(NullSpeaker(), lang="en", track_name="longbeach")
    assert english._about("tip", corner(8, 0.799), tips="brake later") == "Turn 9: brake later."
    assert RaceEngineer(NullSpeaker(), track_name="spielberg gp").corner_label(corner(2, 0.325)) == "Remus"
    assert RaceEngineer(NullSpeaker(), track_name="gibt es nicht").corner_label(corner(2, 0.325)) == "Kurve 2"


def test_several_corners_in_one_named_section_get_parts():
    engineer = RaceEngineer(NullSpeaker(), track_name="nurburgring nordschleife")
    found = [corner(2, 0.021), corner(3, 0.049), corner(4, 0.063), corner(5, 0.074)]
    engineer._corner_cache = (None, None, found)
    assert [engineer.corner_label(c) for c in found] == ["Hatzenbach", "Hatzenbach, Teil 2", "Hatzenbach, Teil 3", "Hoheneichen"]


def test_no_name_right_after_a_tip_for_the_same_corner():
    def told(engineer):
        engineer.toggle_corner_names()
        engineer._given = {3: corner(3, 0.383)}
    assert "Seconda Variante" not in [t for _, t in drive(before=told)]
    assert "Seconda Variante" in [t for _, t in drive(before=lambda e: e.toggle_corner_names())]


def test_the_switch_is_remembered():
    store = SettingsStore(None)
    source = SimulatedSource(laps=1, seed=1, realtime=False)
    info = source.session_info()

    def controller():
        engineer = RaceEngineer(NullSpeaker(), track_name=info.track_name, track_length_m=info.track_length_m)
        made = LiveController(store, LiveSession(info=info, engineer=engineer), engineer, info, lambda voice: NullSpeaker())
        made._apply_engineer(store.get())
        return made

    first = controller()
    assert not first.engineer.naming and first.on_button("corner_name") == "Kurvennamen an."
    assert store.get()["engineer"]["corner_names"] is True
    second = controller()  # nächste Session
    assert second.engineer.naming and second.on_button("corner_name") == "Kurvennamen aus."
    assert store.get()["engineer"]["corner_names"] is False


def test_unknown_track_keeps_the_choice():
    engineer = RaceEngineer(NullSpeaker(), track_name="gibt es nicht")
    engineer.configure(corner_names=True)
    assert engineer.toggle_corner_names() == "Für diese Strecke habe ich keine Kurvennamen." and engineer.naming
