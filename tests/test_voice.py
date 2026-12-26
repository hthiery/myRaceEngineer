import json
import re
import sys
import time
import wave
from io import BytesIO

import pytest

from myraceengineer import engineer as eng
from myraceengineer import phrases
from myraceengineer.engineer import address
from myraceengineer.settings import DEFAULTS, SettingsError, validate
from myraceengineer.voice import CallbackSpeaker, speaker
from myraceengineer.voice.piper_worker import length_scale, spoken


@pytest.fixture
def voices_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(speaker.sys, "platform", "win32")
    monkeypatch.setattr(speaker.importlib.util, "find_spec", lambda name: object())
    (tmp_path / "de_DE-ana-medium.onnx").write_bytes(b"x")
    (tmp_path / "de_DE-ana-medium.onnx.json").write_text(json.dumps({"dataset": "ana", "language": {"code": "de_DE"}}))
    (tmp_path / "ohne-beschreibung.onnx").write_bytes(b"x")
    return tmp_path


def test_piper_voices_need_package_and_description(voices_dir, monkeypatch):
    assert [(v["name"], v["culture"], v["label"]) for v in speaker.piper_voices(voices_dir)] == [
        ("de_DE-ana-medium", "de-DE", "Ana (Piper)")]
    monkeypatch.setattr(speaker, "_windows_voices", lambda: [{"name": "Hedda", "culture": "de-DE", "gender": "Female"}])
    listed = speaker.list_voices(voices_dir)
    assert [v["name"] for v in listed] == ["de_DE-ana-medium", "Hedda"] and "path" not in listed[0]
    monkeypatch.setattr(speaker.importlib.util, "find_spec", lambda name: None)
    assert speaker.piper_voices(voices_dir) == []


def test_choice_and_fallback(voices_dir, monkeypatch):
    made = []

    def piper(voice, rate, volume, radio):
        made.append(("piper", voice["name"], radio))
        return "piper"

    monkeypatch.setattr(speaker, "PiperSpeaker", piper)
    monkeypatch.setattr(speaker, "WindowsSpeaker", lambda **kw: made.append(("windows", kw["voice"])) or "windows")
    make = lambda **kw: speaker.make_speaker(kw.pop("kind", "auto"), piper_dir=voices_dir, **kw)  # noqa: E731
    assert make(radio=True) == "piper" and made[-1] == ("piper", "de_DE-ana-medium", True)
    assert make(voice="de_DE-ana-medium") == "piper"
    assert make(voice="Microsoft Hedda Desktop") == "windows"
    assert make(lang="en") == "windows"
    assert make(kind="windows") == "windows"

    def broken(*args):
        raise OSError("Sprachprozess beendet")

    monkeypatch.setattr(speaker, "PiperSpeaker", broken)
    assert make() == "windows"


@pytest.fixture
def espeak(tmp_path, monkeypatch):
    """Ersetzt espeak-ng durch ein Skript, das Optionen und Text mitschreibt."""
    log, exe = tmp_path / "log", tmp_path / "espeak-ng"
    exe.write_text(f'#!/bin/sh\necho "$* $(cat)" >> "{log}"\n[ ! -f "{tmp_path}/slow" ] || exec sleep 30\n')
    exe.chmod(0o755)
    monkeypatch.setattr(speaker.shutil, "which", lambda name: str(exe) if name == "espeak-ng" else None)
    return tmp_path


@pytest.mark.skipif(sys.platform == "win32", reason="Linux")
def test_espeak_on_linux(espeak):
    assert [v["culture"] for v in speaker.list_voices(espeak)] == ["de-DE", "en-US"]
    s = speaker.make_speaker("auto", lang="en", rate=0, volume=60)
    s.say("Box, box")
    s.say("-v ist Text")
    s.say("Aua!", upset=True)
    assert s.wait_idle(5) and s.spoken == 3
    s.close()
    assert (espeak / "log").read_text().splitlines() == [
        "-v en-us -s 175 -a 60 --stdin Box, box", "-v en-us -s 175 -a 60 --stdin -v ist Text",
        "-v en-us -s 210 -a 90 -p 70 --stdin Aua!"]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux")
