"""JSON-API des Dashboards: Jede Adresse hat eine kleine Funktion, @route trägt sie in ROUTES ein.

API:
  GET  /api/sessions                              Liste aller Sessions
  GET  /api/sessions/<id>?sectors=3               Runden, Sektorzeiten, theoretische Bestzeit
  GET  /api/sessions/<id>/debrief?lang=de|en      Zusammenfassung: besser geworden, hier liegt noch Zeit, Schwankung; null = zu wenige Runden
  GET  /api/sessions/<id>/laps/<n>?points=500     Kanäle einer Runde über die Distanz
  GET  /api/compare?session=<id>&a=<n>&b=<n>[&session_b=<id>]   Delta-Kurve b gegen a
  GET  /api/setups[?session=<id>]                 Setups für Auto/Strecke der Session mit Rundenzeiten und Reifen
  GET  /api/setups/current                        In iRacing geladenes Setup, auch in der Garage, mit dem Stand der letzten Fahrt
  GET  /api/setups/compare?session=<id>&a=<id>&b=<id>   Unterschiede von Setup b gegenüber a
  GET  /api/setup-advice[?session=<id>&setup=<id>&against=<id>]   Setup-Assistent: Fahrverhalten je Kurve, Vorschläge und Vergleich
  GET  /api/map[?known=<key>]                     Streckenkarte: letzte Runde und Referenz als Linien, Vergleich je Kurve;
                                                  "live": Hier wird gerade gefahren; mit dem
                                                  "key" der letzten Antwort nur {"same": true}, solange sich nichts geändert hat
  GET  /api/live                                  Live-Zustand (nur mit `mre live --dashboard`)
  GET  /api/live/stream                           Live-Zustand als Datenstrom (Server-Sent Events)
  GET  /api/rivals                                Fahrer der laufenden Session mit Zeiten
  POST /api/rivals/reference                      Runde eines Fahrers als Referenz, nur im Speicher: {"idx"}, null = beenden
  POST /api/rivals/save                           Diese Runde dauerhaft speichern: {"idx"}
  POST /api/rivals/friend                         Diesen Fahrer in die Freundesliste aufnehmen: {"idx"}
  GET  /api/settings                              Einstellungen (Token maskiert)
  PUT  /api/settings                              Einstellungen ändern (JSON, auch teilweise)
  POST /api/stints/preview                        Stintplan zu diesen Eingaben, ohne zu speichern: wie "stints" in den Einstellungen
  POST /api/stints/export                         Diese Eingaben als Datei zum Weitergeben
  POST /api/stints/import                         Datei eines Teammitglieds prüfen: {"text"}; liefert den Plan, ohne zu speichern
  GET  /api/about                                 Version, Urheber und Lizenz der App und aller fremden Teile
  GET  /api/about/license?part=<Name>             Lizenztext dazu; leer, wenn er nicht auf dem Rechner liegt
  GET  /api/voices                                Installierte Stimmen
  GET  /api/piper                                 Natürliche Stimme: installiert, Größe, Fortschritt; POST {"lang": "de"|"en"} installiert sie
  POST /api/voice-test                            Testansage mit den aktuellen Einstellungen, text oder callout (Ansageart); busy, solange noch eine läuft
  POST /api/briefing                              Start-Briefing nochmal ansagen (nur Live)
  POST /api/demo                                  Simulationsdemo: {"action": "start"|"stop"|"skip", "track": ID, "scenario": Ablauf, "seconds": vor/zurück} (nur Live)
  GET  /api/demo                                  Echte Strecken aus den Aufzeichnungen und Abläufe für die Demo
  GET  /api/imports[?session=<id>]                Importierte Runden (für Auto/Strecke der Session)
  POST /api/imports                               CSV/JSON importieren: {"session", "filename", "text", "driver"}
  GET  /api/iracing                               Prüfung der iRacing-Anbindung: Dienst, Simulator, Session, Telemetrie
  GET  /api/asetek                                Preset der Asetek-Wheelbase: Urteil, RaceHub, Wheelbase;
                                                  POST {"loaded": NAME} bestätigt das geladene Preset
  GET  /api/maira                                 Force Feedback aus MAIRA: Zustand, Stärke und Clipping
  GET  /api/update                                Läuft die neueste Version? POST fragt jetzt bei GitHub nach
  POST /api/update/install                        Neue Version laden, installieren und neu starten (nur mit dem Windows-Installer)
  GET  /api/storage                               Datenmenge der Aufzeichnungen. POST {} löscht die ältesten Sessions bis zur eingestellten Grenze
  GET  /api/discord                               Verbindung zum lokalen Discord-Client; POST verbindet neu
  POST /api/setup-advice/stop                     {"car", "step", "value"}: Dieser Hebel geht nicht weiter; value null nimmt es zurück
  GET  /api/setup-files                           Alle Setup-Dateien von iRacing mit Anbieter, Auto, Strecke, Saison und doppelten
  GET  /api/setup-sync                            Abgleich des Setup-Ordners: Zustand, zuletzt Kopiertes
  POST /api/setup-sync                            Jetzt abgleichen; {"refill": true} füllt einen leeren Ordner wieder
  POST /api/setup-sync/preview                    Auf welche Setups passt der Filter {"only": [Muster], "skip": [Muster]}? Kopiert nichts
  POST /api/pick-folder                           Ordner im Fenster von Windows aussuchen: {"title", "folder": Start}; {"folder": null} = abgebrochen.
                                                  Nur vom Rechner aus, auf dem die App läuft
  GET  /api/team                                  Verbindung zum MQTT-Broker des Teams, wer verbunden ist und Stand des Stintplans
  POST /api/next-corner                           Tipp für die nächste Kurve ansagen
  POST /api/practise                              Im Coaching nur eine Kurve üben: {"at": Scheitel 0..1}, null = wieder alle
  POST /api/button                                Abfrage auslösen: {"action": "corner"|"corner_name"|"coaching"|"practise"|"ahead"|"behind"|"quiet"|"tyres"|"no_tyres"|"refuel"|"no_fuel"|"tearoff"|"fast_repair"|"no_service"}
  POST /api/button/learn                          Nächsten gedrückten Knopf für diese Abfrage festlegen; {"cancel": true} bricht ab
  GET  /api/listen[?microphones=1]                Spracheingabe: Zustand, zuletzt Gehörtes, Sprachmodell
  GET  /api/microphone                            Mikrofontest: Pegel 0 bis 100 und ob etwas ankommt
  POST /api/microphone                            Mikrofontest: {"microphone": Name, leer = Standard} beginnt, {"stop": true} beendet
  POST /api/listen                                Sprechtaste, Sprachmodell, Sprachtest: {"action": "press"|"release"|"download"|"trial"|"trial_end"}
  GET  /api/phrases                               Eigene Wendungen, mögliche Eingaben und die Sätze des Sprachtests
  POST /api/phrases                               Gehörtes zuordnen {"intent", "text"}, mit "remove": true vergessen
  POST /api/imports/delete                        Importierte Runde löschen: {"id"}
  GET  /api/garage61/drivers                      Fahrer der eigenen Garage61-Teams mit iRacing-Name und ID
  GET  /api/garage61/status[?refresh=1]           Verbindung zu Garage61 prüfen
  GET  /api/garage61/laps?session=<id>            Schnellste Garage61-Runden für Auto/Strecke der Session
  GET  /api/garage61/laps/<lapId>?lap_time=<s>    Kanäle einer Garage61-Runde über die Distanz
  GET  /api/garage61/compare?session=<id>&b=<n>&lap=<lapId>&lap_time=<s>   Delta eigene Runde gegen Garage61
"""

