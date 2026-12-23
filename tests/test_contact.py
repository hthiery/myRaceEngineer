"""Wer hat wen getroffen: Urteil, Kommentar und Simulation."""

import pytest

from myraceengineer.contact import ContactJudge
from myraceengineer.controller import LiveController
from myraceengineer.feed import feed, make_engineer
from myraceengineer.gaps import CarState
from myraceengineer.live import LiveSession
from myraceengineer.settings import SettingsError, SettingsStore, validate
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker

LENGTH, HIT = 4000.0, 3.0


def crash(jolt, cars, speed=50.0, brake=0.0, judge=None, start=0.0, off_until=None, spread=0.1):
    """5 s Fahrt mit einem Ruck (m/s) nach 3 s; cars: (Nummer, Abstand beim Stoß in m, Annäherung in m/s)."""
    judge, verdicts = judge or ContactJudge(LENGTH), []
    for i in range(300):
        t = i / 60
        dv = jolt * min(1.0, max(0.0, (t - HIT) / spread))
        verdicts.append(judge.on_sample(TelemetrySample(
            start + t, 1, 0.3 + t * speed / LENGTH, speed + dv, 0, brake, 1, 0, 4, 6000, 0, 0, incidents=0,
            off_track=off_until is not None and t < off_until), contact=i == int(HIT * 60) + 12))
        if i % 15 == 0:
            me = CarState(0, "7", "Du", 1, 0.3 + t * speed / LENGTH)
            judge.on_cars([me, *(CarState(n, str(n), f"Auto {n}", 1, me.pct + (d + (1 if d > 0 else -1) * c * (HIT - t)) / LENGTH)
                                 for n, d, c in cars)], 0)
    found = [v for v in verdicts if v is not None]
    assert len(found) == 1
    return found[0]


def test_clear_cases():
    v = crash(1.5, [(9, -4.6, 4)])
    assert (v.kind, v.number, v.name, v.count) == ("hit", "9", "Auto 9", 1) and "+1.5" in v.reason
    assert crash(0.5, [(9, -4.6, 4)], brake=0.8).kind == "hit"
    v = crash(-3.0, [(9, 4.6, 4)])
    assert (v.kind, v.number) == ("own", "9")
    assert crash(-5.0, [(9, 4.6, 4)], brake=0.8).kind == "own"



def test_nearest_car_counts_in_a_queue():
    queue = [(5, -9.0, 4), (9, -4.6, 4), (8, 5.0, 0.5)]
    assert crash(1.5, queue).number == "9"
    v = crash(-3.0, [(5, -5.9, 1), (9, 4.6, 4)])
    assert (v.kind, v.number) == ("own", "9")


@pytest.mark.parametrize("kwargs", [
    {"jolt": 0.0, "cars": [(9, -4.6, 4)]},  # kein Ruck
    {"jolt": 0.5, "cars": [(9, -4.6, 4)]},  # könnte der Motor sein
    {"jolt": -1.5, "cars": [(9, 4.6, 4)], "brake": 0.8},  # normales Bremsen
    {"jolt": 1.5, "cars": []},
    {"jolt": 1.5, "cars": [(9, -30.0, 4)]},
    {"jolt": 1.5, "cars": [(9, -4.6, 4), (8, -5.5, 4)]},  # zwei gleichauf hinter dir
    {"jolt": 1.5, "cars": [(9, -4.6, 4), (8, 1.0, 0)]},  # noch jemand neben dir
    {"jolt": 1.5, "cars": [(9, -1.0, 0.5)]},  # nebeneinander
    {"jolt": 1.5, "cars": [(9, 4.6, 4)]},  # Auto auf der falschen Seite
    {"jolt": 1.5, "cars": [(9, -4.6, -4)]},  # Abstand wuchs
    {"jolt": 1.5, "cars": [(9, -4.6, 4)], "speed": 5.0},  # du standest fast
    {"jolt": 1.5, "cars": [(9, -4.6, 4)], "off_until": 2.0},  # gerade zurück auf die Strecke
])
def test_unclear_cases_stay_open(kwargs):
    assert crash(**kwargs).kind is None


def test_needs_the_track_length():
    assert crash(1.5, [(9, -4.6, 4)], judge=ContactJudge(None)).kind is None


def test_same_car_is_counted():
    judge = ContactJudge(LENGTH)
    assert [crash(1.5, [(n, -4.6, 4)], judge=judge, start=s).count for s, n in ((0, 9), (100, 9), (200, 8))] == [1, 2, 1]


def test_unusually_slow_is_not_innocent():
    judge = ContactJudge(LENGTH)
    judge._usual = dict.fromkeys(range(200), 90.0)
    assert crash(1.5, [(9, -4.6, 4)], judge=judge).kind is None


def drive(style, value, lang="de", times=1):
    store, src = SettingsStore(None), SimulatedSource(realtime=False, seed=1)
    store.update({"voice": {"lang": lang, "varied": False}, "engineer": {"contact_comments": style}})
    info = src.session_info()
    eng = make_engineer(store.get(), info)
    live = LiveSession(info=info, engineer=eng)
    said = []
    ctl = LiveController(store, live, eng, info, lambda v: CallbackSpeaker(lambda text, prio: said.append(text)))
    ctl.start()
    pushed = 0
    for s, _ in feed(src, live, ctl):
        if pushed < times and s.session_time >= 10 + 15 * pushed:
            src.inject("contact", value)
            pushed += 1
        if s.session_time > 10 + 15 * times:
            break
    return eng, said


def test_simulated_contact_is_commented():
    eng, said = drive("dry", "behind")
    assert eng.last_contact.kind == "hit" and eng.last_contact.number == "99"
    contact = next(i for i, x in enumerate(said) if x.startswith("Kontakt"))
    assert said.index("Der ist dir hinten reingefahren. Weiter, Kopf runter.") > contact
    assert "Schon wieder die 99! Hat der keine Bremse?" in drive("strong", "behind", times=2)[1]
    assert "Das war deiner. Mehr Abstand." in drive("dry", "ahead")[1]
    assert "That one was yours. Leave more room." in drive("dry", "ahead", lang="en")[1]


def test_off_by_default():
    assert SettingsStore(None).get()["engineer"]["contact_comments"] == "off"
    eng, said = drive("off", "behind")
    assert eng.last_contact.kind == "hit" and not any("reingefahren" in x for x in said)
    with pytest.raises(SettingsError):
        validate({"engineer": {"contact_comments": "laut"}})
