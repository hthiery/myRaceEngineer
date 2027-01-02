"""Verbindet Einstellungen mit der laufenden Session: Stimme, Ingenieur, Sektoren, Garage61-Referenz."""

from __future__ import annotations

import threading
from dataclasses import replace
import time
from collections.abc import Callable
from datetime import datetime
from typing import cast

from myraceengineer import alerts, asetek, briefing, friends, penalties, profile, switches
from myraceengineer.conditions import TEMP_NEAR, Conditions, current, other_weather
from myraceengineer.engineer import RaceEngineer
from myraceengineer.events import SessionKind
from myraceengineer.garage61 import Garage61Error, Garage61Service
from myraceengineer.imports import other_car
from myraceengineer.live import LiveSession, press
from myraceengineer.settings import DEFAULTS, MODE_NAMES, SettingsStore, callouts_for, effective_mode
from myraceengineer.setup_advice import SetupAdvisor
from myraceengineer.setupnews import SetupWatcher
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.cue import BrakeCue
from myraceengineer.voice.speaker import NullSpeaker, Speaker
from myraceengineer.understanding import NO, YES, Heard, learned, understand, words
from myraceengineer.watchers.fuel import tank_time
from myraceengineer.watchers.gaps import CarState
from myraceengineer.watchers.rivals import to_lap
from myraceengineer.watchers.session_end import SessionEndWatcher, TimeLeftWatcher
from myraceengineer.watchers.stints import ahead, applies
from myraceengineer.watchers.weather import VERDICTS, WeatherWatcher

SpeakerFactory = Callable[[dict], Speaker]

_VOICE_KEYS = ("enabled", "lang", "name", "rate", "volume", "radio")


REFERENCE_HOLD_S = 60.0  # s: so lange bleibt die gewählte Referenz mindestens, auch wenn die Nässe hin und her springt
PRESET_AGAIN_S = 20.0  # s: so bald nach der letzten Ansage zum Preset kommt keine weitere


