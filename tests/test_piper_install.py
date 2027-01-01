"""Natürliche Stimme auf Klick installieren, ohne Netz und ohne pip: beides ist nachgestellt."""

import hashlib
import io
import re
import sys
import time

import pytest

from myraceengineer.dashboard import DashboardServer
from myraceengineer.voice import piper_install, speaker
from myraceengineer.voice.piper_install import REQUIREMENTS, VOICES, InstallError, PiperInstaller, Voice, fetch

MODEL, CONFIG = b"m" * 5000, b'{"dataset": "ana", "language": {"code": "de_DE"}}'


def until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    return check()


def voice(model=MODEL, size=None):
    return Voice("de_DE-ana-medium", "Ana", "de/ana", (size or len(MODEL), hashlib.sha256(model).hexdigest()),
                 (len(CONFIG), hashlib.sha256(CONFIG).hexdigest()))


def opener(url, timeout):
    return io.BytesIO(CONFIG if url.endswith(".json") else MODEL)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Rechner ohne Piper; calls sammelt die Aufrufe, answers bestimmt ihr Ergebnis."""
    monkeypatch.setattr(piper_install, "VOICES", {"de": voice()})
    monkeypatch.setattr(piper_install, "piper_in_app", lambda: False)
    monkeypatch.setattr(speaker, "piper_in_app", lambda: False)
    monkeypatch.setattr(speaker, "linux_player", lambda: "aplay")
    monkeypatch.setattr(piper_install, "obstacle", lambda: "")
    calls, done = [], []

    def call(self, command, timeout):
        calls.append(command)
        if "pip" in command:
            target = piper_install.Path(command[command.index("--target") + 1])
            (target / "piper_tts").mkdir(parents=True)
        return "READY"

    monkeypatch.setattr(PiperInstaller, "_call", call)
    return PiperInstaller(tmp_path / "voices", lambda: done.append(1), opener), tmp_path, calls, done


def test_installs_packages_and_voice_and_then_offers_it(setup):
    installer, folder, calls, done = setup
    before = installer.status()
    assert not before["voices"]["de"]["installed"] and speaker.piper_voices(folder / "voices") == []
    installer.start("de")
    assert until(lambda: done) and until(lambda: not installer.status()["step"])
    after = installer.status()
    assert after["voices"]["de"]["installed"] and after["error"] == "" and after["voices"]["de"]["size_mb"] < before["voices"]["de"]["size_mb"]
    found, = speaker.piper_voices(folder / "voices")
    own = folder / "piper" / f"cp{sys.version_info[0]}{sys.version_info[1]}"
    assert found["name"] == "de_DE-ana-medium" and found["packages"] == str(own)
    assert calls[1] == speaker.piper_command(found) and calls[1][-1] == str(own)  # vor dem Anbieten einmal ausprobiert
    assert [p.name for p in (folder / "piper").iterdir()] == [own.name] and len(list((folder / "voices").iterdir())) == 2
    assert "packages" not in speaker.list_voices(folder / "voices")[0]


def test_pip_only_takes_pinned_ready_made_files(setup):
    installer, _, calls, done = setup
    installer.start("de")
    assert until(lambda: done)
    assert {"--isolated", "--require-hashes", "--no-deps", "--only-binary"} <= set(calls[0]) and str(REQUIREMENTS) in calls[0]
    entries = re.split(r"\n(?=\w)", re.sub(r"(?m)^#.*\n", "", REQUIREMENTS.read_text(encoding="utf-8")).strip())
    assert len(entries) == 8 and all(re.match(r"[\w-]+==[\d.]+", e) and "--hash=sha256:" in e for e in entries)


def test_failure_is_reported_and_leaves_nothing_half_done(setup, monkeypatch, capsys):
    installer, folder, _, done = setup
    monkeypatch.setattr(PiperInstaller, "_call", lambda self, command, timeout: (_ for _ in ()).throw(InstallError("ERROR: kein Netz")))
    installer.start("de")
    assert until(lambda: installer.status()["error"] == "ERROR: kein Netz") and until(lambda: not installer.status()["step"])
    assert not done and list((folder / "piper").iterdir()) == [] and speaker.piper_voices(folder / "voices") == []


def test_real_call_reports_the_error_and_the_output(tmp_path):
    installer = PiperInstaller(tmp_path / "voices")
    assert "READY" in installer._call([sys.executable, "-c", "print('READY')"], 30)
    with pytest.raises(InstallError, match="ERROR: weg"):
        installer._call([sys.executable, "-c", "import sys; sys.exit('ERROR: weg')"], 30)
    installer.close()
    with pytest.raises(InstallError):
        installer._call([sys.executable, "-c", ""], 30)


@pytest.mark.parametrize("bad", [voice(b"anders"), voice(size=4999), voice(size=5001)])
def test_voice_is_checked_before_it_is_used(tmp_path, bad):
    with pytest.raises(InstallError):
        fetch(bad, tmp_path, lambda share: None, opener)
    assert list(tmp_path.iterdir()) == []


def test_voice_download_shows_progress(tmp_path):
    parts = []
    assert fetch(voice(), tmp_path, parts.append, opener).read_bytes() == MODEL and parts[-1] == 1


def test_obstacles(monkeypatch):
    monkeypatch.setattr(piper_install.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(piper_install.sys, "platform", "win32")
    monkeypatch.setattr(piper_install.sys, "version_info", (3, 13, 0))
    monkeypatch.setattr(piper_install.importlib.util, "find_spec", lambda name: object())
    assert piper_install.obstacle() == ""
    monkeypatch.setattr(piper_install.importlib.util, "find_spec", lambda name: None)
    assert piper_install.obstacle() == "pip"
    monkeypatch.setattr(piper_install.sys, "version_info", (3, 15, 0))
    assert piper_install.obstacle() == "python"
    monkeypatch.setattr(piper_install.platform, "machine", lambda: "ARM64")
    assert piper_install.obstacle() == "system"


def test_api(setup):
    installer, folder, _, done = setup
    srv = DashboardServer(folder, port=0, piper=installer)
    try:
        assert srv.handle_api("GET", "/api/piper", {})["voices"]["de"]["label"] == "Ana"
        for body in ({}, {"lang": "fr"}, {"lang": ["de"]}, None):
            with pytest.raises(Exception) as exc:
                srv.handle_api("POST", "/api/piper", {}, body)
            assert exc.value.status == 400
        srv.handle_api("POST", "/api/piper", {}, {"lang": "de"})
        assert until(lambda: done)
        srv.piper = None
        with pytest.raises(Exception) as exc:
            srv.handle_api("GET", "/api/piper", {})
        assert exc.value.status == 404
    finally:
        srv.httpd.server_close()


def test_only_voices_from_free_recordings():
    assert {lang: v.name for lang, v in VOICES.items()} == {"de": "de_DE-thorsten-medium", "en": "en_US-norman-medium"}