from __future__ import annotations

import json
import sys
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from myraceengineer import about, asetek, debrief, folderpick, friends, iracing_check, stintfile, teams, updates
from myraceengineer.analysis import DEFAULT_SECTORS, LapTrace, compare
from myraceengineer.buttons import ACTIONS, HOLD, ButtonWatcher, describe
from myraceengineer.demo import FULL_RACE, SCENARIOS, DemoUnavailable
from myraceengineer.files import read_text
from myraceengineer.garage61 import Garage61Error, Garage61Service
from myraceengineer.imports import find_session, is_import
from myraceengineer.listening import Listener
from myraceengineer.samples import KINDS, kind_sample
from myraceengineer.profile import in_plan
from myraceengineer.phrasebook import SENTENCES, PhraseError, forget, learn
from myraceengineer.phrases import TEXT
from myraceengineer.settings import CALLOUT_KINDS, DEFAULTS, SettingsError, SettingsStore, public_view, setup_patterns, validate
from myraceengineer.setups import compare_setups, newest_session, overview
from myraceengineer.setupsync import iracing_setups
from myraceengineer.understanding import INTENTS
from myraceengineer.voice.microphone import microphones
from myraceengineer.voice.piper_install import VOICES, PiperInstaller
from myraceengineer.watchers.stints import PLAN_KEYS, Stint, applies, moves, plan, replan, same, table

if TYPE_CHECKING:
    from myraceengineer.dashboard.server import DashboardServer


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _int_param(query: dict, name: str, default: int | None = None, lo: int = 1, hi: int = 5000) -> int:
    raw = query.get(name, [None])[0]
    if raw is None:
        if default is None:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' fehlt")
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' muss eine Zahl sein") from None
    if not lo <= value <= hi:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' außerhalb {lo}..{hi}")
    return value


def _float_param(query: dict, name: str, lo: float, hi: float) -> float:
    raw = query.get(name, [None])[0]
    if raw is None:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' fehlt")
    try:
        value = float(raw)
    except ValueError:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' muss eine Zahl sein") from None
    if not lo <= value <= hi:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' außerhalb {lo}..{hi}")
    return value


def _str_param(query: dict, name: str) -> str:
    value = query.get(name, [None])[0]
    if not value:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Parameter '{name}' fehlt")
    return value


@dataclass(frozen=True)
class Request:
    query: dict = field(default_factory=dict)
    body: object = None
    args: tuple[str, ...] = ()  # was in der Adresse an der Stelle von * steht
    local: bool = False  # kommt vom selben Rechner

    def get(self, name: str, default: Any = None) -> Any:
        """Feld aus dem JSON-Objekt; default auch, wenn etwas anderes geschickt wurde."""
        return self.body.get(name, default) if isinstance(self.body, dict) else default

    def texts(self, *names: str) -> dict[str, str]:
        """Diese Felder als Text; ein fehlendes ist leer."""
        values = {n: v for n in names if isinstance(v := self.get(n, ""), str)}
        if not isinstance(self.body, dict) or len(values) < len(names):
            raise ApiError(HTTPStatus.BAD_REQUEST, f"Erwartet: {', '.join(names)}")
        return values


