# myRaceEngineer

<img src="docs/logo.svg" alt="myRaceEngineer" width="420">

Live-Telemetrie-Analyse für iRacing, geschrieben in Python.

## Funktionen

**Live-Ansicht im Browser**
- Alles auf einer Seite: Delta zur Referenz, Rundenzeiten, Sektoren, Abstände, Sprit, Incidents, Wetter
- Warnband für das Wichtigste: Strafe, Flaggen, Überrundung, Schäden, falsche Reifen, knapper Sprit, Boxenstopp; je Modus wählbar
- Im Coaching: nächster Tipp, Ergebnis der letzten Kurve und die Kurven, die am meisten Zeit kosten
- Positionsanzeige mit deinen Nachbarn und Gegnern bis 10 Sekunden Abstand; andere Autos als Kreise; Balken am Rand, wenn jemand neben dir fährt
- Oben und unten tauschbar, z. B. für einen Bildschirm über dem Lenkrad
- Deutsch/Englisch, Hell/Dunkel

**Renningenieur (Sprachansagen, Deutsch/Englisch)**
- Rundenzeiten und Sektor-Deltas
- Eine einzelne Kurve üben: Tipps nur dazu, Ergebnis und Rückstand nach jeder Durchfahrt; wählbar im Dashboard, per Sprache („Diese Kurve üben“) oder Knopf (Coaching)
- Kurven-Tipps vor der Kurve (von selbst im Coaching): Bremspunkt, Tempo am Scheitel und am Ausgang, früher aufs Gas oder damit warten, wenn du sonst noch einmal lupfen musst; nur bei wiederholtem Zeitverlust und in kleinen Schritten; danach das Ergebnis gegen die übliche Zeit
- Bremssignal am Bremspunkt der Referenz; nach der Kurve, ob Bremsung und Gang gepasst haben
- Tempo auf längeren Geraden im Vergleich zur Runde davor, auch mit Hinweis auf Windschatten (Coaching)
- Nächste Kurve, Vorder- und Hintermann per Lenkradknopf abfragen, in jedem Modus
- Kurvennamen per Lenkradknopf ein- und ausschalten: vor jeder Kurve ihr Name, z. B. zum Streckenlernen; auch die Tipps nennen die Kurven beim Namen
- Coaching per Lenkradknopf oder Taste ein- und ausschalten, auch schon vor der Session
- Per Sprache ein- und ausschalten: „Kurvennamen an“, „Coaching aus“, „Spotter aus“, auch Bremssignal und einzelne Ansagen
- Reifen für den nächsten Boxenstopp (alle, eine Achse oder Seite, einzeln, Regen- oder Trockenreifen) per Lenkradknopf oder Sprechtaste bestellen, Sprit per Sprechtaste („40 Liter tanken“, „voll tanken“ oder „tanke bis zum Ziel“, die Menge rechnet die App aus), dazu Schnellreparatur und Scheibe; „bis ins Ziel tanken“, „nicht tanken“, Scheibe, Schnellreparatur und „alles abbestellen“ auch per Lenkradknopf (alles ab Werk aus); danach sagt der Renningenieur, was das Boxenmenü wirklich zeigt
- Funkstille per Lenkradknopf: nur noch Spotter, Flaggen, Schäden, Box, Nachrichten aus dem Team und Antworten
- Spracheingabe (ab Werk aus): Sprechtaste halten und frei fragen, z. B. „Reicht der Sprit?“, „Wer ist hinter mir?“ oder „Wo liegt Max?“ für Freunde; alles läuft auf dem eigenen Rechner. Ein Sprachtest zeigt, was ankommt; falsch Verstandenes lässt sich zuordnen und gilt ab sofort. Ein Mikrofontest zeigt den Pegel
- Vier Modi: Training, Qualifying und Rennen automatisch nach Sessionart, Coaching im Training per Schalter
- Ansage, wenn das Training noch 10 oder das Qualifying noch 5 Minuten läuft und wenn Training, Qualifying oder Rennen beendet ist (das Rennen erst, wenn es für alle vorbei ist)
- Spotter: wer links oder rechts neben dir fährt
- Flaggen, bei Gelb mit Entfernung zur Gefahrenstelle; Schäden und Motorwarnungen
- Je Modus wählbar, was angesagt wird, mit einem Hauptschalter je Ansage für alle Modi; jede Ansage lässt sich in den Einstellungen anhören

