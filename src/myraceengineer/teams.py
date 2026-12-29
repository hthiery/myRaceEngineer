"""Teams: Jedes hat seinen eigenen Stintplan, genau eines ist aktiv.

Namen und Mitglieder stehen in der Freundesliste (friends.teams und "teams" je Freund). Der Plan des aktiven Teams ist der
Bereich "stints", ihn benutzen Rennen und Team-Verbindung; die der anderen liegen in teams.plans. validate() hält beides
zusammen und leitet aus dem aktiven Team den Namen auf dem Broker ab.
"""

from __future__ import annotations

from myraceengineer import stintfile
from myraceengineer.settings import DEFAULTS, SettingsError, validate


def _named(value: object, what: str) -> dict:
    if not isinstance(value, dict):
        raise SettingsError(f"teams.{what}: Objekt mit Teamnamen erwartet")
    return value


def edit(body: dict, settings: dict) -> dict:
    """Änderungen der Einstellungsseite so umschreiben, dass jedes Team seinen Plan behält; Ergebnis für SettingsStore.update().

    body["teams"], alles freiwillig: "active" = Name; "plans" = {Name: geänderte Werte des Plans}; "was" = {Name: wie das Team
    bisher hieß, None = neu, "" = übernimmt den Plan aus der Zeit ohne Team}. body["stints"] meint das aktive Team.
    """
    if not {"teams", "stints", "friends"} & body.keys():
        return body
    names = validate({"friends": body["friends"]} if "friends" in body else {}, settings)["friends"]["teams"]
    asked, now = _named(body.get("teams", {}), "teams"), settings["teams"]["active"]
    plans, was = {**settings["teams"]["plans"], now: settings["stints"]}, _named(asked.get("was", {}), "was")
    active = asked.get("active", now)
    active = active if active in names else next(iter(names), "")

    def before(name: str) -> dict | None:
        old = was.get(name, name)
        return plans.get(old) if isinstance(old, str) else None

    result = {name: before(name) or DEFAULTS["stints"] for name in names}
    if not now and active and before(active) is None and active not in was:
        result[active] = settings["stints"]  # das erste Team
    if not active:
        result[""] = DEFAULTS["stints"] if now else settings["stints"]
    changes = dict(_named(asked.get("plans", {}), "plans"))
    if "stints" in body:
        changes[active] = body["stints"]
    for name, change in changes.items():
        if name not in result:
            raise SettingsError(f"teams.plans: Das Team {name} gibt es nicht")
        old = result[name]
        new = validate({"stints": {**old, **_named(change, "plans")}}, settings)["stints"]
        if stintfile.differs(old, new):  # von Hand geändert: gilt ab jetzt als neuester
            new |= {"changed": stintfile.stamp(old), "changed_by": ""}
        result[name] = new
    body = {**body, "teams": {"active": active, "plans": {name: plan for name, plan in result.items() if name != active}}}
    body.pop("stints", None)
    if result[active] != settings["stints"]:
        body["stints"] = result[active]
    if now and not active:  # das letzte Team gelöscht: nicht unter seinem Namen verbunden bleiben
        body["team"] = {**_named(body.get("team", {}), "team"), "name": ""}
    return body
