"""Gemeinsamer Kern von `mre live` und der Tray-Anwendung: Demo, Knöpfe, Dashboard und laufende Session."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from myraceengineer.analysis import SessionStore
from myraceengineer.buttons import ACTIONS, make_watcher
from myraceengineer.callouts.team import worded
from myraceengineer.controller import LiveController, SpeakerFactory
from myraceengineer.demo import DemoRunner
from myraceengineer.devtools import DevServer, DevTools
from myraceengineer.discord import DiscordLink
from myraceengineer.events import DiscordEvent
from myraceengineer.feed import feed, make_engineer
from myraceengineer.friends import call_names, find_discord, short_name
from myraceengineer.garage61 import Garage61Service
from myraceengineer.housekeeping import Housekeeping
from myraceengineer.iracing_check import driving
from myraceengineer.laplog import LapLog
from myraceengineer.laps import Lap
from myraceengineer.listening import Listener
from myraceengineer.live import LiveSession
from myraceengineer.maira import MairaLink
from myraceengineer import pitorders, practice, switches
from myraceengineer.phrases import TEXT, Phrases, speak_clock, speak_ffb, speak_small_talk, speak_start
from myraceengineer.pitlanes import PitLanes
from myraceengineer.recorder import BackgroundRecorder, SessionRecorder
from myraceengineer.persontest import PersonTest
from myraceengineer.settings import SettingsStore
from myraceengineer.setupsync import SetupSync
from myraceengineer.stintlog import StintLog
from myraceengineer.teamlink import TeamLink
from myraceengineer.telemetry.expected import describe
from myraceengineer.telemetry.models import SessionInfo, TelemetrySample
from myraceengineer.understanding import SMALL_TALK, Heard, learned, understand, words
from myraceengineer.voice import list_voices
from myraceengineer.update_install import SetupInstaller
from myraceengineer.updates import Updates
from myraceengineer.version import version
from myraceengineer.voice.piper_install import PiperInstaller
from myraceengineer.voice.speaker import NullSpeaker
from myraceengineer.watchers.position import Route
from myraceengineer.watchers.stints import planned_clock

if TYPE_CHECKING:
    from myraceengineer.dashboard import DashboardServer
    from myraceengineer.watchdog import Health

MESSAGE_S = 3600.0  # so lange steht eine Nachricht aus dem Team ohne Session auf der Startseite


def voice_tester(store: SettingsStore, factory: SpeakerFactory, current_speaker=lambda: None):
    """Testansage: über die laufende Stimme, sonst mit einer kurzlebigen eigenen. test.on_air() sagt, ob diese gerade zu hören ist.

    test() gibt False zurück und bleibt still, solange noch eine Ansage läuft. Mit queue=True reiht es sich bei der laufenden Stimme ein.
    """
    own: list = []
    playing = threading.Lock()  # solange die eigene Stimme spricht
    phrases: dict[tuple[str, bool], Phrases] = {}  # merken sich den letzten Satz

    def test(text: str | None = None, upset: bool = False, queue: bool = False, mood: str = "") -> bool:
        v = store.get()["voice"]
        tone: dict[str, Any] = {"upset": upset, **({"mood": mood} if mood else {})}
        speaker = current_speaker()
        live = speaker is not None and not isinstance(speaker, NullSpeaker)
        if (live and not queue and getattr(speaker, "busy", False)) or not playing.acquire(blocking=False):
            return False
        if not text:
            key = (v["lang"], v["varied"])
            text = phrases.setdefault(key, Phrases(*key))["radio_check"]  # ohne Namen, so will es der Benutzer
        if live:
            playing.release()
            speaker.say(text, priority=3, **tone)
            return True

        def run() -> None:
            try:
                tmp = factory(v)
                own.append(tmp)
                try:
                    tmp.say(text, priority=3, **tone)
                    if hasattr(tmp, "wait_idle"):
                        tmp.wait_idle()
                finally:
                    own.remove(tmp)
                    tmp.close()
            finally:
                playing.release()

        threading.Thread(target=run, name="voice-test", daemon=True).start()
        return True

    test.on_air = lambda: any(getattr(s, "on_air", False) for s in list(own))  # type: ignore[attr-defined]
    return test


_RESTARTED = {"de": "Ich wurde nach einem Fehler neu verbunden.", "en": "I was reconnected after an error."}


class Runtime:
    """Hält alles, was über einzelne Sessions hinweg lebt. Eine Session läuft von begin() bis end()."""

    def __init__(self, store: SettingsStore, factory: SpeakerFactory, garage61: Garage61Service,
                 data_dir: Path, voices_dir: Path, record: bool = True, log: Path | None = None,
                 speech_dir: Path | None = None) -> None:
        self.store, self.factory, self.garage61 = store, factory, garage61
        self.data_dir, self.voices_dir, self.record = Path(data_dir), Path(voices_dir), record
        self.log = Path(log) if log else store.path.parent / "app.log" if store.path else None
        self.demo = DemoRunner(store, factory, sessions=SessionStore(self.data_dir))
        self.server: DashboardServer | None = None
        self.dev = DevTools(self)
        self.dev_server: DevServer | None = None
        self._dev_lock = threading.Lock()
        self.info: SessionInfo | None = None
        self.recorder: BackgroundRecorder | None = None
        self._live: tuple[LiveSession, LiveController] | None = None
        self.health: Health | None = None  # wenn ein Wächter läuft
        self.restarted: str | None = None  # Neustart nach "crash" oder "hang"
        self.notice: str | None = None  # Hinweis darauf, noch nicht gesprochen
        self._notice_lock = threading.Lock()
        self._revived = float("-inf")
        self.voice_test = voice_tester(store, factory, lambda: getattr(self.controller, "speaker", None))
        self.discord = DiscordLink(store, store.path.parent / "discord.json" if store.path else None, self._on_discord)
        self.maira = MairaLink(store)
        self._messages: deque[dict] = deque(maxlen=3)
        self.team = TeamLink(store, self._team_data, self._team_name, self._on_team)
        self.updates = Updates(version(), lambda: store.get()["app"]["update_check"], on_new=self._announce_update)  # die Version, die jetzt läuft
        self._update_said = False
        self.update_install = SetupInstaller(self.voices_dir.with_name("updates"), self._no_restart, self._unsaved_laps, self._port)
        self.listener = Listener(store, speech_dir or self.voices_dir.with_name("speech"), self._on_spoken, on_talk=self.discord.talk)
        self.on_voices: Callable[[], None] = lambda: None  # es gibt eine neue Stimme; setzt die App
        self.piper = PiperInstaller(self.voices_dir, self._on_new_voice)
        self.setups = SetupSync(store, self.voices_dir.with_name("setupsync"), self._driving)
        self.housekeeping = Housekeeping(store, self.data_dir, announce=self._announce_storage)
        self.persons = PersonTest(store, self.listener, self.voices_dir.with_name("speechtests"))
        self.buttons = make_watcher(self._bindings, self.press_button, self.release_button)
        if self.buttons is not None:
            self.buttons.start()

    def _port(self) -> int:
        assert self.server is not None  # installiert wird nur über das Dashboard
        return self.server.port

    # --- Nach Fehlern ----------------------------------------------------------------

    def restarted_after(self, reason: str) -> None:
        voice = self.store.get()["voice"]
        self.restarted = reason
        self.notice = _RESTARTED[voice["lang"]] if voice["enabled"] else None

    def _announce_update(self) -> None:
        """Neue Version einmal je Start ansagen: nicht beim Fahren und nicht nach einem Neustart wegen eines Fehlers."""
        settings = self.store.get()
        if (self._update_said or self.restarted or self.current is not None
                or not (settings["voice"]["enabled"] and settings["app"]["update_voice"])):
            return
        self._update_said = self.voice_test(TEXT[settings["voice"]["lang"]]["update"]) is not False  # sonst nach der nächsten Prüfung

    def _announce_storage(self, limit_gb: int) -> bool:
        """Zu viele Aufzeichnungen: einmal nach dem Start ansagen. False, wenn gerade etwas anderes gesprochen wird."""
        settings = self.store.get()
        if self.restarted or self.current is not None or not (settings["voice"]["enabled"] and settings["app"]["storage_voice"]):
            return True
        return self.voice_test(TEXT[settings["voice"]["lang"]]["storage"].format(n=limit_gb)) is not False

    def take_notice(self) -> str | None:
        """Den Hinweis genau einmal herausgeben."""
        with self._notice_lock:
            text, self.notice = self.notice, None
            return text

    def revive_voice(self) -> None:
        """Eine ausgefallene Stimme neu starten; der Rest der Anwendung läuft weiter."""
        controller = self.controller
        if (controller is None or not getattr(controller.speaker, "broken", False)
                or time.monotonic() - self._revived < 60):
            return
        self._revived = time.monotonic()
        print("Die Sprachausgabe ist ausgefallen und startet neu")
        threading.Thread(target=controller.restart_voice, name="voice-restart", daemon=True).start()

    def _on_new_voice(self) -> None:
        """Frisch installiert: überall anbieten und, wenn die Wahl darauf fällt, sofort damit sprechen."""
        if self.server is not None:
            self.server.voices_cache = None
        self.on_voices()
        controller = self.controller
        if controller is not None and not self.store.get()["voice"]["name"]:  # sonst ist eine andere Stimme gewählt
            controller.restart_voice()

    def _driving(self) -> bool:
        live = self._live
        return live is not None and driving(live[0])

    def _no_restart(self) -> str:
        """Warum die App jetzt nicht neu starten soll."""
        return "driving" if self._driving() else "demo" if self.demo.running else ""

    def _unsaved_laps(self) -> int:
        """Mitgeschriebene Runden anderer Fahrer liegen nur im Speicher, bis man sie speichert."""
        live = self._live
        return sum(1 for r in live[0].rivals.rows() if r["recorded"] and not r["saved_id"]) if live is not None else 0

    # --- Zustand ---------------------------------------------------------------------

    @property
    def controller(self) -> LiveController | None:
        """Steuerung der echten Session, sonst die der Demo."""
        live = self._live
        return live[1] if live is not None else self.demo.controller

    @property
    def current(self) -> tuple[LiveSession, LiveController] | None:
        """Echte Session, sonst die der Demo."""
        return self._live or self.demo.live

    def snapshot(self) -> dict:
        live = self._live
        state = self.demo.snapshot() if live is None else {**live[0].snapshot(), **live[1].status()}
        if waiting := state.get("waiting"):
            car = self.demo.mate_car() if live is None else self.team.car(waiting["driver"], waiting["driver_id"], state["event_ids"])
            state["waiting"] = {**waiting, "car": car, "team": live is None or self.store.get()["team"]["enabled"]}
        return self.dev.apply({**state, "on_air": self.on_air, "listen": self.listener.brief(), "demo": self.demo.status(), "restarted": self.restarted,
                               "voice": self.store.get()["voice"]["enabled"], "pictures": self.discord.pictures(state), "team_link": self.team.status(),
                               "team_messages": self._team_messages(), "maira": self._maira(live is None),
                               "discord": self.discord.status() if self.store.get()["discord"]["display"] else None})

    def _maira(self, demo: bool) -> dict | None:
        """Kraft am Lenkrad für die Live-Ansicht; in der Demo erfunden."""
        if not demo or not self.store.get()["maira"]["enabled"]:
            return self.maira.view()
        return self.demo.maira()

    def _team_data(self) -> dict | None:
        """Nur aus der echten Session, nie aus der Demo."""
        live = self._live
        return live[1].team_data() if live is not None else None

    def _team_name(self) -> str:
        settings = self.store.get()
        return settings["voice"]["driver"] or settings["profile"]["name"]

    def _on_team(self, name: str, text: str, hint: str, driving: bool) -> str:
        live = self._live
        if live is not None:
            return live[1].engineer.on_team(name, text, hint, driving)
        # ohne Session und in der Demo spricht niemand: sie steht auf der Startseite
        self._messages.append({"time": time.time(), "text": worded(TEXT[self.store.get()["voice"]["lang"]], name, text, hint)})
        return "shown"

    def _team_messages(self) -> list[dict]:
        """Nachrichten ohne Session, die neueste zuerst; alte verschwinden."""
        return [m for m in reversed(list(self._messages)) if time.time() - m["time"] < MESSAGE_S]

    def _on_discord(self, events: list[DiscordEvent]) -> None:
        controller = self.controller
        if controller is not None:  # ohne Session spricht niemand
            known = self.store.get()["friends"]["list"]
            friends = [find_discord(known, e.id, e.names or (e.name,)) for e in events]
            controller.engineer.on_discord([replace(e, name=short_name(f) or e.name) if f else e for e, f in zip(events, friends)])

    @property
    def on_air(self) -> bool:
        """Gerade ist eine Ansage zu hören, auch eine Testansage ohne Session."""
        return bool(getattr(getattr(self.controller, "speaker", None), "on_air", False)) or self.voice_test.on_air()

    def use_route(self, route: Route) -> None:
        live = self._live
        (live[0] if live is not None else self.demo).use_route(route)

    def fast_snapshot(self) -> dict:
        live = self._live
        fast = (live[0] if live is not None else self.demo).fast_snapshot()
        return {**fast, "on_air": self.on_air, "listen": self.listener.brief()} if fast else fast

    def _bindings(self) -> dict[str, str]:
        engineer = self.store.get()["engineer"]
        return {action: engineer[key] for action, key in ACTIONS.items()}

    def press_button(self, action: str) -> str | None:
        if action == "talk":
            self.listener.press()
            return None
        controller = self.controller
        if controller is None and action == "coaching":  # geht auch schon vor der Session
            settings = self.store.get()
            text = self._switch_idle(switches.Switch("coaching", not settings["mode"]["coaching"]), settings)
            if settings["voice"]["enabled"]:
                self.voice_test(text)
            return text
        return controller.on_button(action) if controller is not None else None

    def release_button(self, action: str) -> None:
        if action == "talk":
            self.listener.release()

    def _on_spoken(self, text: str) -> dict:
        """Erkannter Text der Spracheingabe: verstehen und antworten, im Probebetrieb nur verstehen."""
        controller, trial, settings = self.controller, self.listener.trial, self.store.get()
        if controller is not None and not trial:
            heard, answer = controller.on_spoken(text)
        else:
            voice = settings["voice"]
            own = settings["listen"]["phrases"][voice["lang"]]
            switch = None if learned(text, voice["lang"], own) else switches.parse(words(text), voice["lang"])
            wish = None if learned(text, voice["lang"], own) else practice.parse(words(text), voice["lang"])
            heard = Heard("sure", ("switch",), 1.0) if switch is not None and switch.sure else Heard("sure", ("practise",), 1.0) if wish is not None else understand(text, voice["lang"], own, call_names(settings["friends"]["list"]))
            answer = "" if trial else self._switch_idle(switch, settings) if switch is not None and switch.sure else self._answer_idle(heard, settings, text)
            if answer and voice["enabled"]:
                self.voice_test(answer)
        return {"kind": heard.kind, "intents": list(heard.intents), "answer": answer}

    def _switch_idle(self, switch: switches.Switch, settings: dict) -> str:
        """Umschalten ohne Session; Ansagen gelten je Modus, und den gibt es erst in einer Session."""
        text = TEXT[settings["voice"]["lang"]]
        if switch.topic in switches.KINDS:
            return text["ans_no_session"]
        self.store.update(switches.changes(switch, settings, "training"))
        return text[switches.answer(switch, None)].format(what=text[f"sw_{switch.topic}"])

    def _answer_idle(self, heard: Heard, settings: dict, text: str = "") -> str:
        """Antwort ohne Session: Uhrzeit, geplanter Rennstart, Force Feedback und Plauderei gehen, alles zum Rennen erst später; leer = nichts verstanden."""
        lang, plan = settings["voice"]["lang"], settings["stints"]
        if heard.kind not in ("sure", "ask"):
            return ""
        intent = heard.intents[0] if heard.kind == "sure" else ""
        if intent == "clock":
            now = time.localtime()
            return speak_clock(now.tm_hour, now.tm_min, lang)
        if intent == "start" and plan["enabled"] and (planned := planned_clock(plan)) is not None:
            return speak_start(planned, lang)
        if intent in ("ffb", "clipping"):
            return speak_ffb(intent, self.maira.status(), lang)
        if intent in SMALL_TALK:
            return speak_small_talk(intent, settings["voice"]["engineer_name"], lang)
        return TEXT[lang]["hear_not_yet" if intent == "pit" and pitorders.parse_all(text, lang) is None else "ans_no_session"]

    def _practise(self, apex: float | None) -> str | None:
        controller = self.controller
        return controller.session.practise(apex) if controller is not None else None

    def _ask_corner(self) -> str | None:
        controller = self.controller
        return controller.ask_next_corner() if controller is not None else None

    def _briefing(self) -> str | None:
        controller = self.controller
        return controller.repeat_briefing() if controller is not None else None

    # --- Dashboard -------------------------------------------------------------------

    def open_dashboard(self, host: str, port: int) -> DashboardServer:
        """Dashboard starten; bis zur Verbindung zeigt die Live-Ansicht "Warte auf Telemetrie"."""
        from myraceengineer.dashboard import DashboardServer

        self.server = DashboardServer(
            self.data_dir, host=host, port=port, live_snapshot=self.snapshot, settings=self.store,
            garage61=self.garage61, voices=lambda: list_voices(self.voices_dir), voice_test=self.voice_test,
            briefing=self._briefing, demo=self.demo, ask_corner=self._ask_corner, buttons=self.buttons,
            discord=self.discord, maira=self.maira, team=self.team, updates=self.updates, update_install=self.update_install, listener=self.listener, piper=self.piper, setup_sync=self.setups, housekeeping=self.housekeeping, live_fast=self.fast_snapshot, live_route=self.use_route, live_access=lambda: self._live,
            practise=self._practise, dev_url=lambda: self.dev_server.url if self.dev_server is not None else None,
        )
        self.server.start()
        self.store.subscribe(self._on_settings)
        self._sync_dev(self.store.get()["app"]["developer"])
        self.updates.status()  # gleich beim Start nachsehen, falls eingeschaltet
        self.housekeeping.start()
        return self.server

    def _on_settings(self, old: dict, new: dict) -> None:
        if old["app"]["developer"] != new["app"]["developer"]:
            self._sync_dev(new["app"]["developer"])

    def _sync_dev(self, wanted: bool) -> None:
        """Entwickler-Seite öffnen oder schließen; ihr Port ist der nächste nach dem Dashboard."""
        with self._dev_lock:
            if wanted and self.dev_server is None and self.server is not None:
                self.dev_server = DevServer(self.dev, self.server.port + 1)
                print(f"Entwickler-Seite: {self.dev_server.url}")
            elif not wanted and self.dev_server is not None:
                self.dev_server.stop()
                self.dev_server = None

    def close_dashboard(self) -> None:
        self.store.unsubscribe(self._on_settings)
        server, self.server = self.server, None
        if server is not None:
            server.stop()

    # --- Session ---------------------------------------------------------------------

    def begin(self, source) -> tuple[LiveSession, LiveController]:
        """Echte Telemetrie ist da: Demo beenden, Aufzeichnung und Renningenieur starten."""
        self.demo.block()
        self.info = info = source.session_info()
        self.recorder = BackgroundRecorder(SessionRecorder(self.data_dir, info)) if self.record else None
        settings = self.store.get()
        # Der Ingenieur läuft immer mit; ohne Sprachausgabe spricht er in einen NullSpeaker und
        # kann über die Einstellungen jederzeit eingeschaltet werden.
        engineer = make_engineer(settings, info)
        session = LiveSession(self.recorder, info=info, sectors=settings["engineer"]["sectors"], engineer=engineer)
        session.deviations = source.deviations() if hasattr(source, "deviations") else []
        if info.build:
            print(f"iRacing {info.build}")
        if session.deviations:
            print(f"iRacing liefert anders als erwartet: {describe(session.deviations)}")
        session.ffb = self.maira.status
        session.pit.lane_ends = PitLanes(self.data_dir).get(info.track)
        session.stint_log = StintLog(self.data_dir) if self.record else None
        session.lap_log = LapLog(self.data_dir) if self.record else None
        controller = LiveController(self.store, session, engineer, info, self.factory, self.garage61,
                                    history=SessionStore(self.data_dir))
        controller.start()
        self._live = (session, controller)
        if (notice := self.take_notice()) is not None:
            engineer.announce(notice)
        elif settings["voice"]["enabled"]:
            engineer.greet()
        controller.announce_preset()
        controller.announce_bests()
        return self._live

    def feed(self, source) -> Iterator[tuple[TelemetrySample, Lap | None]]:
        assert self._live is not None  # erst begin()
        return feed(source, *self._live)

    def end(self) -> None:
        """Session vorbei: fertig speichern, Stimme schließen, die Demo ist wieder möglich."""
        self._finish_recording()
        live, info, self._live, self.info = self._live, self.info, None, None
        if live is not None:
            live[1].close()
            if self.record and info is not None:
                try:
                    PitLanes(self.data_dir).put(info.track, live[0].pit.lane_ends)
                except OSError as exc:  # beim nächsten Mal wird sie eben neu gelernt
                    print(f"Boxengasse nicht gemerkt: {exc}")
        self.demo.unblock()

    def _finish_recording(self) -> None:
        if self.recorder is not None and not self.recorder.close():
            print("Aufzeichnung: Das Laufwerk antwortet nicht, die letzten Runden fehlen vielleicht")

    def close(self) -> None:
        self._finish_recording()
        self.demo.block()
        self.close_dashboard()
        self._sync_dev(False)
        self.dev.corner_test.close()
        self.discord.close()
        self.maira.close()
        self.listener.close()
        self.piper.close()
        self.update_install.close()
        self.setups.close()
        self.housekeeping.close()
        self.team.close()
        live, self._live = self._live, None
        if live is not None:
            live[1].close()
        if self.buttons is not None:
            self.buttons.stop()