**Im Rennen**
- Rennstart: Restzeit in der Startaufstellung (angesagt und anstelle des Deltas), „Mach dich bereit“, Einführungsrunde und Safety-Car (auch bei Gelb im Rennen: kommt heraus, Tempo, fährt in die Box)
- Start-Briefing in der Startaufstellung: Startplatz, Vorder- und Hintermann, Sprit (mit Warnung bei gleicher Menge wie im Qualifying), Renndauer, Fahrhilfen, Wetter; jeder Teil abschaltbar
- Position und Abstände zu Vorder- und Hintermann in der Klasse; im Rennen auch, wenn einer von beiden an die Box fährt oder der Vordermann außer Sicht von der Strecke abkommt
- Profil mit vollem Namen und iRacing-ID, aus iRacing übernommen oder selbst eingetragen
- Mehrere Teams mit eigenen Mitgliedern und eigenem Stintplan; das aktive gilt im Rennen und für die Team-Verbindung
- Stintplan für Teamrennen: Fahrerfolge, Stints nach fester Zeit, festen Wechseln oder Tankfüllung und Pflichtstopps, auch einzeln in einer Tabelle bearbeitbar, auf Wunsch nur für ein bestimmtes iRacing-Event; im Rennen Anzeige und Erinnerung für den Fahrer und für den, der als Nächster dran ist, gefahrene Stints mit ihren wirklichen Zeiten und gegen Änderungen gesperrt; mit Namen für das Event; als Datei oder über die Team-Verbindung im Team geteilt; Fahrer mit Rufnamen und Profilbild aus Discord
- Anzeige in der Live-Ansicht, wenn die Session zum Event oder zur Liga aus dem Stintplan gehört
- Warteansicht, solange ein Teamkollege fährt: wann du dran bist (vor dem Rennen schon der geplante Ablauf), Position, Abstände und alle gefahrenen Runden des Autos mit Fahrer und Abstand zu dessen schnellster
- Boxenstopp live: Reparatur, Tankmenge, Reifen und Standzeit, für den Fahrer in der Boxengasse und für die Wartenden im Team
- Rundenverlauf in der Warteansicht als Balkendiagramm, die schnellste Runde in Lila
- Team-Verbindung über einen eigenen MQTT-Broker (z. B. EMQX Cloud Serverless oder HiveMQ Cloud): Tank, Verbrauch, Schäden und Incidents des Fahrers für alle, die warten, derselbe Stintplan bei allen und Nachrichten an den Fahrer, die ihm vorgelesen werden
- Rennverlauf: Restzeit, Halbzeit, Platzwechsel (die Stimme klingt erfreut oder enttäuscht), Zusammenfassung im Ziel
- Verkehr: wer dich überrundet, andere Klassen, Überrundete voraus mit Name und Runden Rückstand
- Natürliche Stimme (Piper) auf Klick aus den Einstellungen installieren, Deutsch und Englisch; ohne sie spricht die Stimme des Systems
- Kommentar nach Kontakten (abschaltbar, trocken oder deftig): erkennt klare Auffahrunfälle
- Sprit: Reichweite und Bedarf bis ins Ziel
- Boxenausfahrt (auch im Training): frei oder Auto kommt; im Rennen auch, ob es hinter dir platziert ist, dich überrundet oder nicht dein Gegner ist
- Boxenstopp: wann, wie viel tanken, ungefähre Position danach; Meter bis zur Boxeneinfahrt (je Strecke gelernt); in der Boxengasse Meter bis zum Standplatz, Tempolimit, zu spät ausgeschalteter Limiter, Reparaturzeit, geschätzte Standzeit und „Gleich fertig“
- Incidents: Grund, Punktestand und Abstand zur Strafe oder Disqualifikation, auch mit eigener Ligaregel
- Wetter und Reifenwahl: Urteil am Start, Warnung bei falschen Reifen, Hinweise bei Regen und Abtrocknen

**Referenzrunden**
- Eigene Bestzeit der Session oder Allzeit-Bestzeit
- Garage61: Team, Fahrer oder feste Runde
- Importierte Runden (CSV/JSON), ohne Garage61-Token
- Runden anderer Fahrer aus der laufenden Session
- Fairer Vergleich: Asphalttemperatur, Sprit und Nässe der Referenz zählen bei der Auswahl und bei den Kurven-Tipps mit

