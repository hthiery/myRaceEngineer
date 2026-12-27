"""Ansagen zu Incidents, Strafen und Kontakten."""

from __future__ import annotations

import random
from typing import Any

from myraceengineer import penalties
from myraceengineer.callouts.base import PRIO_INCIDENT, PRIO_LAP, Announcer, spoken_name
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.watchers.contact import ContactJudge, Verdict

INCIDENT_RUN_S = 3.0  # s, so lange gehören Punkte zum selben Vorfall
REPORT_WAIT_S = 0.5  # s, so lange auf den Grund von iRacing warten, falls er nach den Punkten kommt
REPORT_AGE_S = 1.0  # s, so alt darf er sein, falls er vor den Punkten kam
# irsdk_IncidentFlags: unteres Byte = Grund, oberes = Strafe (1 = 0x, also ohne Punkte)
_REPORTED = {1: "control", 2: "off", 3: "off", 5: "object", 6: "object", 8: "contact"}
_CAR_CONTACT = (7, 8)  # Berührung und Zusammenstoß mit einem Auto, mit und ohne Punkte
COMMENT_AFTER_S = 2.5  # s nach dem Kontakt: erst das Auto wieder im Griff haben
OWN_TEXT_SHARE = 0.5  # so oft kommt ein eigener Text statt eines eingebauten
COMMENT_UNTIL_S = 8.0  # danach nicht mehr
OFF_TRACK_S = 3.0  # s, so lange nach dem Verlassen der Strecke gilt sie als Grund


def _reported_cause(flags: int) -> str | None:
    """Grund aus der iRacing-Meldung; Berührungen ohne Strafpunkte zählen nicht."""
    return _REPORTED.get(flags & 0xFF) if flags >> 8 != 1 else None


