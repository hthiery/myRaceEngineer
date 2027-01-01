"""Abstände zu Vorder- und Hintermann."""

from dataclasses import replace

import pytest

from myraceengineer.controller import LiveController
from myraceengineer.callouts.base import spoken_name
from myraceengineer.engineer import RaceEngineer
from myraceengineer.events import NeighbourPit
from myraceengineer.live import LiveSession
from myraceengineer.phrases import TEXT, VARIANTS
from myraceengineer.settings import SettingsStore
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker, NullSpeaker
from myraceengineer.watchers.gaps import CarState, Gap, GapTracker, best_lap_ranking


def car(idx, lap, pct, pos=0, cls=0, pit=False):
    return CarState(idx=idx, number=str(idx), name=f"D{idx}", lap=lap, pct=pct,
                    position=pos, class_position=pos, class_id=cls, on_pit_road=pit)


def test_race_neighbours_by_position():
    g = GapTracker()
    cars = [car(0, 3, 0.50, pos=2), car(1, 3, 0.52, pos=1), car(2, 3, 0.47, pos=3),
            car(3, 2, 0.51, pos=4)]  # P4 eine Runde zurück, aber direkt hinter dir auf der Strecke
    g.update(cars, 0, 100.0)
    st = g.status()
    assert st["race"] and st["position"] == 2
    assert st["ahead"]["number"] == "1" and st["ahead"]["gap"] == pytest.approx(2.0)
    assert st["behind"]["number"] == "2" and st["behind"]["gap"] == pytest.approx(3.0)


def test_lapped_cars_count_laps():
    g = GapTracker()
    g.update([car(0, 5, 0.5, pos=1), car(1, 3, 0.6, pos=2)], 0, 100.0)
    assert g.status()["behind"]["laps"] == 1  # 1,9 Runden zurück


def test_practice_uses_track_order_and_skips_pit():
    g = GapTracker()
    cars = [car(0, 1, 0.95), car(1, 9, 0.05), car(2, 4, 0.90), car(3, 2, 0.97, pit=True)]
    g.update(cars, 0, 100.0)
    st = g.status()
    assert not st["race"] and st["position"] is None
    assert st["ahead"]["number"] == "1" and st["ahead"]["gap"] == pytest.approx(10.0)  # über die Linie
    assert st["behind"]["number"] == "2" and st["behind"]["gap"] == pytest.approx(5.0)


def test_class_positions():
    g = GapTracker()
    cars = [car(0, 3, 0.5, pos=1, cls=10), car(1, 3, 0.55, pos=1, cls=20), car(2, 3, 0.4, pos=2, cls=10)]
    g.update(cars, 0, 100.0)
    st = g.status()
    assert st["ahead"] is None and st["behind"]["number"] == "2"


def test_trend_and_close_behind_once():
    g = GapTracker()
    ev = g.update([car(0, 1, 0.9, pos=1), car(1, 1, 0.895, pos=2)], 0, 100.0)
    assert ev.close_behind is None  # erste Runde: Startgetümmel
    g.update([car(0, 1, 0.99, pos=1), car(1, 1, 0.97, pos=2)], 0, 100.0)
    ev = g.update([car(0, 2, 0.01, pos=1), car(1, 1, 0.99, pos=2)], 0, 100.0)  # Linie: 2,0 s
    assert ev.line and g.behind.trend is None
    ev = g.update([car(0, 2, 0.99, pos=1), car(1, 2, 0.985, pos=2)], 0, 100.0)
    assert ev.close_behind is not None and ev.close_behind.gap == pytest.approx(0.5)
    ev = g.update([car(0, 2, 0.995, pos=1), car(1, 2, 0.99, pos=2)], 0, 100.0)
    assert ev.close_behind is None  # nur einmal
    ev = g.update([car(0, 3, 0.01, pos=1), car(1, 3, 0.005, pos=2)], 0, 100.0)
    assert ev.line and g.behind.trend == pytest.approx(0.5 - 2.0)
    g.update([car(0, 3, 0.5, pos=1), car(1, 3, 0.47, pos=2)], 0, 100.0)  # wieder 3 s weg
    ev = g.update([car(0, 3, 0.6, pos=1), car(1, 3, 0.595, pos=2)], 0, 100.0)
    assert ev.close_behind is not None  # nach Entspannung erneut


