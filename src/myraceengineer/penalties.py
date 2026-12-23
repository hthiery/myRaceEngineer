"""Incident-Grenzen: ab wann es eine Strafe oder die Disqualifikation gibt.

iRacing liefert sie in WeekendOptions: IncidentWarningInitialLimit (erste Durchfahrtsstrafe),
IncidentWarningSubsequentLimit (danach alle so viele Punkte wieder eine) und IncidentLimit
(Disqualifikation). Ligen mit eigener Regel geben sie in den Einstellungen vor.
"""

from __future__ import annotations

KINDS = ("drive_through", "stop_go")
WARN_LEFT = 5  # so knapp vor der Grenze wird sie mit angesagt (ein Kontakt zählt 4)


def parse_limit(value) -> int | None:
    """Zahl oder Text aus iRacing; "unlimited", 0 und Fehlendes heißen: keine Grenze."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def rules(raw: dict | None, own: dict) -> dict | None:
    """Geltende Grenzen: eine eigene Vorgabe ersetzt die Strafe von iRacing, nicht die Disqualifikation."""
    raw = raw or {}
    if own["penalty_at"]:
        first, every, kind = own["penalty_at"], own["penalty_every"] or None, own["penalty_kind"]
    else:
        first, every, kind = raw.get("first"), raw.get("every"), "drive_through"
    if not first and not raw.get("dq"):
        return None
    return {"first": first, "every": every, "kind": kind, "dq": raw.get("dq")}


def given(count: int, r: dict) -> int:
    """Wie viele Strafen bei diesem Punktestand schon fällig waren."""
    first, every = r["first"], r["every"]
    if not first or count < first:
        return 0
    return 1 + ((count - first) // every if every else 0)


def status(count: int, r: dict | None) -> dict | None:
    """Punktestand gegen die nächste Grenze; at/left/kind sind None, wenn keine mehr kommt."""
    if r is None:
        return None
    n, at, kind = given(count, r), None, None
    if r["first"] and (n == 0 or r["every"]):
        at, kind = r["first"] + n * (r["every"] or 0), r["kind"]
    if r["dq"] and (at is None or r["dq"] <= at or count >= r["dq"]):
        at, kind = r["dq"], "dq"
    return {"count": count, "given": n, "at": at, "kind": kind, "left": max(0, at - count) if at else None}
