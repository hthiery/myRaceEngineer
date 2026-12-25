"""Renningenieur: entscheidet, was wann angesagt wird, und formuliert es auf Deutsch oder Englisch.

Ansagen:
- Sektoren: an jeder Sektorgrenze Gewinn/Verlust in diesem Sektor, ab dem zweiten auch der
           Gesamtstand ("Sektor 2: 3 Zehntel schneller, insgesamt gleichauf").
- Runde:   Rundenzeit und Abstand zur bisherigen Bestzeit, neue Bestzeit.
- Kurven:  (Coaching) Tipps für die Kurven mit dem größten Zeitverlust gegenüber der Referenz (eigene
           Bestzeit oder Garage61-Runde): später/früher bremsen, mehr Speed am Scheitel,
           früher aufs Gas. Entweder in der nächsten Runde kurz vor der Kurve ("before")
           oder direkt nach der Runde ("after"). Gleich nach einer Kurve mit Tipp folgt das
           Ergebnis: besser oder langsamer als in der vorigen Runde, und ob der Bremspunkt
           gegenüber der Referenz gut, zu früh oder zu spät war. Keine Tipps nach Ausrutschern, in Boxenrunden
           und wenn die laufende Runde schon verloren ist.
"""

from __future__ import annotations

import random
import time
from bisect import bisect_left
from collections import deque

from myraceengineer import penalties
from myraceengineer.discord import sayable_name
from myraceengineer.contact import ContactJudge, Verdict
from myraceengineer.analysis import (
    Corner,
    CornerComparison,
    LapTrace,
    brake_point,
    brake_zones,
    compare_corners,
    corner_exit,
    detect_corners,
)
from myraceengineer.laps import Lap, ReferenceLap, sector_cuts
from myraceengineer.pit import stage as pit_stage
from myraceengineer.telemetry.models import TelemetrySample
from myraceengineer.voice.speaker import Speaker
from myraceengineer.weather import RAIN_MIN, VERDICTS

ALL_CALLOUTS = frozenset({"sectors", "laps", "corners", "fuel", "incidents", "contact", "gaps", "traffic", "pit", "briefing", "weather",
                          "spotter", "flags", "damage", "progress", "discord", "friends", "rejoin", "asetek"})

# Das kommt auch bei Funkstille; Antworten auf Knopfdruck ebenso
QUIET_KINDS = frozenset({"spotter", "flags", "damage", "pit", "rejoin"})

PRIO_DISCORD = 0
PRIO_FRIENDS = 1
MAX_FRIEND_TIMES = 3  # so viele Bestzeiten nennt die Ansage beim Start
PRIO_SECTOR = 1
PRIO_CORNER = 2
PRIO_LAP = 3
PRIO_FUEL = 2
PRIO_INCIDENT = 3
PRIO_GAP = 2
PRIO_CLOSE = 3
PRIO_WEATHER = 3
PRIO_PIT = 4  # vor allem anderen: Tempolimit und Einfahrt dulden keinen Aufschub
PRIO_SPOTTER = 6
PRIO_FLAG = 5
PRIO_DAMAGE = 4
PRIO_PROGRESS = 2
PIT_SOON_TTL_S = 2.5  # danach steht die Ampel schon auf Grün
PRIO_REJOIN = 5  # vor dem Boxenstopp: gleich bist du auf der Strecke
REJOIN_TTL_S = 3.0  # s
SPOTTER_TTL_S = 1.5  # s: älter stimmt die Lage neben dir nicht mehr
RANKING_CLEAR_PCT = 0.06  # Rundenanteil: im Coaching muss bis zum nächsten Tipp so viel Zeit sein
GAP_TREND_MIN = 0.05  # s pro Runde, darunter keine Trendansage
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
FUEL_LOW_LAPS = 2.5  # darunter wird gewarnt