def pit_field(ahead=False, behind=False, third=False):
    return [car(0, 3, 0.5, pos=3), replace(car(1, 3, 0.52, pos=2), on_pit_road=ahead), replace(car(2, 3, 0.48, pos=4), on_pit_road=behind),
            replace(car(3, 3, 0.4, pos=5), on_pit_road=third)]


def pit_in(tracker, cars):
    return [(side, c.idx) for side, c in tracker.update(cars, 0, 100.0).pit_in]


def test_neighbour_enters_the_pits():
    g = GapTracker()
    assert pit_in(g, pit_field(behind=True)) == []  # stand schon in der Box, als die App dazukam
    assert pit_in(g, pit_field()) == []
    assert pit_in(g, pit_field(third=True)) == []  # kein direkter Gegner
    assert pit_in(g, pit_field(ahead=True, third=True)) == [("ahead", 1)]
    assert pit_in(g, pit_field(ahead=True, behind=True)) == [("behind", 2)]  # jeder nur einmal
    # der Dritte wird Hintermann, während er schon in der Box ist
    g = GapTracker()
    pit_in(g, pit_field(third=True))
    assert pit_in(g, [car(0, 3, 0.6, pos=3), replace(car(3, 3, 0.5, pos=4), on_pit_road=True)]) == []


def test_neighbour_in_the_pits_counts_in_races_only():
    g = GapTracker()
    field = [car(0, 3, 0.5), car(1, 3, 0.52)]
    g.update(field, 0, 100.0)
    assert g.update([field[0], replace(field[1], on_pit_road=True)], 0, 100.0).pit_in == []


@pytest.mark.parametrize("lang, texts", [
    ("de", ["Müller vor dir fährt an die Box.", "Dein Hintermann fährt an die Box.", "Maxi vor dir fährt an die Box."]),
    ("en", ["Müller ahead of you is pitting.", "The car behind you is pitting.", "Maxi ahead of you is pitting."])])
def test_neighbour_pit_callout(lang, texts):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), lang=lang, callouts={"gaps"})
    eng.configure(varied=False)
    for side, name, nickname in (("ahead", "Max Müller2", ""), ("behind", "", ""), ("ahead", "Max Müller", "Maxi")):
        assert eng.on_neighbour_pit([NeighbourPit(side, name, nickname)])
    assert said == texts
    eng.configure(callouts={"laps"})
    assert not eng.on_neighbour_pit([NeighbourPit("ahead", "Max Müller")]) and len(said) == 3


@pytest.mark.parametrize("kinds, text", [({"gaps", "friends"}, "Maxi vor dir fährt an die Box."), ({"friends"}, "Maxi ist an der Box.")])
def test_a_friend_ahead_is_reported_once(kinds, text):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda t, prio: said.append(t)), callouts=kinds)
    eng.configure(varied=False)
    live = LiveSession(engineer=eng)
    live.friends = [{"nickname": "Maxi", "iracing_name": "Max Müller", "iracing_id": 0, "garage61": "", "team": False, "callouts": True}]
    live.process(next(SimulatedSource(laps=1, realtime=False).samples()))
    live._gap_lap_time = lambda: 100.0
    for ahead in (False, True):
        live.update_cars([replace(c, name="Max Müller") if c.idx == 1 else c for c in pit_field(ahead=ahead)], 0)
    assert [t for t in said if "Box" in t] == [text]


def test_engineer_gap_callouts():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"gaps"})
    status = {"race": True, "position": 4,
              "ahead": {"gap": 1.23, "laps": 0, "trend": -0.3, "number": "1", "name": "", "position": 3},
              "behind": {"gap": 2.5, "laps": 0, "trend": -0.2, "number": "2", "name": "", "position": 5}}
    eng.on_gaps(status, line=False)
    assert said == []
    eng.on_gaps(status, line=True)
    assert said == ["P4. Vorne 1,2, 3 Zehntel aufgeholt. Hinten 2,5, kommt 2 Zehntel näher."]
    eng.on_gaps({**status, "race": False}, line=True)
    assert len(said) == 1  # im Training keine Abstandsansage pro Runde
    close = GapTracker()
    close.behind = None
    eng.on_gaps(status, close_behind=Gap(2, "2", "", 0.6, 0, None, 5))
    assert said[-1] == "Achtung, hinten dran, 0,6."
    eng.configure(callouts={"laps"})
    eng.on_gaps(status, line=True)
    assert len(said) == 2