def test_espeak_abort_stops_at_once(espeak):
    (espeak / "slow").touch()
    s = speaker.make_speaker("auto")
    s.say("lange Ansage")
    end = time.monotonic() + 5
    while not (espeak / "log").exists() and time.monotonic() < end:
        time.sleep(0.01)
    s.abort()
    s._thread.join(5)
    assert not s._thread.is_alive()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux")
def test_piper_on_linux_needs_a_player(voices_dir, monkeypatch):
    monkeypatch.setattr(speaker.sys, "platform", "linux")
    monkeypatch.setattr(speaker, "linux_player", lambda: None)
    assert speaker.piper_voices(voices_dir) == []
    monkeypatch.setattr(speaker, "linux_player", lambda: "/usr/bin/paplay")
    assert [v["name"] for v in speaker.piper_voices(voices_dir)] == ["de_DE-ana-medium"]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux")
def test_abort_also_stops_the_player(tmp_path):
    pid = tmp_path / "pid"
    s = speaker._ProcessSpeaker(["sh", "-c", f'echo READY x; read a; sleep 30 & echo $! > "{pid}.part"; '
                                             f'mv "{pid}.part" "{pid}"; wait'])
    s.say("lange Ansage")
    end = time.monotonic() + 5
    while not pid.exists() and time.monotonic() < end:
        time.sleep(0.01)
    s.abort()
    s._thread.join(5)  # endet erst, wenn auch das Kind stdout geschlossen hat
    assert not s._thread.is_alive()


def test_on_air_only_while_something_is_audible(tmp_path):
    """Berechnen zählt nicht: erst PLAY schaltet die Funk-Anzeige ein, DONE wieder aus."""
    gate = tmp_path / "gate"
    script = ("import sys, time, pathlib\n"
              "gate = pathlib.Path(sys.argv[1])\n"
              "def wait(n):\n"
              "    while not gate.with_suffix(n).exists(): time.sleep(0.01)\n"
              "print('READY x', flush=True)\n"
              "sys.stdin.readline(); wait('.play'); print('PLAY', flush=True)\n"
              "wait('.done'); print('DONE', flush=True); sys.stdin.readline()\n")

    def until(state):
        end = time.monotonic() + 5
        while s.on_air is not state and time.monotonic() < end:
            time.sleep(0.01)
        return s.on_air is state

    s = speaker._ProcessSpeaker([sys.executable, "-c", script, str(gate)])
    try:
        s.say("Box, box")
        time.sleep(0.2)
        assert s._speaking is not None and not s.on_air
        gate.with_suffix(".play").touch()
        assert until(True)
        gate.with_suffix(".done").touch()
        assert until(False) and s.wait_idle(5)
    finally:
        s.abort()


def test_pronunciation():
    assert spoken("1 Zehntel, 1 Sekunde, 1,3 Sekunden, 2,1 Meter, Runde 1.", "de") == (
        "ein Zehntel, eine Sekunde, 1,3 Sekunden, 2,1 Meter, Runde 1.")
    assert spoken("Incident, jetzt 5 Incidents.", "de") == "Inzident, jetzt 5 Inzidents."
    assert spoken("jetzt 1 Incident.", "de") == "jetzt ein Inzident." and spoken("Incident.", "en") == "Incident."
    assert spoken("Neue Bestzeit, 3 Zehntel über Bestzeit. Sprit reicht.", "de") == (
        "Neue Best-Zeit, 3 Zehntel über Best-Zeit. Spritt reicht.")
    assert spoken("Bremsbalance 54,5, ABS 2.", "de") == "Brems-Balangs 54,5, A-B-S 2."
    assert spoken("Viel Erfolg, Ingo! Ingolstadt.", "de") == "Viel Erfolg, Inggo! Ingolstadt."
    assert spoken("Preset der Wheelbase", "de") == "Prieset der Wielbejs"
    assert spoken("Qualifying beendet.", "de") == "Quollifeiing beendet." and spoken("Qualifying is over.", "en") == "Qualifying is over."
    assert spoken("Rote Flagge, Session unterbrochen! 2 Sessions.", "de") == "Rote Flagge, Seschen unterbrochen! 2 Seschens."
    assert spoken("Red flag, session stopped!", "en") == "Red flag, session stopped!"
    assert spoken("Good luck, Ingo!", "en") == "Good luck, Ingo!"