class LiveController:
    def __init__(
        self,
        store: SettingsStore,
        session: LiveSession,
        engineer: RaceEngineer,
        info: SessionInfo,
        speaker_factory: SpeakerFactory,
        garage61: Garage61Service | None = None,
        history=None,
    ) -> None:
        self.store = store
        self.session = session
        self.engineer = engineer
        self.info = info
        self.speaker_factory = speaker_factory
        self.garage61 = garage61
        self.cue_factory = BrakeCue
        self.history = history  # SessionStore mit früheren Sessions (für die persönliche Bestzeit)
        self.speaker: Speaker = NullSpeaker()
        self.reference_status: dict = {"state": "off"}
        self.session_type = session.session_type = info.session_type
        if self.session_type is not None:  # sonst fehlt beim Einstieg direkt ins Rennen das Grün
            session.race = briefing.is_race(self.session_type)
        session.alone = briefing.is_alone(self.session_type)
        self.mode = effective_mode(self.session_type, store.get()["mode"]["coaching"])
        self._switch_asked: tuple[switches.Switch | None, float] = None, 0.0  # Rückfrage zum Umschalten und bis wann sie gilt
        self._confirming = False  # per Sprache oder Taste umgeschaltet: Die Bestätigung folgt von dort
        self._cue_kind: str = DEFAULTS["engineer"]["brake_cue"]  # Art des Bremssignals, bevor es ausgeschaltet wurde
        self._g61_ref: tuple | None = None  # geladene Garage61-Runde (lap, info), im Rennen geparkt
        self._conditions: Conditions | None = None  # zu diesen Bedingungen ist die Referenz gewählt; None = noch unbekannt
        self._conditions_at = 0.0  # Sitzungszeit dazu
        self._ref_thread: threading.Thread | None = None
        self._ref_generation = 0
        self._setup_thread: threading.Thread | None = None
        self._friends_asked = False  # Bestzeiten der Freunde: einmal pro Session
        self._friends_thread: threading.Thread | None = None
        self._friends_lock = threading.Lock()
        self._friends_loading = False
        self._friends_told = self._own_told = False  # Bestzeiten: je einmal pro Session
        self._greeted = False
        self._preset_said = float("-inf")
        self._preset_waits = False  # Sessionart noch unbekannt, damit auch der Modus
        self.friend_times: list[dict] | None = None  # für die Seite: Name, Zeit, angesagt; die schnellste zuerst
        self._lock = threading.Lock()
        self._briefing_watch = briefing.BriefingWatcher()
        self._quali_fuel = briefing.QualifyingFuel()
        self._end_watch = SessionEndWatcher()
        self._left_watch = TimeLeftWatcher()
        self.raw: dict | None = None  # letzte Session-Daten der Quelle, für die Entwickler-Seite
        self._incident_alert = alerts.IncidentAlert()
        self._weather_watch = WeatherWatcher()
        self.weather: dict | None = None  # Wetter und Reifen-Urteil für das Dashboard
        self.briefing: dict | None = None
        self.debrief: dict | None = None  # Zusammenfassung, solange der Fahrer nicht im Auto sitzt
        self._in_car = False
        self.race_length: float | None = None  # s, auch schon im Training bekannt; für die Vorschau des Stintplans
        self.tank_time: float | None = None  # s, so lange reicht ein voller Tank
        self._usual: tuple[float | None, float | None] | None = None  # Verbrauch und Rundenzeit früherer Sessions
        self.user: dict | None = None  # in iRacing angemeldet: {"id", "name"}
        self.event_ids: list[int] = []  # Nummern des iRacing-Events, die des eigenen Splits zuerst

    # --- Start / Ende --------------------------------------------------------------

    def start(self) -> None:
        settings = self.store.get()
        self._apply_voice(settings["voice"])
        self._apply_engineer(settings)
        self._apply_reference(settings["garage61"])
        if hasattr(self.history, "alltime"):  # die Demo hat keine Allzeit-Bestzeit
            self.session.find_alltime = lambda: self.history.alltime(self._combo())
            self.session.update_alltime()
            self._advisor, self._setup_watch = SetupAdvisor(self.history, lambda car: self.store.get()["setups"]["stops"].get(car, {})), SetupWatcher()
            self.session.on_clean_lap = self._check_setup
        self._friend_times(settings)
        self.store.subscribe(self._on_change)

    def close(self, abort: bool = False) -> None:
        """abort: laufende Ansage sofort abbrechen statt ausreden lassen."""
        self.store.unsubscribe(self._on_change)
        with self._lock:
            speaker, self.speaker = self.speaker, NullSpeaker()
            self.engineer.configure(speaker=self.speaker)
            cue, self.engineer.brake_cue = self.engineer.brake_cue, None
        if cue is not None:
            cue.close()
        (getattr(speaker, "abort", speaker.close) if abort else speaker.close)()

    def _alerts(self, cfg: dict) -> list[dict]:
        traffic, fuel = self.session.alert_inputs()
        return alerts.choose(cfg, self.mode, self._incident_alert.current(), traffic, self.weather, fuel, *self.session.watch_alerts())

    def announce_bests(self) -> None:
        """Nach der Begrüßung: eigene Bestzeit; werden noch Zeiten der Freunde geladen, kommt sie mit ihnen."""
        self._greeted = True
        self._tell_bests(self.store.get())

    def announce_preset(self) -> None:
        """Zu Beginn der Session und beim Einsteigen: ansagen, wenn das Preset der Wheelbase nicht zum Auto passt."""
        settings = self.store.get()
        self._preset_waits = self.session_type is None
        check = asetek.judge(settings["asetek"], self.info.car)
        if not self._preset_waits and check and check["state"] in ("mismatch", "unconfirmed"):
            self._preset_said = time.monotonic()
            self.engineer.announce_preset(check["preset"], check["loaded"])

    def on_enter_car(self) -> None:
        """Der Fahrer ist eingestiegen; wer direkt mit der Session startet, hört die Ansage nicht doppelt."""
        self._in_car, self.debrief = True, None
        self.learn_friends()  # vor den ersten Autos, damit alle Freunde in einer Ansage stehen
        if time.monotonic() - self._preset_said >= PRESET_AGAIN_S:
            self.announce_preset()

    def status(self) -> dict:
        alert_cfg = self.store.get()["alerts"]
        return {
            "alerts": self._alerts(alert_cfg),
            "alert_slot": alerts.needs_slot(alert_cfg, self.mode),  # Platz freihalten, damit nichts springt
            "voice_name": getattr(self.speaker, "voice_name", None),
            "reference_status": self.reference_status,
            "quiet": self.engineer.quiet,
            "mode": self.mode,
            "coaching": self.store.get()["mode"]["coaching"],  # eingeschaltet, auch wenn es gerade nicht wirkt
            "session_type": self.session_type,
            "weather": self.weather,
            "friend_times": self.friend_times and [{"name": f["name"], "lap_time": f["lap_time"]} for f in self.friend_times],
            "incident_limit": self.engineer.incident_status(),
            "race_length": self.race_length, "event_ids": self.event_ids, "event": self._planned_event(), "tank_time": self.tank_time, "user": self.user,
            "stints_ahead": self._stints_ahead(),
            "debrief": self.debrief,
            "briefing": self.briefing,
            "briefing_text": self.briefing_text(),
            "asetek": asetek.judge(self.store.get()["asetek"], self.info.car),
        }

    def team_data(self) -> dict | None:
        """Die eigenen Renndaten für die anderen im Team, siehe teamlink.py; None, wenn du nicht fährst."""
        data, raw = self.session.team_data(), self.raw or {}
        if data is None:
            return None
        user, known, incidents = raw.get("user") or {}, self.store.get()["profile"], self.engineer.incident_status()
        return {**data, "driver": user.get("name") or known["name"], "driver_id": user.get("id") or known["iracing_id"],
                "events": list(self.event_ids),
                "incidents": {"count": incidents["count"], "limit": incidents["at"]} if incidents else None}

    # --- Start-Briefing ----------------------------------------------------------------

    def on_briefing_info(self, raw: dict | None) -> None:
        """Von der Telemetrie-Schleife aufgerufen; sagt in der Startaufstellung einmal das Briefing an."""
        if not raw:
            return
        self.raw = raw
        self._watch_end(raw, driving=True)  # noch mit den Ansagen des alten Modus
        self._watch_conditions(raw)
        if raw.get("session_type") is not None:
            self.set_session_type(raw["session_type"])  # Modus vor dem Briefing umschalten
        self.race_length = raw.get("race_time_total") or self.race_length
        self.event_ids = raw.get("event_ids") or []
        self._learn_profile(raw.get("user"))
        self.tank_time = self._tank_time(raw)
        self.session.update_stints(raw, driving=True, tank_s=self.tank_time)
        limits = raw.get("incidents") if briefing.is_race(self.session_type) else None
        self.engineer.set_incident_rules(
            penalties.rules(limits, self.store.get()["engineer"]) if briefing.is_race(self.session_type) else None,
            (limits or {}).get("team"))
        self._incident_alert.update(raw.get("time"), self.engineer.incident_status(), self.engineer.incident_rules,
                                    self.store.get()["alerts"])
        self._quali_fuel.update(raw)
        weather, events = raw.get("weather"), self._weather_watch.update(raw)
        self.weather = self._weather_watch.status(raw)
        if not self._briefing_watch.check(raw):
            self.engineer.announce_weather(events, weather or {})
            return
        self.briefing = briefing.build(raw, self._fuel_per_lap(), self._lap_time(), self._quali_fuel.same(raw.get("fuel_level")))
        for side in ("grid_ahead", "grid_behind"):  # Freunde mit Rufnamen, auch wenn ihre eigenen Ansagen aus sind
            if other := raw.get(side):
                friend = friends.find(self.store.get()["friends"]["list"], other)
                self.briefing[side] = {"name": other["name"], "nickname": friends.short_name(friend, other["name"]) if friend else ""}
        if weather and events and events[0] in VERDICTS:  # Reifenwahl gleich im Briefing, als Erstes
            self.briefing["weather"] = {"event": events[0], "wetness": weather["wetness"], "rain": weather["rain"]}
        text = self.briefing_text()
        if text:
            print(f"\nStart-Briefing: {text}")
        if self.engineer.announce_briefing(self.briefing) is None:
            self.engineer.announce_weather(events, weather or {})

    def briefing_text(self) -> str | None:
        return self.engineer.briefing_text(self.briefing) if self.briefing else None

    def repeat_briefing(self) -> str | None:
        """Knopf im Dashboard: Briefing nochmal ansagen."""
        if self.briefing is None:
            return None
        return self.engineer.announce_briefing(self.briefing, force=True)

    def ask_next_corner(self) -> str:
        """Knopf am Lenkrad oder im Dashboard: Tipp für die nächste Kurve ansagen."""
        return self.session.ask_next_corner()

    def on_button(self, action: str) -> str:
        """Festgelegter Knopf: "corner", "corner_name", "coaching", "practise", "ahead", "behind", "quiet" oder eine Bestellung für die Box ("tyres", "refuel", …, siehe live.press())."""
        if action == "coaching":  # steht in den Einstellungen, nicht in der Session
            return self._switch(switches.Switch("coaching", not self.store.get()["mode"]["coaching"]))
        text = press(self.session, action)
        if action == "corner_name" and self.engineer.naming != self.store.get()["engineer"]["corner_names"]:
            self.store.update({"engineer": {"corner_names": self.engineer.naming}})  # gilt auch in der nächsten Session
        return text

    def on_spoken(self, text: str) -> tuple[Heard, str]:
        """Gesprochene Frage oder Befehl, schon als Text."""
        self.session.weather = self.weather
        settings = self.store.get()
        lang = settings["voice"]["lang"]
        self.session.phrases = settings["listen"]["phrases"]
        said, (asked, until) = words(text), self._switch_asked
        self._switch_asked = None, 0.0
        if asked is not None and time.monotonic() < until and said:
            if said[0] in YES[lang]:
                return Heard("sure", ("switch",), 1.0), self._switch(asked)
            if said[0] in NO[lang]:
                return Heard("no"), self.engineer.reply("hear_ok")
        known = understand(text, lang, self.session.phrases.get(lang), friends.call_names(settings["friends"]["list"]))
        switch = switches.parse(said, lang)
        if switch is None or learned(text, lang, self.session.phrases.get(lang)) or not switch.sure and known.kind == "sure":
            return self.session.on_spoken(text)
        if switch.sure:
            return Heard("sure", ("switch",), 1.0), self._switch(switch)
        self._switch_asked = switch, time.monotonic() + switches.CONFIRM_S
        return Heard("ask", ("switch",), 0.5), self.engineer.answer_switch("sw_ask_on" if switch.on else "sw_ask_off", switch.topic)

    def _switch(self, switch: switches.Switch) -> str:
        """Umschalten, speichern und bestätigen; die Einstellungen zeigen danach denselben Stand."""
        if switch.topic == "corner_names" and switch.on and not self.engineer.named_corners:
            return self.engineer.reply("names_unknown")
        settings = self.store.get()
        if (cue := settings["engineer"]["brake_cue"]) != "off":
            self._cue_kind = cue
        self._confirming = True  # sonst käme vor „Coaching an“ noch die Ansage zum neuen Modus
        try:
            self.store.update(switches.changes(switch, settings, self.mode, self._cue_kind))
        finally:
            self._confirming = False
        return self.engineer.answer_switch(switches.answer(switch, self.mode), switch.topic)

    def _combo(self) -> dict:
        return {"car": self.info.car, "car_id": self.info.car_id, "track": self.info.track,
                "track_id": self.info.track_id, "track_config": self.info.track_config}

    def _fuel_per_lap(self) -> float | None:
        """Verbrauch aus dieser Session (Training/Quali), sonst aus früheren Sessions."""
        if self.session.fuel.per_lap:
            return self.session.fuel.per_lap
        if self.history is None:
            return None
        current = self.session.recorder.path.name if self.session.recorder else None
        return self.history.fuel_per_lap(self._combo(), exclude=current)

    def _lap_time(self) -> float | None:
        """Erwartete Rundenzeit im Rennen: Session-Bestzeit, sonst persönliche Bestzeit, mit 2 % Aufschlag."""
        best = self.session.best.lap_time if self.session.best else None
        if best is None and self.history is not None:
            current = self.session.recorder.path.name if self.session.recorder else None
            pb = self.history.personal_best(self._combo(), exclude=current)
            best = pb["lap_time"] if pb else None
        return best * 1.02 if best else None

    def _tank_time(self, raw: dict) -> float | None:
        if self._usual is None:
            self._usual = self._fuel_per_lap(), self._lap_time()  # liest Dateien, deshalb nur einmal
        fuel = self.session.fuel
        return tank_time(raw.get("tank"), fuel.per_lap or self._usual[0], fuel.lap_time or self._usual[1])

    # --- Modus -----------------------------------------------------------------------

    def set_session_type(self, session_type: str | None) -> None:
        """Von der Telemetrie-Schleife aufgerufen, wenn iRacing die Session wechselt."""
        if session_type == self.session_type:
            return
        self.session_type = self.session.session_type = session_type
        self.session.race = briefing.is_race(session_type)
        self.session.alone = briefing.is_alone(session_type)
        self.engineer.new_session()
        self._update_mode(self.store.get())
        if self._preset_waits:
            self.announce_preset()

    def on_garage(self, raw: dict | None, cars: tuple[list[CarState], int] | None = None) -> None:
        """Einmal pro Sekunde, solange man nicht im Auto sitzt: Wetter, Restzeit und Rennstand für die Seite, neue Freunde ansagen."""
        if not raw:
            return
        self._watch_end(raw, driving=False)
        if self._in_car:
            self._in_car = False
            self.engineer.announce_debrief(self.session.reference)
        self.debrief = self.engineer.debrief_view(self.session.reference)
        self._watch_conditions(raw)
        self.session.update_remaining(raw.get("time_remain"), raw.get("laps_remain"))
        self.weather = self._weather_watch.status(raw)
        kind = raw.get("session_type")
        # Beim Verbinden manchmal noch unbekannt; im Teamrennen kann das Rennen beginnen, während ein anderer im Auto sitzt
        if kind is not None and (self.session_type is None or self._stints_apply(raw) and briefing.is_race(kind)):
            self.set_session_type(raw["session_type"])
        self.race_length = raw.get("race_time_total") or self.race_length
        self.event_ids = raw.get("event_ids") or []
        self._learn_profile(raw.get("user"))
        self.tank_time = self._tank_time(raw)
        self.session.update_stints(raw, driving=False, tank_s=self.tank_time)
        self.session.update_waiting(raw, cars)
        self.learn_friends()

    def _stints_ahead(self) -> dict | None:
        """Für die Warteansicht im Training und Qualifying: der Plan, wie er im Rennen gelten wird."""
        if self.session.teammate.view is None or self.session.race or not self._stints_apply({"event_ids": self.event_ids}):
            return None
        cfg = self.session.watch_cfg["stints"]
        found = ahead(cfg, self.race_length or cfg["race_minutes"] * 60, self.tank_time, datetime.now())
        for row in found["rows"] if found else ():
            row["nickname"] = friends.nickname(self.session.nicknames, row["driver"])
        return found

    def _planned_event(self) -> dict | None:
        """Das Event aus dem Stintplan, wenn iRacing gerade eine Session davon meldet, egal ob Training, Qualifying oder Rennen."""
        cfg = self.store.get()["stints"]
        here = cfg["enabled"] and cfg["event_id"] and applies(cfg, self.event_ids)
        return {"id": cfg["event_id"], "name": cfg["name"]} if here else None

    def _stints_apply(self, raw: dict) -> bool:
        cfg = self.store.get()["stints"]
        return cfg["enabled"] and applies(cfg, raw.get("event_ids") or ())

    def _watch_end(self, raw: dict, driving: bool) -> None:
        """Ansagen, wenn Training, Qualifying oder Rennen beendet ist oder Training und Qualifying es bald sind."""
        session_type, sample = raw.get("session_type"), self.session.last_sample
        lap = sample.lap if driving and sample is not None and not sample.on_pit_road else None
        kind = cast(SessionKind, effective_mode(session_type)) if session_type else None  # ohne Coaching
        end = self._end_watch.update(raw.get("session_num"), kind, raw.get("state"), lap, self.session.progress.finished)
        left = self._left_watch.update(raw.get("session_num"), kind, raw.get("state"), raw.get("time_remain"))
        if left is not None:
            self.engineer.on_time_left(left)
        if end is not None:
            print(f"\n{MODE_NAMES[end.kind]} beendet")
            self.engineer.on_session_end(end.kind)

    def _learn_profile(self, user: dict | None) -> None:
        """Deinen Namen und deine ID aus iRacing übernehmen, soweit du sie nicht selbst eingetragen hast."""
        self.user = user
        known = self.store.get()["profile"]
        new = profile.learn(known, user)
        if new != known:
            try:
                self.store.update({"profile": new})
            except (OSError, ValueError) as exc:  # darf die Fahrt nicht stören
                print(f"\nProfil nicht ergänzt: {exc}")

    def learn_friends(self) -> None:
        """Von der Telemetrie-Schleife aufgerufen: Freunde in der Session ansagen und ihre IDs nachtragen."""
        known = self.store.get()["friends"]["list"]
        if not known:
            return
        new = friends.learn(known, [d for d in self.session.rivals.drivers() if not d.get("me")])
        if new != known:
            try:
                self.store.update({"friends": {"list": new}})
            except (OSError, ValueError) as exc:  # darf die Fahrt nicht stören
                print(f"\nFreundesliste nicht ergänzt: {exc}")
        self.session.watch_presence()

    def _update_mode(self, settings: dict, announce: bool = True) -> None:
        mode = effective_mode(self.session_type, settings["mode"]["coaching"])
        changed = mode != self.mode
        self.mode = mode
        self._apply_engineer(settings)
        self._apply_external()
        if changed and announce:
            print(f"\nModus: {MODE_NAMES[mode]}")
            if settings["voice"]["enabled"] and not self._confirming:
                self.engineer.announce_mode(mode)
        self._friend_times(settings)

    def _friend_times(self, settings: dict) -> None:
        """Bestzeiten der Freunde mit diesem Auto auf dieser Strecke von Garage61 holen, zeigen und ansagen, nie im Rennen."""
        if self._friends_asked:
            self._tell_bests(settings)  # die Ansage kann erst jetzt eingeschaltet worden sein
            return
        known = {f["garage61"]: f for f in settings["friends"]["list"] if f["garage61"]}
        if (not known or self.session_type is None or self.mode == "race"
                or self.garage61 is None or not self.garage61.configured):
            self._tell_bests(settings)
            return
        self._friends_asked = self._friends_loading = True
        garage61 = self.garage61

        def load() -> None:
            try:
                best = garage61.best_times(self._combo(), list(known))
            except Exception as exc:  # darf die Fahrt nicht stören
                print(f"\nBestzeiten der Freunde nicht geladen: {exc}")
                self._friends_loading = False
                self._tell_bests(self.store.get())
                return
            self.friend_times = [{"name": friends.short_name(known[slug]), "lap_time": lap_time, "say": known[slug]["callouts"]}
                                 for slug, lap_time in best.items()]
            print("\nBestzeiten der Freunde (Garage61): "
                  + (", ".join(f"{f['name']} {f['lap_time']:.3f} s" for f in self.friend_times) or "keine"))
            self._friends_loading = False
            self._tell_bests(self.store.get())  # inzwischen kann das Rennen begonnen haben

        self._friends_thread = threading.Thread(target=load, name="friend-times", daemon=True)
        self._friends_thread.start()

    def _check_setup(self) -> None:
        """Nach einer sauberen Runde fragen, was der Setup-Assistent dazu meint. Er liest viele Runden, deshalb nebenher."""
        recorder = self.session.recorder
        if recorder is None or "setup" not in self.engineer.callouts or self._setup_thread is not None and self._setup_thread.is_alive():
            return

        def check() -> None:
            try:
                news = self._setup_watch.update(self._advisor.report(recorder.path.name))
            except Exception as exc:  # darf die Fahrt nicht stören
                print(f"\nSetup-Assistent: {type(exc).__name__}: {exc}")
                return
            if news is not None:
                self.engineer.on_setup_news(news)

        self._setup_thread = threading.Thread(target=check, name="setup-advice", daemon=True)
        self._setup_thread.start()

    def _tell_bests(self, settings: dict) -> None:
        """Bestzeiten der Freunde und die eigene einmal pro Session ansagen, nie im Rennen."""
        if self.session_type is None or self.mode == "race" or self._friends_loading:
            return
        with self._friends_lock:
            kinds, alltime = callouts_for(self.mode, settings), self.session.alltime
            times = []
            if "friends" in kinds and not self._friends_told:
                times = [(f["name"], f["lap_time"]) for f in self.friend_times or [] if f["say"]]
            own = alltime["lap_time"] if alltime and not alltime["new"] and not self._own_told else None
            if not times and (own is None or "laps" not in kinds or not self._greeted):
                return
            self._friends_told |= bool(times)
            self._own_told |= own is not None
        self.engineer.announce_friend_times(times, own)

    def _apply_external(self) -> None:
        """Garage61-Referenz im Training und Coaching verwenden; im Rennen zählt die eigene Bestzeit."""
        if self.mode != "race" and self._g61_ref is not None:
            self.session.set_external_reference(*self._g61_ref)
        else:
            self.session.set_external_reference(None)

    def _watch_conditions(self, raw: dict) -> None:
        """Ist die Strecke deutlich wärmer, kälter, nass oder trocken geworden, passt vielleicht eine andere Runde besser."""
        now, before, t = current(raw), self._conditions, raw.get("time") or 0.0
        if now.temp is None or self.mode == "race":  # im Rennen zählt die eigene Bestzeit
            return
        if before is not None and (abs(t - self._conditions_at) < REFERENCE_HOLD_S
                                   or abs(now.temp - (before.temp or 0.0)) < TEMP_NEAR and not other_weather(before, now)):
            return
        self._conditions, self._conditions_at = now, t
        g61 = self.store.get()["garage61"]
        if g61["fair"] and self.reference_status.get("source") != "rival" and (g61["reference"] == "alltime" or g61["reference"] == "garage61" and not g61["lap_id"]):
            self._apply_reference(g61)

    # --- Änderungen ------------------------------------------------------------------

    def _on_change(self, old: dict, new: dict) -> None:
        if any(old["voice"][k] != new["voice"][k] for k in _VOICE_KEYS):
            self._apply_voice(new["voice"])
        elif old["engineer"]["brake_cue"] != new["engineer"]["brake_cue"]:
            self._apply_cue(new)
        self._update_mode(new)
        if old["engineer"]["sectors"] != new["engineer"]["sectors"]:
            self.session.set_sectors(new["engineer"]["sectors"])
        if any(old["garage61"][k] != new["garage61"][k] for k in new["garage61"] if k != "token") or (
            new["garage61"]["reference"] == "garage61" and old["garage61"]["token"] != new["garage61"]["token"]
        ):
            self._apply_reference(new["garage61"])

    def restart_voice(self) -> None:
        self._apply_voice(self.store.get()["voice"])

    def _apply_voice(self, voice: dict) -> None:
        with self._lock:
            old = self.speaker
            try:
                self.speaker = self.speaker_factory(voice) if voice["enabled"] else NullSpeaker()
            except Exception as exc:  # Sprachausgabe darf die Session nie stoppen
                print(f"\nSprachausgabe nicht verfügbar: {exc}")
                self.speaker = NullSpeaker()
            self.engineer.configure(speaker=self.speaker)
            old.close()
        self._apply_cue(self.store.get())

    def _apply_cue(self, settings: dict) -> None:
        """Bremssignal passend zur Stimme neu erzeugen."""
        v, kind = settings["voice"], settings["engineer"]["brake_cue"]
        old = self.engineer.brake_cue
        wanted = v["enabled"] and kind != "off" and not isinstance(self.speaker, NullSpeaker)
        self.engineer.brake_cue = self.cue_factory(kind, v["lang"], v["volume"], self.speaker) if wanted else None
        if old is not None:
            old.close()

    def _apply_engineer(self, settings: dict) -> None:
        v, e = settings["voice"], settings["engineer"]
        self.session.gaps.traffic_gap = e["traffic_gap"]
        self.session.pit_orders = e["pit_orders"]
        self.session.fair = settings["garage61"]["fair"]
        self.session.watch_cfg = {k: settings[k] for k in ("spotter", "flags", "damage", "progress", "start")}
        self.session.watch_cfg["stints"] = {**settings["stints"], "me": profile.in_plan(settings["stints"], settings)}
        self.session.nicknames = friends.nicknames(settings["friends"]["list"], self.session.watch_cfg["stints"]["me"], v["driver"])
        self.session.known_friends = settings["friends"]["list"]
        self.session.friends = [f for f in settings["friends"]["list"] if f["callouts"]]
        self.engineer.configure(
            lang=v["lang"], callouts=callouts_for(self.mode, settings), min_corner_loss=e["min_corner_loss"], sectors=self.session.sectors,
            corner_timing=e["corner_timing"], corner_tips=e["corner_tips"],
            speech_rate=v["rate"], varied=v["varied"], mode=self.mode, driver=v["driver"], engineer_name=v["engineer_name"], brake_lead=e["brake_lead"], brake_feedback=e["brake_feedback"],
            gear_feedback=e["gear_feedback"], straight_feedback=e["straight_feedback"], straight_min_diff=e["straight_min_diff"], corner_names=e["corner_names"], debrief=e["debrief"], fair_reference=settings["garage61"]["fair"],
            contact_comments=e["contact_comments"], contact_texts=e["contact_texts"], briefing_parts=settings["briefing"],
        )

    def _apply_reference(self, g61: dict) -> None:
        """Garage61-Referenz im Hintergrund laden; bis dahin gilt die eigene Bestzeit."""
        self._ref_generation += 1
        generation = self._ref_generation
        if g61["reference"] == "alltime":
            now = self._conditions if g61["fair"] else None
            if now is None:
                self._load_alltime(generation)
            else:  # kommt auch während der Fahrt: Das Lesen vieler Sessions darf die Telemetrie nicht aufhalten
                self._ref_thread = threading.Thread(target=self._load_alltime, args=(generation, now), name="alltime-reference", daemon=True)
                self._ref_thread.start()
            return
        if g61["reference"] != "garage61":
            self._g61_ref = None
            self._apply_external()
            self.reference_status = {"state": "off"}
            return
        if self.garage61 is None or not (g61["token"] or getattr(self.garage61, "has_imports", False)):
            self._g61_ref = None
            self._apply_external()
            self.reference_status = {"state": "error", "message": "Kein Garage61-Token eingetragen"}
            return
        self.reference_status = {"state": "loading"}
        garage61, now = self.garage61, self._conditions if g61["fair"] else None

        def load() -> None:
            meta = {
                "car": self.info.car, "car_id": self.info.car_id, "track": self.info.track,
                "track_id": self.info.track_id, "track_config": self.info.track_config,
                "track_length_m": self.info.track_length_m,
            }
            try:
                found = garage61.chosen_reference(meta, g61, now)
            except Garage61Error as exc:
                status, lap, info = {"state": "error", "message": str(exc)}, None, None
            except Exception as exc:  # unerwartetes CSV o. Ä.
                status, lap, info = {"state": "error", "message": f"Referenz nicht ladbar: {exc}"}, None, None
            else:
                if found is None:
                    status = {"state": "error", "message": "Keine Garage61-Runde mit sichtbarer Telemetrie gefunden"}
                    lap, info = None, None
                else:
                    entry, lap = found
                    if other_car(entry, meta):  # dessen Gänge sagen für dein Auto nichts aus
                        lap = replace(lap, samples=[replace(s, gear=0) for s in lap.samples])
                    lap.conditions = garage61.conditions(entry, meta)
                    info = {"driver": entry["driver"], "lap_id": entry["id"]}
                    status = {"state": "ok", **info, "lap_time": entry["lap_time"]}
            if generation != self._ref_generation:
                return  # inzwischen wieder geändert
            if lap is not None and info is not None and not self._same_reference(info):
                self._g61_ref = lap, info
            elif lap is None:
                self._g61_ref = None
            self._apply_external()
            self.reference_status = status
            if status["state"] == "ok":
                print(f"\nGarage61-Referenz: {status['driver']} {status['lap_time']:.3f} s")
            else:
                print(f"\nGarage61-Referenz: {status['message']}")

        self._ref_thread = threading.Thread(target=load, name="garage61-reference", daemon=True)
        self._ref_thread.start()

    def use_rival(self, idx: int | None) -> None:
        """Mitgeschriebene Runde eines anderen Fahrers als Referenz, nur für diese Session.

        Weder Runde noch Auswahl werden gespeichert. None: zurück zur eingestellten Referenz.
        """
        if idx is None:
            self._apply_reference(self.store.get()["garage61"])
            return
        driver, recorded = self.session.rivals.lap(idx)
        if not self.info.track_length_m:
            raise ValueError("Streckenlänge unbekannt")
        lap = to_lap(recorded, self.info.track_length_m)
        self._ref_generation += 1  # ein noch laufendes Laden gilt nicht mehr
        info = {"source": "rival", "driver": driver["name"], "lap_id": f"rival-{idx}"}
        self._g61_ref = (lap, info)
        self._apply_external()
        self.reference_status = {"state": "ok", **info, "lap_time": recorded.lap_time}
        print(f"\nReferenz: {driver['name']} {recorded.lap_time:.3f} s (diese Session)")

    def _same_reference(self, info: dict) -> bool:
        """Dieselbe Runde noch einmal geladen: Die alte bleibt, sonst finge der Kurvenvergleich von vorn an."""
        return self._g61_ref is not None and self._g61_ref[1] == info

    def _load_alltime(self, generation: int, now: Conditions | None = None) -> None:
        """now: Bedingungen von jetzt; dann statt der schnellsten die eigene Runde, die dazu am besten passt."""
        best = fastest = lap = None
        info: dict = {}
        if self.history is not None:
            meta = {"car": self.info.car, "car_id": self.info.car_id, "track": self.info.track,
                    "track_id": self.info.track_id, "track_config": self.info.track_config}
            running = self.session.recorder.path.name if self.session.recorder else None
            fastest = best = self.history.personal_best(meta, exclude=running)
            if best is not None and now is not None and hasattr(self.history, "fair_best"):  # die Demo kennt nur eine Runde
                best = self.history.fair_best(meta, now, exclude=running) or best
        if best is not None and fastest is not None:
            info = {"source": "alltime", "session": best["session"], "lap_number": best["number"], "started": best.get("started"),
                    "personal_best": fastest["lap_time"]}
            if self.history is not None and not self._same_reference(info):
                lap = self.history.load_lap(best["session"], best["number"])
                lap.lap_time, lap.complete = best["lap_time"], True
                if (known := best.get("conditions")) is not None:
                    lap.conditions = replace(known, fuel=lap.samples[0].fuel_level)
        if generation != self._ref_generation:
            return  # inzwischen wieder geändert
        if best is None or fastest is None:
            self._g61_ref = None
            self.reference_status = {"state": "error", "message": "Noch keine frühere Runde mit diesem Auto auf dieser Strecke"}
            print("\nReferenz: noch keine frühere Runde mit diesem Auto auf dieser Strecke – nutze Session-Bestzeit")
        else:
            if lap is not None:
                self._g61_ref = lap, info
            self.reference_status = {"state": "ok", "source": "alltime", "lap_time": best["lap_time"],
                                     "session": best["session"]}
            print(f"\nReferenz: {'persönliche Bestzeit' if best['lap_time'] == fastest['lap_time'] else 'eigene Runde bei ähnlichen Bedingungen'} {best['lap_time']:.3f} s ({best['session']})")
        self._apply_external()

    def wait_reference(self, timeout: float = 30.0) -> None:
        if self._ref_thread is not None:
            self._ref_thread.join(timeout)