Handler = Callable[["DashboardServer", Request], object]
ROUTES: dict[tuple[str, str], Handler] = {}  # (Methode, Adresse ohne /api/); * steht für genau einen Teil
# hier heißt es bei falscher Methode 405, sonst 404
MAX_SKIP_S = 600  # so weit lässt sich die Demo auf einmal spulen
ONLY_OTHER_METHOD = {"settings", "voice-test", "briefing", "demo", "next-corner", "button", "button/learn"}
_G61_STATUS = {401: HTTPStatus.BAD_GATEWAY, 403: HTTPStatus.FORBIDDEN, 404: HTTPStatus.NOT_FOUND,
               429: HTTPStatus.TOO_MANY_REQUESTS}


def route(method: str, path: str) -> Callable[[Handler], Handler]:
    def add(handler: Handler) -> Handler:
        ROUTES[method, path] = handler
        return handler
    return add


def _find(method: str, parts: list[str]) -> tuple[Handler, tuple[str, ...]] | None:
    exact = ROUTES.get((method, "/".join(parts)))
    if exact is not None and "*" not in parts:
        return exact, ()
    for (m, path), handler in ROUTES.items():
        pattern = path.split("/")
        if m == method and "*" in pattern and len(pattern) == len(parts) and all(p in ("*", x) for p, x in zip(pattern, parts)):
            return handler, tuple(x for p, x in zip(pattern, parts) if p == "*")
    return None


def handle(srv: DashboardServer, method: str, path: str, query: dict, body: object = None, local: bool = False) -> object:
    """Anfrage beantworten; was schiefgeht, wird zum ApiError mit dem passenden Status."""
    parts = [p for p in path.split("/") if p][1:]  # ohne "api"
    found = _find(method, parts)
    if found is None:
        if method != "GET" and "/".join(parts) in ONLY_OTHER_METHOD:
            raise ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "Methode nicht erlaubt")
        raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")
    handler, args = found
    try:
        return handler(srv, Request(query, body, args, local))
    except DemoUnavailable as exc:
        raise ApiError(HTTPStatus.CONFLICT, str(exc)) from None
    except SettingsError as exc:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from None
    except Garage61Error as exc:
        raise ApiError(_G61_STATUS.get(exc.status or 0, HTTPStatus.BAD_GATEWAY), str(exc)) from None
    except KeyError as exc:
        raise ApiError(HTTPStatus.NOT_FOUND, f"Nicht gefunden: {exc.args[0]}") from None
    except ValueError as exc:
        raise ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from None
    except ApiError:
        raise
    except Exception as exc:  # ohne Antwort hielte die Seite die ganze Anwendung für beendet
        traceback.print_exc()
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unerwarteter Fehler: {type(exc).__name__}: {exc}") from None


# --- was mehrere Adressen brauchen ------------------------------------------------


def _settings(srv: DashboardServer) -> SettingsStore:
    if srv.settings is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Einstellungen nicht verfügbar")
    return srv.settings


def _access(srv: DashboardServer) -> tuple | None:
    """(LiveSession, LiveController) der echten Session."""
    return srv.live_access() if srv.live_access is not None else None


def _imports(srv: DashboardServer) -> Any:
    if srv.garage61 is None or srv.garage61.imports is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Import nicht verfügbar")
    return srv.garage61.imports


def _session_meta(srv: DashboardServer, session_id: str) -> dict:
    path = srv.store.session_dir(session_id) / "session.json"
    return json.loads(read_text(path))


# --- Auswertung -------------------------------------------------------------------


@route("GET", "sessions")
def _sessions(srv: DashboardServer, req: Request) -> object:
    return srv.store.list_sessions()


@route("GET", "sessions/*")
def _session(srv: DashboardServer, req: Request) -> object:
    sectors = _int_param(req.query, "sectors", DEFAULT_SECTORS, 1, 20) if "sectors" in req.query else None
    return srv.store.session_detail(req.args[0], sectors)


@route("GET", "sessions/*/debrief")
def _debrief(srv: DashboardServer, req: Request) -> object:
    settings = srv.settings.get() if srv.settings else DEFAULTS
    lang = req.query.get("lang", ["de"])[0]
    if lang not in TEXT:
        raise ApiError(HTTPStatus.BAD_REQUEST, "lang: de oder en")
    return debrief.recorded(srv.store, req.args[0], lang, settings["engineer"]["min_corner_loss"], settings["garage61"]["fair"])


@route("GET", "sessions/*/laps/*")
def _lap(srv: DashboardServer, req: Request) -> object:
    points = _int_param(req.query, "points", 500, 10, 5000)
    sid, lap = req.args
    try:
        number = int(lap)
    except ValueError:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Rundennummer muss eine Zahl sein") from None
    trace = srv.store.trace(sid, number)
    return {"lap_time": trace.lap_time, **trace.resample(points)}


