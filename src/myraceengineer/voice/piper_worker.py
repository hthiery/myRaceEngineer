"""Sprechprozess für Piper-Stimmen: liest Ansagen von stdin und spielt sie ab.

Läuft getrennt von der App, damit die Berechnung die Telemetrie nicht bremst und ein Abbruch sofort
verstummt. Aufruf: python -m myraceengineer.voice.piper_worker MODELL SPRACHE TEMPO LAUTSTÄRKE FUNK(0/1) [ORDNER MIT PIPER]
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import wave
from dataclasses import dataclass

from myraceengineer.voice.cornerspeech import with_sounds
from myraceengineer.voice.cue import play_wav

THREADS = 2  # iRacing braucht die übrigen Kerne; mehr macht kurze Sätze kaum schneller
SENTENCE_PAUSE_S = 0.12
RADIO_LEAD_S = 0.25  # offener Funk zwischen Knacken und Ansage; sonst geht ein kurzes "Frei" im Knacken unter
FILE_MARK = "\tFILE\t"  # dahinter Pfad, Tabulator, Text


@dataclass(frozen=True)
class Tone:
    """Klang der Stimme gegenüber einer normalen Ansage."""

    mark: str  # steht in der Zeile an den Sprechprozess vor dem Text
    speed: float
    pitch: float
    lively: float = 0.8  # Schwankung der Lautlängen, 0.8 = wie sonst
    loud: bool = False


UPSET_MARK, HAPPY_MARK, SAD_MARK = "\tUPSET\t", "\tHAPPY\t", "\tSAD\t"
UPSET_PITCH = 1.1
TONES = {
    "upset": Tone(UPSET_MARK, 1.18, UPSET_PITCH, 1.0, loud=True),
    "happy": Tone(HAPPY_MARK, 1.1, 1.14, 1.0),
    "sad": Tone(SAD_MARK, 0.86, 0.92, 0.6),
}


def split_tone(line: str) -> tuple[str, str]:
    """Zeile an den Sprechprozess in Klang ("" = normal) und Text zerlegen."""
    return next(((name, line.removeprefix(t.mark)) for name, t in TONES.items() if line.startswith(t.mark)), ("", line))


# Aussprache: Schreibweisen, die Piper und eSpeak NG im Deutschen falsch lesen
_SPOKEN_DE = [
    (r"(?<![\d,.])1 (?=Zehntel\b|Meter\b|Liter\b|Gigabyte\b|Incident\b)", "ein "),
    (r"(?<![\d,.])1 (?=Runde\b|Sekunde\b|Minute\b)", "eine "),
    (r"\bIncident(?=s?\b)", "Inzident"),
    (r"\bCoaching\b", "Koutsching"),
    (r"\bSession(?=s?\b)", "Seschen"),  # sonst „Sesjoon“
    (r"\bSetup(?=s?\b)", "ßettapp"),  # sonst „Seetuhp“; ß, weil ein S am Anfang weich klingt
    (r"\bQualifying(?=s?\b)", "Quollifeiing"),  # sonst „Qualifüing“
    (r"\bWheelbase\b", "Wielbejs"),  # sonst „Weelbase“
    (r"\bPreset(?=s?\b)", "Prieset"),
    (r"\bForce Feedback(?=s?\b)", "Fohrs Fiedbäck"),  # sonst „Forke Feedback“
    (r"\biRacing\b", "Ei-Rejssing"),  # sonst „Ie-Racking“
    (r"\bBestzeit", "Best-Zeit"),
    (r"\bSprit\b", "Spritt"),
    (r"\bFunkcheck\b", "Funktscheck"),
    (r"\bBremsbalance\b", "Brems-Balangs"),
    (r"\bABS\b", "A-B-S"),
    (r"(?i)\bIngo(?=s?\b)", "Inggo"),  # sonst ohne hörbares g
    (r"\bFahrzeug vor dir\b", "Fahrzeug, vor dir,"),  # sonst geht das „vor“ hinter dem „g“ unter
    (r"\bvor dir\b", "fohr dir"),  # sonst kurz und unbetont: „vorr“
]


def spoken(text: str, lang: str) -> str:
    text = text.replace(",\u00a0", " ")  # Name am Satzende (engineer.address): mit Komma entstünde eine Pause davor
    if lang == "de":
        for pattern, replacement in _SPOKEN_DE:
            text = re.sub(pattern, replacement, text)
    return with_sounds(text, lang)


def length_scale(rate: int) -> float:
    """Tempo wie bei den Windows-Stimmen: 10 ist dreimal so schnell wie 0."""
    return 3 ** (-rate / 10)


def tone_effect(audio, tone: Tone):
    """Tonlage ändern; das Tempo gleicht render() aus. loud: übersteuert, wie jemand, der sich aufregt."""
    import numpy as np

    if len(audio) < 2:
        return audio
    audio = np.interp(np.arange(0, len(audio) - 1, tone.pitch), np.arange(len(audio)), audio)
    if not tone.loud:
        return audio
    return np.tanh(2.2 * audio / max(1e-6, float(np.abs(audio).max()))) / np.tanh(2.2)


def radio_effect(audio, rate: int, drive: float = 2.5, lead: float = 0.0):
    """Klingt nach Boxenfunk: enges Frequenzband, leichte Verzerrung, Rauschen, Knacken an den Enden; lead = Pause in s nach dem ersten."""
    import numpy as np

    audio = np.concatenate([np.zeros(int(lead * rate)), audio])
    spectrum = np.fft.rfft(audio)
    freq = np.fft.rfftfreq(len(audio), 1 / rate)
    spectrum *= 1 / (1 + (350 / np.maximum(freq, 1)) ** 6) / (1 + (freq / 3200) ** 8)
    band = np.fft.irfft(spectrum, len(audio))
    band = np.tanh(drive * band / max(1e-6, float(np.abs(band).max())))
    noise = np.random.default_rng(1)
    band = 0.8 * band + noise.normal(0, 0.006, len(band))
    click = noise.normal(0, 0.12, int(0.04 * rate)) * np.linspace(1, 0, int(0.04 * rate))
    return np.concatenate([click, band, click])


def to_wav(audio, rate: int, volume: int) -> bytes:
    import numpy as np

    data = (np.clip(audio * volume / 100, -1, 1) * 32767).astype("<i2").tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(data)
    return out.getvalue()


def trim(audio, hz: int):
    """Stille am Anfang entfernen, damit ein Signal sofort zu hören ist."""
    import numpy as np

    loud = np.flatnonzero(np.abs(audio) > 0.05 * max(1e-6, float(np.abs(audio).max())))
    return audio[max(0, int(loud[0]) - int(0.01 * hz)):] if len(loud) else audio


def play(data: bytes) -> None:
    if sys.platform != "win32":
        play_wav(data)
        return
    import winsound

    winsound.PlaySound(data, winsound.SND_MEMORY)


def main(argv: list[str]) -> int:
    if len(argv) > 5 and argv[5]:
        sys.path.insert(0, argv[5])
    # Vor numpy: Dessen Rechenbibliothek reserviert sonst je Prozessorkern Speicher, bei zwölf Kernen fast 400 MB
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    import numpy as np
    import onnxruntime
    from piper_tts import PiperVoice
    from piper_tts.config import SynthesisConfig

    model, lang, rate, volume, radio = argv[0], argv[1], int(argv[2]), int(argv[3]), argv[4] == "1"
    voice = PiperVoice.load(model)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = THREADS, 1
    voice.session = onnxruntime.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
    config = SynthesisConfig(length_scale=length_scale(rate))
    # Höhere Tonlage entsteht durch schnelleres Abspielen, deshalb entsprechend länger berechnen
    configs = {name: SynthesisConfig(length_scale=length_scale(rate) / t.speed * t.pitch, noise_scale=0.9 if t.loud else None,
                                     noise_w_scale=t.lively) for name, t in TONES.items()}

    def render(text: str, cue: bool = False, tone: str = "") -> bytes:
        parts, hz = [], 22050
        for chunk in voice.synthesize(spoken(text, lang), configs.get(tone, config)):
            hz = chunk.sample_rate
            parts += [chunk.audio_float_array, np.zeros(int(SENTENCE_PAUSE_S * hz))]
        audio = np.concatenate(parts) if parts else np.zeros(1)
        if cue:
            audio = trim(audio, hz)
        if tone:
            audio = tone_effect(audio, TONES[tone])
        if radio:  # das Bremssignal (cue) muss sofort kommen
            audio = radio_effect(audio, hz, 4.0 if tone == "upset" else 2.5, 0.0 if cue else RADIO_LEAD_S)
        return to_wav(audio, hz, volume)

    render("Funkcheck.")  # der erste Lauf ist der langsamste
    out = sys.stdout
    print("READY", flush=True, file=out)
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace")
        if line.startswith(FILE_MARK):  # nicht sprechen, sondern als Datei ablegen
            path, text = line[len(FILE_MARK):].strip().split("\t", 1)
            try:
                with open(path + ".part", "wb") as f:
                    f.write(render(text, cue=True))
                os.replace(path + ".part", path)
            except OSError:
                pass
            print("DONE", flush=True, file=out)
            continue
        tone, text = split_tone(line)
        text = text.strip()
        if text:
            try:
                data = render(text, tone=tone)
                print("PLAY", flush=True, file=out)
                play(data)
            except (RuntimeError, OSError, subprocess.SubprocessError):  # kein Ausgabegerät: diese Ansage entfällt
                pass
        print("DONE", flush=True, file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
