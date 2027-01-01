"""Wächter: startet die Anwendung als eigenen Prozess, protokolliert sie und startet sie nach Fehlern neu.

Zwei Seiten: Der Supervisor (außen) bemerkt Abstürze und ausbleibende Lebenszeichen. Health (in der
Anwendung) prüft, ob die Teile arbeiten, und schickt nur dann Lebenszeichen. Beide reden über die
Standardausgabe der Anwendung; geht der Supervisor weg, endet ihre Standardeingabe und sie beendet sich.
"""

from __future__ import annotations

import faulthandler
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

ENV = "MRE_WATCHDOG"  # gesetzt in der überwachten Anwendung: warum sie gestartet wurde
BEAT, BYE = b"\0beat", b"\0bye"
EXIT_HUNG = 70
LOG_MAX = 1_000_000  # Bytes, danach wird app.log zu app.log.1


# --- außen -------------------------------------------------------------------------


class Supervisor:
    """command(restarted) liefert den Aufruf der Anwendung."""

    BEAT_TIMEOUT = 20.0  # s ohne Lebenszeichen
    START_TIMEOUT = 90.0  # s bis zum ersten
    QUIT_TIMEOUT = 20.0  # s zum Aufräumen
    MAX_RESTARTS, WINDOW = 5, 600.0  # danach aufgeben: der Fehler vergeht nicht von selbst
    POLL = 0.5

    def __init__(self, command: Callable[[bool], list[str]], log: Path) -> None:
        self._command, self._log = command, Path(log)
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._last = 0.0
        self._beaten = self._bye = False

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> int:
        reason = "first"
        restarts: deque[float] = deque()
        while True:
            code, hung = self._once(reason)
            if self._stop.is_set() or self._bye or (code == 0 and not hung):
                return 0
            if os.name == "posix" and not hung and code in (-signal.SIGTERM, -signal.SIGINT):
                return 0  # von außen beendet
            if reason == "first" and not self._beaten and not hung:
                self.note(f"Start fehlgeschlagen (Code {code})")
                return code
            reason = "hang" if hung or code == EXIT_HUNG else "crash"
            now = time.monotonic()
            restarts.append(now)
            while now - restarts[0] > self.WINDOW:
                restarts.popleft()
            what = "hängt" if reason == "hang" else f"ist abgestürzt (Code {code})"
            if len(restarts) > self.MAX_RESTARTS:
                self.note(f"Die Anwendung {what}. {self.MAX_RESTARTS} Neustarts haben nicht geholfen, ich gebe auf.")
                return code or EXIT_HUNG
            delay = min(30.0, 3.0 ** (len(restarts) - 1))
            self.note(f"Die Anwendung {what}. Neustart {len(restarts)} in {delay:.0f} s")
            if self._stop.wait(delay):
                return 0

    def note(self, text: str) -> None:
        self._emit(f"[Wächter] {text}")

    def _once(self, reason: str) -> tuple[int, bool]:
        """Anwendung einmal laufen lassen; liefert Rückgabewert und ob sie hängend beendet wurde."""
        self._beaten = self._bye = False
        env = {**os.environ, ENV: reason, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8:replace"}
        proc = subprocess.Popen(
            self._command(reason != "first"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=True)  # Strg+C geht nur an den Wächter; er beendet die Anwendung geordnet
        self._last = seen = time.monotonic()
        reader = threading.Thread(target=self._read, args=(proc.stdout,), name="output", daemon=True)
        reader.start()
        hung, quit_at = False, None
        while True:
            try:
                proc.wait(self.POLL)
                break
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if now - seen > 10 * self.POLL + 5:  # der Rechner hat geschlafen
                self._last = now
            seen = now
            if quit_at is None and (self._stop.is_set() or self._bye):
                quit_at = now
                _close(proc.stdin)
            if quit_at is not None:
                if now - quit_at > self.QUIT_TIMEOUT:
                    self.note("Die Anwendung beendet sich nicht, ich breche sie ab")
                    self._kill(proc)
            elif now - self._last > (self.BEAT_TIMEOUT if self._beaten else self.START_TIMEOUT):
                self.note(f"Kein Lebenszeichen seit {now - self._last:.0f} s")
                hung = True
                if os.name == "posix":  # faulthandler schreibt damit alle Aufrufe ins Protokoll
                    proc.send_signal(signal.SIGABRT)
                    try:
                        proc.wait(3)
                    except subprocess.TimeoutExpired:
                        pass
                self._kill(proc)
        reader.join(2)  # nicht länger: ein übrig gebliebenes Abspielprogramm hält die Ausgabe offen
        _close(proc.stdin)
        return proc.returncode, hung

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # type: ignore[attr-defined]  # fehlt unter Windows
            except ProcessLookupError:
                pass
        else:
            proc.kill()

    def _read(self, stream) -> None:
        for raw in stream:
            if BEAT in raw:
                self._last, self._beaten = time.monotonic(), True
            if BYE in raw:
                self._bye = True
            text = raw.replace(BEAT, b"").replace(BYE, b"").decode("utf-8", errors="replace").rstrip()
            if text:
                self._emit(text)

    def _emit(self, text: str) -> None:
        """Auf die Konsole, soweit es eine gibt, und mit Uhrzeit ins Protokoll; Fehler dabei sind egal."""
        with self._write_lock:
            try:
                if sys.stdout is not None:
                    print(text, flush=True)
            except (OSError, ValueError):
                pass
            try:
                self._log.parent.mkdir(parents=True, exist_ok=True)
                if self._log.is_file() and self._log.stat().st_size > LOG_MAX:
                    self._log.replace(self._log.with_name(self._log.name + ".1"))
                with self._log.open("a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
            except OSError:
                pass


def _close(stream) -> None:
    try:
        stream.close()
    except OSError:
        pass


# --- in der Anwendung ----------------------------------------------------------------


def start_reason() -> str | None:
    """"first", "crash" oder "hang"; None, wenn kein Wächter läuft."""
    return os.environ.get(ENV)


def _send(mark: bytes) -> None:
    try:
        os.write(1, mark + b"\n")
    except OSError:
        pass  # Wächter ist weg, dann endet auch die Standardeingabe


class Health:
    """Prüft regelmäßig und meldet sich beim Wächter; check() liefert den Fehler oder None."""

    INTERVAL = 3.0

    def __init__(self, check: Callable[[], str | None], on_pause: Callable[[], None], quit: Callable[[], None]) -> None:
        self._check, self._on_pause, self._quit = check, on_pause, quit
        self._stop = threading.Event()
        self.silent = False  # zum Testen: keine Lebenszeichen mehr

    def start(self) -> None:
        faulthandler.enable()  # auch Abstürze in Bibliotheken landen im Protokoll
        lifeline = os.dup(0)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)  # Unterprozesse sollen die Leitung nicht erben
        os.close(null)
        threading.Thread(target=self._watch_parent, args=(lifeline,), name="lifeline", daemon=True).start()
        _send(BEAT)
        threading.Thread(target=self._run, name="health", daemon=True).start()

    def stop(self, wanted: bool) -> None:
        """wanted: absichtlich beendet, also kein Neustart."""
        self._stop.set()
        if wanted:
            _send(BYE)

    def _watch_parent(self, fd: int) -> None:
        try:
            while os.read(fd, 64):
                pass
        except OSError:
            pass
        self._quit()
        time.sleep(Supervisor.QUIT_TIMEOUT)
        os._exit(0)

    def _run(self) -> None:
        last = time.monotonic()
        while not self._stop.wait(self.INTERVAL):
            now = time.monotonic()
            if now - last > 4 * self.INTERVAL + 10:  # der Rechner hat geschlafen
                self._on_pause()
            last = now
            problem = self._check()
            if self._stop.is_set():
                return
            if problem is not None:
                print(f"Selbstprüfung: {problem}")
                sys.stdout.flush()
                faulthandler.dump_traceback(file=2, all_threads=True)
                os._exit(EXIT_HUNG)
            if not self.silent:
                _send(BEAT)