@route("GET", "compare")
def _compare(srv: DashboardServer, req: Request) -> object:
    session_a = _str_param(req.query, "session")
    session_b = req.query.get("session_b", [session_a])[0]
    a = srv.store.trace(session_a, _int_param(req.query, "a"))
    b = srv.store.trace(session_b, _int_param(req.query, "b"))
    points = _int_param(req.query, "points", 500, 10, 5000)
    return {"lap_time_a": a.lap_time, "lap_time_b": b.lap_time, **compare(a, b, points)}


@route("GET", "setups")
def _setups(srv: DashboardServer, req: Request) -> object:
    return overview(srv.store, req.query.get("session", [None])[0])


@route("GET", "setups/current")
def _setups_current(srv: DashboardServer, req: Request) -> object:
    access = _access(srv)
    setup = access[0].current_setup() if access else None
    if access is None or setup is None:
        return {"setup": None}
    info = access[0].info
    combo = {k: getattr(info, k, None) for k in ("car", "track", "track_config", "car_id", "track_id")}
    # Die Suche nach passenden Aufzeichnungen liest viele Dateien, deshalb nur auf Wunsch
    session = newest_session(srv.store, combo) if req.query.get("find", [""])[0] else None
    return {"setup": setup, **combo, "session": session}


@route("GET", "setups/compare")
def _setups_compare(srv: DashboardServer, req: Request) -> object:
    found = {s["id"]: s for s in overview(srv.store, _str_param(req.query, "session"))["setups"]}
    return compare_setups(found[_str_param(req.query, "a")], found[_str_param(req.query, "b")])


@route("GET", "setup-advice")
def _setup_advice(srv: DashboardServer, req: Request) -> object:
    with srv.advisor_lock:  # liest viele Runden; zwei Seiten zugleich sollen das nicht doppelt tun
        return srv.advisor.report(*(req.query.get(k, [None])[0] for k in ("session", "setup", "against")))


# --- Live und Fahrer der Session --------------------------------------------------


@route("GET", "map")
def _map(srv: DashboardServer, req: Request) -> object:
    access = _access(srv)
    settings = srv.settings.get()["garage61"] if srv.settings else {}
    now = srv.live_state()  # auch die Demo
    where = (now.get("track"), now.get("track_config"), now.get("car")) if now.get("connected") else None
    return srv.track_map.report(srv.garage61, settings, access[0] if access else None, req.query.get("known", [""])[0], where, srv.live_route)


@route("GET", "live")
def _live(srv: DashboardServer, req: Request) -> object:
    return srv.live_state()


@route("GET", "rivals")
def _rivals(srv: DashboardServer, req: Request) -> object:
    access = _access(srv)
    known = srv.settings.get()["friends"]["list"] if srv.settings is not None else None
    return {"drivers": access[0].rivals.rows(known) if access else []}


def _rival(srv: DashboardServer, req: Request, optional: bool = False) -> tuple[Any, Any, Any]:
    """Session, Controller und der gewählte Fahrer (None nur, wenn optional)."""
    access = _access(srv)
    if access is None:
        raise ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
    idx = req.get("idx")
    if isinstance(idx, bool) or not (isinstance(idx, int) or (idx is None and optional)):
        raise ApiError(HTTPStatus.BAD_REQUEST, "Erwartet: idx")
    session, controller = access
    return session, controller, idx


@route("POST", "rivals/reference")
def _rival_reference(srv: DashboardServer, req: Request) -> object:
    _, controller, idx = _rival(srv, req, optional=True)
    try:
        controller.use_rival(idx)
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "Von diesem Fahrer gibt es noch keine Runde") from None
    return {"ok": True}


@route("POST", "rivals/save")
def _rival_save(srv: DashboardServer, req: Request) -> object:
    session, _, idx = _rival(srv, req)
    try:
        driver, lap = session.rivals.lap(idx)
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "Von diesem Fahrer gibt es noch keine Runde") from None
    entry = _imports(srv).add_recorded(lap, asdict(session.info), driver)
    session.rivals.mark_saved(idx, lap, entry["id"])
    return entry


@route("POST", "rivals/friend")
def _rival_friend(srv: DashboardServer, req: Request) -> object:
    session, _, idx = _rival(srv, req)
    driver = next((d for d in session.rivals.drivers() if d["idx"] == idx and not d.get("me")), None)
    if driver is None or srv.settings is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Dieser Fahrer ist nicht mehr in der Session")
    srv.settings.update({"friends": {"list": friends.add(srv.settings.get()["friends"]["list"], driver)}})
    return {"ok": True}


# --- Einstellungen und Anbindungen ------------------------------------------------


@route("GET", "settings")
def _settings_view(srv: DashboardServer, req: Request) -> object:
    settings = _settings(srv)
    return {
        "settings": public_view(settings.get()),
        "callout_kinds": CALLOUT_KINDS,
        "live": srv.live_snapshot is not None,
        "voice_test": srv.voice_test is not None,
        "buttons": srv.buttons is not None,
        "button_keys": sys.platform == "win32",  # Tasten der Tastatur gehen nur dort
        "button_labels": {a: describe(settings.get()["engineer"][key]) for a, key in ACTIONS.items()},
        "iracing": sys.platform == "win32",  # die Anbindung gibt es nur dort
        "dev_url": srv.dev_url(),
        "version": srv.version,
        "path": str(settings.path) if settings.path else None,
    }


