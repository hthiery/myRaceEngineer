"""Abstände zu Vorder- und Hintermann."""

import pytest

from myraceengineer.engineer import RaceEngineer
from myraceengineer.gaps import CarState, GapTracker
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker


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
    assert ev["close_behind"] is None  # erste Runde: Startgetümmel
    g.update([car(0, 1, 0.99, pos=1), car(1, 1, 0.97, pos=2)], 0, 100.0)
    ev = g.update([car(0, 2, 0.01, pos=1), car(1, 1, 0.99, pos=2)], 0, 100.0)  # Linie: 2,0 s
    assert ev["line"] and g.behind.trend is None
    ev = g.update([car(0, 2, 0.99, pos=1), car(1, 2, 0.985, pos=2)], 0, 100.0)
    assert ev["close_behind"] is not None and ev["close_behind"].gap == pytest.approx(0.5)
    ev = g.update([car(0, 2, 0.995, pos=1), car(1, 2, 0.99, pos=2)], 0, 100.0)
    assert ev["close_behind"] is None  # nur einmal
    ev = g.update([car(0, 3, 0.01, pos=1), car(1, 3, 0.005, pos=2)], 0, 100.0)
    assert ev["line"] and g.behind.trend == pytest.approx(0.5 - 2.0)
    g.update([car(0, 3, 0.5, pos=1), car(1, 3, 0.47, pos=2)], 0, 100.0)  # wieder 3 s weg
    ev = g.update([car(0, 3, 0.6, pos=1), car(1, 3, 0.595, pos=2)], 0, 100.0)
    assert ev["close_behind"] is not None  # nach Entspannung erneut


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
    from myraceengineer.gaps import Gap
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