_TEXT = {
    "de": {
        "sector_even": "Sektor {n}: gleichauf.",
        "sector_faster": "Sektor {n}: {amount} schneller.",
        "sector_slower": "Sektor {n}: {amount} langsamer.",
        "sector_total": ", insgesamt {total}.",
        "total_even": "gleichauf",
        "total_same": "{amount}",
        "total_faster": "{amount} schneller",
        "total_slower": "{amount} langsamer",
        "result_better": "Kurve {n}: {amount} besser als vorher{brake}.",
        "result_worse": "Kurve {n}: {amount} langsamer als vorher{brake}.",
        "result_even": "Kurve {n}: so schnell wie vorher{brake}.",
        "result_brake_only": "Kurve {n}{brake}.",
        "brake_good": "Bremspunkt gut",
        "braked_ok": "Richtig gebremst.",
        "braked_much": "Zu viel gebremst, {v} km/h zu langsam.",
        "braked_little": "Zu wenig gebremst, {v} km/h zu schnell.",
        "apex_slow": "Am Scheitel {v} km/h zu langsam.",
        "apex_fast": "Am Scheitel {v} km/h zu schnell.",
        "ask_ok": "Kurve {n}: passt, weiter so.",
        "ask_no_data": "Noch kein Vergleich. Fahr erst eine volle Runde.",
        "ask_no_corner": "Zur nächsten Kurve habe ich noch keinen Vergleich.",
        "ask_mode": "Kurven-Tipps gibt es nur im Coaching.",
        "brake_early": "{m} Meter zu früh gebremst",
        "brake_late": "{m} Meter zu spät gebremst",
        "second_1": "1 Sekunde",
        "lap": "Runde {n}: {time}.",
        "first_lap": "Erste gezeitete Runde.",
        "new_best": "Neue Bestzeit, {amount} schneller.",
        "new_best_even": "Neue Bestzeit.",
        "off_best": "{amount} über Bestzeit.",
        "personal_best": "Persönliche Bestzeit, {amount} schneller als je zuvor!",
        "corner": "Kurve {n}: {amount} verloren.",
        "tip": "Kurve {n}: {tips}.",
        "tip_brake_later": "{m} Meter später bremsen",
        "tip_brake_earlier": "{m} Meter früher bremsen",
        "tip_apex_faster": "{v} km/h mehr am Scheitel",
        "tip_fast_faster": "{v} km/h schneller durch die Kurve",
        "tip_fast_slower": "{v} km/h langsamer durch die Kurve",
        "tip_apex_slower": "am Scheitel {v} km/h weniger",
        "tip_apex_faster_big": "deutlich schneller durch die Kurve",
        "tip_apex_slower_big": "deutlich langsamer durch die Kurve",
        "tip_throttle_earlier": "{m} Meter früher aufs Gas",
        "tip_throttle_earlier_big": "deutlich früher aufs Gas",
        "tenths_1": "1 Zehntel",
        "tenths_n": "{n} Zehntel",
        "under_tenth": "knapp ein Zehntel",
        "seconds": "{s} Sekunden",
        "minute_1": "1 Minute",
        "minutes_n": "{n} Minuten",
        "decimal": ",",
        "join": ", ",
        "ready": "Funk steht. Viel Erfolg.",
        "mode_race": "Rennmodus. Ich halte mich kurz.",
        "fuel_laps": "Sprit für {laps} Runden.",
        "incident": "{cause}, jetzt {total} {word}. Runde zählt nicht.",
        "penalty_left": "Noch {n} {word} bis zur {what}.",
        "penalty_left_dq": "Noch {n} {word}, dann wirst du disqualifiziert.",
        "penalty_due": "Achtung, {what}.",
        "penalty_dq": "Achtung, Grenze erreicht, Disqualifikation.",
        "penalty_drive_through": "Durchfahrtsstrafe",
        "penalty_stop_go": "Stop-and-Go-Strafe",
        "incident_1": "Incident",
        "cause_off": "Strecke verlassen",
        "cause_contact": "Kontakt",
        "contact_hit_dry": "Der ist dir hinten reingefahren. Weiter, Kopf runter.",
        "contact_hit_strong": "Ey! Was macht der denn da? Der knallt dir voll hinten rein!",
        "contact_again_dry": "Schon wieder die {number}. Halt Abstand zu dem.",
        "contact_again_strong": "Schon wieder die {number}! Jetzt reicht's aber! Hat der keine Bremse?",
        "contact_own_dry": "Das war deiner. Mehr Abstand.",
        "contact_own_strong": "Mann, was war das denn? Der war deiner! Das ist ein Auto, kein Bremspunkt!",
        "cause_control": "Kontrolle verloren",
        "cause_object": "Hindernis berührt",
        "cause_unknown": "Strafe",
        "incidents_n": "Incidents",
        "gap_pos": "P{p}.",
        "gap_ahead": "Vorne {name}{gap}",
        "gap_behind": "Hinten {name}{gap}",
        "rank_pos": "P{p} von {n}.",
        "nobody_ahead": "Vor dir ist niemand.",
        "nobody_behind": "Hinter dir ist niemand.",
        "unseen_ahead": "Vor dir sehe ich niemanden.",
        "unseen_behind": "Hinter dir sehe ich niemanden.",
        "quiet_on": "Funkstille.",
        "quiet_off": "Ich bin wieder da.",
        "ask_no_time": "Dazu fehlt mir noch eine Rundenzeit von dir.",
        "rank_ahead": "Vor dir {name}, {amount} schneller.",
        "rank_behind": "Hinter dir {name}, {amount} langsamer.",
        "rank_short_ahead": "Vorne {name}, {amount}.",
        "rank_short_behind": "Hinten {name}, {amount}.",
        "gap_lapped": "{n} Runden",
        "gap_lapped_1": "1 Runde",
        "gap_ahead_closer": "{amount} aufgeholt",
        "gap_ahead_away": "{amount} verloren",
        "gap_behind_away": "{amount} rausgefahren",
        "gap_behind_closer": "kommt {amount} näher",
        "traffic_leader": "Blaue Flagge, der Führende kommt, {gap}.",
        "traffic_lapping": "Blaue Flagge, du wirst überrundet, {gap}.",
        "traffic_faster_class": "Schnellere Klasse von hinten, {gap}.",
        "traffic_lapped": "Überrundeter voraus, {gap}.",
        "traffic_slower_class": "Langsamere Klasse voraus, {gap}.",
        "close_behind_race": "Achtung, hinten dran, {gap}.",
        "close_behind": "Auto direkt hinter dir.",
        "pit_in_ahead": "{name} vor dir fährt an die Box.",
        "pit_in_behind": "{name} hinter dir fährt an die Box.",
        "pit_in_ahead_nn": "Dein Vordermann fährt an die Box.",
        "pit_in_behind_nn": "Dein Hintermann fährt an die Box.",
        "brief_grid": "Startplatz {p} von {n}.",
        "brief_grid_class": "Startplatz {p}, in der Klasse {cp} von {cn}.",
        "brief_fuel": "Getankt {l} Liter",
        "brief_fuel_laps": ", reicht für etwa {laps} Runden",
        "brief_race_laps": "Rennen über {n} Runden.",
        "brief_race_time": "Rennen {m} Minuten, etwa {n} Runden.",
        "brief_race_time_only": "Rennen {m} Minuten.",
        "brief_fuel_ok": "Sprit reicht bis ins Ziel.",
        "brief_fuel_short": "Bis ins Ziel fehlen etwa {l} Liter, Boxenstopp einplanen.",
        "brief_bb": "Bremsbalance {v}",
        "brief_tc": "Traktionskontrolle {v}",
        "brief_abs": "ABS {v}",
        "brief_temps": "Strecke {t} Grad, Luft {a} Grad.",
        "brief_end": "Viel Erfolg!",
        "wetness": ("", "trocken", "fast trocken", "leicht feucht", "leicht nass", "nass", "sehr nass", "extrem nass"),
        "weather_raining": "Es regnet.",
        "weather_ok_dry": "Strecke {state}, Trockenreifen sind die richtige Wahl.",
        "weather_ok_wet": "Strecke {state}, Regenreifen sind die richtige Wahl.",
        "weather_damp": "Strecke {state}, bei den Reifen geht beides.",
        "weather_not_allowed": "Strecke {state}, aber Regenreifen sind noch nicht freigegeben.",
        "weather_wrong_dry": "Achtung, falsche Reifen: Strecke {state}, Regenreifen wären richtig.",
        "weather_wrong_wet": "Achtung, falsche Reifen: Strecke {state}, Trockenreifen wären richtig.",
        "weather_rain_start": "Es fängt an zu regnen.",
        "weather_rain_stop": "Der Regen hat aufgehört.",
        "weather_damp_up": "Die Strecke wird feucht, Regenreifen könnten bald nötig sein.",
        "weather_damp_down": "Die Strecke trocknet ab, Trockenreifen könnten bald schneller sein.",
        "pit_approach": "Boxengasse, Limit {v}.",
        "pit_approach_m": "Boxengasse in {m} Metern, Limit {v}.",
        "pit_entry_mark": "Einfahrt in {m} Metern.",
        "pit_speeding": "Zu schnell! Limit {v}!",
        "pit_limiter_off": "Limiter aus!",
        "pit_limiter_late": "Limiter {late} zu spät ausgeschaltet.",
        "spot_left": "Links!",
        "spot_right": "Rechts!",
        "spot_both": "Drei nebeneinander, du in der Mitte!",
        "spot_left2": "Zwei links!",
        "spot_right2": "Zwei rechts!",
        "spot_clear": "Frei.",
        "spot_clear_left": "Links frei.",
        "spot_clear_right": "Rechts frei.",
        "spot_still_left": "Immer noch links.",
        "spot_still_right": "Immer noch rechts.",
        "spot_still_both": "Immer noch auf beiden Seiten.",
        "flag_green": "Grün, los!",
        "flag_yellow": "Gelbe Flagge, Vorsicht!",
        "flag_clear": "Strecke wieder frei.",
        "flag_yellow_stopped": "Gelbe Flagge! In {m} Metern steht ein Auto.",
        "flag_yellow_slow": "Gelbe Flagge! Langsames Auto in {m} Metern.",
        "flag_yellow_off": "Gelbe Flagge! Auto neben der Strecke in {m} Metern.",
        "flag_hazard": "Gefahrenstelle, {m} Meter.",
        "flag_blue": "Blaue Flagge.",
        "flag_white": "Weiße Flagge, letzte Runde!",
        "flag_checkered": "Zielflagge!",
        "flag_red": "Rote Flagge, Session unterbrochen!",
        "flag_debris": "Achtung, Trümmer auf der Strecke.",
        "flag_black": "Schwarze Flagge! Du musst an die Box.",
        "flag_furled": "Verwarnung! Tempo rausnehmen, bis die Flagge weg ist.",
        "flag_repair": "Reparaturflagge! Du musst an die Box.",
        "flag_dq": "Schwarze Flagge, du bist disqualifiziert.",
        "car_repair": "Schaden am Auto, das muss repariert werden.",
        "car_repair_opt": "Leichter Schaden. In der Box lässt sich das reparieren.",
        "car_water": "Wasser zu heiß{v}! Raus aus dem Windschatten.",
        "car_oil": "Öl zu heiß{v}! Dreh nicht so hoch.",
        "car_oil_pressure": "Öldruck fällt! Der Motor hält nicht mehr lange.",
        "car_fuel_pressure": "Benzindruck fällt, der Tank ist fast leer.",
        "degrees": ", {n} Grad",
        "prog_minutes": "Noch {n} Minuten.",
        "prog_minutes_1": "Noch eine Minute.",
        "prog_laps": "Noch {n} Runden.",
        "prog_laps_1": "Letzte Runde.",
        "as_mismatch": "Für die Wheelbase wurde das falsche Setting für das Fahrzeug geladen. Bitte anpassen.",
        "as_needed": "Für dieses Auto brauchst du am Lenkrad das Preset {preset}.",
        "dc_joined": "{names} ist im Sprachkanal.",
        "dc_joined_n": "{names} sind im Sprachkanal.",
        "dc_left": "{names} hat den Sprachkanal verlassen.",
        "dc_left_n": "{names} haben den Sprachkanal verlassen.",
        "dc_and": " und ",
        "dc_someone": "Jemand",
        "fr_best": "Bestzeit mit diesem Auto von {name}: {time}.",
        "fr_best_n": "Bestzeiten deiner Freunde mit diesem Auto:",
        "own_best": "Deine Bestzeit mit diesem Auto: {time}.", "own_best_too": "Deine Bestzeit: {time}.",
        "fr_here": "{names} ist in der Session.",
        "fr_here_n": "{names} sind in der Session.",
        "fr_lap": "{name} fährt {time}.",
        "fr_lap_best": "{name} fährt {time}, neue Bestzeit.",
        "fr_position": "Platz {p}.",
        "fr_ahead": "{gap} vor dir.",
        "fr_behind": "{gap} hinter dir.",
        "fr_laps_ahead": "Mindestens eine Runde vor dir.",
        "fr_laps_behind": "Mindestens eine Runde hinter dir.",
        "fr_pit_in": "{name} ist an der Box.",
        "fr_pit_out": "{name} ist wieder aus der Box.",
        "fr_off": "{name} ist neben der Strecke.",
        "fr_gone": "{name} ist nicht mehr auf der Strecke.",
        "fr_back": "{name} ist wieder auf der Strecke.",
        "fr_up": "{name} ist jetzt auf Platz {p}.",
        "fr_down": "{name} fällt auf Platz {p} zurück.",
        "prog_half": "Halbzeit.",
        "prog_gained": "Platz gewonnen, jetzt P{p}.",
        "prog_gained_n": "{n} Plätze gewonnen, jetzt P{p}.",
        "prog_lost": "Platz verloren, jetzt P{p}.",
        "prog_lost_n": "{n} Plätze verloren, jetzt P{p}.",
        "sum_finish": "Ziel!",
        "sum_position": "Du bist P{p}.",
        "sum_gained": "{n} Plätze gewonnen.",
        "sum_gained_1": "Einen Platz gewonnen.",
        "sum_lost": "{n} Plätze verloren.",
        "sum_lost_1": "Einen Platz verloren.",
        "sum_held": "Startplatz gehalten.",
        "sum_best": "Beste Runde {time}.",
        "sum_clean": "Ohne Incident, saubere Arbeit!",
        "sum_incidents": "{n} {word}.",
        "pit_window": "Boxenfenster offen. Ab jetzt reicht ein Stopp bis ins Ziel.",
        "pit_next": "Nächste Runde Box.",
        "pit_box": "Box diese Runde.",
        "pit_box_again": "Jetzt rein in die Box!",
        "pit_box_again_m": "Jetzt rein in die Box! Noch {m} Meter.",
        "pit_litres": "{l} Liter tanken.",
        "pit_full": "Volltanken.",
        "pit_rejoin": "Danach etwa P{p}.",
        "pit_repair": "Reparatur, {n} Sekunden.",
        "pit_repair_opt": "Freiwillige Reparatur, {n} Sekunden.",
        "pit_stall": "Noch {m} Meter bis zu deinem Platz.",
        "pit_stall_mark": "{m} Meter.",
        "pit_service": "Noch etwa {n} Sekunden.",
        "pit_soon": "Gleich fertig.",
        "pit_soon_optional": "Gleich kannst du los, nur die freiwillige Reparatur läuft noch.",
        "pit_go": "Fertig, los!",
        "pit_position": "Du bist auf P{p}.",
        "rejoin_clear": "Ausfahrt frei.",
        "rejoin_clear_again": "Jetzt frei.",
        "rejoin_car": "Achtung, Auto kommt, {gap}.",
        "rejoin_beside": "Achtung, Auto direkt neben der Ausfahrt!",
        "rejoin_rival": "{name}, hinter dir platziert.",
        "rejoin_rival_p": "{name}, hinter dir platziert, P{p}.",
        "rejoin_lapping": "Überrundet dich, vorbeilassen.",
        "rejoin_lapped": "Ist überrundet, nicht dein Gegner.",
        "rejoin_class": "Schnellere Klasse, nicht dein Gegner.",
        "rejoin_class_slow": "Langsamere Klasse, nicht dein Gegner.",
        "rejoin_more_1": "Dahinter noch eins.",
        "rejoin_more": "Dahinter noch {n}.",
        "fuel_ok": "Reicht bis ins Ziel.",
        "fuel_short": "Bis ins Ziel fehlen {l} Liter.",
        "fuel_low": "Achtung, Sprit nur noch für {laps} Runden.",
        "mode_training": "Trainingsmodus. Ich sage dir deine Zeiten.",
        "mode_qualifying": "Qualifying. Jetzt zählt die eine schnelle Runde.",
        "mode_coaching": "Coaching. Ich vergleiche dich mit der Referenz, Tipps kommen nach der nächsten vollen Runde.",
    },
    "en": {
        "sector_even": "Sector {n}: even.",
        "sector_faster": "Sector {n}: {amount} faster.",
        "sector_slower": "Sector {n}: {amount} slower.",
        "sector_total": ", {total} overall.",
        "total_even": "even",
        "total_same": "{amount}",
        "total_faster": "{amount} faster",
        "total_slower": "{amount} slower",
        "result_better": "Turn {n}: {amount} better than before{brake}.",
        "result_worse": "Turn {n}: {amount} slower than before{brake}.",
        "result_even": "Turn {n}: same as before{brake}.",
        "result_brake_only": "Turn {n}{brake}.",
        "brake_good": "good brake point",
        "braked_ok": "Braking was right.",
        "braked_much": "Too much brake, {v} km/h too slow.",
        "braked_little": "Not enough brake, {v} km/h too fast.",
        "apex_slow": "{v} km/h too slow at the apex.",
        "apex_fast": "{v} km/h too fast at the apex.",
        "ask_ok": "Turn {n}: fine, keep going.",
        "ask_no_data": "Nothing to compare yet. Drive a full lap first.",
        "ask_no_corner": "I have no comparison for the next corner yet.",
        "ask_mode": "Corner tips are only available in coaching.",
        "brake_early": "braked {m} metres too early",
        "brake_late": "braked {m} metres too late",
        "second_1": "1 second",
        "lap": "Lap {n}: {time}.",
        "first_lap": "First timed lap.",
        "new_best": "New best lap, {amount} faster.",
        "new_best_even": "New best lap.",
        "off_best": "{amount} off your best.",
        "personal_best": "Personal best, {amount} faster than ever before!",
        "corner": "Turn {n}: {amount} lost.",
        "tip": "Turn {n}: {tips}.",
        "tip_brake_later": "brake {m} metres later",
        "tip_brake_earlier": "brake {m} metres earlier",
        "tip_apex_faster": "{v} km/h more at the apex",
        "tip_fast_faster": "carry {v} km/h more through the corner",
        "tip_fast_slower": "{v} km/h less through the corner",
        "tip_apex_slower": "{v} km/h less at the apex",
        "tip_apex_faster_big": "much faster through the corner",
        "tip_apex_slower_big": "much slower through the corner",
        "tip_throttle_earlier": "back on throttle {m} metres earlier",
        "tip_throttle_earlier_big": "back on throttle much earlier",
        "tenths_1": "1 tenth",
        "tenths_n": "{n} tenths",
        "under_tenth": "just under a tenth",
        "seconds": "{s} seconds",
        "minute_1": "1 minute",
        "minutes_n": "{n} minutes",
        "decimal": ".",
        "join": ", ",
        "ready": "Radio check. Good luck out there.",
        "mode_race": "Race mode. I'll keep it short.",
        "fuel_laps": "Fuel for {laps} laps.",
        "incident": "{cause}, now {total} {word}. Lap won't count.",
        "penalty_left": "{n} more {word} until a {what}.",
        "penalty_left_dq": "{n} more {word} and you are disqualified.",
        "penalty_due": "Attention, {what}.",
        "penalty_dq": "Attention, limit reached, disqualification.",
        "penalty_drive_through": "drive-through penalty",
        "penalty_stop_go": "stop-and-go penalty",
        "incident_1": "incident",
        "cause_off": "Off track",
        "cause_contact": "Contact",
        "contact_hit_dry": "They ran into the back of you. Head down, keep going.",
        "contact_hit_strong": "Oi! What are they doing? They just slammed into the back of you!",
        "contact_again_dry": "Car {number} again. Give them some room.",
        "contact_again_strong": "Car {number} again! That's enough now! Have they got no brakes?",
        "contact_own_dry": "That one was yours. Leave more room.",
        "contact_own_strong": "Come on, what was that? That one was yours! That's a car, not a braking marker!",
        "cause_control": "Lost control",
        "cause_object": "Hit an obstacle",
        "cause_unknown": "Penalty",
        "incidents_n": "incidents",
        "gap_pos": "P{p}.",
        "gap_ahead": "Ahead {name}{gap}",
        "gap_behind": "Behind {name}{gap}",
        "rank_pos": "P{p} of {n}.",
        "nobody_ahead": "Nobody ahead of you.",
        "nobody_behind": "Nobody behind you.",
        "unseen_ahead": "I can't see anyone ahead.",
        "unseen_behind": "I can't see anyone behind.",
        "quiet_on": "Radio silence.",
        "quiet_off": "I'm back.",
        "ask_no_time": "I need a lap time from you first.",
        "rank_ahead": "Ahead of you {name}, {amount} faster.",
        "rank_behind": "Behind you {name}, {amount} slower.",
        "rank_short_ahead": "Ahead {name}, {amount}.",
        "rank_short_behind": "Behind {name}, {amount}.",
        "gap_lapped": "{n} laps",
        "gap_lapped_1": "1 lap",
        "gap_ahead_closer": "gained {amount}",
        "gap_ahead_away": "lost {amount}",
        "gap_behind_away": "pulled {amount}",
        "gap_behind_closer": "closing by {amount}",
        "traffic_leader": "Blue flag, the leader is coming, {gap}.",
        "traffic_lapping": "Blue flag, you are being lapped, {gap}.",
        "traffic_faster_class": "Faster class from behind, {gap}.",
        "traffic_lapped": "Lapped car ahead, {gap}.",
        "traffic_slower_class": "Slower class ahead, {gap}.",
        "close_behind_race": "Heads up, car right behind, {gap}.",
        "close_behind": "Car right behind you.",
        "pit_in_ahead": "{name} ahead of you is pitting.",
        "pit_in_behind": "{name} behind you is pitting.",
        "pit_in_ahead_nn": "The car ahead of you is pitting.",
        "pit_in_behind_nn": "The car behind you is pitting.",
        "brief_grid": "Starting P{p} of {n}.",
        "brief_grid_class": "Starting P{p}, P{cp} of {cn} in class.",
        "brief_fuel": "Fuel on board {l} litres",
        "brief_fuel_laps": ", good for about {laps} laps",
        "brief_race_laps": "Race distance {n} laps.",
        "brief_race_time": "Race {m} minutes, about {n} laps.",
        "brief_race_time_only": "Race {m} minutes.",
        "brief_fuel_ok": "Fuel is enough to the finish.",
        "brief_fuel_short": "About {l} litres short to the finish, plan a pit stop.",
        "brief_bb": "Brake bias {v}",
        "brief_tc": "traction control {v}",
        "brief_abs": "ABS {v}",
        "brief_temps": "Track {t} degrees, air {a} degrees.",
        "brief_end": "Good luck!",
        "wetness": ("", "dry", "mostly dry", "slightly damp", "lightly wet", "wet", "very wet", "extremely wet"),
        "weather_raining": "It is raining.",
        "weather_ok_dry": "Track is {state}, dry tyres are the right choice.",
        "weather_ok_wet": "Track is {state}, wet tyres are the right choice.",
        "weather_damp": "Track is {state}, either tyre can work.",
        "weather_not_allowed": "Track is {state}, but wet tyres are not allowed yet.",
        "weather_wrong_dry": "Warning, wrong tyres: track is {state}, wet tyres would be right.",
        "weather_wrong_wet": "Warning, wrong tyres: track is {state}, dry tyres would be right.",
        "weather_rain_start": "It is starting to rain.",
        "weather_rain_stop": "The rain has stopped.",
        "weather_damp_up": "The track is getting damp, wet tyres may be needed soon.",
        "weather_damp_down": "The track is drying, dry tyres may soon be faster.",
        "pit_approach": "Pit lane, limit {v}.",
        "pit_approach_m": "Pit lane in {m} metres, limit {v}.",
        "pit_entry_mark": "Pit entry in {m} metres.",
        "pit_speeding": "Too fast! Limit {v}!",
        "pit_limiter_off": "Limiter off!",
        "pit_limiter_late": "Limiter off {late} late.",
        "spot_left": "Car left!",
        "spot_right": "Car right!",
        "spot_both": "Three wide, you're in the middle!",
        "spot_left2": "Two cars left!",
        "spot_right2": "Two cars right!",
        "spot_clear": "Clear.",
        "spot_clear_left": "Clear left.",
        "spot_clear_right": "Clear right.",
        "spot_still_left": "Still there, left.",
        "spot_still_right": "Still there, right.",
        "spot_still_both": "Still there on both sides.",
        "flag_green": "Green, go go go!",
        "flag_yellow": "Yellow flag, careful!",
        "flag_clear": "Track is clear again.",
        "flag_yellow_stopped": "Yellow flag! Stopped car in {m} metres.",
        "flag_yellow_slow": "Yellow flag! Slow car in {m} metres.",
        "flag_yellow_off": "Yellow flag! Car off track in {m} metres.",
        "flag_hazard": "Hazard, {m} metres.",
        "flag_blue": "Blue flag.",
        "flag_white": "White flag, last lap!",
        "flag_checkered": "Checkered flag!",
        "flag_red": "Red flag, session stopped!",
        "flag_debris": "Careful, debris on track.",
        "flag_black": "Black flag! You have to pit.",
        "flag_furled": "Warning! Slow down until the flag is gone.",
        "flag_repair": "Repair flag! You have to pit.",
        "flag_dq": "Black flag, you are disqualified.",
        "car_repair": "Damage to the car, it needs repairs.",
        "car_repair_opt": "Light damage. It can be repaired in the pits.",
        "car_water": "Water too hot{v}! Get out of the slipstream.",
        "car_oil": "Oil too hot{v}! Keep the revs down.",
        "car_oil_pressure": "Oil pressure is dropping! The engine won't last.",
        "car_fuel_pressure": "Fuel pressure is dropping, the tank is nearly empty.",
        "degrees": ", {n} degrees",
        "prog_minutes": "{n} minutes to go.",
        "prog_minutes_1": "One minute to go.",
        "prog_laps": "{n} laps to go.",
        "prog_laps_1": "Last lap.",
        "as_mismatch": "The wrong setting for this car is loaded on the wheelbase. Please change it.",
        "as_needed": "This car needs the wheel preset {preset}.",
        "dc_joined": "{names} joined the voice channel.",
        "dc_joined_n": "{names} joined the voice channel.",
        "dc_left": "{names} left the voice channel.",
        "dc_left_n": "{names} left the voice channel.",
        "dc_and": " and ",
        "dc_someone": "Someone",
        "fr_best": "Best lap in this car by {name}: {time}.",
        "fr_best_n": "Your friends' best laps in this car:",
        "own_best": "Your best lap in this car: {time}.", "own_best_too": "Your best lap: {time}.",
        "fr_here": "{names} is in the session.",
        "fr_here_n": "{names} are in the session.",
        "fr_lap": "{name} did a {time}.",
        "fr_lap_best": "{name} did a {time}, a new personal best.",
        "fr_position": "P{p}.",
        "fr_ahead": "{gap} ahead of you.",
        "fr_behind": "{gap} behind you.",
        "fr_laps_ahead": "At least a lap ahead of you.",
        "fr_laps_behind": "At least a lap behind you.",
        "fr_pit_in": "{name} is in the pits.",
        "fr_pit_out": "{name} is out of the pits.",
        "fr_off": "{name} is off the track.",
        "fr_gone": "{name} is no longer on track.",
        "fr_back": "{name} is back on track.",
        "fr_up": "{name} is up to P{p}.",
        "fr_down": "{name} drops to P{p}.",
        "prog_half": "Halfway.",
        "prog_gained": "Position gained, now P{p}.",
        "prog_gained_n": "{n} positions gained, now P{p}.",
        "prog_lost": "Position lost, now P{p}.",
        "prog_lost_n": "{n} positions lost, now P{p}.",
        "sum_finish": "That's the finish!",
        "sum_position": "You are P{p}.",
        "sum_gained": "{n} positions gained.",
        "sum_gained_1": "One position gained.",
        "sum_lost": "{n} positions lost.",
        "sum_lost_1": "One position lost.",
        "sum_held": "Grid position held.",
        "sum_best": "Best lap {time}.",
        "sum_clean": "No incidents, clean drive!",
        "sum_incidents": "{n} {word}.",
        "pit_window": "Pit window open. One stop gets you to the finish from here.",
        "pit_next": "Box next lap.",
        "pit_box": "Box this lap.",
        "pit_box_again": "Box now, box now!",
        "pit_box_again_m": "Box now, box now! {m} metres to go.",
        "pit_litres": "Take {l} litres.",
        "pit_full": "Fill it up.",
        "pit_rejoin": "You should come out around P{p}.",
        "pit_repair": "Repairs, {n} seconds.",
        "pit_repair_opt": "Optional repairs, {n} seconds.",
        "pit_stall": "{m} metres to your stall.",
        "pit_stall_mark": "{m} metres.",
        "pit_service": "About {n} seconds to go.",
        "pit_soon": "Almost done.",
        "pit_soon_optional": "You can go in a moment, only optional repairs are left.",
        "pit_go": "Done, go go go!",
        "pit_position": "You are P{p}.",
        "rejoin_clear": "Pit exit clear.",
        "rejoin_clear_again": "Clear now.",
        "rejoin_car": "Careful, car coming, {gap}.",
        "rejoin_beside": "Careful, car right at the pit exit!",
        "rejoin_rival": "{name}, placed behind you.",
        "rejoin_rival_p": "{name}, placed behind you, P{p}.",
        "rejoin_lapping": "Lapping you, let it through.",
        "rejoin_lapped": "A lap down, not your rival.",
        "rejoin_class": "Faster class, not your rival.",
        "rejoin_class_slow": "Slower class, not your rival.",
        "rejoin_more_1": "One more behind it.",
        "rejoin_more": "{n} more behind it.",
        "fuel_ok": "Enough to the finish.",
        "fuel_short": "{l} litres short to the finish.",
        "fuel_low": "Warning, fuel for {laps} laps only.",
        "mode_training": "Practice mode. I'll give you your times.",
        "mode_qualifying": "Qualifying mode. It is all about that one fast lap.",
        "mode_coaching": "Coaching. I'll compare you with the reference, tips follow after your next full lap.",
    },
}