@route("PUT", "settings")
def _settings_change(srv: DashboardServer, req: Request) -> object:
    settings = _settings(srv)
    if not isinstance(req.body, dict):
        raise ApiError(HTTPStatus.BAD_REQUEST, "JSON-Objekt erwartet")
    settings.update(teams.edit(req.body, settings.get()))
    return _settings_view(srv, req)


@route("POST", "stints/preview")
def _stints_preview(srv: DashboardServer, req: Request) -> object:
    """Plan vor dem Rennen; ohne eingetragene Rennlänge gilt die, die iRacing nennt."""
    settings = validate({"stints": req.body}, _settings(srv).get())
    cfg = settings["stints"]
    me = in_plan(cfg, settings)
    live = srv.live_state()
    ids = live.get("event_ids") or []
    fits = not ids or applies(cfg, ids)
    known = live.get("race_length") if fits else None  # die Länge eines anderen Rennens hilft nicht
    total = cfg["race_minutes"] * 60 or known
    by_tank = not all(r["minutes"] for r in cfg["rows"]) if cfg["rows"] else cfg["stint_by"] == "fuel"
    tank = live.get("tank_time") if fits and by_tank else None
    running = not isinstance(req.body, dict) or req.body.get("for_team", cfg["for_team"]) == cfg["for_team"]  # sonst der Plan eines anderen Teams
    race = live.get("stints") if running and fits and not (live.get("demo") or {}).get("running") else None  # läuft das Rennen, steht fest, was gefahren ist
    past = [Stint(r["driver"], r["start"], r["end"]) for r in race["rows"] if r["state"] == "done"] if race else []
    if cfg["rows"]:
        stints = table(cfg, tank, past)  # auch ohne Rennlänge und alle
    elif race and past and all(cfg[k] == _settings(srv).get()["stints"][k] for k in PLAN_KEYS):  # unverändert: so, wie er gerade gilt
        stints = [Stint(r["driver"], r["start"], r["end"]) for r in race["rows"]]
    elif race and past and total and not moves(cfg):
        stints = plan({**cfg, "rows": replan(cfg, total, past, race["at"], race["rows"][len(past)]["driver"]), "cycle": False}, total, tank, past)
    else:
        stints = plan(cfg, total, tank, past)
    return {"race_length": known, "event_id": ids[0] if ids else None, "event_fits": fits, "tank_time": tank, "total": total, "me": me,
            "driven": len(past), "race_time": race["at"] if race else None,
            "stints": [{"driver": x.driver, "start": x.start, "end": x.end, "me": same(x.driver, me)} for x in stints]}


@route("POST", "stints/export")
def _stints_export(srv: DashboardServer, req: Request) -> object:
    settings = _settings(srv).get()
    plan, team = validate({"stints": req.body}, settings)["stints"], req.get("for_team")
    return stintfile.pack({**plan, "for_team": team if team in settings["friends"]["teams"] else ""})


@route("POST", "stints/import")
def _stints_import(srv: DashboardServer, req: Request) -> object:
    text, settings = req.get("text"), _settings(srv).get()
    if not isinstance(text, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "text erwartet")
    stints = stintfile.unpack(text, settings)
    return {"stints": stints, "me": in_plan(stints, settings)}


def _with_install(srv: DashboardServer, found: dict) -> dict:
    """Dazu, wie man aktualisiert: installed, und install, wenn es auf Klick geht."""
    found = {**found, "installed": updates.installed()}
    setup, installer = found.pop("setup", None), srv.update_install
    if installer is not None and found["installed"]:
        if setup:
            found["install"] = installer.status(setup)
        elif found["state"] == "current":
            installer.tidy()
    return found


@route("GET", "update")
def _update(srv: DashboardServer, req: Request) -> object:
    found = srv.updates.status() if srv.updates is not None else {"state": "off", "busy": False}
    return _with_install(srv, found)


@route("POST", "update")
def _update_now(srv: DashboardServer, req: Request) -> object:
    if srv.updates is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")
    return _with_install(srv, srv.updates.status(now=True))


@route("POST", "update/install")
def _update_install(srv: DashboardServer, req: Request) -> object:
    found = srv.updates.status() if srv.updates is not None else {}
    setup = found.get("setup")
    if srv.update_install is None or not setup or not updates.installed():
        raise ApiError(HTTPStatus.CONFLICT, "Hier gibt es nichts, was sich auf Klick installieren lässt")
    srv.update_install.start(setup)
    return _with_install(srv, found)


@route("GET", "storage")
def _storage(srv: DashboardServer, req: Request) -> object:
    if srv.housekeeping is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")
    return srv.housekeeping.status()


@route("POST", "storage")
def _storage_tidy(srv: DashboardServer, req: Request) -> object:
    if srv.housekeeping is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannter API-Pfad")
    srv.housekeeping.tidy()
    return srv.housekeeping.status()


@route("GET", "discord")
def _discord(srv: DashboardServer, req: Request) -> object:
    if srv.discord is None:
        return {"state": "off"}
    return {**srv.discord.status(), "people": srv.discord.people(), "avatars": srv.discord.avatars.urls(),
            "own_picture": srv.discord.own_picture()}


@route("POST", "discord")
def _discord_reconnect(srv: DashboardServer, req: Request) -> object:
    if srv.discord is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
    srv.discord.reconnect()
    return {"ok": True}