**Analyse und Setup**
- Aufzeichnung jeder Runde (60 Messungen pro Sekunde, im Stand eine) als CSV, dazu eine `session.json`
- Prüfung der Datenmenge beim Start: Hinweis und Ansage ab einer einstellbaren Größe (beides abschaltbar), auf Wunsch werden die ältesten Sessions gelöscht (nie die letzten 30 Tage oder die Bestzeiten)
- Runden- und Sektoranalyse, Vergleich zweier Runden, Kurve für Kurve
- Streckenkarte: deine letzte Runde und die Referenz als Linien auf der Fahrbahn mit Randsteinen, je Kurve mit Bremspunkt und Metern weiter außen oder innen; beim Fahren folgt sie dem Auto wie ein Navi, mit der nächsten Kurve voraus
- Statistik je Session: Durchschnitt, Konstanz, Potenzial
- Zusammenfassung nach der Fahrt: was eindeutig besser wurde, wo noch am meisten Zeit liegt (mit Tipp) und in welchen Kurven deine Runden schwanken; im Coaching auch angesagt
- Setup-Seite: geladenes Setup live, aufgebaut wie in der Garage von iRacing, mit markierten Änderungen, Reifenwerte nach dem Stint, Vergleich zweier Setups mit Rundenzeiten
- Setup-Assistent: erkennt aus mindestens 3 sauberen Runden Unter- und Übersteuern je Kurve, Rutscher und Dreher, schlägt bis zu drei kleine Änderungen vor, färbt sie im geladenen Setup grün, sobald sie in iRacing eingestellt sind, und zeigt danach, ob sie geholfen haben; wenn nicht, nennt er den nächsten Schritt, ebenso wenn du meldest, dass sich ein Wert in iRacing nicht weiter verstellen lässt. Verglichen werden nur Runden mit ähnlicher Streckentemperatur und Tankfüllung, nasse Runden getrennt. Aus Reifentemperaturen und ABS leitet er Vorschläge zu Sturz, Reifendruck und ABS ab, und die Reihenfolge der Schritte richtet sich nach dem Auto. Im Training und Coaching sagt der Renningenieur das Ergebnis an
- Setup-Dateien: alle `.sto` im Ordner von iRacing nach Anbieter (Coach Dave, GO, HYMO, …), Auto, Strecke, Saison und Art (Quali, Sprint, Endurance, Wet, Safe, …) filtern und sortieren, doppelte finden; geändert wird nichts

**Anwendung**
- Läuft im Hintergrund mit Tray-Symbol (Windows) und verbindet sich selbst mit iRacing
- Discord (Sprachkanal des lokal laufenden Programms): Kanal, Personen und wer spricht in der Live-Ansicht, Ansage wer kommt und geht
- Freundesliste mit Rufname, iRacing-Name und ID, Vorschläge aus den eigenen Garage61-Teams, mit Anzeige, wer in welchem Team ist; in der Zeitenliste hervorgehoben und dort mit einem Klick ergänzt
- Freunde ihrem Discord-Namen zuordnen: Beim Kommen und Gehen im Sprachkanal wird der Rufname angesagt, ihr Profilbild erscheint in der Live-Ansicht und in der Freundesliste
- Live-Ansicht schon vor dem Einsteigen: Sessionart, Restzeit, Wetter, Fahrerliste, Freunde, Bestzeiten und Ansagen
- Ansagen zu Freunden: wer in der Session ist (schon vor dem Einsteigen), Rundenzeiten, Platz und Abstand, Box, Ausritte; je Freund und je Modus abschaltbar, auch in der Demo;
  beim Start von Training und Qualifying die Bestzeiten der Freunde aus Garage61, auch als Liste mit deiner Bestzeit