# Andere Formulierungen, damit es nicht immer gleich klingt; gleiche Platzhalter wie in _TEXT.
# Kurven-Tipps und Briefing bleiben fest: Tipps muss man vor der Kurve sofort verstehen.
_VARIANTS = {
    "de": {
        "sector_even": ["Sektor {n}: gleich schnell.", "Sektor {n}: keine Veränderung.", "Sektor {n}: auf Kurs."],
        "sector_faster": ["Sektor {n}: {amount} gutgemacht.", "Gut, Sektor {n}: {amount} schneller.",
                          "Sektor {n}: {amount} gewonnen.", "Schöner Sektor {n}: {amount} schneller."],
        "sector_slower": ["Sektor {n}: {amount} liegen gelassen.", "Sektor {n}: {amount} verloren.",
                          "Sektor {n} kostet {amount}."],
        "result_better": ["Gut, Kurve {n}: {amount} besser{brake}.", "Kurve {n}: {amount} gewonnen{brake}.",
                          "Sauber, Kurve {n}: {amount} schneller{brake}.", "Das war besser, Kurve {n}: {amount} gewonnen{brake}."],
        "result_worse": ["Kurve {n}: {amount} verloren{brake}.", "Kurve {n} war langsamer: {amount}{brake}."],
        "result_even": ["Kurve {n}: unverändert{brake}.", "Kurve {n}: gleich schnell{brake}."],
        "ask_ok": ["Kurve {n}: sieht gut aus.", "Kurve {n}: genau so weiter.", "Kurve {n}: da passt alles."],
        "braked_ok": ["Gut gebremst.", "Bremsung passt.", "Genau richtig gebremst."],
        "lap": ["{time} in Runde {n}.", "Runde {n} mit {time}."],
        "first_lap": ["Das ist die erste gezeitete Runde.", "Die erste Zeit steht."],
        "new_best": ["Stark, neue Bestzeit, {amount} schneller.", "Schnellste Runde bisher, {amount} schneller.",
                     "Sehr gut, {amount} unter deiner alten Bestzeit.", "Das ist deine neue Bestzeit, {amount} besser."],
        "new_best_even": ["Schnellste Runde bisher.", "Ganz knapp eine neue Bestzeit."],
        "off_best": ["{amount} hinter deiner Bestzeit.", "Zur Bestzeit fehlen {amount}.", "{amount} langsamer als deine Bestzeit."],
        "personal_best": ["Klasse, persönliche Bestzeit, {amount} schneller als je zuvor.",
                          "So schnell warst du hier noch nie, {amount} besser."],
        "incident": ["{cause}, jetzt {total} {word}. Die Runde zählt nicht."],
        "contact_hit_dry": ["Er hat dich getroffen, nicht umgekehrt. Weiter geht's.",
            "Das war seine Schuld, nicht deine. Weiterfahren."],
        "contact_hit_strong": ["Verdammt noch mal! Hat der keine Augen im Kopf?",
            "Das gibt's doch nicht! Hat der seinen Führerschein im Lotto gewonnen?",
            "Sag mal, geht's noch? Der räumt dich einfach ab!",
            "Was soll der Mist? Bremsen ist da vorne, nicht in deinem Heck!",
            "Ich glaub, ich spinne! Der fährt dir einfach hinten rein! Unfassbar!"],
        "contact_again_dry": ["Die {number} zum zweiten Mal. Lass den lieber ziehen."],
        "contact_again_strong": ["Nein! Nicht schon wieder die {number}! Ist das hier Autoscooter?"],
        "contact_own_dry": ["Du bist aufgefahren. Etwas früher bremsen."],
        "contact_own_strong": ["Hey! Bremsen, nicht schieben! Der geht auf dich!"],
        "gap_pos": ["Position {p}.", "Du bist P{p}."],
        "rank_pos": ["Position {p} von {n}.", "Du bist P{p} von {n}."],
        "rank_ahead": ["{name} ist vor dir, {amount} schneller.", "Auf {name} vor dir fehlen {amount}."],
        "rank_behind": ["{name} ist hinter dir, {amount} langsamer.", "Dahinter {name}, {amount} langsamer."],
        "close_behind": ["Achtung, direkt hinter dir.", "Hinten dicht dran."],
        "pit_in_ahead": ["Vordermann {name} geht an die Box.", "{name} vor dir biegt in die Box ab."],
        "pit_in_behind": ["Hintermann {name} geht an die Box.", "{name} hinter dir biegt in die Box ab."],
        "close_behind_race": ["Dicht hinter dir, {gap}.", "Druck von hinten, {gap}."],
        "fuel_laps": ["Sprit reicht für {laps} Runden.", "Im Tank sind noch {laps} Runden."],
        "fuel_low": ["Sprit wird knapp, nur noch {laps} Runden."],
        "ready": ["Funkcheck. Ich bin bereit, viel Erfolg.", "Funk ist an. Gute Fahrt.", "Funk steht. Dann mal los."],
    },
    "en": {
        "sector_even": ["Sector {n}: same pace.", "Sector {n}: no change.", "Sector {n}: on target."],
        "sector_faster": ["Sector {n}: gained {amount}.", "Good, sector {n}: {amount} faster.",
                          "Sector {n}: {amount} up.", "Nice sector {n}: {amount} faster."],
        "sector_slower": ["Sector {n}: lost {amount}.", "Sector {n}: {amount} down.", "Sector {n} cost you {amount}."],
        "result_better": ["Good, turn {n}: {amount} better{brake}.", "Turn {n}: gained {amount}{brake}.",
                          "Clean, turn {n}: {amount} faster{brake}.", "That was better, turn {n}: gained {amount}{brake}."],
        "result_worse": ["Turn {n}: lost {amount}{brake}.", "Turn {n} was slower: {amount}{brake}."],
        "result_even": ["Turn {n}: no change{brake}.", "Turn {n}: same pace{brake}."],
        "ask_ok": ["Turn {n}: looking good.", "Turn {n}: keep doing that.", "Turn {n}: nothing to fix there."],
        "braked_ok": ["Good braking.", "Braking spot on.", "That braking was right."],
        "lap": ["{time} on lap {n}.", "Lap {n} in {time}."],
        "first_lap": ["That's your first timed lap.", "First time on the board."],
        "new_best": ["Great, new best lap, {amount} faster.", "Fastest lap so far, {amount} faster.",
                     "Very good, {amount} under your old best.", "That's your new best, {amount} better."],
        "new_best_even": ["Fastest lap so far.", "New best lap, just about."],
        "off_best": ["{amount} slower than your best.", "Your best is {amount} faster.", "{amount} away from your best."],
        "personal_best": ["Brilliant, personal best, {amount} faster than ever before.",
                          "You've never been this quick here, {amount} better."],
        "incident": ["{cause}, now {total} {word}. That lap won't count."],
        "contact_hit_dry": ["They hit you, not the other way round. Carry on.",
            "That was their fault, not yours. Keep going."],
        "contact_hit_strong": ["Bloody hell! Are they driving with their eyes shut?",
            "Unbelievable! Did they win their licence in a raffle?",
            "Are you kidding me? They just took you out!",
            "What was that? The brakes are in their car, not on your bumper!",
            "I don't believe it! Straight into the back of you! Ridiculous!"],
        "contact_again_dry": ["That's car {number} for the second time. Better let them go."],
        "contact_again_strong": ["No! Not car {number} again! Are these bumper cars?"],
        "contact_own_dry": ["You ran into them. Brake a little earlier."],
        "contact_own_strong": ["Hey! Brake, don't push! That one's on you!"],
        "gap_pos": ["Position {p}.", "You're P{p}."],
        "rank_pos": ["Position {p} of {n}.", "You're P{p} of {n}."],
        "rank_ahead": ["{name} is ahead of you, {amount} faster.", "Next ahead is {name}, {amount} faster."],
        "rank_behind": ["{name} is behind you, {amount} slower.", "Next behind is {name}, {amount} slower."],
        "close_behind": ["Heads up, car right behind.", "Car close behind."],
        "pit_in_ahead": ["{name}, the car ahead, is pitting.", "{name} ahead is heading for the pits."],
        "pit_in_behind": ["{name}, the car behind, is pitting.", "{name} behind is heading for the pits."],
        "close_behind_race": ["Car close behind, {gap}.", "Pressure from behind, {gap}."],
        "fuel_laps": ["Fuel is good for {laps} laps.", "{laps} laps of fuel left."],
        "fuel_low": ["Fuel is getting low, only {laps} laps left."],
        "ready": ["Radio check. Ready when you are.", "Radio is up. Have a good one.", "Radio check. Let's go."],
    },
}