def test_simulated_race_with_opponents():
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"gaps"})
    live = LiveSession(engineer=eng)
    src = SimulatedSource(laps=3, realtime=False, seed=3, opponents=5, session_type="Race")
    last = -1.0
    for s in src.samples():
        live.process(s)
        if s.session_time - last >= 0.25:
            last = s.session_time
            live.update_cars(*src.cars())
    st = live.snapshot()["gaps"]
    assert st["race"] and 1 <= st["position"] <= 6
    assert st["ahead"] or st["behind"]
    assert sum(t.startswith("P") for t in said) >= 2  # eine Ansage je Linienüberfahrt


def test_simulated_practice_has_no_positions():
    src = SimulatedSource(laps=1, realtime=False, seed=3, opponents=3)
    next(src.samples())
    cars, player = src.cars()
    assert player == 0 and all(c.position == 0 for c in cars) and len(cars) == 4


def driver(idx, name, best, me=False, same_class=True):
    return {"idx": idx, "user_id": idx, "name": name, "best": best, "me": me, "same_class": same_class}


FIELD = [driver(0, "Ich", 90.0, me=True), driver(1, "Max Müller2", 89.7), driver(2, "Eva Schmidt", 91.4),
         driver(3, "Tom Weit Weg", 88.0), driver(4, "Andere Klasse", 89.9, same_class=False), driver(5, "Ohne Zeit", None)]


def ranking_engineer(mode):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"gaps"})
    eng.configure(mode=mode)
    return eng, said


def test_ranking_by_best_lap_in_class():
    r = best_lap_ranking(FIELD)
    assert (r["position"], r["count"]) == (3, 4)
    assert r["ahead"]["name"] == "Max Müller2" and r["ahead"]["gap"] == pytest.approx(0.3)
    assert r["behind"]["name"] == "Eva Schmidt" and r["behind"]["gap"] == pytest.approx(1.4)
    assert best_lap_ranking(FIELD[1:]) is None
    assert best_lap_ranking([driver(0, "Ich", None, me=True), FIELD[1]]) is None


def test_spoken_name():
    assert [spoken_name(n) for n in ("Max Müller2", "John Smith Jr.", "Solo", "", "42")] == ["Müller", "Smith", "Solo", "", ""]


def test_ranking_in_training_when_something_changed():
    eng, said = ranking_engineer("training")
    r = best_lap_ranking(FIELD)
    assert eng.on_ranking(r) and eng.on_ranking(r)
    assert said == ["P3 von 4. Vor dir Müller, 3 Zehntel schneller. Hinter dir Schmidt, 1,4 Sekunden langsamer."]
    eng.on_ranking(best_lap_ranking([*FIELD[:2], driver(2, "Eva Schmidt", 90.2), *FIELD[3:]]))
    assert said[-1].endswith("Hinter dir Schmidt, 2 Zehntel langsamer.")
    eng.on_ranking(best_lap_ranking(FIELD[:1]))  # allein: nichts zu vergleichen
    assert len(said) == 2


def test_ranking_in_coaching_is_short_and_waits_for_tips():
    eng, said = ranking_engineer("coaching")
    eng._prev_pct = 0.98
    eng.pending_tips = [[0.01, "Kurve 1", 1, False, None]]
    assert not eng.on_ranking(best_lap_ranking(FIELD)) and said == []
    eng.pending_tips[0][3] = True
    assert eng.on_ranking(best_lap_ranking(FIELD))
    assert said == ["P3. Vorne Müller, 3 Zehntel. Hinten Schmidt, 1,4 Sekunden."]
    eng.on_ranking(best_lap_ranking([*FIELD[:2], driver(2, "Eva Schmidt", 90.2), *FIELD[3:]]))
    assert len(said) == 1  # gleicher Platz, gleiche eigene Zeit