- Asetek RaceHub: Warnung, wenn das bestätigte Force-Feedback-Preset der Wheelbase nicht zum Auto passt (z. B. F1 statt GT3)
- MAIRA (Marvin's Awesome iRacing App): eingestellte Stärke des Force Feedbacks und Clipping in der Live-Ansicht und auf Nachfrage per Sprache, nur gelesen, ab Werk aus
- Setup-Ordner von iRacing mit einem zweiten Ordner gleich halten, z. B. aus Google Drive, OneDrive oder von einem NAS, auf Wunsch nur bestimmte (Filter mit Platzhaltern und Vorschau); die Ordner lassen sich im Fenster von Windows aussuchen, gelöscht wird dabei nichts
- Ansagen von Discord und Asetek je Modus (Training, Qualifying, Rennen, Coaching) wählbar
- Einstellungen mit der Gruppe „Verbindungen“ für iRacing (mit Prüfung der Verbindung), Garage61, Discord, Asetek, MAIRA und den Setup-Ordner
- Alle Einstellungen im Dashboard, wirksam in der laufenden Session, gespeichert in `settings.json` im Datenordner
- Einstellungsseite „Updates“: laufende und neueste Version auf GitHub, geprüft beim Start der App; Hinweis in der Titelleiste und auf der Live-Seite sowie eine Ansage, wenn es etwas Neueres gibt (abschaltbar); mit dem Windows-Installer eingerichtet, lädt, prüft und installiert die App eine neue Version auf Klick und startet neu
- Startet sich nach einem Absturz oder Hänger selbst neu, mit Ansage und Protokoll; das Dashboard bleibt offen
- „Über“ in den Einstellungen: Urheber und Lizenztexte der App und aller fremden Teile
- Entwickler-Seite auf eigenem Port (abschaltbar): Einblick in die Anwendung, Auslöser zum Testen, Kurvennamen jeder Strecke anhören, Boxenbefehle per Sprache testen, Übersicht der Spracheingaben mit eigenen Wörtern, Personentest der Spracheingabe mit Protokoll, gespeicherte Daten löschen
- Demo ohne iRacing, mit Vor- und Zurückspulen: simuliertes Rennen auf einer erfundenen Strecke oder mit eigenen Aufzeichnungen, dazu kurze Abläufe (Boxenstopp, knapper Sprit, Boxenausfahrt, Kollision am Start, Regen, Überrundung, Strafe, Zweikampf, Flaggen, Schäden, Zieleinlauf)
- Linux: Dashboard, Demo, Analyse, Sprachausgabe und Lenkradknöpfe, aber keine Verbindung zu iRacing

## Stand

In Entwicklung. Alle Funktionen oben sind eingebaut.

**Bisher nur mit Simulator und Tests geprüft, noch nicht mit echtem iRacing:**
- [ ] Wetter und Reifenwahl
- [ ] Incident-Grenzen für Strafe und Disqualifikation
- [ ] Verkehr im Rennen, besonders mit mehreren Klassen
- [ ] Neue Live-Ansicht
- [ ] Spracheingabe unter Windows; Englisch ist noch gar nicht mit gesprochenen Sätzen geprüft

**Nur mit einem nachgebauten Client geprüft:**
- [ ] Discord

**Nur an wenigen echten Runden geprüft:**
- [ ] Setup-Assistent, vor allem Übersteuern und der Vergleich nach einer Änderung

## Installation

Windows, ohne Python und Git: Setup-Datei von der [Release-Seite](https://github.com/hthiery/myRaceEngineer/releases) laden und ausführen.

Schritt für Schritt, auch für Claude Code: [INSTALL.md](INSTALL.md). Zum Entwickeln:

Benötigt Python 3.11 oder neuer.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Benutzung

```powershell
mre                 # Tray-Anwendung: läuft im Hintergrund, Anzeige im Browser
mre live            # wartet auf iRacing, zeigt Live-Daten und zeichnet auf
mre live --sim      # Simulator statt iRacing
mre live --sim --fast --laps 5   # 5 simulierte Runden ohne Echtzeit
mre live --no-record             # nur anzeigen
mre live --dashboard             # zusätzlich Web-Dashboard mit Live-Ansicht
mre live --no-voice              # ohne Sprachansagen (Standard: an, --voice-lang en für Englisch)
mre dashboard                    # gespeicherte Sessions auswerten
mre voices                       # installierte Stimmen
mre say "Box, box"               # Sprachausgabe testen
```

Ohne iRacing: In den Einstellungen des Dashboards, Seite „Anzeige“, startet **Demo starten** ein simuliertes Rennen (ohne Aufzeichnung).

Runden schnellerer Fahrer: Garage61-Telemetrie (CSV/JSON) in der Analyse importieren und als Live-Referenz nutzen, ohne Token.

Die vollständige Dokumentation (Deutsch/Englisch) liegt in [docs/index.html](docs/index.html).
Wie der Code aufgebaut ist und zusammenspielt, steht in [docs/architektur.md](docs/architektur.md) (auch als [HTML-Seite](docs/architektur.html)).

### Datenordner

| Start | Einstellungen und Daten |
|---|---|
| aus dem Projektordner, Windows | `data/` im Projekt |
| aus dem Projektordner, Linux | `data/` im Projekt, wenn es den Ordner gibt, sonst wie installiert |
| installiert, Windows | `%LOCALAPPDATA%\myRaceEngineer` |
| installiert, Linux | `~/.config/myraceengineer` (Einstellungen), `~/.local/share/myraceengineer` (Aufzeichnungen, Importe, Stimmen), `~/.local/state/myraceengineer` (Protokoll), `~/.cache/myraceengineer` (Garage61) |

Ein `data/` mit eigenen Daten im aktuellen Verzeichnis geht vor, `--config` und `--data-dir` gelten vor allem anderen. Daten aus dem früheren `~/myRaceEngineer/data` ziehen beim ersten Start um. Aufzeichnungen landen in `sessions/<datum>_<strecke>/`.

## Tests

```powershell
pytest
ruff check   # wahrscheinliche Fehler
mypy         # Typen
oxlint       # JavaScript der Oberfläche, braucht kein Node.js
pytest --cov # Testabdeckung, am wenigsten geprüfte Dateien zuerst
```

## Paket bauen

```powershell
pip install build
git tag -a 0.2.0 -m "myRaceEngineer 0.2.0"   # die Version kommt aus dem letzten Git-Tag
python -m build          # erzeugt dist/myraceengineer-<version>-py3-none-any.whl
```

Auf dem Zielrechner: `pip install myraceengineer-<version>-py3-none-any.whl`.

**Windows-Installer** (`installer/`): eine Datei mit eigenem Python, allen Paketen und Lizenztexten; der Zielrechner braucht kein Python.
GitHub baut ihn bei jedem Tag und legt ihn an einen Release-Entwurf (`.github/workflows/installer.yml`). Von Hand, mit [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```powershell
python installer/build.py            # erzeugt installer/dist/myRaceEngineer-Setup-<version>.exe
python installer/build.py --folder   # nur der Programmordner installer/build/app
```

Die Paketversionen stehen mit Prüfsummen in `installer/requirements.txt`. Dependabot sucht einmal im Monat nach neuen Versionen und öffnet dafür Pull Requests (`.github/dependabot.yml`). Die Setup-Datei ist nicht signiert, Windows warnt daher beim ersten Start.

## Aufbau

```
src/myraceengineer/
  Start und Ablauf
    cli.py                  Kommando `mre`
    app.py                  Tray-Anwendung (Sessions, Menü)
    tray.py                 Windows-Tray-Symbol
    runtime.py              Gemeinsamer Kern von Tray-Anwendung und `mre live`
    feed.py                 Verarbeitungsschleife Telemetrie -> Session
    controller.py           Verbindet Einstellungen mit der laufenden Session
    version.py              Version aus dem letzten Git-Tag
    updates.py              Gibt es auf GitHub eine neuere Version?
    update_install.py       Neue Version auf Klick laden, prüfen und installieren (Windows-Installer)
    about.py                Urheber und Lizenzen der App und aller fremden Teile
    folders.py              Wo Einstellungen und Daten liegen (Windows, Linux, Entwicklung)
    migrations.py           Ältere Einstellungsdateien auf den aktuellen Aufbau bringen
    settings.py             Einstellungen prüfen und speichern
    devtools.py             Entwickler-Seite (eigener Webserver)
    laplog.py               Runden des Autos über einen Neustart merken
    pitlanes.py             Ein- und Ausfahrt der Boxengasse je Strecke merken
    watchdog.py             Wächter: Absturz und Hänger erkennen, protokollieren, neu starten
    iracing_check.py        Prüfung der iRacing-Anbindung in vier Stufen (iRacing, Simulator, Session, Telemetrie)
    asetek.py               Passt das Preset der Asetek-Wheelbase zum Auto?
    maira.py                Stärke und Clipping des Force Feedbacks aus MAIRA lesen
    balance.py              Unter- und Übersteuern, Rutscher und ABS aus den gefahrenen Runden
    setup_advice.py         Setup-Assistent: Befunde, Vorschläge und Vergleich mit dem vorigen Setup
    setupnews.py            Setup-Assistent beim Fahren: wann es etwas zu melden gibt
    setupfiles.py           Setup-Dateien: Anbieter, Auto, Strecke, Saison und doppelte erkennen
    setupsync.py            Setup-Ordner von iRacing mit einem zweiten Ordner gleich halten
    discord.py              Sprachkanal aus dem lokalen Discord-Client
    teamlink.py             Renndaten und Stintplan im Team teilen (MQTT)
    avatars.py              Eigenes Profilbild und die zugeordneter Freunde
    storage.py              Gespeicherte Daten zählen und löschen
    housekeeping.py         Datenmenge beim Start prüfen, alte Sessions auf Wunsch löschen
    devlog.py               Letzte Meldungen für die Entwickler-Seite
    demo.py                 Simulationsdemo (Knopf im Dashboard)
  Telemetrie
    telemetry/models.py     TelemetrySample, SessionInfo
    telemetry/source.py     Gemeinsame Schnittstelle der Quellen
    telemetry/iracing.py    Live-Quelle iRacing
    telemetry/expected.py   Prüft beim Verbinden, ob iRacing die Werte noch wie erwartet liefert
    telemetry/simulated.py  Simulator
    telemetry/replay.py     Demo mit aufgezeichneten Runden
  Session
    live.py                 LiveSession (Live-Zustand fürs Dashboard)
    laps.py                 LapDetector, ReferenceLap (Delta)
    alerts.py               Warnband der Live-Ansicht
    penalties.py            Incident-Grenzen
    briefing.py             Start-Briefing
    profile.py              Wer du bist: voller Name und iRacing-ID
    stintfile.py            Stintplan zum Weitergeben im Team
    teams.py                Teams: je Team ein Stintplan, eines ist aktiv
    stintlog.py             Gefahrene Stints über einen Neustart merken
    friends.py              Freundesliste: Fahrer wiedererkennen
  Beobachter
    watchers/aheadoff.py    Vordermann außer Sicht von der Strecke, mit Zeitverlust
    watchers/gaps.py        Abstände und Verkehr, Nachbarn an der Box
    watchers/rivals.py      Andere Fahrer: Zeitenliste und Runden
    watchers/friendwatch.py Freunde auf der Strecke: Runden, Platz, Box, Ausritte
    watchers/pit.py         Boxenstopp: Zeitpunkt, Spritmenge, Position danach, Boxengasse
    watchers/pitstop.py     Was beim Boxenstopp passiert: Tanken, Reifen, Reparatur
    watchers/stopclock.py   Standzeit beim Boxenstopp schätzen (Tanken, Reifen, Reparatur)
    watchers/rejoin.py      Boxenausfahrt: Strecke frei oder wer kommt
    watchers/fuel.py        Verbrauch, Reichweite, Bedarf
    watchers/spotter.py     Wer neben dir fährt
    watchers/flags.py       Flaggen
    watchers/hazard.py      Gefahrenstelle bei Gelb
    watchers/damage.py      Schäden und Motorwarnungen
    watchers/contact.py     Wer hat wen getroffen
    watchers/progress.py    Restzeit, Platzwechsel, Zusammenfassung
    watchers/start.py       Ablauf vor dem Rennstart
    watchers/straights.py   Tempo auf den Geraden gegenüber der Runde davor
    watchers/stints.py      Stintplan: Fahrerwechsel und Pflichtstopps
    watchers/teammate.py    Warteansicht: Platz und Abstände, während ein Teamkollege fährt
    watchers/position.py    Lage des Autos neben der Linie und in der Boxengasse, für die Karte
    watchers/carlaps.py     Runden des Autos mit Fahrer
    watchers/session_end.py Ende von Training, Qualifying und Rennen
    watchers/weather.py     Regen, Streckennässe und Reifenwahl
  Renningenieur
    events.py               Ereignisse der Beobachter für den Renningenieur
    engineer.py             RaceEngineer: was wann angesagt wird
    callouts/base.py        Gemeinsames aller Ansagen: Sprechen, Funkstille, Verlauf, Vorrang
    callouts/friends.py     Ansagen zu Freunden und Discord
    callouts/pit.py         Ansagen zu Sprit, Boxenstopp und Boxenausfahrt
    callouts/race.py        Ansagen zu Spotter, Flaggen, Schäden, Rennverlauf und Start
    callouts/stints.py      Ansagen zum Stintplan
    callouts/setup.py       Ansagen des Setup-Assistenten
    callouts/team.py        Nachrichten aus dem Team
    callouts/questions.py   Antworten auf Fragen des Fahrers und Rückfragen
    callouts/incidents.py   Ansagen zu Incidents, Strafen und Kontakten
    callouts/coaching.py    Coaching: Tipps zu Kurven, Ergebnis danach, Bremssignal und Urteil
    callouts/debrief.py     Zusammenfassung nach der Fahrt
    callouts/briefing.py    Start-Briefing und Wetter
    callouts/neighbours.py  Ansagen zu Abständen, Verkehr und Platz nach Bestzeit
    phrases.py              Ansagetexte DE/EN
    samples.py              Beispielansagen zum Anhören
    pitorders.py            Boxenstopp bestellen: was gemeint ist und ob das Boxenmenü es übernommen hat
    numberwords.py          Zahlwörter für gesprochene Mengen
    understanding.py        Frei formulierte Fragen und Befehle verstehen
    listening.py            Spracheingabe: Sprechtaste, Hörprozess, Sprachmodell laden
    cornertest.py           Kurvennamen einer Strecke anhören (Entwickler-Seite)
    tyretest.py             Boxenbefehle per Sprache testen (Entwickler-Seite)
    persontest.py           Personentest der Spracheingabe: Aufgaben, Protokoll, Auswertung
    practice.py             Kurve zum Üben per Sprache wählen: welche gemeint ist
    switches.py             Funktionen per Sprache ein- und ausschalten: was gemeint ist und was sich ändert
    phrasebook.py           Eigene Wendungen der Spracheingabe lernen, Sätze des Sprachtests
    buttons.py              Lenkradknöpfe und Tasten für Abfragen, Reifen, Funkstille und Sprechtaste
    voice/                  Sprachausgabe, Bremssignal, Mikrofon und Spracherkennung
  Analyse und Daten
    recorder.py             Speichern von Runden
    folderpick.py           Ordner im Auswahlfenster von Windows aussuchen
    files.py                Dateien sicher schreiben: erst daneben, dann ersetzen
    analysis.py             Sektoren, Rundenvergleich, Kurvenerkennung
    debrief.py              dieselbe Zusammenfassung für aufgezeichnete Sessions
    conditions.py           Asphalttemperatur, Sprit und Nässe: wie fair ist der Vergleich mit der Referenz
    voice/cornerspeech.py  Lautschrift für Kurvennamen, die Piper falsch liest
    cornernames.py          Kurvennamen; die Daten stehen in corner_names.json (lovely-track-data, CC BY-NC-SA 4.0)
    tracks.py               Offizielle Kurvennummern (Road America, Monza)
    tracksurface.py         Fahrbahn und Randsteine aus den eigenen Fahrten schätzen
    trackmap.py             Streckenkarte: letzte Runde und Referenz als Linien, Vergleich je Kurve
    setups.py               Setup und Reifenwerte aufzeichnen und vergleichen
    garage61.py             Anbindung an Garage61
    imports.py              Import heruntergeladener Runden (CSV/JSON)
  Oberfläche
    webserver.py            Webserver für Dashboard und Entwickler-Seite, lehnt belegte Ports ab
    dashboard/              Webserver und Browser-Oberfläche
```

## Lizenz

© 2026 Heiko Thiery, [PolyForm Noncommercial License 1.0.0](LICENSE.md): Nutzen, Ändern und Weitergeben ist für nicht kommerzielle Zwecke erlaubt.
Die Kurvennamen in `corner_names.json` sind bearbeitete Daten aus [lovely-track-data](https://github.com/Lovely-Sim-Racing/lovely-track-data) von Lovely Sim Racing und stehen unter CC BY-NC-SA 4.0. Fremde Teile behalten ihre eigenen Lizenzen; alle stehen unter „Einstellungen → Über & Entwickler“ (`about.py`).
