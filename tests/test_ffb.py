from myraceengineer import ffb


def test_read(tmp_path):
    path = tmp_path / "Settings.xml"
    path.write_text("<Settings><RacingWheelEnableForceFeedback>true</RacingWheelEnableForceFeedback>"
                    "<RacingWheelWheelForce>27.03</RacingWheelWheelForce>"
                    "<RacingWheelStrength>0.459</RacingWheelStrength></Settings>", encoding="utf-8")
    assert ffb.read(path) == {"strength": 46, "wheel_force": 27}
    assert ffb.read(tmp_path / "fehlt.xml") is None
