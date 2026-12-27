"""Wer du bist: voller Name und iRacing-ID, aus iRacing übernommen oder von Hand eingetragen.

Eingetragenes wird nie überschrieben, iRacing füllt nur leere Felder.
"""

from __future__ import annotations

from collections.abc import Iterable


def _words(name: str) -> list[str]:
    return [w for w in (w.rstrip("0123456789").casefold() for w in name.split()) if w]  # iRacing nummeriert Namensvettern: "Max Muster2"


def learn(profile: dict, user: dict | None) -> dict:
    """Profil, ergänzt um das in iRacing angemeldete Konto. user: {"id", "name"}, der Name fehlt, solange iRacing ihn nicht nennt."""
    if not user or not user["id"] or profile["iracing_id"] not in (0, user["id"]):
        return profile
    if not profile["iracing_id"] and profile["name"] and user["name"] and _words(profile["name"]) != _words(user["name"]):
        return profile  # ein anderes Konto oder ein Tippfehler: das entscheidet der Fahrer
    return {"name": profile["name"] or user["name"], "iracing_id": user["id"]}


def own_name(names: Iterable[str], settings: dict) -> str:
    """Welcher dieser Namen du bist, "" wenn keiner oder mehrere passen. Ohne vollen Namen genügt die Anrede."""
    unique = {" ".join(n.split()).casefold(): n for n in names if n.strip()}
    name = settings["profile"]["name"]
    if name:
        exact = unique.get(" ".join(name.split()).casefold())
        hits = [exact] if exact else [n for n in unique.values() if _words(n) == _words(name)]
    else:
        called = _words(settings["voice"]["driver"])
        hits = [n for n in unique.values() if called and set(called) <= set(_words(n))]
    return hits[0] if len(hits) == 1 else ""


def in_plan(stints: dict, settings: dict) -> str:
    """Dein Name im Stintplan."""
    return own_name([*stints["drivers"], *(r["driver"] for r in stints["rows"])], settings)