class IncidentCallouts(Announcer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._prev_incidents: int | None = None
        self._incident_rules: dict | None = None  # Grenzen für Strafen, siehe penalties.py
        self._team_extra = 0  # Punkte der Teamkollegen
        self._penalties_said: int | None = None  # so viele Strafen sind schon bekannt
        self._off_track_at: float | None = None  # zuletzt neben der Strecke
        self._report: tuple[float, str] | None = None  # von iRacing gemeldeter Grund, noch nicht angesagt
        self._report_flags = 0  # Meldung im vorigen Messpunkt
        self.contact_comments = "dry"  # Ton der Kommentare nach Kontakten: "dry" oder "strong"
        self.contact_texts: list[str] = []  # eigene Texte, wenn dich jemand getroffen hat
        self._contact_text = ""  # zuletzt gesagter eigener Text
        self.contacts = ContactJudge(self.track_length_m)
        self.last_contact: Verdict | None = None
        self._comment: tuple[float, Verdict] | None = None  # noch nicht gesagt: Zeitpunkt, Urteil
        self._incident_wait: tuple[float, str] | None = None  # Punkte da, Grund noch nicht: Zeit, abgeleiteter Grund
        self._incident_run: tuple[float, int] | None = None  # letzter Vorfall: Zeitpunkt, Punkte

    def _watch_incidents(self, s: TelemetrySample) -> bool:
        """Punkte, Grund und Kontakte auswerten und ansagen. True = in diesem Messpunkt kamen Punkte dazu."""
        if s.incidents is None:
            return False
        if s.off_track:
            self._off_track_at = s.session_time
        flags = s.incident_report or 0
        contact = flags != self._report_flags and flags & 0xFF in _CAR_CONTACT
        if flags != self._report_flags and (reported := _reported_cause(flags)):
            self._report = (s.session_time, reported)
        self._report_flags = flags
        prev_inc, self._prev_incidents = self._prev_incidents, s.incidents
        points = s.incidents - prev_inc if prev_inc is not None else 0
        if points > 0:
            self._incident_wait = (s.session_time, self._incident_cause(s, points))
            contact |= s.incident_report is None and self._incident_wait[1] == "contact"
        self._announce_incident(s)
        self._judge_contact(s, contact)
        return points > 0

    def _announce_incident(self, s: TelemetrySample) -> None:
        """Sagt den gemeldeten Grund an; kommt keiner, den aus den Punkten abgeleiteten."""
        if self._incident_wait is None or s.incidents is None:
            return
        since, cause = self._incident_wait
        waited = s.session_time - since
        if self._report is not None and -REPORT_WAIT_S <= since - self._report[0] <= REPORT_AGE_S:
            cause = self._report[1]
        elif s.incident_report is not None and 0 <= waited < REPORT_WAIT_S:
            return
        else:
            cause = _reported_cause(s.incident_report or 0) or cause
        self._incident_wait = self._report = None
        if "incidents" in self.callouts:
            text = self._t["incident"].format(cause=self._t[f"cause_{cause}"], total=s.incidents,
                                              word=self._incident_word(s.incidents))
            self._say(" ".join(filter(None, [text, self._penalty_text()])), PRIO_INCIDENT, "incident")

    def _incident_cause(self, s: TelemetrySample, points: int) -> str:
        """Vermutlicher Grund, falls iRacing keinen meldet.

        1 = Strecke verlassen, 4 = harter Kontakt mit einem Auto. 2 kann ein Dreher oder eine Berührung
        sein und bleibt offen. Folgt auf einen Vorfall gleich ein schwererer, zählt iRacing nur die
        Differenz dazu, deshalb werden kurz aufeinanderfolgende Punkte zusammengerechnet.
        """
        run = self._incident_run
        if run is not None and 0 <= s.session_time - run[0] <= INCIDENT_RUN_S:
            points += run[1]
        self._incident_run = (s.session_time, points)
        if points == 4:
            return "contact"
        recently_off = self._off_track_at is not None and 0 <= s.session_time - self._off_track_at <= OFF_TRACK_S
        if points == 1 and (recently_off or s.off_track is None):
            return "off"
        return "unknown"

    def _judge_contact(self, s: TelemetrySample, contact: bool) -> None:
        verdict = self.contacts.on_sample(s, contact)
        if verdict is not None:
            self.last_contact = verdict
            print(f"\nKontakt: {verdict.kind or 'unklar'} ({verdict.reason})")  # zum Abgleich der Schwellen
            self._comment = (s.session_time, verdict) if verdict.kind else None
        if self._comment is None:
            return
        waited = s.session_time - self._comment[0]
        if not 0 <= waited <= COMMENT_UNTIL_S:
            self._comment = None
        elif waited >= COMMENT_AFTER_S and not s.off_track:
            verdict, self._comment = self._comment[1], None
            if "contact" in self.callouts:
                self.comment_contact(verdict, self.contact_comments)

    def comment_contact(self, verdict: Verdict, style: str) -> None:
        kind = "again" if verdict.count > 1 and verdict.number else verdict.kind
        text = self._t[f"contact_{kind}_{style}"].format(number=verdict.number)
        if verdict.kind == "hit" and self.contact_texts and random.random() < OWN_TEXT_SHARE:
            own = [x for x in self.contact_texts if x != self._contact_text] or self.contact_texts
            text = self._contact_text = random.choice(own)
            for key, value in (("{nummer}", verdict.number), ("{number}", verdict.number), ("{name}", spoken_name(verdict.name))):
                text = text.replace(key, value)
        self._say(text, PRIO_LAP, "incident", upset=style == "strong")

    def set_incident_rules(self, rules: dict | None, team: int | None = None) -> None:
        """Grenzen (penalties.rules) und Punktestand des Teams; einmal pro Sekunde."""
        own = self._prev_incidents
        self._team_extra = max(0, team - own) if team is not None and own is not None else 0
        if rules != self._incident_rules:
            self._incident_rules = rules
            now = self.incident_status()
            self._penalties_said = now["given"] if now else None  # frühere Strafen nicht nachträglich ansagen

    @property
    def incident_rules(self) -> dict | None:
        return self._incident_rules

    def incident_status(self) -> dict | None:
        """Punktestand gegen die nächste Grenze, siehe penalties.status."""
        if self._prev_incidents is None:
            return None
        return penalties.status(self._prev_incidents + self._team_extra, self._incident_rules)

    def _penalty_text(self) -> str:
        now = self.incident_status()
        if now is None or self._incident_rules is None:
            return ""
        due = now["given"] > (self._penalties_said or 0)
        self._penalties_said = now["given"]
        if now["kind"] == "dq" and now["left"] == 0:
            return self._t["penalty_dq"]
        if due:
            return self._t["penalty_due"].format(what=self._t[f"penalty_{self._incident_rules['kind']}"])
        if now["left"] is None or now["left"] > penalties.WARN_LEFT:
            return ""
        key = "penalty_left_dq" if now["kind"] == "dq" else "penalty_left"
        what = "" if now["kind"] == "dq" else self._t[f"penalty_{now['kind']}"]
        return self._t[key].format(n=now["left"], word=self._incident_word(now["left"]), what=what)
