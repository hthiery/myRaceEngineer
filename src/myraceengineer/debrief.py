"""Zusammenfassung einer aufgezeichneten Session für die Analyse; während der Fahrt macht das callouts/debrief.py."""

from __future__ import annotations

from myraceengineer.analysis import SessionStore
from myraceengineer.conditions import Conditions
from myraceengineer.engineer import RaceEngineer
from myraceengineer.laps import ReferenceLap
from myraceengineer.recorder import is_overwritten, read_session
from myraceengineer.voice.speaker import NullSpeaker


def recorded(store: SessionStore, session_id: str, lang: str, min_corner_loss: float, fair: bool) -> dict | None:
    """Gemessen wird an deiner besten Runde aller Sessions, die zu den Bedingungen passt; None = zu wenige Runden."""
    meta = read_session(store.session_dir(session_id))
    engineer = RaceEngineer(NullSpeaker(), lang=lang, callouts=frozenset(), track_length_m=meta.get("track_length_m"),
                            track=meta.get("track"), track_name=meta.get("track_name"), min_corner_loss=min_corner_loss)
    engineer.configure(fair_reference=fair)
    conditions = Conditions()
    for entry in meta.get("laps", []):
        if entry.get("complete") and not entry.get("pit") and entry.get("lap_time") and not is_overwritten(meta, entry):
            try:
                lap = store.load_lap(session_id, entry["number"])
            except KeyError:
                continue  # die Datei gibt es nicht mehr
            engineer._remember(lap)
            conditions = lap.conditions or conditions
    best = store.fair_best(meta, conditions) if fair else store.personal_best(meta)
    if best is None:
        return None
    view = engineer.debrief_view(ReferenceLap(store.load_lap(best["session"], best["number"])))
    return view and {**view, "reference": {"lap_time": best["lap_time"], "started": best["started"], "same": best["session"] == session_id}}
