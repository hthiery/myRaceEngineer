"""Personentest der Spracheingabe: Mehrere Leute sprechen dieselben Aufgaben, das Protokoll zeigt, was bei wem ankam.

Je Durchlauf ein Ordner mit protokoll.json und, nur wenn die Person zugestimmt hat, ihren Aufnahmen als WAV.
Eigene Wendungen aus den Einstellungen zählen nicht mit. Ausgewertet wird beim Ansehen neu: Versteht die App später mehr,
steigt auch das Ergebnis alter Durchläufe.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import threading
import time
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from myraceengineer.listening import Listener
from myraceengineer.settings import SettingsStore
from myraceengineer.understanding import understand
from myraceengineer.version import version

LOG = "protokoll.json"
NAME = re.compile(r"[A-Za-z0-9-]{1,12}")
RUN = re.compile(r"\d{8}-\d{6}-[A-Za-z0-9-]{1,12}")


@dataclass(frozen=True)
class Task:
    """read: vorlesen, word: kurzes Wort, free: in eigenen Worten fragen, nothing: vorlesen, darf nichts auslösen (intent leer)."""

    kind: str
    intent: str
    text: str


def _tasks(read: dict[str, str], word: dict[str, str], free: dict[str, str], nothing: tuple[str, ...]) -> tuple[Task, ...]:
    return (*(Task(kind, intent, text) for kind, group in (("read", read), ("word", word), ("free", free)) for intent, text in group.items()),
            *(Task("nothing", "", text) for text in nothing))


TASKS: dict[str, tuple[Task, ...]] = {
    "de": _tasks(
        {"fuel": "Wie viel Sprit habe ich noch?", "position": "Auf welchem Platz bin ich?", "last_lap": "Wie war meine letzte Runde?", "time_left": "Wie lange noch bis zum Ende?",
         "clock": "Wie spät ist es?", "ahead": "Wie weit ist es zum Vordermann?", "behind": "Wer ist hinter mir?", "corner": "Gib mir einen Tipp für die nächste Kurve",
         "stint": "Wann ist Fahrerwechsel?", "repeat": "Kannst du das wiederholen?", "incidents": "Wie viele Zwischenfälle haben wir?", "weather": "Wie wird das Wetter?",
         "damage": "Ist das Auto beschädigt?", "ffb": "Wie stark ist das Force Feedback?", "clipping": "Habe ich Clipping?", "quiet_on": "Funkstille bitte", "quiet_off": "Du kannst wieder reden",
         "start": "Wann startet das Rennen?", "name": "Wie heißt du?", "pit": "Bitte einmal volltanken"},
        {"fuel": "Sprit", "position": "Platz", "weather": "Wetter", "damage": "Zustand", "behind": "Hintermann"},
        {"fuel": "Du willst wissen, ob das Benzin noch reicht. Wie fragst du?", "ahead": "Du willst wissen, wer vor dir fährt. Wie fragst du?",
         "time_left": "Du willst wissen, wann das Rennen vorbei ist. Wie fragst du?", "damage": "Du hattest einen Unfall und willst wissen, ob etwas kaputt ist. Wie fragst du?",
         "weather": "Der Himmel wird dunkel. Wie fragst du, ob es nass wird?", "quiet_on": "Der Renningenieur redet dir zu viel. Was sagst du ihm?",
         "repeat": "Du hast ihn akustisch nicht verstanden. Was sagst du?"},
        ("Ich hole mir gleich einen Kaffee", "Das war ein schöner Abend gestern", "Kannst du bitte das Fenster aufmachen", "Moment, mein Telefon klingelt",
         "Hast du gestern das Spiel gesehen", "Ich bin gleich wieder da", "Der Hund muss noch raus", "Was machst du am Wochenende")),
    "en": _tasks(
        {"fuel": "How much fuel do I have left?", "position": "What position am I in?", "last_lap": "How was my last lap?", "time_left": "How long until the end?",
         "clock": "What time is it?", "ahead": "Who is ahead of me?", "behind": "Who is behind me?", "corner": "Give me a tip for the next corner",
         "stint": "When is the driver change?", "repeat": "Can you repeat that?", "incidents": "How many incidents do we have?", "weather": "How is the weather?",
         "damage": "Is the car damaged?", "ffb": "How strong is the force feedback?", "clipping": "Do I have any clipping?", "quiet_on": "Radio silence please", "quiet_off": "You can talk again",
         "start": "When does the race start?", "name": "What is your name?", "pit": "Fill the tank please"},
        {"fuel": "Fuel", "position": "Position", "weather": "Weather", "damage": "Damage", "behind": "Behind"},
        {"fuel": "You want to know if you can make it on this tank. How do you ask?", "ahead": "You want to know who is driving in front of you. How do you ask?",
         "time_left": "You want to know when the race is over. How do you ask?", "damage": "You had a crash and want to know if something is broken. How do you ask?",
         "weather": "The sky is getting dark. How do you ask if it will get wet?", "quiet_on": "The race engineer talks too much. What do you tell him?",
         "repeat": "You did not hear what he said. What do you say?"},
        ("I am going to get a coffee", "That was a lovely evening yesterday", "Could you open the window please", "Hang on, my phone is ringing",
         "Did you watch the game yesterday", "I will be right back", "The dog needs to go out", "What are you doing this weekend")),
}


class PersonTestError(ValueError):
    pass


def outcome(task: dict, attempt: dict, lang: str) -> str:
    """ok, asked (er fragt nach und das Richtige ist dabei), wrong, unknown oder silent."""
    if attempt["silent"]:
        return "silent"
    heard = understand(attempt["text"], lang)
    if not task["intent"]:
        return {"sure": "wrong", "ask": "asked"}.get(heard.kind, "ok")
    if task["intent"] in heard.intents:
        return "ok" if heard.kind == "sure" else "asked"
    return "wrong" if heard.intents else "unknown"


def _counted(task: dict) -> dict | None:
    """Der erste Versuch zählt, außer jemand hat sich verlesen oder nur die Taste angetippt."""
    return next((a for a in task["attempts"] if not a["silent"] and not a["discarded"]), None)


def summary(run_id: str, log: dict) -> dict:
    score: dict[str, list[int]] = {}
    results = []
    for task in log["tasks"]:
        if (attempt := _counted(task)) is None:
            continue
        result = outcome(task, attempt, log["lang"])
        right, of = score.get(task["kind"], (0, 0))
        score[task["kind"]] = [right + (result == "ok"), of + 1]
        results.append({"kind": task["kind"], "intent": task["intent"], "text": task["text"], "heard": attempt["text"], "outcome": result})
    return {"id": run_id, "person": log["person"], "lang": log["lang"], "started": log["started"], "microphone": log["microphone"], "audio": log["audio"],
            "score": score, "right": sum(r for r, _ in score.values()), "done": len(results), "of": len(log["tasks"]), "results": results}


def problems(runs: list[dict]) -> list[dict]:
    """Aufgaben, die bei jemandem nicht geklappt haben, die häufigsten zuerst."""
    rows: dict[tuple[str, str], dict] = {}
    for run in runs:
        for r in run["results"]:
            row = rows.setdefault((run["lang"], r["text"]), {"kind": r["kind"], "intent": r["intent"], "text": r["text"], "of": 0, "failed": []})
            row["of"] += 1
            if r["outcome"] != "ok":
                row["failed"].append({"person": run["person"], "heard": r["heard"], "outcome": r["outcome"]})
    return sorted((r for r in rows.values() if r["failed"]), key=lambda r: (-len(r["failed"]) / r["of"], -len(r["failed"])))


class PersonTest:
    @property
    def running(self) -> bool:
        return self._run is not None

    def __init__(self, store: SettingsStore, listener: Listener, folder: Path) -> None:
        self._store, self._listener, self._folder = store, listener, Path(folder)
        self._lock = threading.RLock()
        self._run: Path | None = None  # Ordner des laufenden Durchlaufs
        self._log: dict = {}
        self._index = 0
        self._seen: int | None = None

    # --- Durchlauf ---------------------------------------------------------------------

    def start(self, person: object, audio: bool) -> None:
        if not isinstance(person, str) or not NAME.fullmatch(person):
            raise PersonTestError("Kürzel: 1 bis 12 Buchstaben, Ziffern oder Bindestriche")
        with self._lock:
            if self._run is not None:
                raise PersonTestError("Es läuft schon ein Durchlauf")
            if self._listener.state() != "ready":
                raise PersonTestError("Die Spracheingabe ist nicht bereit. Schalte sie im Dashboard unter Einstellungen → Tasten & Sprache ein")
            settings = self._store.get()
            lang = settings["voice"]["lang"]
            run = self._folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{person}"
            run.mkdir(parents=True)
            self._log = {"version": 1, "app": version(), "person": person, "lang": lang, "started": time.time(), "microphone": settings["listen"]["microphone"], "audio": audio,
                         "tasks": [{**asdict(task), "attempts": []} for task in TASKS[lang]]}
            self._run, self._index = run, 0
            self._seen = self._heard_id()
            self._save()
            self._prepare()

    def stop(self) -> None:
        with self._lock:
            self._collect()
            self._run, self._listener.keep = None, None
            self._listener.release()  # der Probebetrieb endet von selbst, sonst liefe der letzte Satz noch als echter Befehl

    def go(self, index: object) -> None:
        with self._lock:
            self._active()
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self._log["tasks"]):
                raise PersonTestError("Diese Aufgabe gibt es nicht")
            self._collect()
            if self._listener.state() in ("listening", "thinking"):
                raise PersonTestError("Erst muss der letzte Satz erkannt sein")
            self._index = index
            self._prepare()

    def press(self) -> None:
        with self._lock:
            self._active()
            self._collect()
            if self._listener.state() != "ready":
                raise PersonTestError("Die Spracheingabe ist gerade nicht bereit")
            self._prepare()
        self._listener.press()

    def release(self) -> None:
        self._listener.release()

    def discard(self) -> None:
        """Verlesen: Der letzte Versuch zählt nicht, seine Aufnahme wird gelöscht."""
        with self._lock:
            run = self._active()
            self._collect()
            attempts = self._log["tasks"][self._index]["attempts"]
            if not attempts:
                raise PersonTestError("Noch kein Versuch")
            attempts[-1]["discarded"] = True
            if name := attempts[-1]["audio"]:
                (run / name).unlink(missing_ok=True)
                attempts[-1]["audio"] = ""
            self._save()

    def _active(self) -> Path:
        if self._run is None:
            raise PersonTestError("Es läuft kein Durchlauf")
        return self._run

    def _heard_id(self) -> int | None:
        heard = self._listener.status()["heard"]
        return heard["id"] if heard else None

    def _audio_name(self) -> str:
        return f"{self._index + 1:02}-{len(self._log['tasks'][self._index]['attempts']) + 1}.wav"

    def _prepare(self) -> None:
        """Hält den Probebetrieb am Leben: Nichts wird ausgeführt. Meldet sich die Seite nicht mehr, endet er von selbst."""
        self._listener.set_trial(True)
        self._listener.keep = self._run / self._audio_name() if self._run is not None and self._log["audio"] else None

    def _collect(self) -> None:
        """Neu Gehörtes zur laufenden Aufgabe schreiben."""
        heard = self._listener.status()["heard"]
        if self._run is None or heard is None or heard["id"] == self._seen:
            return
        self._seen = heard["id"]
        task, name = self._log["tasks"][self._index], self._audio_name()
        attempt = {"text": heard["text"], "silent": heard["kind"] == "silent", "discarded": False, "audio": name if (self._run / name).is_file() else "", "hint": heard.get("hint", "")}
        attempt["outcome"] = outcome(task, attempt, self._log["lang"])
        task["attempts"].append(attempt)
        self._save()

    def _save(self) -> None:
        run = self._active()
        fresh = run / f"{LOG}.neu"
        fresh.write_text(json.dumps(self._log, ensure_ascii=False, indent=1), encoding="utf-8")
        fresh.replace(run / LOG)

    # --- Ansehen -----------------------------------------------------------------------

    def status(self) -> dict:
        with self._lock:
            state = self._listener.status()
            if self._run is None:
                runs = self._runs()
                return {"state": state["state"], "running": None, "runs": [{k: v for k, v in r.items() if k != "results"} for r in runs], "problems": problems(runs)}
            self._collect()
            self._prepare()
            task = self._log["tasks"][self._index]
            return {"state": state["state"], "error": state["error"], "running": {
                "person": self._log["person"], "audio": self._log["audio"], "index": self._index, "of": len(self._log["tasks"]), "kind": task["kind"], "intent": task["intent"],
                "text": task["text"], "attempts": task["attempts"], "kinds": [t["kind"] for t in self._log["tasks"]],
                "open": [i for i, t in enumerate(self._log["tasks"]) if _counted(t) is None]}}

    def _runs(self) -> list[dict]:
        runs = []
        for path in sorted(self._folder.glob(f"*/{LOG}"), reverse=True):
            try:
                if RUN.fullmatch(path.parent.name):
                    runs.append(summary(path.parent.name, json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"\nPersonentest {path.parent.name} nicht lesbar: {exc}")
        return runs

    def _find(self, run_id: object) -> Path:
        if not isinstance(run_id, str) or not RUN.fullmatch(run_id) or not (self._folder / run_id / LOG).is_file():
            raise PersonTestError("Diesen Durchlauf gibt es nicht")
        return self._folder / run_id

    def export(self, run_id: object) -> bytes:
        """Als ZIP zum Verschicken; entpackt in den Ordner speechtests eines anderen Rechners erscheint er auch dort."""
        run, out = self._find(run_id), io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for file in sorted([run / LOG, *run.glob("*.wav")]):
                z.write(file, f"{run.name}/{file.name}")
        return out.getvalue()

    def delete(self, run_id: object, confirmed: bool) -> None:
        with self._lock:
            run = self._find(run_id)
            if not confirmed:
                raise PersonTestError("Bestätigung fehlt")
            if run == self._run:
                raise PersonTestError("Dieser Durchlauf läuft noch")
            shutil.rmtree(run)