def test_race_gaps_name_the_neighbours():
    status = {"race": True, "position": 4,
              "ahead": {"gap": 1.23, "laps": 0, "trend": -0.3, "number": "1", "name": "Max Müller2", "position": 3},
              "behind": {"gap": 2.5, "laps": 1, "trend": None, "number": "2", "name": "Eva Schmidt", "position": 5}}
    eng, said = ranking_engineer("race")
    eng.on_gaps(status, line=True)
    assert said == ["P4. Vorne Müller 1,2, 3 Zehntel aufgeholt. Hinten Schmidt 1 Runde."]
    eng, said = ranking_engineer("coaching")
    eng.on_gaps(status, line=True)
    assert said == ["P4. Vorne Müller 1,2. Hinten Schmidt 1 Runde."]


@pytest.mark.parametrize("session_type", ["Practice", "Race"])
def test_ranking_after_a_lap_only_outside_the_race(session_type):
    eng, said = ranking_engineer("training")
    live = LiveSession(engineer=eng)
    live.rivals.set_drivers(FIELD)
    src = SimulatedSource(laps=2, realtime=False, seed=3, opponents=3, session_type=session_type)
    last = -1.0
    for s in src.samples():
        live.process(s)
        if s.session_time - last >= 0.25:
            last = s.session_time
            live.update_cars(*src.cars())
    assert sum(" von 4." in t for t in said) == (1 if session_type == "Practice" else 0)


@pytest.mark.parametrize("mode", ["training", "coaching", "race"])
def test_ask_for_one_neighbour(mode):
    eng, said = ranking_engineer(mode)
    eng.configure(callouts=set())  # der Knopf geht auch ohne die automatische Ansage
    r = best_lap_ranking(FIELD)
    practice = {"race": False, "position": None, "ahead": None, "behind": None}
    assert eng.ask_neighbour("ahead", practice, r) == "Vor dir Müller, 3 Zehntel schneller."
    assert eng.ask_neighbour("behind", None, r) == "Hinter dir Schmidt, 1,4 Sekunden langsamer."
    assert eng.ask_neighbour("ahead", None, None) == "Dazu fehlt mir noch eine Rundenzeit von dir."
    assert eng.ask_neighbour("behind", None, best_lap_ranking(FIELD[:2])) == "Hinter dir ist niemand."
    ahead = {"gap": 1.23, "laps": 0, "trend": -0.3, "number": "1", "name": "Max Müller2", "position": 3}
    race = {"race": True, "position": 4, "ahead": ahead, "behind": None}
    assert eng.ask_neighbour("ahead", race, r) == "Vorne Müller 1,2, 3 Zehntel aufgeholt."
    assert eng.ask_neighbour("behind", race, r) == "Hinter dir sehe ich niemanden."
    assert eng.ask_neighbour("ahead", {**race, "position": 1, "ahead": None}, r) == "Vor dir ist niemand."
    assert len(said) == 7


@pytest.mark.parametrize("session_type, seen", [("Lone Qualify", False), ("Open Qualify", True)])
def test_no_gaps_when_everyone_qualifies_alone(session_type, seen, tmp_path):
    said = []
    eng = RaceEngineer(NullSpeaker())
    live = LiveSession(engineer=eng)
    live.rivals.set_drivers(FIELD)
    src = SimulatedSource(laps=2, realtime=False, seed=3, opponents=3, session_type="Practice")
    store = SettingsStore(tmp_path / "s.json")
    store.update({"voice": {"enabled": True}})
    ctl = LiveController(store, live, eng, src.session_info(), lambda v: CallbackSpeaker(lambda text, prio: said.append(text)))
    ctl.start()
    ctl.set_session_type(session_type)
    cars, me = [CarState(0, "0", "Ich", 3, 0.5), CarState(1, "1", "Müller", 3, 0.495), CarState(2, "2", "Schmidt", 3, 0.53)], 0
    last = -1.0
    for s in src.samples():
        live.process(s)
        if s.session_time - last >= 0.25:
            last = s.session_time
            pos = (s.lap + s.lap_dist_pct)
            field = [replace(c, lap=int(pos + d), pct=(pos + d) % 1.0) for c, d in zip(cars, (0.0, -0.005, 0.03))]
            live.update_cars(field, me)
    gaps = live.snapshot()["gaps"]
    assert bool(gaps and gaps["behind"]) == seen
    assert any(t in said for t in close_texts()) == seen
    assert any(" von 4." in t for t in said)  # der Platz nach Bestzeit bleibt
    ctl.set_session_type("Race")
    assert live.alone is False
    ctl.close()