@route("GET", "setup-files")
def _setup_files(srv: DashboardServer, req: Request) -> object:
    try:
        return srv.setup_files.overview(srv.setup_sync.own_folder() if srv.setup_sync is not None else iracing_setups())
    except OSError as exc:
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"Setup-Ordner nicht lesbar: {exc.strerror or exc}") from exc


@route("GET", "setup-sync")
def _setup_sync(srv: DashboardServer, req: Request) -> object:
    if srv.setup_sync is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
    return {**srv.setup_sync.status(), "pick": req.local and folderpick.available()}


@route("POST", "setup-advice/stop")
def _setup_stop(srv: DashboardServer, req: Request) -> object:
    settings, (car, step, value) = _settings(srv), (req.get(k, None) for k in ("car", "step", "value"))
    if not isinstance(car, str) or not isinstance(step, str) or not car or not step:
        raise ApiError(HTTPStatus.BAD_REQUEST, "car und step erwartet")
    stops = settings.get()["setups"]["stops"]
    own = {k: v for k, v in stops.get(car, {}).items() if k != step}
    return {"stops": settings.update({"setups": {"stops": {**stops, car: own if value is None else {**own, step: value}}}})["setups"]["stops"].get(car, {})}


@route("POST", "setup-sync")
def _setup_sync_now(srv: DashboardServer, req: Request) -> object:
    refill = req.get("refill", False)
    if not isinstance(refill, bool):
        raise ApiError(HTTPStatus.BAD_REQUEST, "refill muss true oder false sein")
    if srv.setup_sync is not None:
        srv.setup_sync.sync_now(refill)
    return _setup_sync(srv, req)


@route("POST", "setup-sync/preview")
def _setup_sync_preview(srv: DashboardServer, req: Request) -> object:
    if srv.setup_sync is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
    return srv.setup_sync.preview(setup_patterns(req.get("only", [])), setup_patterns(req.get("skip", [])))


@route("POST", "pick-folder")
def _pick_folder(srv: DashboardServer, req: Request) -> object:
    """Das Fenster geht auf diesem Rechner auf; vom Handy aus sähe es niemand. Antwortet erst, wenn es zu ist."""
    if not req.local or not folderpick.available():
        raise ApiError(HTTPStatus.FORBIDDEN, "Nur auf dem Windows-Rechner, auf dem die App läuft")
    texts = req.texts("title", "folder")
    try:
        return {"folder": folderpick.pick(texts["title"], texts["folder"])}
    except folderpick.PickerBusy as exc:
        raise ApiError(HTTPStatus.CONFLICT, str(exc)) from None


@route("GET", "team")
def _team(srv: DashboardServer, req: Request) -> object:
    return srv.team.status() if srv.team is not None else {"team": "", "state": "off", "error": "", "peers": [], "me": "", "sending": False, "plan": None}


@route("GET", "iracing")
def _iracing(srv: DashboardServer, req: Request) -> object:
    access = _access(srv)
    return iracing_check.check(access[0] if access else None, available=srv.live_access is not None)


@route("GET", "asetek")
def _asetek(srv: DashboardServer, req: Request) -> object:
    settings = _settings(srv)
    live = srv.live_snapshot() if srv.live_snapshot is not None else {}
    return asetek.status(settings.get()["asetek"], live.get("car"))  # das Auto steht fest, sobald die Session steht, auch vor dem Einsteigen


@route("GET", "maira")
def _maira(srv: DashboardServer, req: Request) -> object:
    return srv.maira.status() if srv.maira is not None else {"state": "off"}


@route("POST", "asetek")
def _asetek_loaded(srv: DashboardServer, req: Request) -> object:
    settings = _settings(srv)
    if not isinstance(req.body, dict) or req.body.keys() != {"loaded"}:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Erwartet: loaded")
    settings.update({"asetek": req.body})
    return _asetek(srv, req)


# --- Ansagen, Knöpfe und Demo -----------------------------------------------------


def _piper_installer(srv: DashboardServer) -> PiperInstaller:
    if srv.piper is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Installieren der Stimme nicht verfügbar")
    return srv.piper


@route("GET", "piper")
def _piper(srv: DashboardServer, req: Request) -> object:
    return _piper_installer(srv).status()


@route("POST", "piper")
def _piper_install(srv: DashboardServer, req: Request) -> object:
    installer, lang = _piper_installer(srv), str(req.get("lang"))
    if lang not in VOICES:
        raise ApiError(HTTPStatus.BAD_REQUEST, "lang muss de oder en sein")
    installer.start(lang)
    return installer.status()


@route("GET", "about")
def _about(srv: DashboardServer, req: Request) -> object:
    return {**about.overview(srv.piper.folder if srv.piper else None), "version": srv.version}


@route("GET", "about/license")
def _about_license(srv: DashboardServer, req: Request) -> object:
    text = about.text(_str_param(req.query, "part"), srv.piper.folder if srv.piper else None)
    if text is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Diesen Teil gibt es nicht")
    return {"text": text}


@route("GET", "voices")
def _voices(srv: DashboardServer, req: Request) -> object:
    if srv.voices is None:
        return []
    if srv.voices_cache is None:
        srv.voices_cache = srv.voices()
    return srv.voices_cache


