import pytest

from myraceengineer import ffb


def test_read(tmp_path):
    path = tmp_path / "Settings.xml"
    path.write_text("<Settings><RacingWheelEnableForceFeedback>true</RacingWheelEnableForceFeedback>"
                    "<RacingWheelWheelForce>27.03</RacingWheelWheelForce>"
                    "<RacingWheelStrength>0.459</RacingWheelStrength></Settings>", encoding="utf-8")
    assert ffb.read(path) == {"strength": 46, "wheel_force": 27}
    assert ffb.read(tmp_path / "fehlt.xml") is None


@pytest.mark.parametrize("on", [True, False])
def test_only_when_switched_on(buttons_live, monkeypatch, on):
    _, controller, store, said = buttons_live
    reads = []
    monkeypatch.setattr(ffb, "read", lambda: reads.append(1) or {"strength": 46, "wheel_force": 27})
    store.update({"features": {"ffb": on}})
    controller.start()
    controller.on_button("ffb")
    text = "Force Feedback auf 46 Prozent, Lenkradbasis 27 Newtonmeter."
    assert [x for x in said if "Force" in x] == [text] * (2 if on else 0) and len(reads) == (2 if on else 0)