def close_texts():
    return [TEXT["de"]["close_behind"], *VARIANTS["de"].get("close_behind", ())]


@pytest.mark.parametrize("practice_lap", [0, 12])
def test_race_starts_fresh_after_practice(practice_lap):
    """Runden und Abstände aus dem Training gelten im Rennen nicht: Startgetümmel still, danach wird gewarnt."""
    base = replace(next(SimulatedSource().samples()), on_pit_road=False)
    session = LiveSession()
    session.gaps.traffic_gap = 2.0
    session._gap_lap_time = lambda: 90.0

    def drive(t, lap, pct, gap, pos):
        session.process(replace(base, session_time=t, lap=lap, lap_dist_pct=pct))
        before = session.gaps._close_warned
        session.update_cars([car(0, lap, pct, pos), car(1, lap, pct - gap / 90, pos and pos + 1)], 0)
        return session.gaps._close_warned and not before

    for i in range(2):
        drive(1000.0 + i, practice_lap + i, 0.5, 40.0, 0)
    assert not drive(5.0, 0, 0.98, 0.5, 1)
    assert not drive(20.0, 1, 0.1, 0.5, 1)
    assert session.gaps.behind.trend is None and session.gaps.traffic_gap == 2.0
    drive(100.0, 2, 0.1, 2.0, 1)
    assert drive(110.0, 2, 0.2, 0.5, 1)


def test_the_same_reference_again_keeps_the_delta():
    """Jede geänderte Einstellung setzt die Referenz neu; Delta-Kurve und Kurvenvergleiche sollen das überstehen."""
    session, laps = LiveSession(), []
    for s in SimulatedSource(laps=1, realtime=False).samples():
        if (lap := session.process(s)) is not None:
            laps.append(lap)
    session.set_external_reference(laps[0], {"source": "rival"})
    ref, session._delta_trace = session.external, [(0.1, 0.2)]
    session.set_external_reference(laps[0], {"source": "rival"})
    assert session.external is ref and session._delta_trace
    session.set_external_reference(None)
    assert session.external is None and not session._delta_trace


def test_catching_the_car_ahead_is_told_once():
    g = GapTracker()

    def caught(gap, lap=3, rival=1, race=True, pit=False):
        cars = [car(0, lap, 0.5, pos=2 if race else 0), car(rival, lap, 0.5 + gap / 100, pos=1 if race else 0, pit=pit)]
        return g.update(cars, 0, 100.0).close_ahead

    assert caught(3.0, lap=1) is None and caught(0.5, lap=1) is None  # Startgetümmel
    assert caught(1.5) is None
    assert caught(0.9).gap == pytest.approx(0.9)
    assert caught(1.2) is None and caught(0.8) is None  # am Rand nicht flackern
    assert caught(2.0) is None and caught(0.9) is not None  # abgerissen und wieder dran
    assert caught(0.4, rival=2) is None and caught(0.8, rival=2) is None  # hat dich gerade überholt
    assert caught(1.8, rival=2) is None and caught(0.7, rival=2, pit=True) is None  # er fährt an die Box
    assert caught(0.7, rival=2) is not None
    assert caught(3.0, race=False) is None and caught(0.5, race=False) is None  # nur im Rennen


@pytest.mark.parametrize("lang, name, nickname, expected", [
    ("de", "Lena Vogel", "", "Du bist an Vogel dran, 0,9."), ("de", "Lena Vogel", "Leni", "Du bist an Leni dran, 0,9."),
    ("de", "", "", "Du bist am Vordermann dran, 0,9."), ("en", "Lena Vogel", "", "You've caught Vogel, 0.9.")])
def test_caught_callout(lang, name, nickname, expected):
    said = []
    eng = RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)), callouts={"gaps"}, lang=lang)
    status = {"race": True, "position": 4, "ahead": None, "behind": None}
    gap = Gap(1, "1", name, 0.9, 0, None, 3, nickname)
    eng.on_gaps(status, close_ahead=gap)
    assert said == [expected]
    eng.on_gaps(status, line=True, close_ahead=gap)  # an der Linie kommt der Abstand ohnehin
    eng.configure(callouts={"laps"})
    eng.on_gaps(status, close_ahead=gap)
    assert said == [expected]


