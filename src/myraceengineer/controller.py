"""Verbindet Einstellungen mit der laufenden Session: Stimme, Ingenieur, Sektoren, Garage61-Referenz."""

from __future__ import annotations

import threading
from collections.abc import Callable

from myraceengineer import alerts, briefing, ffb, penalties, voicecmd
from myraceengineer.engineer import RaceEngineer
from myraceengineer.friend import FriendHistory, matches, watched
from myraceengineer.garage61 import Garage61Error, Garage61Service
from myraceengineer.live import LiveSession
from myraceengineer.rivals import to_lap
from myraceengineer.settings import MODE_NAMES, SettingsStore, callouts_for, effective_mode
from myraceengineer.telemetry.models import SessionInfo
from myraceengineer.voice.cue import BrakeCue
from myraceengineer.voice.speaker import NullSpeaker, Speaker
from myraceengineer.weather import VERDICTS, WeatherWatcher

SpeakerFactory = Callable[[dict], Speaker]

_VOICE_KEYS = ("enabled", "lang", "name", "rate", "volume", "radio")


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
        self.listener: voicecmd.Listener | None = None  # setzt start()
        self.history = history  # SessionStore mit früheren Sessions (für die persönliche Bestzeit)
        self.speaker: Speaker = NullSpeaker()
        self.reference_status: dict = {"state": "off"}
        self.session_type = info.session_type
        self.mode = effective_mode(store.get()["mode"]["active"], self.session_type)
        self._g61_ref: tuple | None = None  # geladene Garage61-Runde (lap, info), im Rennen geparkt
        self._ref_thread: threading.Thread | None = None
        self._ref_generation = 0
        self._lock = threading.Lock()
        self._briefing_watch = briefing.BriefingWatcher()
        self.raw: dict | None = None  # letzte Session-Daten der Quelle, für die Entwickler-Seite
        self._incident_alert = alerts.IncidentAlert()
        self._weather_watch = WeatherWatcher()
        self.weather: dict | None = None  # Wetter und Reifen-Urteil für das Dashboard
        self.briefing: dict | None = None

    # --- Start / Ende --------------------------------------------------------------

    def start(self) -> None:
        settings = self.store.get()
        self._apply_voice(settings["voice"])
        self._apply_engineer(settings)
        self._apply_reference(settings["garage61"])
        if hasattr(self.history, "base_dir"):
            self.listener = voicecmd.Listener(self.history.base_dir.parent / "vosk",
                                              lambda: self.store.get()["commands"]["microphone"])
        if hasattr(self.history, "alltime"):  # die Demo hat keine Allzeit-Bestzeit
            self.session.find_alltime = lambda: self.history.alltime(self._combo())
            self.session.update_alltime()
            self.session.friend.history = FriendHistory(self.history.base_dir.parent / "friend_times.json")
            self.session.friend.track = f"{self.info.track}|{self.info.track_config or ''}"
            self._announce_friend(watched(settings["friend"]))
            if settings["commands"]["ffb_at_start"] and (values := ffb.read()):
                self.engineer.answer_ffb(values)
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

    def _alerts(self, cfg: dict, race: bool) -> list[dict]:
        traffic, fuel = self.session.alert_inputs()
        return alerts.choose(cfg, race, self._incident_alert.current(), traffic, self.weather, fuel, *self.session.watch_alerts())

    def status(self) -> dict:
        alert_cfg, race = self.store.get()["alerts"], briefing.is_race(self.session_type)
        return {
            "alerts": self._alerts(alert_cfg, race),
            "alert_slot": race and alerts.needs_slot(alert_cfg),  # Platz freihalten, damit nichts springt
            "voice_name": getattr(self.speaker, "voice_name", None),
            "reference_status": self.reference_status,
            "mode": self.mode,
            "mode_setting": self.store.get()["mode"]["active"],
            "session_type": self.session_type,
            "weather": self.weather,
            "incident_limit": self.engineer.incident_status(),
            "briefing": self.briefing,
            "briefing_text": self.briefing_text(),
        }

    # --- Start-Briefing ----------------------------------------------------------------

    def on_briefing_info(self, raw: dict | None) -> None:
        """Von der Telemetrie-Schleife aufgerufen; sagt in der Startaufstellung einmal das Briefing an."""
        if not raw:
            return
        self.raw = raw
        if raw.get("session_type") is not None:
            self.set_session_type(raw["session_type"])  # Modus vor dem Briefing umschalten
        limits = raw.get("incidents") if briefing.is_race(self.session_type) else None
        self.engineer.set_incident_rules(
            penalties.rules(limits, self.store.get()["engineer"]) if briefing.is_race(self.session_type) else None,
            (limits or {}).get("team"))
        self._incident_alert.update(raw.get("time"), self.engineer.incident_status(), self.engineer.incident_rules,
                                    self.store.get()["alerts"])
        weather, events = raw.get("weather"), self._weather_watch.update(raw)
        self.weather = self._weather_watch.status(raw)
        if not self._briefing_watch.check(raw):
            self.engineer.announce_weather(events, weather)
            return
        self.briefing = briefing.build(raw, self._fuel_per_lap(), self._lap_time())
        if events and events[0] in VERDICTS:  # Reifenwahl gleich im Briefing, als Erstes
            self.briefing["weather"] = {"event": events[0], "wetness": weather["wetness"], "rain": weather["rain"]}
        text = self.briefing_text()
        if text:
            print(f"\nStart-Briefing: {text}")
        if self.engineer.announce_briefing(self.briefing) is None:
            self.engineer.announce_weather(events, weather)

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
        """Festgelegter Knopf oder erkannter Sprachbefehl."""
        if action == "corner":
            return self.ask_next_corner()
        if action in ("ahead", "behind"):
            return self.session.ask_neighbour(action)
        if action == "talk_on":
            return self.listen()
        return self.session.command(action)

    def listen(self) -> str:
        if self.listener is None:
            return ""
        lang = self.store.get()["voice"]["lang"]

        def heard(text: str) -> None:
            action = voicecmd.parse(text, lang)
            print(f"\nGehört: {text!r} -> {action}")
            if action is None:
                self.engineer.command_reply("cmd_not_understood")
            else:
                self.on_button(action)

        if problem := self.listener.listen(lang, heard):
            print(f"\n{problem}")
            return problem
        return ""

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

    # --- Modus -----------------------------------------------------------------------

    def set_session_type(self, session_type: str | None) -> None:
        """Von der Telemetrie-Schleife aufgerufen, wenn iRacing die Session wechselt."""
        if session_type == self.session_type:
            return
        self.session_type = session_type
        self.session.race = briefing.is_race(session_type)
        self._update_mode(self.store.get())

    def _update_mode(self, settings: dict, announce: bool = True) -> None:
        mode = effective_mode(settings["mode"]["active"], self.session_type)
        changed = mode != self.mode
        self.mode = mode
        self._apply_engineer(settings)
        self._apply_external()
        if changed and announce:
            print(f"\nModus: {MODE_NAMES[mode]}")
            if settings["voice"]["enabled"]:
                self.engineer.announce_mode(mode)

    def _apply_external(self) -> None:
        """Garage61-Referenz im Training und Coaching verwenden; im Rennen zählt die eigene Bestzeit."""
        if self.mode != "race" and self._g61_ref is not None:
            self.session.set_external_reference(*self._g61_ref)
        else:
            self.session.set_external_reference(None)

    # --- Änderungen ------------------------------------------------------------------

    def _on_change(self, old: dict, new: dict) -> None:
        if any(old["voice"][k] != new["voice"][k] for k in _VOICE_KEYS):
            self._apply_voice(new["voice"])
        elif old["engineer"]["brake_cue"] != new["engineer"]["brake_cue"]:
            self._apply_cue(new)
        self._update_mode(new)
        if watched(old["friend"]) != watched(new["friend"]):
            self._announce_friend(watched(new["friend"]))
        if old["engineer"]["sectors"] != new["engineer"]["sectors"]:
            self.session.set_sectors(new["engineer"]["sectors"])
        if any(old["garage61"][k] != new["garage61"][k] for k in new["garage61"] if k != "token") or (
            new["garage61"]["reference"] == "garage61" and old["garage61"]["token"] != new["garage61"]["token"]
        ):
            self._apply_reference(new["garage61"])

    def watch_friend(self, history, track: str, names: list[str]) -> None:
        """Zeiten von woanders (Demo) setzen und wie beim Start ansagen."""
        self.session.friend.history, self.session.friend.track = history, track
        self._announce_friend(names)

    def _announce_friend(self, names: list[str]) -> None:
        """Bestzeiten auf dieser Strecke ansagen; Garage61 im Hintergrund fragen."""
        history = self.session.friend.history
        if not names or history is None:
            return

        def load() -> None:
            laps = []
            if self.garage61 is not None and self.store.get()["garage61"]["token"]:
                try:
                    laps = self.garage61.reference_laps(
                        {**self._combo(), "track_length_m": self.info.track_length_m}, limit=200)["laps"]
                except Exception as exc:  # ohne Garage61 bleiben die selbst gesehenen Zeiten
                    print(f"\nGarage61-Zeiten nicht geladen: {exc}")
            known = False
            for name in names:
                garage = next((e for e in laps if matches(name, e["driver"]) or matches(name, e.get("full_name", ""))), None)
                seen = history.times(name, self.session.friend.track)
                if len(names) == 1 or garage or seen:  # in der Gruppe nur, von wem es Zeiten gibt
                    known = True
                    self.engineer.on_friend_history(name, garage, seen)
            if not known:
                self.engineer.on_friend_history(names[0], None, [])

        threading.Thread(target=load, name="friend-times", daemon=True).start()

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
        self.session.auto_fuel = settings["commands"]["auto_fuel"]
        self.session.watch_cfg = {k: settings[k] for k in ("spotter", "flags", "damage", "progress", "friend", "stints")}
        self.engineer.configure(
            lang=v["lang"], callouts=callouts_for(self.mode, settings), min_corner_loss=e["min_corner_loss"], sectors=self.session.sectors,
            corner_timing=e["corner_timing"], corner_tips=e["corner_tips"],
            speech_rate=v["rate"], varied=v["varied"], mode=self.mode, driver=v["driver"], brake_lead=e["brake_lead"], brake_feedback=e["brake_feedback"],
            contact_comments=e["contact_comments"], contact_texts=e["contact_texts"],
        )

    def _apply_reference(self, g61: dict) -> None:
        """Garage61-Referenz im Hintergrund laden; bis dahin gilt die eigene Bestzeit."""
        self._ref_generation += 1
        generation = self._ref_generation
        if g61["reference"] == "alltime":
            self._load_alltime()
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

        def load() -> None:
            meta = {
                "car": self.info.car, "car_id": self.info.car_id, "track": self.info.track,
                "track_id": self.info.track_id, "track_config": self.info.track_config,
                "track_length_m": self.info.track_length_m,
            }
            try:
                found = self.garage61.chosen_reference(meta, g61)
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
                    info = {"driver": entry["driver"], "lap_id": entry["id"]}
                    status = {"state": "ok", **info, "lap_time": entry["lap_time"]}
            if generation != self._ref_generation:
                return  # inzwischen wieder geändert
            self._g61_ref = (lap, info) if lap is not None else None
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

    def _load_alltime(self) -> None:
        self._g61_ref = None
        best = None
        if hasattr(self.history, "base_dir"):
            meta = {"car": self.info.car, "car_id": self.info.car_id, "track": self.info.track,
                    "track_id": self.info.track_id, "track_config": self.info.track_config}
            current = self.session.recorder.path.name if self.session.recorder else None
            best = self.history.personal_best(meta, exclude=current)
        if best is None:
            self.reference_status = {"state": "error", "message": "Noch keine frühere Runde mit diesem Auto auf dieser Strecke"}
            print("\nReferenz: noch keine frühere Runde mit diesem Auto auf dieser Strecke – nutze Session-Bestzeit")
        else:
            lap = self.history.load_lap(best["session"], best["number"])
            lap.lap_time, lap.complete = best["lap_time"], True
            self._g61_ref = (lap, {"source": "alltime", "session": best["session"], "lap_number": best["number"]})
            self.reference_status = {"state": "ok", "source": "alltime", "lap_time": best["lap_time"],
                                     "session": best["session"]}
            print(f"\nReferenz: persönliche Bestzeit {best['lap_time']:.3f} s ({best['session']})")
        self._apply_external()

    def wait_reference(self, timeout: float = 30.0) -> None:
        if self._ref_thread is not None:
            self._ref_thread.join(timeout)
