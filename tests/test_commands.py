from myraceengineer import commands, voicecmd
from myraceengineer.buttons import ACTIONS
from myraceengineer.engineer import RaceEngineer
from myraceengineer.live import LiveSession
from myraceengineer.telemetry.simulated import SimulatedSource
from myraceengineer.voice.speaker import CallbackSpeaker


def _session():
    said = []
    engineer = RaceEngineer(CallbackSpeaker(lambda text, _: said.append(text)))
    engineer.configure(varied=False)
    return LiveSession(engineer=engineer), said


def test_all_voice_commands_exist():
    for lang, phrases in voicecmd.PHRASES.items():
        assert set(phrases) <= set(ACTIONS)
        for action, words in phrases.items():
            assert all(voicecmd.parse(w, lang) == action for w in words)
    assert voicecmd.parse("bitte nicht tanken", "de") == "pit_no_fuel"
    assert voicecmd.parse("[unk]", "de") is None


def test_pit_commands():
    session, said = _session()
    assert session.command("pit_tyres") == "Das geht nur, wenn du im Auto sitzt."
    source = SimulatedSource(laps=1, realtime=False, seed=1)
    session.process(next(source.samples()))
    session.pit_command = source.pit_command
    session.command("pit_tyres")
    session.command("pit_fuel")
    assert [name for name, _ in source.pit_commands] == ["lf", "rf", "lr", "rr", "fuel"]
    assert said[1] == "Vier Reifen beim nächsten Stopp."


def test_fuel_litres():
    assert commands.fuel_litres({"to_add": 12.2, "level": 5.0}, 100.0) == 13
    assert commands.fuel_litres({"to_add": None, "level": 40.0}, 100.0) == 60
    assert commands.fuel_litres(None, None) == 0


def test_quiet():
    session, said = _session()
    session.command("quiet")
    session.engineer.announce("Unwichtig")
    session.command("quiet")
    assert said == ["Funkstille.", "Ich bin wieder da."]