class _Phrases(dict):
    """Texte einer Sprache; mit varied wechseln die Formulierungen, nie zweimal hintereinander dieselbe."""

    def __init__(self, lang: str, varied: bool) -> None:
        super().__init__(_TEXT[lang])
        self._variants = _VARIANTS[lang] if varied else {}
        self._last: dict[str, str] = {}

    def plain(self, key: str) -> str:
        """Grundform, zum Einbauen in einen anderen Satz."""
        return super().__getitem__(key)

    def __getitem__(self, key: str) -> str:
        text = super().__getitem__(key)
        if key in self._variants:
            choices = [v for v in (text, *self._variants[key]) if v != self._last.get(key)]
            text = self._last[key] = random.choice(choices)
        return text


# Schwellen: darunter wird nichts angesagt bzw. ein Detail weggelassen
EVEN_THRESHOLD = 0.05  # s
MIN_CORNER_LOSS = 0.1  # s
MIN_APEX_DIFF = 2.0  # km/h
MIN_BRAKE_DIFF = 5.0  # m
MIN_THROTTLE_DIFF = 10.0  # m
MAX_BRAKE_DIFF = 60.0  # m, darüber ist der Bremspunkt falsch erkannt (z. B. kurz angetippt)
MAX_TIP_PARTS = 2  # mehr kann man sich vor einer Kurve nicht merken
MISTAKE_LOSS = 1.0  # s in einer Kurve gegenüber der eigenen Bestzeit: Fehler, keine Fahrtechnik
BOTCHED_LAP = 1.05  # ab 5 % über der eigenen Bestzeit ist die Runde kein Maßstab
BOTCHED_LAP_REF = 1.1  # dasselbe gegenüber einer fremden Referenz, solange es keine eigene Bestzeit gibt
BIG_APEX_DIFF = 20.0  # km/h, darüber ist die genaue Zahl kein brauchbares Ziel für die nächste Runde
BIG_THROTTLE_DIFF = 60.0  # m, ebenso
VERDICT_AFTER_APEX_S = 1.0  # s nach dem Scheitel kommt das Urteil über die Bremsung frühestens
VERDICT_MIN_DIFF = 4.0  # km/h am Scheitel, darunter war die Bremsung richtig
VERDICT_MAX_DIFF = 35.0
CUE_REARM_S = 5.0  # s vor dem Bremspunkt wird das Bremssignal vorbereitet
CUE_BRAKING = 0.1  # wer schon bremst, braucht kein Signal mehr
CUE_MIN_SPEED = 0.75  # deutlich langsamer als die Referenz: ihr Bremspunkt passt nicht
LOST_LAP_DELTA = 5.0  # s, ab diesem Rückstand ist die laufende Runde verloren: Ruhe im Funk
ASK_LEAD_S = 1.0  # Abfrage: ist der Bremspunkt näher, geht es schon um die Kurve danach
RESULT_AFTER_APEX_S = 3.0  # s nach dem Scheitel kommt das Ergebnis zu einer Kurve mit Tipp
MAX_REPEATS = 2  # so viele Runden hintereinander derselbe Kurven-Tipp, dann eine Runde Pause
# Ein Tipp soll etwa eine Sekunde vor dem Bremspunkt der Referenz fertig gesprochen sein
SPEECH_CHARS_PER_S = 10.0  # gemessen mit der Windows-Stimme bei Sprechtempo 1
TIP_MARGIN_S = 1.5
TIP_LEAD_MAX_S = 12.0
CORNER_TIMINGS = ("before", "after")


def _num(value: float, decimals: int, lang: str) -> str:
    text = f"{value:.{decimals}f}"
    return text.replace(".", _TEXT[lang]["decimal"])


def speak_amount(seconds: float, lang: str) -> str:
    """Zeitabstand sprechbar: '3 Zehntel', '1,4 Sekunden'."""
    t = _TEXT[lang]
    s = abs(seconds)
    if s < 0.05:
        return t["under_tenth"]
    tenths = round(s * 10)
    if tenths < 10:
        return t["tenths_1"] if tenths == 1 else t["tenths_n"].format(n=tenths)
    if tenths == 10:
        return t["second_1"]
    return t["seconds"].format(s=_num(s, 0 if tenths % 10 == 0 else 1, lang))


def _round5(meters: float) -> int:
    """Meter auf 5 gerundet – genauer kann man beim Fahren nicht zielen."""
    return max(5, 5 * round(abs(meters) / 5))


def _tip_trigger(ref: LapTrace, start_pct: float, text: str, chars_per_s: float = SPEECH_CHARS_PER_S) -> float:
    """Rundenanteil, an dem der Tipp beginnen muss, um vor start_pct fertig gesprochen zu sein."""
    lead = min(TIP_LEAD_MAX_S, len(text) / chars_per_s + TIP_MARGIN_S)
    at = (ref.time_at(start_pct) - lead) % ref.lap_time  # negativ: noch vor der Ziellinie
    i = bisect_left(ref.time, at)
    return ref.pct[min(i, len(ref.pct) - 1)]


def speak_lap_time(seconds: float, lang: str) -> str:
    """Rundenzeit sprechbar: '1 Minute 28,3' / '1 minute 28.3'."""
    t = _TEXT[lang]
    tenths = round(seconds * 10)
    minutes, rest = divmod(tenths, 600)
    sec = _num(rest / 10, 1, lang)
    if minutes == 0:
        return t["seconds"].format(s=sec)
    head = t["minute_1"] if minutes == 1 else t["minutes_n"].format(n=minutes)
    return f"{head} {sec}"


def spoken_name(name: str) -> str:
    """Nachname zum Ansagen; iRacing hängt bei gleichen Namen Ziffern an ("Max Muster2")."""
    words = [w for w in (word.rstrip("0123456789") for word in name.split())
             if w and w.lower().rstrip(".") not in ("jr", "sr", "ii", "iii", "iv")]
    return words[-1] if words else ""


def _effort(time_s: list[float], brake: list[float], a: int, b: int) -> float:
    """Bremsdruck mal Zeit zwischen zwei Messpunkten."""
    return sum(brake[i] * (time_s[i + 1] - time_s[i]) for i in range(a, min(b, len(time_s) - 1)))


def address(text: str, driver: str, end: bool = False) -> str:
    """Fahrer mit Namen ansprechen, vor dem Satz oder am Ende vor dem Satzzeichen; ohne Namen unverändert."""
    if not driver:
        return text
    return f"{text[:-1]}, {driver}{text[-1]}" if end else f"{driver}, {text}"


def _reported_cause(flags: int) -> str | None:
    """Grund aus der iRacing-Meldung; Berührungen ohne Strafpunkte zählen nicht."""
    return _REPORTED.get(flags & 0xFF) if flags >> 8 != 1 else None