@route("POST", "voice-test")
def _voice_test(srv: DashboardServer, req: Request) -> object:
    if srv.voice_test is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Sprachausgabe nicht verfügbar")
    kind = req.get("callout")
    if kind is not None:  # Beispiel zu einer Ansageart, bei jedem Aufruf das nächste
        if srv.settings is None or not isinstance(kind, str) or kind not in KINDS:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Unbekannte Ansage")
        step = srv.sample_steps.get(kind, 0)
        text, tone = kind_sample(kind, step, srv.settings.get())
    else:
        text, tone = req.get("text"), {"upset": True} if req.get("upset") is True else {}
        if text is not None and (not isinstance(text, str) or len(text) > 200):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Text zu lang")
    if srv.voice_test(text, **tone) is False:
        return {"ok": False, "busy": True}
    if kind is None:
        return {"ok": True}
    srv.sample_steps[kind] = step + 1
    return {"ok": True, "text": text}


@route("POST", "briefing")
def _briefing(srv: DashboardServer, req: Request) -> object:
    if srv.briefing is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
    text = srv.briefing()
    if text is None:
        raise ApiError(HTTPStatus.CONFLICT, "Noch kein Start-Briefing – erst in der Startaufstellung")
    return {"ok": True, "text": text}


@route("POST", "next-corner")
def _next_corner(srv: DashboardServer, req: Request) -> object:
    text = srv.ask_corner() if srv.ask_corner is not None else None
    if text is None:
        raise ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
    return {"ok": True, "text": text}


@route("POST", "practise")
def _practise(srv: DashboardServer, req: Request) -> object:
    at = req.get("at")
    if at is not None and (isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= at <= 1):
        raise ApiError(HTTPStatus.BAD_REQUEST, "at muss der Scheitel der Kurve (0 bis 1) oder null sein")
    text = srv.practise(at) if srv.practise is not None else None
    if text is None:
        raise ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
    return {"ok": True, "text": text}


def _buttons(srv: DashboardServer) -> tuple[ButtonWatcher, SettingsStore]:
    if srv.buttons is None or srv.settings is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Knöpfe sind hier nicht lesbar")
    return srv.buttons, srv.settings


def _button_action(req: Request) -> str:
    action = req.get("action", "corner")
    if not isinstance(action, str) or action not in ACTIONS:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"action muss {', '.join(ACTIONS)} sein")
    return action


@route("POST", "button")
def _button(srv: DashboardServer, req: Request) -> object:
    buttons, _ = _buttons(srv)
    action = _button_action(req)
    if action in HOLD:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Die Sprechtaste geht über /api/listen")
    text = buttons.press(action)
    if text is None:
        raise ApiError(HTTPStatus.CONFLICT, "Nur während einer Live-Session möglich")
    return {"ok": True, "text": text}


@route("POST", "button/learn")
def _button_learn(srv: DashboardServer, req: Request) -> object:
    buttons, settings = _buttons(srv)
    if req.get("cancel") is True:
        buttons.cancel_learn()
        return {"ok": True}
    action = _button_action(req)
    binding = buttons.learn()
    if binding is None:
        raise ApiError(HTTPStatus.CONFLICT, "Kein Knopf erkannt")
    engineer = settings.get()["engineer"]  # ein Knopf gehört immer nur zu einer Ansage
    freed = {key: "" for key in ACTIONS.values() if engineer[key] == binding}
    settings.update({"engineer": {**freed, ACTIONS[action]: binding}})
    return _settings_view(srv, req)


def _listener(srv: DashboardServer) -> Listener:
    if srv.listener is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
    return srv.listener


@route("GET", "listen")
def _listen(srv: DashboardServer, req: Request) -> object:
    status = {**_listener(srv).status(), **({"mute": srv.discord.mute_state()} if srv.discord is not None else {})}
    return {**status, "microphones": microphones()} if "microphones" in req.query else status


@route("POST", "listen")
def _listen_control(srv: DashboardServer, req: Request) -> object:
    listener = _listener(srv)
    actions = {"press": listener.press, "release": listener.release, "download": listener.download,
               "trial": lambda: listener.set_trial(True), "trial_end": lambda: listener.set_trial(False)}
    action = req.get("action")
    if not isinstance(action, str) or action not in actions:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"action muss {', '.join(actions)} sein")
    actions[action]()
    return _listen(srv, req)


@route("GET", "microphone")
def _microphone(srv: DashboardServer, req: Request) -> object:
    return srv.meter.status()


@route("POST", "microphone")
def _microphone_test(srv: DashboardServer, req: Request) -> object:
    if req.get("stop") is True:
        srv.meter.stop()
    else:
        device = req.texts("microphone")["microphone"]
        if len(device) > 300:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Name des Mikrofons zu lang")
        srv.meter.start(device)
    return srv.meter.status()


@route("GET", "phrases")
def _phrases(srv: DashboardServer, req: Request) -> object:
    settings = _settings(srv).get()
    lang = settings["voice"]["lang"]
    return {"lang": lang, "own": settings["listen"]["phrases"][lang], "intents": list(INTENTS[lang]),
            "sentences": [{"intent": intent, "text": text} for intent, text in SENTENCES[lang]]}