# --- Abstand nach der Zeit, nicht nach der Strecke -----------------------------------------


def test_the_gap_is_a_time_not_a_distance():
    """Auf der schnellen Geraden: 3 % der Strecke, aber nur 2 % der Rundenzeit."""
    me, ahead, behind = (replace(car(i, 3, pct, pos=pos), time_pct=t) for i, pct, pos, t in ((0, 0.10, 2, 0.08), (1, 0.13, 1, 0.10), (2, 0.07, 3, 0.06)))
    g = GapTracker()
    g.update([me, ahead, behind], 0, 100.0)
    assert [g.ahead.gap, g.behind.gap] == [pytest.approx(2.0), pytest.approx(2.0)]
    g.update([me, replace(ahead, time_pct=-1.0), behind], 0, 100.0)
    assert g.ahead.gap == pytest.approx(3.0)  # keine Zeit bekannt: wie früher nach der Strecke


def test_time_gap_across_the_line():
    me, ahead = replace(car(0, 3, 0.98, pos=2), time_pct=0.985), replace(car(1, 4, 0.02, pos=1), time_pct=0.01)
    g = GapTracker()
    g.update([me, ahead], 0, 100.0)
    assert g.ahead.gap == pytest.approx(2.5) and g.ahead.laps == 0
    g = GapTracker()
    g.update([replace(me, position=0, class_position=0), replace(ahead, lap=9, position=0, class_position=0)], 0, 100.0)
    assert g.ahead.gap == pytest.approx(2.5)  # Training: Runden zählen nicht


def test_time_gap_to_traffic_and_cars_alongside():
    me = replace(car(0, 5, 0.50, pos=4, cls=1), time_pct=0.50)
    lapping = replace(car(1, 6, 0.46, pos=1, cls=1), time_pct=0.48)
    beside = replace(car(2, 5, 0.501, pos=2, cls=2), time_pct=0.499)  # andere Klasse: knapp vorn, nach der Zeit knapp dahinter
    g = GapTracker()
    for lap in (4, 5, 5, 5):
        g.update([replace(me, lap=lap), lapping, beside], 0, 100.0)
    assert g.traffic()["behind"]["gap"] == pytest.approx(2.0)
    assert {c["idx"]: pytest.approx(c["gap"]) for c in g.nearby} == {1: 2.0, 2: 0.0}


@pytest.mark.parametrize("est, lap, pct, share", [
    (50.0, 100.0, 0.55, 0.5), (0.0, 100.0, 0.001, 0.0),
    (99.5, 100.0, 0.001, 0.0), (0.2, 100.0, 0.999, 0.999999), (101.0, 100.0, 0.99, 0.999999),  # rund um die Linie
    (0.0, 100.0, 0.2, -1.0), (None, 100.0, 0.2, -1.0), (-1.0, 100.0, 0.2, -1.0), (50.0, 0.0, 0.5, -1.0), (90.0, 100.0, 0.3, -1.0)])  # unbrauchbar
def test_time_share(est, lap, pct, share):
    from myraceengineer.watchers.gaps import time_share

    assert time_share(est, lap, pct) == pytest.approx(share)


def test_simulated_gaps_hold_all_around_the_lap():
    """Ein Gegner fährt 2 s vor dir dieselbe Linie: Der Abstand bleibt auf der ganzen Runde bei 2 s."""
    from myraceengineer.telemetry.simulated import _pct_at

    source, seen = SimulatedSource(realtime=False, seed=1), []
    for k in range(200):
        pos = [_pct_at(k / 200), _pct_at(k / 200 + 0.02)]
        me, rival = (replace(car(i, 3 + (i and k >= 196), p, pos=2 - i), time_pct=source._time_pct(p)) for i, p in enumerate(pos))
        g = GapTracker()
        g.update([me, rival], 0, 100.0)
        seen.append(g.ahead.gap)
    assert min(seen) == pytest.approx(2.0, abs=0.05) and max(seen) == pytest.approx(2.0, abs=0.05)