@pytest.mark.parametrize("lang", ["de", "en"])
def test_no_pause_before_the_name_at_the_end(lang):
    text = address("Neue Bestzeit, 3 Zehntel schneller.", "Max", end=True)
    assert text.replace("\u00a0", " ") == "Neue Bestzeit, 3 Zehntel schneller, Max."  # zum Lesen mit Komma
    assert spoken(text, lang).endswith("schneller Max.") and spoken(text, lang).count(",") == 1
    assert length_scale(0) == 1 and length_scale(10) == pytest.approx(1 / 3)


def test_radio_effect_limits_band_and_volume():
    np = pytest.importorskip("numpy")
    from myraceengineer.voice.piper_worker import radio_effect, to_wav

    hz = 22050
    t = np.arange(hz) / hz
    out = radio_effect(np.sin(2 * np.pi * 80 * t) + np.sin(2 * np.pi * 1000 * t), hz)
    spec = np.abs(np.fft.rfft(out[1000:1000 + hz]))
    assert spec[995:1006].max() > 20 * spec[75:86].max()
    assert np.abs(out).max() <= 1
    with wave.open(BytesIO(to_wav(out, hz, 0))) as f:
        assert f.getframerate() == hz and set(f.readframes(f.getnframes())) == {0}


@pytest.mark.parametrize("lang", ["de", "en"])
def test_variants_keep_placeholders(lang):
    fields = lambda text: sorted(re.findall(r"{(\w+)}", text))  # noqa: E731
    for key, variants in phrases.VARIANTS[lang].items():
        for text in variants:
            assert fields(text) == fields(phrases.TEXT[lang][key]), text
            assert text.endswith((".", "!", "?")), text  # der Sektor-Text hängt die Summe vor dem Punkt an
    assert phrases.VARIANTS["de"].keys() == phrases.VARIANTS["en"].keys()


def test_engineer_varies_only_when_enabled():
    said = []
    e = eng.RaceEngineer(CallbackSpeaker(lambda text, prio: said.append(text)))
    for _ in range(4):
        e.greet()
    assert len(set(said)) == 1
    e.configure(varied=True)
    said.clear()
    for _ in range(6):
        e.greet()
    assert all(a != b for a, b in zip(said, said[1:]))
    e.configure(lang="en")
    said.clear()
    e.greet()
    e.greet()
    assert said[0] != said[1] and all("Radio" in s for s in said)


def test_settings_for_voice_effects():
    assert DEFAULTS["voice"]["varied"] is True and DEFAULTS["voice"]["radio"] is True
    assert validate({"voice": {"radio": False, "varied": False}})["voice"]["radio"] is False
    with pytest.raises(SettingsError):
        validate({"voice": {"radio": "ja"}})


def test_upset_line_is_marked_and_louder():
    np = pytest.importorskip("numpy")
    from myraceengineer.voice.piper_worker import UPSET_MARK, UPSET_PITCH, upset_effect

    lines = []

    class Fake(speaker._QueueSpeaker):
        def _speak(self, text):
            lines.append(text)

    s = Fake()
    s.say("So  nicht!", upset=True)
    s.say("Gut.")
    assert s.wait_idle(5)
    assert sorted(lines) == sorted([UPSET_MARK + "So nicht!", "Gut."])
    tone = 0.3 * np.sin(np.linspace(0, 200, 22050)) * np.linspace(0.2, 1, 22050)
    out = upset_effect(tone)
    assert len(out) == pytest.approx(len(tone) / UPSET_PITCH, abs=2)  # schneller abgespielt = höher
    assert np.sqrt((out ** 2).mean()) > np.sqrt((tone ** 2).mean()) and abs(out).max() <= 1
    assert len(upset_effect(np.zeros(1))) == 1