@route("POST", "phrases")
def _phrases_change(srv: DashboardServer, req: Request) -> object:
    store, intent, text = _settings(srv), req.get("intent"), req.get("text")
    try:
        if req.get("remove") is True:
            forget(store, intent, text)
        else:
            learn(store, intent, text, sentence=True)
    except PhraseError as exc:
        raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
    return _phrases(srv, req)


@route("GET", "demo")
def _demo(srv: DashboardServer, req: Request) -> object:
    if srv.demo is None:
        return {"tracks": [], "scenarios": []}
    return {"tracks": srv.demo.tracks(), "scenarios": [FULL_RACE, *SCENARIOS]}


@route("POST", "demo")
def _demo_control(srv: DashboardServer, req: Request) -> object:
    if srv.demo is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Nur im Live-Modus verfügbar")
    action = req.get("action")
    if action == "start":
        track, scenario = req.get("track"), req.get("scenario", FULL_RACE)
        if track is not None and not isinstance(track, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, "track muss eine ID aus GET /api/demo sein")
        if not isinstance(scenario, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, "scenario muss einer aus GET /api/demo sein")
        srv.demo.start(track or None, scenario)
    elif action == "stop":
        srv.demo.stop()
    elif action == "skip":
        seconds = req.get("seconds")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not abs(seconds) <= MAX_SKIP_S:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"seconds muss eine Zahl von -{MAX_SKIP_S} bis {MAX_SKIP_S} sein")
        srv.demo.skip(seconds)
    else:
        raise ApiError(HTTPStatus.BAD_REQUEST, "action muss 'start', 'stop' oder 'skip' sein")
    return srv.demo.status()


# --- Importe und Garage61 ---------------------------------------------------------


@route("GET", "imports")
def _imports_list(srv: DashboardServer, req: Request) -> object:
    sid = req.query.get("session", [""])[0]
    if not sid:
        return {"laps": _imports(srv).list()}
    meta = _session_meta(srv, sid)
    return {"laps": _imports(srv).list(meta), "personal_best": srv.store.personal_best(meta, exclude=sid)}


@route("POST", "imports")
def _imports_add(srv: DashboardServer, req: Request) -> object:
    fields = req.texts("session", "filename", "text", "driver")
    imports, sid = _imports(srv), fields["session"]
    selected = {"id": sid, **_session_meta(srv, sid)} if sid else None
    others = ({"id": s["id"], **_session_meta(srv, s["id"])} for s in srv.store.list_sessions())
    meta = find_session(fields["filename"], selected, others)
    return {**imports.add(fields["filename"], fields["text"], meta, fields["driver"]), "session": meta.get("id")}


@route("POST", "imports/delete")
def _imports_delete(srv: DashboardServer, req: Request) -> object:
    lap_id = req.texts("id")["id"]
    _imports(srv).delete(lap_id)
    access = _access(srv)
    if access:
        access[0].rivals.forget_saved(lap_id)
    return {"ok": True}


def _garage61(srv: DashboardServer, lap_id: str = "") -> Garage61Service:
    """Mit Token; für importierte Runden geht es ohne."""
    if srv.garage61 is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Garage61 nicht verfügbar")
    if not srv.garage61.configured and not is_import(lap_id):
        raise ApiError(HTTPStatus.CONFLICT, "Kein Garage61-Token eingetragen")
    return srv.garage61


@route("GET", "garage61/status")
def _garage61_status(srv: DashboardServer, req: Request) -> object:
    if srv.garage61 is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "Garage61 nicht verfügbar")
    return srv.garage61.status(force=req.query.get("refresh", ["0"])[0] == "1")


@route("GET", "garage61/drivers")
def _garage61_drivers(srv: DashboardServer, req: Request) -> object:
    return _garage61(srv).team_drivers()


@route("GET", "garage61/laps")
def _garage61_laps(srv: DashboardServer, req: Request) -> object:
    garage61 = _garage61(srv)
    meta = _session_meta(srv, _str_param(req.query, "session"))
    g61 = srv.settings.get()["garage61"] if srv.settings else {"drivers": "visible", "team": ""}
    return garage61.reference_laps(meta, drivers=g61["drivers"], team=g61["team"])


@route("GET", "garage61/laps/*")
def _garage61_lap(srv: DashboardServer, req: Request) -> object:
    lap_id = req.args[0]
    garage61 = _garage61(srv, lap_id)
    lap_time = _float_param(req.query, "lap_time", 1, 3600)
    points = _int_param(req.query, "points", 500, 10, 5000)
    trace = LapTrace.from_lap(garage61.load_lap(lap_id, lap_time))
    return {"lap_time": trace.lap_time, **trace.resample(points)}


@route("GET", "garage61/compare")
def _garage61_compare(srv: DashboardServer, req: Request) -> object:
    garage61 = _garage61(srv, req.query.get("lap", [""])[0])
    sid = _str_param(req.query, "session")
    meta = _session_meta(srv, sid)
    ref = LapTrace.from_lap(garage61.load_lap(
        _str_param(req.query, "lap"), _float_param(req.query, "lap_time", 1, 3600), meta.get("track_length_m")))
    own = srv.store.trace(sid, _int_param(req.query, "b"))
    points = _int_param(req.query, "points", 500, 10, 5000)
    return {"lap_time_a": ref.lap_time, "lap_time_b": own.lap_time, **compare(ref, own, points)}
