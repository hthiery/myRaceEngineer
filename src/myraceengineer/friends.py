"""Freundesliste: Fahrer aus iRacing wiedererkennen.

Ein Eintrag ist {"nickname", "iracing_name", "iracing_id", "garage61", "discord", "discord_id", "team", "teams", "callouts"}. Die ID ist eindeutig und bleibt
bei einer Umbenennung gleich; ohne sie (0) zählt der volle Name. Dasselbe gilt für Discord. Hier wird nichts gespeichert und
nichts angesagt; was es über Freunde zu sagen gibt, findet watchers/friendwatch.py.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def driver_id(driver: dict) -> int:
    """iRacing-ID aus der Fahrerliste; 0, wenn es keine gibt (z. B. KI-Fahrer)."""
    value = driver.get("user_id")
    return value if isinstance(value, int) and value > 0 else 0


def find(friends: list[dict], driver: dict) -> dict | None:
    """Der Eintrag zu einem Fahrer der Zeitenliste, oder None."""
    uid, name = driver_id(driver), _key(driver.get("name") or "")
    by_id = next((f for f in friends if uid and f["iracing_id"] == uid), None)
    # Der Name zählt nur, wenn nicht beide IDs bekannt sind: Namensvettern sind keine Freunde
    return by_id or next((f for f in friends if name and _key(f["iracing_name"]) == name and not (uid and f["iracing_id"])), None)


def short_name(friend: dict, name: str = "") -> str:
    """So heißt der Freund in den Ansagen: Rufname, sonst Vorname."""
    words = (friend["nickname"] or friend["iracing_name"] or name).split()
    return friend["nickname"] or (words[0] if words else "")


def call_names(friends: list[dict]) -> dict[str, tuple[str, ...]]:
    """Wie man in der Spracheingabe nach Freunden fragt: Name in den Ansagen -> Rufname und Vorname. Den Vornamen nur, wenn er eindeutig ist."""
    first = [f["iracing_name"].split()[0] for f in friends if f["iracing_name"].split()]
    taken = [_key(n) for n in first] + [_key(f["nickname"]) for f in friends if f["nickname"]]
    names: dict[str, tuple[str, ...]] = {}
    for f in friends:
        if not (short := short_name(f)):
            continue
        own = (f["iracing_name"].split() or [""])[0]
        extra = (own,) if own and _key(own) != _key(short) and taken.count(_key(own)) == 1 else ()
        names[short] = tuple(dict.fromkeys((*names.get(short, ()), short, *extra)))
    return names


def nicknames(friends: list[dict], me: str = "", driver: str = "") -> dict[str, str]:
    """Rufnamen zu vollen Namen, für nickname(); me und driver: der eigene Name und die eigene Anrede."""
    names = {_key(f["iracing_name"]): f["nickname"] for f in friends if f["iracing_name"] and f["nickname"]}
    return names | ({_key(me): driver} if me and driver else {})


def nickname(names: dict[str, str], name: str | None) -> str:
    return names.get(_key(name or ""), "")


def add(friends: list[dict], driver: dict) -> list[dict]:
    """Liste mit diesem Fahrer; wer schon darin steht, bleibt unverändert."""
    if find(friends, driver) is not None:
        return friends
    return [*friends, {"nickname": "", "iracing_name": " ".join((driver.get("name") or "").split()), "iracing_id": driver_id(driver),
                         "garage61": "", "discord": "", "discord_id": "", "team": False, "teams": [], "callouts": True}]


def learn(friends: list[dict], drivers: list[dict]) -> list[dict]:
    """Fehlende IDs und geänderte Namen aus der Session nachtragen, aber nur, wenn es eindeutig ist."""
    result, taken = [], {f["iracing_id"] for f in friends if f["iracing_id"]}
    for f in friends:
        if f["iracing_id"]:
            name = next((" ".join((d.get("name") or "").split()) for d in drivers if driver_id(d) == f["iracing_id"]), "")
            result.append({**f, "iracing_name": name or f["iracing_name"]})
            continue
        ids = {driver_id(d) for d in drivers if _key(d.get("name") or "") == _key(f["iracing_name"])}
        uid = ids.pop() if len(ids) == 1 else 0
        result.append({**f, "iracing_id": 0 if uid in taken else uid})
        taken.add(uid)
    return result


def find_discord(friends: list[dict], uid: str, names: Iterable[str]) -> dict | None:
    """Der Eintrag zu einer Person in Discord; names: Servername, Anzeigename und Benutzername."""
    by_id = next((f for f in friends if uid and f["discord_id"] == uid), None)
    keys = {_key(n) for n in names if n}
    return by_id or next((f for f in friends if f["discord"] and not f["discord_id"] and _key(f["discord"]) in keys), None)


def learn_discord(friends: list[dict], people: dict[str, list[str]]) -> list[dict]:
    """Fehlende Discord-IDs nachtragen, wenn der eingetragene Name eindeutig ist; people: ID -> Namen."""
    result, taken = [], {f["discord_id"] for f in friends if f["discord_id"]}
    for f in friends:
        ids = [uid for uid, names in people.items() if _key(f["discord"]) in {_key(n) for n in names if n}] if f["discord"] else []
        if not f["discord_id"] and len(ids) == 1 and ids[0] not in taken:
            f = {**f, "discord_id": ids[0]}
            taken.add(ids[0])
        result.append(f)
    return result


def slug(name: str) -> str:
    """So steht ein Team im Thema auf dem Broker; wie teamSlug() in app.js."""
    name = name.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        name = name.replace(a, b)
    plain = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9_-]+", "-", plain).strip("-")[:40]