class RaceEngineer:
    def __init__(
        self,
        speaker: Speaker,
        lang: str = "de",
        sectors: int | Sequence[float] = 3,
        callouts: frozenset[str] | set[str] = ALL_CALLOUTS,
        track_length_m: float | None = None,
        track: str | None = None,
        history: int = 12,
        min_corner_loss: float = MIN_CORNER_LOSS,
        corner_timing: str = "before",
        corner_tips: int = 2,
    ) -> None:
        if lang not in _TEXT:
            raise ValueError(f"Sprache nicht unterstützt: {lang}")
        unknown = set(callouts) - ALL_CALLOUTS
        if unknown:
            raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
        self.speaker = speaker
        self.lang = lang
        self.sectors = sector_cuts(sectors)
        self.callouts = frozenset(callouts)
        self.track_length_m = track_length_m
        self.track = track
        self.min_corner_loss = min_corner_loss
        self.corner_timing = corner_timing
        self.corner_tips = corner_tips
        # Tipps für die laufende Runde: [Auslöse-Anteil, Text, Kurvennummer, schon gesagt, Kurve]
        self.pending_tips: list[list] = []
        self._given: dict[int, Corner] = {}  # in der laufenden Runde angesagte Tipps
        self._given_next: dict[int, Corner] = {}  # schon angesagt, Kurve kommt erst nach der Linie
        self._repeats: dict[int, int] = {}  # Kurvennummer -> Runden hintereinander angesagt
        self._last_trace: LapTrace | None = None  # vorige vollständige Runde, für das Ergebnis
        self._judged: set[int] = set()  # Kurven dieser Runde, deren Ergebnis feststeht
        self._results: list[str] = []  # Ergebnisse, die noch gesagt werden müssen
        self._now_pct: list[float] = []  # laufende Runde: Position und Zeitpunkt
        self._now_time: list[float] = []
        self._now_brake: list[float] = []  # %
        self._now_speed: list[float] = []  # km/h
        # Letzter brauchbarer Vergleich je Kurve (für die Abfrage), gilt für eine Referenz
        self._compared: dict[int, CornerComparison] = {}
        self._compared_ref: ReferenceLap | None = None
        self._now_incidents: list[float] = []  # Position der Incidents in dieser Runde
        self._prev_time: float | None = None
        self._chars_per_s = SPEECH_CHARS_PER_S
        self._pit_lap = False  # laufende Runde mit Boxengasse (z. B. Outlap)
        self._sector_delta: tuple[int, float] | None = (0, 0.0)  # letzte Sektorgrenze und Delta dort
        self.history: deque[dict] = deque(maxlen=history)
        self.quiet = False  # Funkstille: nur noch QUIET_KINDS und Antworten
        self.brake_cue = None  # Klang am Bremspunkt der Referenz (voice/cue.py), nur im Coaching
        self.brake_lead = 0.3
        self._brake_ref: ReferenceLap | None = None  # Runde, zu der _brake_points gehört
        self._brake_trace: LapTrace | None = None
        self._brake_points: list[tuple[float, float, float]] = []  # Position, Zeit und Tempo der Referenz
        self._brake_checks: list[tuple[Corner, float]] = []  # Kurve und Stelle für das Urteil
        self._brake_judged: set[int] = set()
        self._brake_verdicts: dict[int, tuple[str, int]] = {}
        self.brake_feedback = True
        self._brake_done: float | None = None  # zuletzt erledigter Bremspunkt
        self.driver = ""  # Name für die Anrede
        self._varied = False
        self._t = _Phrases(lang, self._varied)
        self._prev_pct: float | None = None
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
        self.contacts = ContactJudge(track_length_m)
        self.last_contact: Verdict | None = None
        self._comment: tuple[float, Verdict] | None = None  # noch nicht gesagt: Zeitpunkt, Urteil
        self._incident_wait: tuple[float, str] | None = None  # Punkte da, Grund noch nicht: Zeit, abgeleiteter Grund
        self._incident_run: tuple[float, int] | None = None  # letzter Vorfall: Zeitpunkt, Punkte
        self._prev_lap: int | None = None
        self.mode = "training"
        self._ranking_said: tuple | None = None  # zuletzt angesagte Wertung
        self._corner_cache: tuple[ReferenceLap, LapTrace, list[Corner]] | None = None

    def configure(
        self,
        lang: str | None = None,
        sectors: int | Sequence[float] | None = None,
        callouts=None,
        min_corner_loss: float | None = None,
        speaker: Speaker | None = None,
        corner_timing: str | None = None,
        corner_tips: int | None = None,
        speech_rate: int | None = None,
        varied: bool | None = None,
        mode: str | None = None,
        driver: str | None = None,
        brake_lead: float | None = None,
        brake_feedback: bool | None = None,
        contact_comments: str | None = None,
        contact_texts: list[str] | None = None,
    ) -> None:
        """Einstellungen während der Fahrt ändern."""
        if corner_timing is not None:
            if corner_timing not in CORNER_TIMINGS:
                raise ValueError(f"Unbekannter Zeitpunkt: {corner_timing}")
            if corner_timing != self.corner_timing:
                self.pending_tips = []
            self.corner_timing = corner_timing
        if speech_rate is not None:  # SAPI: Tempo 10 ist dreimal so schnell wie 0
            self._chars_per_s = SPEECH_CHARS_PER_S * 3 ** ((speech_rate - 1) / 10)
        if corner_tips is not None:
            self.corner_tips = corner_tips
        if lang is not None:
            if lang not in _TEXT:
                raise ValueError(f"Sprache nicht unterstützt: {lang}")
            self.lang = lang
        if lang is not None or varied is not None:
            self._varied = self._varied if varied is None else varied
            self._t = _Phrases(self.lang, self._varied)
        if sectors is not None and sector_cuts(sectors) != self.sectors:
            self.sectors = sector_cuts(sectors)
            self._sector_delta = None  # alte Grenzen passen nicht mehr
        if callouts is not None:
            unknown = set(callouts) - ALL_CALLOUTS
            if unknown:
                raise ValueError(f"Unbekannte Ansagen: {', '.join(sorted(unknown))}")
            self.callouts = frozenset(callouts)
            if "corners" not in self.callouts:  # beim Zurückschalten nichts Altes ansagen
                self.pending_tips = []
                self._given, self._given_next, self._repeats, self._results = {}, {}, {}, []
        if mode is not None and mode != self.mode:
            self.mode, self._ranking_said = mode, None
        if min_corner_loss is not None:
            self.min_corner_loss = min_corner_loss
        if brake_lead is not None:
            self.brake_lead = brake_lead
        if brake_feedback is not None:
            self.brake_feedback = brake_feedback
        if contact_comments is not None:
            self.contact_comments = contact_comments
        if contact_texts is not None:
            self.contact_texts = list(contact_texts)
        if driver is not None:
            self.driver = driver
        if speaker is not None:
            self.speaker = speaker

    # --- Ereignisse aus der LiveSession ------------------------------------------

    def greet(self) -> None:
        self._say(address(self._t["ready"], self.driver), PRIO_LAP, "info")

    def announce(self, text: str) -> None:
        self._say(text, PRIO_LAP, "info")

    def announce_preset(self, preset: str, loaded: str) -> None:
        """Lenkrad-Preset passt nicht zum Auto (loaded leer = noch nie bestätigt), siehe asetek.py."""
        if "asetek" not in self.callouts:
            return
        text = self._t["as_mismatch" if loaded else "as_needed"].format(preset=preset, loaded=loaded)
        self._say(text, PRIO_LAP, "asetek", ttl=30)

    def announce_mode(self, mode: str) -> None:
        self._say(self._t[f"mode_{mode}"], PRIO_LAP, "info")

    def on_sample(self, s: TelemetrySample, delta: float | None, reference: ReferenceLap | None = None) -> None:
        prev_pct, prev_lap = self._prev_pct, self._prev_lap
        self._prev_pct, self._prev_lap = s.lap_dist_pct, s.lap
        self._track_lap(s, prev_pct)
        if s.incidents is not None:
            if s.off_track:
                self._off_track_at = s.session_time
            flags = s.incident_report or 0
            contact = flags != self._report_flags and flags & 0xFF in _CAR_CONTACT
            if flags != self._report_flags and (reported := _reported_cause(flags)):
                self._report = (s.session_time, reported)
            self._report_flags = flags
            prev_inc, self._prev_incidents = self._prev_incidents, s.incidents
            if prev_inc is not None and s.incidents > prev_inc:
                self._now_incidents.append(s.lap_dist_pct)
                self._incident_wait = (s.session_time, self._incident_cause(s, s.incidents - prev_inc))
                contact |= s.incident_report is None and self._incident_wait[1] == "contact"
            if self._incident_wait is not None:
                self._announce_incident(s)
            self._judge_contact(s, contact)
        pct = s.lap_dist_pct
        if prev_pct is not None and prev_pct - pct > 0.5:
            self._pit_lap = False
            self._sector_delta = (0, 0.0)
        self._pit_lap |= s.on_pit_road
        if prev_pct is None or s.on_pit_road:
            return
        if pct < prev_pct and prev_pct - pct > 0.5:
            # Linie überfahren: Tipps für die neue Runde scharf schalten
            for tip in self.pending_tips:
                tip[3] = False
            prev_pct -= 1.0
        if pct <= prev_pct or pct - prev_pct > 0.05:
            return  # Reset oder Sprung
        if self.mode == "coaching" and reference is not None and not self._pit_lap:
            self._coach_brake(s, reference)
        quiet = self._pit_lap or (delta is not None and delta > LOST_LAP_DELTA)
        if "corners" in self.callouts and not self._pit_lap and (self._given or self._results):
            self._judge_corners(pct)
        if not quiet and "corners" in self.callouts and self.corner_timing == "before":
            for tip in self.pending_tips:
                trigger = tip[0]
                if self._already_told(tip[2]):
                    continue  # gerade per Knopf abgefragt
                if not tip[3] and (prev_pct < trigger <= pct or prev_pct < trigger - 1.0 <= pct):
                    self._speak_tip(tip, pct)
        if quiet or "sectors" not in self.callouts or delta is None:
            return
        for k, boundary in enumerate(self.sectors, 1):
            if prev_pct < boundary <= pct:
                self._sector_callout(k, delta)

    def on_lap(
        self, lap: Lap, previous_best: ReferenceLap | None, reference: ReferenceLap | None = None,
        personal_best: float | None = None,
        fuel: dict | None = None,
    ) -> None:
        """Aufruf nach jeder abgeschlossenen Runde.

        previous_best: eigene Bestzeit *vor* dieser Runde (für die Rundenansage).
        reference:     Vergleichsrunde für Kurven (z. B. Garage61); Standard = previous_best.
        """
        given, self._given, self._given_next = self._given, self._given_next, {}
        self._judged = set()
        results, self._results = " ".join(self._results), []
        whole = lap.complete and not lap.pit and lap.lap_time is not None
        coaching = "corners" in self.callouts
        self._last_trace = LapTrace.from_lap(lap, allow_incidents=True) if whole and coaching else None
        if results and not (lap.valid and "laps" in self.callouts):
            self._say(results, PRIO_CORNER, "result")
        if not lap.valid:
            self.pending_tips = []  # nach Box oder Incident nichts Altes wiederholen
            if whole and coaching:
                self._tips_after_incident(lap, previous_best, reference or previous_best, given)
            return
        if "laps" in self.callouts:
            self._lap_callout(lap, previous_best, personal_best, results)
        corner_ref = reference or previous_best
        if "corners" in self.callouts and corner_ref is not None:
            self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
            if previous_best is not None and lap.lap_time > previous_best.lap_time * BOTCHED_LAP:
                self.pending_tips = []
            else:
                self._corner_callout(lap, corner_ref, previous_best)
        if "fuel" in self.callouts and fuel:
            self._fuel_callout(fuel)

    def _coach_brake(self, s: TelemetrySample, ref: ReferenceLap) -> None:
        """Im Coaching: Signal am Bremspunkt der Referenz und nach der Kurve ein Urteil über die Bremsung."""
        if ref is not self._brake_ref:
            trace = LapTrace.from_lap(ref.lap)
            corners = detect_corners(trace, track=self.track, track_length_m=self.track_length_m)
            zones = brake_zones(trace, corners)
            self._brake_ref, self._brake_trace, self._brake_done = ref, trace, None
            self._brake_points = [(z, trace.time_at(z), trace.channel_at("speed_kmh", z)) for z, _ in zones]
            self._brake_checks = [(c, self._verdict_pct(trace, c)) for _, c in zones]
            self._brake_judged = {c.number for c, check in self._brake_checks if s.lap_dist_pct >= check}
        if not self._brake_points:
            return
        trace = self._brake_trace
        now = trace.time_at(s.lap_dist_pct)
        waits = [(t - now) % trace.lap_time for _, t, _ in self._brake_points]
        k = min(range(len(waits)), key=waits.__getitem__)
        if self.brake_cue is not None:
            self._cue_brake(s, k, waits[k])
        if self.brake_feedback:
            self._judge_braking(s.lap_dist_pct, now, waits[k])

    def _verdict_pct(self, trace: LapTrace, c: Corner) -> float:
        """Stelle für das Urteil: Kurvenende, früher nur, wenn es sonst ins nächste Bremssignal liefe."""
        apex = trace.time_at(c.apex_pct)
        until_brake = min((t - apex) % trace.lap_time for _, t, _ in self._brake_points)
        speech = len(self._t.plain("braked_much")) / self._chars_per_s + 0.6
        latest = apex + until_brake - self.brake_lead - speech
        at = max(apex + VERDICT_AFTER_APEX_S, min(trace.time_at(corner_exit(trace, c)), latest))
        return trace.pct_at(min(at, trace.time_at(min(c.end_pct, 0.995))))

    def _cue_brake(self, s: TelemetrySample, k: int, wait: float) -> None:
        point, _, ref_speed = self._brake_points[k]
        if wait > CUE_REARM_S:
            if point == self._brake_done:
                self._brake_done = None  # eine Runde weiter (Strecke mit nur einem Bremspunkt)
            return
        if point == self._brake_done or s.speed_kmh <= 0:
            return
        meters = ((point - s.lap_dist_pct) % 1.0) * (self.track_length_m or 0)
        if meters:  # schneller als die Referenz: der Punkt ist früher erreicht
            wait = min(wait, meters / (s.speed_kmh / 3.6))
        if wait > self.brake_cue.lead + self.brake_lead:
            return
        self._brake_done = point
        if not self.quiet and s.brake < CUE_BRAKING and s.speed_kmh >= CUE_MIN_SPEED * ref_speed:
            self.brake_cue.play()

    def _judge_braking(self, pct: float, now: float, until_brake: float) -> None:
        """Am Ende der Kurve: richtig, zu viel oder zu wenig gebremst?"""
        for c, check in self._brake_checks:
            if pct < check or c.number in self._brake_judged:
                continue
            self._brake_judged.add(c.number)
            verdict = self._brake_verdict(c, check)
            if verdict is None:
                continue
            key, speed = verdict
            if c.number in self._given and c.number not in self._judged:
                self._brake_verdicts[c.number] = verdict  # kommt mit dem Ergebnis zum Tipp
                continue
            text = self._t[key].format(v=speed)
            # Nie in das nächste Signal oder einen Tipp hinein: dann entfällt das Urteil
            ends = len(text) / self._chars_per_s + 0.5
            tips = [(self._brake_trace.time_at(tip[0]) - now) % self._brake_trace.lap_time
                    for tip in self.pending_tips if not tip[3]]
            if ends < min([until_brake - self.brake_lead, *tips]):
                self._say(text, PRIO_SECTOR, "result")

    def _brake_verdict(self, c: Corner, check: float) -> tuple[str, int] | None:
        """Maßstab ist das Tempo am Scheitel: Dafür wird gebremst, und es hängt nicht vom Pedal ab."""
        ref, start = self._brake_trace, c.start_pct
        begin, end = self._time_now(start), self._time_now(check)
        if begin is None or end is None or any(start <= p <= check for p in self._now_incidents):
            return None
        a, b = bisect_left(self._now_pct, start), bisect_left(self._now_pct, check)
        if b - a < 2:
            return None
        ra, rb = bisect_left(ref.pct, start), bisect_left(ref.pct, check)
        want = min(ref.channels["speed_kmh"][ra:rb + 1])
        diff = min(self._now_speed[a:b + 1]) - want
        if abs(diff) > VERDICT_MAX_DIFF:
            return None  # Fehler oder Verkehr, keine Frage der Bremsung
        gained = end - begin <= ref.time_at(check) - ref.time_at(start)
        if abs(diff) < max(VERDICT_MIN_DIFF, 0.04 * want) or gained:
            return "braked_ok", 0
        mine = _effort(self._now_time, self._now_brake, a, b)
        theirs = _effort(ref.time, ref.channels["brake"], ra, rb)
        if diff < 0:
            return "braked_much" if mine >= theirs else "apex_slow", round(-diff)
        return "braked_little" if mine <= theirs else "apex_fast", round(diff)

    def _tips_after_incident(self, lap: Lap, own_best: ReferenceLap | None, ref: ReferenceLap | None,
                             given: dict[int, Corner]) -> None:
        """Ein Incident (z. B. 1x fürs Abkürzen) entwertet die Runde, aber nicht jede Kurve darin."""
        if ref is None:
            return
        limit = own_best.lap_time * BOTCHED_LAP if own_best else ref.lap_time * BOTCHED_LAP_REF
        if lap.lap_time > limit:
            return
        self._repeats = {n: self._repeats.get(n, 0) + 1 for n in given}
        self._corner_callout(lap, ref, own_best)

    # --- Ansagen --------------------------------------------------------------------

    def _sector_callout(self, k: int, delta: float) -> None:
        """delta ist der Gesamtstand an der Grenze; der Sektor selbst ist die Differenz zur vorigen."""
        t = self._t
        last, self._sector_delta = self._sector_delta, (k, delta)
        if last is None or last[0] != k - 1:
            return  # mitten in der Runde dazugekommen: Sektoranteil unbekannt
        own = delta - last[1]
        word = "even" if abs(own) < EVEN_THRESHOLD else "faster" if own < 0 else "slower"
        text = t[f"sector_{word}"].format(n=k, amount=speak_amount(own, self.lang))
        if k > 1:
            word = "even" if abs(delta) < EVEN_THRESHOLD else "faster" if delta < 0 else "slower"
            if delta * own > 0 and abs(own) >= EVEN_THRESHOLD and word != "even":
                word = "same"  # gleiche Richtung: "3 Zehntel langsamer, insgesamt 5 Zehntel"
            total = t[f"total_{word}"].format(amount=speak_amount(delta, self.lang))
            text = text[:-1] + t["sector_total"].format(total=total)
        self._say(text, PRIO_SECTOR, "sector")

    def _track_lap(self, s: TelemetrySample, prev_pct: float | None) -> None:
        """Zeiten der laufenden Runde mitschreiben, um eine Kurve sofort danach zu bewerten."""
        pct, prev_time, self._prev_time = s.lap_dist_pct, self._prev_time, s.session_time
        if prev_pct is None or prev_time is None:
            return
        if prev_pct - pct > 0.5:  # Linie überfahren
            self._now_pct, self._now_time, self._now_incidents = [prev_pct - 1.0], [prev_time], []
            self._now_brake, self._now_speed = [0.0], [s.speed_kmh]
            self._brake_judged, self._brake_verdicts = set(), {}
        elif pct - prev_pct > 0.05 or prev_pct - pct > 0.001:  # Sprung oder zurückgesetzt
            self._now_pct, self._now_time, self._now_brake, self._now_speed = [], [], [], []
        if not self._now_pct or pct > self._now_pct[-1]:
            self._now_pct.append(pct)
            self._now_time.append(s.session_time)
            self._now_brake.append(s.brake * 100)
            self._now_speed.append(s.speed_kmh)

    def _time_now(self, pct: float) -> float | None:
        """Zeitpunkt, zu dem in der laufenden Runde pct erreicht wurde."""
        p, t = self._now_pct, self._now_time
        i = bisect_left(p, pct)
        if i == 0 or i >= len(p):
            return None  # diese Stelle wurde in der Runde nicht (durchgehend) gemessen
        return t[i - 1] + (t[i] - t[i - 1]) * (pct - p[i - 1]) / (p[i] - p[i - 1])

    def _judge_corners(self, pct: float) -> None:
        """Direkt nach einer Kurve mit Tipp: besser oder schlechter als in der vorigen Runde?"""
        before = self._last_trace
        for n, c in self._given.items():
            if n in self._judged:
                continue
            check = self._check_pct(c, before)
            if pct < check:
                continue
            self._judged.add(n)
            start, end = self._time_now(c.start_pct), self._time_now(check)
            if before is None or start is None or end is None:
                continue
            if any(c.start_pct <= p <= check for p in self._now_incidents):
                # mit Incident (Abkürzen, Ausrutscher) sagt die Zeit nichts, ein falscher Bremspunkt schon
                brake = self._judge_brake(c, None)
                if brake and brake != self._t["brake_good"]:
                    self._results.append(self._t["result_brake_only"].format(n=n, brake=": " + brake))
                continue
            brake = self._judge_brake(c, (check, end - start))
            verdict = self._brake_verdicts.pop(n, None)
            if verdict is not None and not (brake and verdict[0] == "braked_ok"):
                text = self._t.plain(verdict[0]).format(v=verdict[1]).rstrip(".")
                text = text[0].lower() + text[1:]
                brake = brake + self._t["join"] + text if brake else text
            gain = (before.time_at(check) - before.time_at(c.start_pct)) - (end - start)
            word = "even" if abs(gain) < EVEN_THRESHOLD else "better" if gain > 0 else "worse"
            self._results.append(self._t[f"result_{word}"].format(
                n=n, amount=speak_amount(gain, self.lang), brake=self._t["join"] + brake if brake else ""))
        waiting = self._given_next or any(n not in self._judged for n in self._given)
        if self._results and not waiting:  # sonst steht gerade die nächste angesagte Kurve an
            text = " ".join(self._results)
            self._results = []
            self._say(text, PRIO_CORNER, "result")
            self._pull_tips(pct, text)

    def _announce_incident(self, s: TelemetrySample) -> None:
        """Sagt den gemeldeten Grund an; kommt keiner, den aus den Punkten abgeleiteten."""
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

    def _incident_word(self, n: int) -> str:
        return self._t["incident_1" if n == 1 else "incidents_n"]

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
        if now is None:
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

    def _judge_brake(self, c: Corner, driven: tuple[float, float] | None) -> str | None:
        """Bremspunkt gegenüber der Referenz; driven = (Messstelle, gefahrene Zeit seit Kurvenbeginn)."""
        if self._corner_cache is None or not self.track_length_m:
            return None
        ref = self._corner_cache[1]
        want = brake_point(ref.pct, ref.channels["brake"], c.start_pct, c.apex_pct)
        got = brake_point(self._now_pct, self._now_brake, c.start_pct, c.apex_pct)
        if want is None or got is None:
            return None
        diff = (got - want) * self.track_length_m
        if abs(diff) > MAX_BRAKE_DIFF:
            return None  # falsch erkannt, wie bei den Tipps
        fast = driven is not None and driven[1] <= ref.time_at(driven[0]) - ref.time_at(c.start_pct)
        if abs(diff) < MIN_BRAKE_DIFF or fast:  # schneller als die Referenz: dann war er richtig
            return self._t["brake_good"]
        return self._t["brake_late" if diff > 0 else "brake_early"].format(m=_round5(diff))

    @staticmethod
    def _check_pct(c: Corner, before: LapTrace | None) -> float:
        """Stelle kurz nach dem Scheitel, an der auch das Herausbeschleunigen schon zählt."""
        if before is None:
            return c.end_pct
        i = bisect_left(before.time, before.time_at(c.apex_pct) + RESULT_AFTER_APEX_S)
        check = before.pct[min(i, len(before.pct) - 1)]
        return min(c.end_pct, 0.995, max(check, c.span[1] if c.span is not None else 0.0))

    def _pull_tips(self, pct: float, text: str) -> None:
        """Ein Tipp, der noch während des Ergebnisses fällig würde, kommt gleich hinterher, damit er nicht zu spät ist."""
        before = self._last_trace
        if before is None:
            return
        until = before.time_at(pct) + len(text) / self._chars_per_s
        for tip in self.pending_tips:
            if not tip[3] and not self._already_told(tip[2]) and tip[0] > pct and before.time_at(tip[0]) < until:
                self._speak_tip(tip, pct)

    def _already_told(self, number: int) -> bool:
        """Tipp ist gesagt, die Kurve kommt noch."""
        return number in self._given_next or (number in self._given and number not in self._judged)

    def ask_next_corner(self) -> str:
        """Auf Knopfdruck: Tipp für die nächste Kurve, auch wenn sie nicht zu den schlimmsten gehört."""
        text = self._next_corner_text()
        self._say(text, PRIO_LAP, "corner", answer=True)
        return text

    def _next_corner_text(self) -> str:
        t, pct = self._t, self._prev_pct
        if "corners" not in self.callouts:
            return t["ask_mode"]
        if self._corner_cache is None or pct is None or not self._compared:
            return t["ask_no_data"]
        _, ref, corners = self._corner_cache
        now = ref.time_at(pct)

        def wait(c: Corner) -> float:  # Zeit bis zum Bremspunkt der Referenz, auch über die Linie
            brake = brake_point(ref.pct, ref.channels["brake"], c.start_pct, c.apex_pct)
            entry = c.span[0] if c.span is not None else c.apex_pct  # ohne Bremsen: Kurveneingang
            return (ref.time_at(brake if brake is not None else entry) - now - ASK_LEAD_S) % ref.lap_time

        corner = min(corners, key=wait)
        r = self._compared.get(corner.number)
        if r is None:
            return t["ask_no_corner"]
        (self._given if pct <= corner.apex_pct else self._given_next)[corner.number] = corner  # Ergebnis folgt
        self._judged -= {corner.number} if pct <= corner.apex_pct else set()
        parts = self._tip_parts(r) if r.time_loss >= EVEN_THRESHOLD else []
        if parts:
            return t["tip"].format(n=corner.number, tips=t["join"].join(parts))
        if r.time_loss >= self.min_corner_loss:
            return t["corner"].format(n=corner.number, amount=speak_amount(r.time_loss, self.lang))
        return t["ask_ok"].format(n=corner.number)

    def _speak_tip(self, tip: list, pct: float) -> None:
        tip[3] = True
        (self._given if pct <= tip[4].apex_pct else self._given_next)[tip[2]] = tip[4]
        self._say(tip[1], PRIO_CORNER, "corner")

    def _lap_callout(self, lap: Lap, previous_best: ReferenceLap | None, personal_best: float | None = None,
                     results: str = "") -> None:
        t = self._t
        parts = [t["lap"].format(n=lap.number, time=speak_lap_time(lap.lap_time, self.lang))]
        if personal_best is not None and lap.lap_time < personal_best:
            parts.append(address(t["personal_best"].format(amount=speak_amount(lap.lap_time - personal_best, self.lang)),
                                 self.driver, end=True))
        elif previous_best is None:
            parts.append(t["first_lap"])
        else:
            gap = lap.lap_time - previous_best.lap_time
            if gap < 0:
                text = (t["new_best_even"] if -gap < EVEN_THRESHOLD
                        else t["new_best"].format(amount=speak_amount(gap, self.lang)))
                parts.append(address(text, self.driver, end=True))
            else:
                parts.append(t["off_best"].format(amount=speak_amount(gap, self.lang)))
        if results:
            parts.append(results)
        self._say(" ".join(parts), PRIO_LAP, "lap")

    def announce_briefing(self, b: dict, force: bool = False) -> str | None:
        """Start-Briefing ansagen; force = auch wenn die Ansageart abgewählt ist (Knopf im Dashboard)."""
        if not force and "briefing" not in self.callouts:
            return None
        text = self.briefing_text(b)
        if text:
            self._say(text, PRIO_LAP, "briefing")
        return text

    def briefing_text(self, b: dict) -> str:
        t, lang = self._t, self.lang
        parts = []
        if b.get("weather") and "weather" in self.callouts:
            parts.append(self.weather_text(b["weather"]["event"], b["weather"]))
        if b.get("grid_position"):
            if b.get("grid_class_position") and b.get("class_size"):
                parts.append(t["brief_grid_class"].format(p=b["grid_position"], cp=b["grid_class_position"],
                                                          cn=b["class_size"]))
            elif b.get("field_size"):
                parts.append(t["brief_grid"].format(p=b["grid_position"], n=b["field_size"]))
        if b.get("fuel_level") is not None:
            text = t["brief_fuel"].format(l=_num(b["fuel_level"], 1, lang))
            if b.get("fuel_laps") is not None:
                text += t["brief_fuel_laps"].format(laps=_num(b["fuel_laps"], 0, lang))
            parts.append(text + ".")
        if b.get("laps_total"):
            parts.append(t["brief_race_laps"].format(n=b["laps_total"]))
        elif b.get("time_total"):
            minutes = round(b["time_total"] / 60)
            parts.append(t["brief_race_time"].format(m=minutes, n=int(b["race_laps"])) if b.get("race_laps")
                         else t["brief_race_time_only"].format(m=minutes))
        if b.get("to_add") is not None:
            parts.append(t["brief_fuel_ok"] if b["to_add"] <= 0
                         else t["brief_fuel_short"].format(l=_num(b["to_add"], 0, lang)))
        aids = []
        if b.get("brake_bias") is not None:
            aids.append(t["brief_bb"].format(v=_num(b["brake_bias"], 1, lang)))
        for key in ("tc", "abs"):
            if b.get(key) is not None:
                aids.append(t[f"brief_{key}"].format(v=_num(b[key], 0, lang)))
        if aids:
            parts.append(t["join"].join(aids) + ".")
        if b.get("track_temp") is not None and b.get("air_temp") is not None:
            parts.append(t["brief_temps"].format(t=round(b["track_temp"]), a=round(b["air_temp"])))
        if parts:
            parts.append(address(t["brief_end"], self.driver, end=True))
        return " ".join(parts)

    def on_gaps(self, status: dict | None, line: bool = False, close_behind=None) -> None:
        """Abstände: nach jeder eigenen Linienüberfahrt im Rennen, und wenn jemand dicht auffährt."""
        if "gaps" not in self.callouts or status is None:
            return
        t = self._t
        coaching = self.mode == "coaching"
        if close_behind is not None and (status["race"] or not coaching):
            text = (t["close_behind_race"].format(gap=_num(close_behind.gap, 1, self.lang))
                    if status["race"] else t["close_behind"])
            self._say(text, PRIO_CLOSE, "gap")
        if not (line and status["race"]):
            return
        parts = [t["gap_pos"].format(p=status["position"])] if status.get("position") else []
        parts += [self._race_gap(key, status[key], with_trend=not coaching)  # im Coaching kurz: die Tipps gehen vor
                  for key in ("ahead", "behind") if status.get(key)]
        if len(parts) > 1 or (parts and not status.get("position")):
            self._say(" ".join(parts), PRIO_GAP, "gap")

    def on_neighbour_pit(self, events: list[dict]) -> bool:
        """Im Rennen: Vorder- oder Hintermann fährt an die Box; {"side", "name", "nickname"} (leer = kein Freund). True = angesagt."""
        if "gaps" not in self.callouts or not events:
            return False
        parts = []
        for e in events:
            name = sayable_name(e["nickname"]) or spoken_name(e["name"])
            parts.append(self._t[f"pit_in_{e['side']}" + ("" if name else "_nn")].format(name=name))
        self._say(" ".join(parts), PRIO_GAP, "gap", ttl=15)
        return True

    def on_traffic(self, events: list) -> None:
        """Autos außerhalb des Positionskampfs, siehe gaps.Traffic; von hinten ist es dringender."""
        if "traffic" not in self.callouts:
            return
        for side, car in events:
            self._say(self._t[f"traffic_{car.kind}"].format(gap=speak_amount(car.gap, self.lang)),
                      PRIO_CLOSE if side == "behind" else PRIO_GAP, "gap")

    def on_spotter(self, events: list[str]) -> None:
        """Wer neben dir fährt, siehe spotter.Spotter. Veraltetes wird nicht mehr gesprochen."""
        if "spotter" in self.callouts:
            for e in events:
                self._say(self._t[f"spot_{e}"], PRIO_SPOTTER, "spotter", ttl=SPOTTER_TTL_S)

    def on_flags(self, events: list[str], hazard: dict | None = None) -> None:
        """hazard: Gefahrenstelle bei Gelb, siehe hazard.HazardWatcher.ahead."""
        if "flags" not in self.callouts:
            return
        for e in events:
            if e == "blue" and "traffic" in self.callouts:  # sonst sagt der Verkehr, wer kommt
                continue
            key = f"flag_yellow_{hazard['hazard']}" if e == "yellow" and hazard else f"flag_{e}"
            metres = max(50, round(hazard["metres"] / 50) * 50) if hazard else 0
            self._say(self._t[key].format(m=metres), PRIO_FLAG, "flags")

    def on_damage(self, events: list[dict]) -> None:
        if "damage" in self.callouts:
            for e in events:
                degrees = self._t["degrees"].format(n=round(e["value"])) if e.get("value") is not None else ""
                self._say(self._t[f"car_{e['kind']}"].format(v=degrees), PRIO_DAMAGE, "damage")

    def on_progress(self, events: list[dict], best: float | None = None, incidents: int | None = None) -> None:
        """Restzeit, Platzwechsel und Zusammenfassung, siehe progress.ProgressWatcher."""
        if "progress" not in self.callouts:
            return
        t = self._t
        for e in events:
            kind = e["kind"]
            if kind == "summary":
                text = self._summary(e, best, incidents)
            elif kind == "half":
                left, n = ("laps", e["laps"]) if e["laps"] else ("minutes", e["minutes"])
                text = t["prog_half"] + (" " + self._left(left, n) if n else "")
            elif kind in ("minutes", "laps"):
                text = self._left(kind, e["n"])
            else:
                text = t[f"prog_{kind}" + ("_n" if e["n"] > 1 else "")].format(n=e["n"], p=e["position"])
            self._say(text, PRIO_LAP if kind == "summary" else PRIO_PROGRESS, "progress")

    def on_discord(self, events: list[dict]) -> None:
        """Wer den Sprachkanal betreten oder verlassen hat, siehe discord.DiscordLink."""
        if "discord" not in self.callouts:
            return
        t = self._t
        for kind in ("joined", "left"):
            names = [sayable_name(e["name"]) or t["dc_someone"] for e in events if e["kind"] == kind]
            if names:
                self._say(t[f"dc_{kind}" + ("_n" if len(names) > 1 else "")].format(names=self._listed(names)), PRIO_DISCORD, "discord", ttl=15)

    def _listed(self, names: list[str]) -> str:
        return ", ".join(names[:-1]) + self._t["dc_and"] + names[-1] if len(names) > 1 else names[0]

    def announce_friend_times(self, times: list[tuple[str, float]], own: float | None = None) -> None:
        """Bestzeiten der Freunde (Name, Sekunden), die schnellste zuerst, danach die eigene; ohne Freunde nur diese."""
        t = self._t
        if "friends" not in self.callouts or not times:
            if own is not None and "laps" in self.callouts:
                self._say(t["own_best"].format(time=speak_lap_time(own, self.lang)), PRIO_FRIENDS, "laps", ttl=30)
            return
        said = [(sayable_name(name) or t["dc_someone"], speak_lap_time(s, self.lang)) for name, s in times[:MAX_FRIEND_TIMES]]
        if len(said) == 1:
            text = t["fr_best"].format(name=said[0][0], time=said[0][1])
        else:
            text = " ".join([t["fr_best_n"], *(f"{name} {time}." for name, time in said)])
        if own is not None:
            text += " " + t["own_best_too"].format(time=speak_lap_time(own, self.lang))
        self._say(text, PRIO_FRIENDS, "friends", ttl=30)

    def on_friends(self, events: list[dict]) -> None:
        """Was bei Freunden auf der Strecke passiert, siehe friendwatch.FriendWatcher."""
        if "friends" not in self.callouts or not events:
            return
        t, by_car = self._t, {}
        here = [sayable_name(e["name"]) or t["dc_someone"] for e in events if e["kind"] == "here"]
        if here:
            self._say(t["fr_here_n" if len(here) > 1 else "fr_here"].format(names=self._listed(here)), PRIO_FRIENDS, "friends", ttl=20)
        for e in events:
            if e["kind"] == "here":
                continue
            name, parts = sayable_name(e["name"]) or t["dc_someone"], by_car.setdefault(e["idx"], [])
            if e["kind"] != "lap":
                parts.append(t[f"fr_{e['kind']}"].format(name=name, p=e.get("position")))
                continue
            parts.append(t["fr_lap_best" if e["best"] else "fr_lap"].format(name=name, time=speak_lap_time(e["time"], self.lang)))
            if e["position"]:
                parts.append(t["fr_position"].format(p=e["position"]))
            if e["gap"] is not None:
                side = "ahead" if e["gap"] > 0 else "behind"
                parts.append(t[f"fr_laps_{side}"] if e["laps"] else t[f"fr_{side}"].format(gap=speak_amount(e["gap"], self.lang)))
        for parts in by_car.values():
            self._say(" ".join(parts), PRIO_FRIENDS, "friends", ttl=15)

    def _left(self, unit: str, n: int) -> str:
        return self._t[f"prog_{unit}" + ("_1" if n == 1 else "")].format(n=n)

    def _summary(self, e: dict, best: float | None, incidents: int | None) -> str:
        t, parts, gained = self._t, [self._t["sum_finish"]], e["gained"]
        if e["position"]:
            parts.append(t["sum_position"].format(p=e["position"]))
        if gained is not None:
            key = "sum_held" if not gained else f"sum_{'gained' if gained > 0 else 'lost'}" + ("_1" if abs(gained) == 1 else "")
            parts.append(t[key].format(n=abs(gained)))
        if best:
            parts.append(t["sum_best"].format(time=speak_lap_time(best, self.lang)))
        if incidents is not None:
            parts.append(t["sum_incidents"].format(n=incidents, word=self._incident_word(incidents)) if incidents else t["sum_clean"])
        return " ".join(parts)

    def on_pit(self, events: list[dict]) -> None:
        """Boxenstrategie und Boxengasse, siehe pit.PitWatcher."""
        if "pit" not in self.callouts:
            return
        t = self._t
        for e in events:
            kind = e["kind"]
            if kind == "exit":
                parts = [t["pit_position"].format(p=e["position"])] if e["position"] else []
                if e["short"] is not None:
                    parts.append(t["fuel_short"].format(l=e["short"]) if e["short"] else t["fuel_ok"])
            else:
                key = f"pit_{kind}_m" if kind in ("approach", "box_again") and e.get("metres") else f"pit_{kind}"
                late = speak_amount(e["seconds"], self.lang) if kind == "limiter_late" else None
                parts = [t[key].format(v=e.get("limit"), n=e.get("seconds"), m=e.get("metres"), late=late)]
            if kind == "box":
                parts.append(t["pit_full"] if e["full"] else t["pit_litres"].format(l=e["litres"]))
                if e["position"]:
                    parts.append(t["pit_rejoin"].format(p=e["position"]))
            if parts:
                self._say(" ".join(parts), PRIO_PIT, "pit", ttl=PIT_SOON_TTL_S if kind.startswith("soon") or kind in ("entry_mark", "limiter_off") else None)

    def on_rejoin(self, events: list[dict]) -> None:
        """Boxenausfahrt frei oder wer kommt, siehe rejoin.RejoinWatcher. Veraltetes wird nicht mehr gesprochen."""
        if "rejoin" not in self.callouts:
            return
        t = self._t
        for e in events:
            if e["kind"] == "clear":
                parts = [t["rejoin_clear_again" if e["again"] else "rejoin_clear"]]
            else:
                parts = [t["rejoin_beside"] if e["gap"] < 0.5 else t["rejoin_car"].format(gap=speak_amount(e["gap"], self.lang))]
                if e["role"]:  # nur im Rennen
                    key = "rejoin_rival_p" if e["role"] == "rival" and e["position"] else f"rejoin_{e['role']}"
                    parts.append(t[key].format(name=spoken_name(e["name"]), p=e["position"]))
                if e["more"]:
                    parts.append(t["rejoin_more_1"] if e["more"] == 1 else t["rejoin_more"].format(n=e["more"]))
            self._say(" ".join(parts), PRIO_REJOIN, "rejoin", ttl=REJOIN_TTL_S)

    def _race_gap(self, key: str, g: dict, with_trend: bool) -> str:
        t = self._t
        if g["laps"]:
            gap = t["gap_lapped_1"] if g["laps"] == 1 else t["gap_lapped"].format(n=g["laps"])
        else:
            gap = _num(g["gap"], 1, self.lang)
        text = t[f"gap_{key}"].format(gap=gap, name=f"{name} " if (name := spoken_name(g["name"])) else "")
        trend = g.get("trend")
        if with_trend and trend is not None and abs(trend) >= GAP_TREND_MIN and not g["laps"]:
            word = f"gap_{key}_{'closer' if trend < 0 else 'away'}"
            text += t["join"] + t[word].format(amount=speak_amount(trend, self.lang))
        return text + "."

    def ask_neighbour(self, key: str, status: dict | None, ranking: dict | None) -> str:
        """Auf Knopfdruck, in jedem Modus: Vordermann ("ahead") oder Hintermann ("behind") in der Wertung."""
        t = self._t
        race = bool(status and status["race"])
        source = status if race else ranking
        if source is None:
            text = t["ask_no_time"]
        elif source[key]:
            g = source[key]
            text = self._race_gap(key, g, with_trend=True) if race else t[f"rank_{key}"].format(
                name=spoken_name(g["name"]), amount=speak_amount(g["gap"], self.lang))
        else:  # im Rennen kann der Nachbar auch nur ausgestiegen sein
            text = t[f"unseen_{key}" if race and not (key == "ahead" and source["position"] == 1) else f"nobody_{key}"]
        if source is not None and source.get("position"):
            text = t["gap_pos"].format(p=source["position"]) + " " + text
        self._say(text, PRIO_LAP, "gap", answer=True)
        return text

    def on_ranking(self, r: dict | None) -> bool:
        """Wertung nach Bestzeit (Training, Qualifying). False = gerade kein Platz dafür, später noch einmal.

        Im Training nach jeder Runde, in der sich etwas geändert hat. Im Coaching kürzer und nur bei neuem
        Platz oder neuer Bestzeit, und nicht kurz vor einem Kurven-Tipp.
        """
        if "gaps" not in self.callouts or r is None:
            return True
        coaching = self.mode == "coaching"
        near = [(key, r[key]) for key in ("ahead", "behind") if r[key]]
        now = (r["position"], round(r["best"], 3))
        if not coaching:
            now += tuple((g["idx"], round(g["gap"], 1)) for _, g in near)
        if now == self._ranking_said or not near:
            return True
        if coaching and self._prev_pct is not None and any(
                not tip[3] and (tip[0] - self._prev_pct) % 1.0 < RANKING_CLEAR_PCT for tip in self.pending_tips):
            return False
        self._ranking_said = now
        t = self._t
        parts = [t["gap_pos"].format(p=r["position"]) if coaching
                 else t["rank_pos"].format(p=r["position"], n=r["count"])]
        parts += [t[f"rank_{'short_' if coaching else ''}{key}"].format(
            name=spoken_name(g["name"]), amount=speak_amount(g["gap"], self.lang)) for key, g in near]
        self._say(" ".join(parts), PRIO_GAP, "gap")
        return True

    def weather_text(self, event: str, w: dict) -> str:
        text = self._t[f"weather_{event}"].format(state=self._t["wetness"][w.get("wetness") or 0])
        if event.startswith("wrong"):
            text = address(text, self.driver)
        if event in VERDICTS and (w.get("rain") or 0) >= RAIN_MIN:
            text = f"{self._t['weather_raining']} {text}"
        return text

    def announce_weather(self, events: list[str], w: dict) -> None:
        """Ereignisse aus weather.WeatherWatcher in einer Ansage zusammenfassen."""
        if events and "weather" in self.callouts:
            self._say(" ".join(self.weather_text(e, w) for e in events), PRIO_WEATHER, "weather")

    def _fuel_callout(self, fuel: dict) -> None:
        t = self._t
        if fuel.get("laps_left") is None:
            return  # noch keine gemessene Runde
        if "pit" in self.callouts and pit_stage(fuel, 1.0) is not None:
            return  # gleich kommt die Ansage zur Box, mit der Spritmenge
        laps = _num(fuel["laps_left"], 1, self.lang)
        low = fuel["laps_left"] < FUEL_LOW_LAPS
        text = t["fuel_low" if low else "fuel_laps"].format(laps=laps)
        if low:
            text = address(text, self.driver)
        to_add = fuel.get("to_add")
        if to_add is not None and (to_add > 0 or not low):
            text += " " + (t["fuel_ok"] if to_add <= 0 else t["fuel_short"].format(l=_num(to_add, 1, self.lang)))
        self._say(text, PRIO_FUEL, "fuel")

    def corner_tips_for(self, lap: Lap, reference: ReferenceLap,
                        own_best: ReferenceLap | None = None) -> list[tuple[CornerComparison, list[str]]]:
        """Kurven mit dem größten Zeitverlust und was dort zu ändern ist (schlimmste zuerst).

        own_best: eigene Bestzeit; Kurven mit einem Fahrfehler ihr gegenüber fallen weg.
        Der Vergleich läuft bewusst nicht gegen eine Garage61-Runde – dort ist viel Rückstand normal.
        """
        trace = LapTrace.from_lap(lap, allow_incidents=True)
        ref_trace, corners = self._reference_corners(reference, trace)
        if not corners:
            return []
        results = compare_corners(ref_trace, trace, corners, self.track_length_m)
        own = None
        if own_best is not None:
            own = ref_trace if own_best is reference else LapTrace.from_lap(own_best.lap)

        incidents = [b.lap_dist_pct for a, b in zip(lap.samples, lap.samples[1:])
                     if a.incidents is not None and b.incidents is not None and b.incidents > a.incidents]

        def mistake(c: Corner) -> bool:
            if any(c.start_pct <= pct <= c.end_pct for pct in incidents):
                return True
            return own is not None and (
                (trace.time_at(c.end_pct) - trace.time_at(c.start_pct))
                - (own.time_at(c.end_pct) - own.time_at(c.start_pct)) > MISTAKE_LOSS)

        if self._compared_ref is not reference:
            self._compared, self._compared_ref = {}, reference
        self._compared |= {r.corner.number: r for r in results if not mistake(r.corner)}
        lossy = sorted((r for r in results if r.time_loss >= self.min_corner_loss and not mistake(r.corner)),
                       key=lambda r: -r.time_loss)
        tips = [(r, self._tip_parts(r)) for r in lossy]
        if self.corner_timing == "before":
            # Vor der Kurve hilft nur, was man umsetzen kann; und nicht ewig dasselbe
            tips = [(r, parts) for r, parts in tips
                    if parts and self._repeats.get(r.corner.number, 0) < MAX_REPEATS]
        return tips[: self.corner_tips]

    def _tip_parts(self, r: CornerComparison) -> list[str]:
        t = self._t
        parts = []
        # Reihenfolge wie in der Kurve: Bremsen, Scheitel, Gas
        if r.brake_diff_m is not None and MIN_BRAKE_DIFF <= abs(r.brake_diff_m) <= MAX_BRAKE_DIFF:
            key = "tip_brake_later" if r.brake_diff_m < 0 else "tip_brake_earlier"
            parts.append(t[key].format(m=_round5(r.brake_diff_m)))
        if abs(r.min_speed_diff) >= MIN_APEX_DIFF:
            way = "faster" if r.min_speed_diff < 0 else "slower"
            key = f"tip_apex_{way}"
            if abs(r.min_speed_diff) > BIG_APEX_DIFF:
                key += "_big"
            elif r.corner.span is not None:
                key = f"tip_fast_{way}"
            parts.append(t[key].format(v=round(abs(r.min_speed_diff))))
        if r.throttle_diff_m is not None and r.throttle_diff_m >= MIN_THROTTLE_DIFF:
            key = "tip_throttle_earlier" + ("_big" if r.throttle_diff_m > BIG_THROTTLE_DIFF else "")
            parts.append(t[key].format(m=_round5(r.throttle_diff_m)))
        return parts[:MAX_TIP_PARTS]

    def _corner_callout(self, lap: Lap, reference: ReferenceLap, own_best: ReferenceLap | None = None) -> None:
        tips = self.corner_tips_for(lap, reference, own_best)
        t = self._t
        if self.corner_timing == "after":
            for r, parts in tips:
                text = t["corner"].format(n=r.corner.number, amount=speak_amount(r.time_loss, self.lang))
                if parts:
                    detail = t["join"].join(parts)
                    text += " " + detail[0].upper() + detail[1:] + "."
                self._say(text, PRIO_CORNER, "corner")
            return
        pending = []
        for r, parts in tips:
            start = r.ref_brake_pct
            if start is None:
                start = r.corner.span[0] if r.corner.span is not None else r.corner.start_pct
            text = t["tip"].format(n=r.corner.number, tips=t["join"].join(parts))
            trigger = _tip_trigger(self._reference_corners(reference)[0], start, text, self._chars_per_s)
            pending.append([trigger, text, r.corner.number, False, r.corner])
        # Tipps gelten für die nächste Runde; ohne neuen Zeitverlust bleibt es still
        self.pending_tips = sorted(pending, key=lambda tip: tip[0])

    def _reference_corners(self, ref: ReferenceLap, own: LapTrace | None = None) -> tuple[LapTrace, list[Corner]]:
        """own: eigene Runde; ihre Seitenkraft zeigt schnelle Kurven, wenn die Referenz keine enthält."""
        if self._corner_cache is None or self._corner_cache[0] is not ref:
            trace = LapTrace.from_lap(ref.lap)
            if own is not None and not any(trace.lat_accel):
                trace.lat_accel = own.lat_accel_at(trace.pct)
            self._corner_cache = (ref, trace, detect_corners(trace, track=self.track, track_length_m=self.track_length_m))
        return self._corner_cache[1], self._corner_cache[2]

    def toggle_quiet(self) -> str:
        """Funkstille an oder aus; gilt bis zum Ende der Session."""
        self.quiet = not self.quiet
        if self.quiet and (drop := getattr(self.speaker, "drop_below", None)):
            drop(PRIO_PIT)  # was noch wartet, käme sonst danach
        text = self._t["quiet_on" if self.quiet else "quiet_off"]
        self._say(text, PRIO_PIT, "info", answer=True)
        return text

    def _say(self, text: str, priority: int, kind: str, upset: bool = False, ttl: float | None = None, answer: bool = False) -> None:
        """answer: vom Fahrer verlangt, kommt auch bei Funkstille."""
        if self.quiet and not answer and kind not in QUIET_KINDS:
            return
        self.history.append({"time": time.time(), "kind": kind, "text": text})
        self.speaker.say(text, priority, upset=upset, **({} if ttl is None else {"ttl": ttl}))
