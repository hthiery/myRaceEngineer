# myRaceEngineer

Live-Telemetrie-Analyse für iRacing, geschrieben in Python.

## Funktionen

**Live-Ansicht im Browser**
- Alles auf einer Seite: Delta zur Referenz, Rundenzeiten, Sektoren, Abstände, Sprit, Incidents, Wetter
- Warnband für das Wichtigste: Strafe, Flaggen, Überrundung, Schäden, falsche Reifen, knapper Sprit, Boxenstopp
- Positionsanzeige mit deinen Nachbarn und Gegnern bis 10 Sekunden Abstand; andere Autos als Kreise; Balken am Rand, wenn jemand neben dir fährt
- Oben und unten tauschbar, z. B. für einen Bildschirm über dem Lenkrad
- Deutsch/Englisch, Hell/Dunkel

**Renningenieur (Sprachansagen, Deutsch/Englisch)**
- Rundenzeiten und Sektor-Deltas
- Kurven-Tipps vor der Kurve: Bremspunkt, Tempo am Scheitel, früher aufs Gas; danach das Ergebnis
- Bremssignal am Bremspunkt der Referenz
- Nächste Kurve, Vorder- und Hintermann per Lenkradknopf abfragen
- Drei Modi: Training, Coaching und Rennen, von Hand oder automatisch nach Sessionart
- Spotter: wer links oder rechts neben dir fährt
- Flaggen, bei Gelb mit Entfernung zur Gefahrenstelle; Schäden und Motorwarnungen
- Je Modus wählbar, was angesagt wird; jede Ansage lässt sich in den Einstellungen anhören

**Freund im Blick**
- Beim Start seine Bestzeiten auf der Strecke (Garage61 und aus gemeinsamen Sessions)
- Seine Rundenzeiten, Platz und Abstand zu dir, Box, Ausritte, Positionswechsel
In der Demo heißt der Gegner direkt vor dir wie dein Freund, und die Demo drückt selbst ein paar Knöpfe (FFB, Freund, Sprit, Boxenbefehle).

**Stintplan (lange Rennen)**
- Fahrerreihenfolge, Stintlänge oder feste Wechselzeiten, Vor-/Nachlauf und Pflichtstopps unter Einstellungen → Stintplan
- Erinnerungen an den Boxenstopp; wer als Nächster dran ist, wird vorgewarnt (dafür läuft die App mit demselben Plan auch bei ihm)
- Plan im Dashboard und im Overlay; iRacing liefert weder Pflichtstopps noch alle Teamfahrer, beides wird eingetragen

**Befehle und Overlay**
- Per Lenkradknopf, Taste oder Stimme: Reifen, Nachtanken, Schnellreparatur, Scheibe; Fragen nach Sprit, Platz, Rundenzeit, Restzeit, Freund; Funkstille
- FFB-Stärke aus MAIRA: beim Start und auf Nachfrage
- Auf Wunsch automatisches Nachtanken im Rennen; Ansage, wenn Vorder- oder Hintermann an die Box geht
- Sprachbefehle offline mit Vosk (`pip install -e ".[listen]"`, Modell nach `data/vosk/`)
- Overlay mit durchsichtigem Hintergrund unter `/overlay.html`, z. B. für OpenKneeboard in VR

**Im Rennen**
- Start-Briefing in der Startaufstellung: Startplatz, Sprit, Fahrhilfen, Wetter
- Position und Abstände zu Vorder- und Hintermann in der Klasse
- Rennverlauf: Restzeit, Halbzeit, Platzwechsel, Zusammenfassung im Ziel
- Verkehr: wer dich überrundet, andere Klassen, Überrundete voraus
- Kommentar nach Kontakten (abschaltbar, trocken oder deftig): erkennt klare Auffahrunfälle
- Sprit: Reichweite und Bedarf bis ins Ziel
- Boxenstopp: wann, wie viel tanken, ungefähre Position danach; in der Boxengasse Meter bis zum Standplatz, Tempolimit, Limiter und Reparaturzeit
- Incidents: Grund, Punktestand und Abstand zur Strafe oder Disqualifikation, auch mit eigener Ligaregel
- Wetter und Reifenwahl: Urteil am Start, Warnung bei falschen Reifen, Hinweise bei Regen und Abtrocknen

**Referenzrunden**
- Eigene Bestzeit der Session oder Allzeit-Bestzeit
- Garage61: Team, Fahrer oder feste Runde
- Importierte Runden (CSV/JSON), ohne Garage61-Token
- Runden anderer Fahrer aus der laufenden Session

**Analyse und Setup**
- Aufzeichnung jeder Runde (60 Messungen pro Sekunde) als CSV, dazu eine `session.json`
- Runden- und Sektoranalyse, Vergleich zweier Runden, Kurve für Kurve
- Statistik je Session: Durchschnitt, Konstanz, Potenzial
- Setup-Seite: geladenes Setup, Reifenwerte nach dem Stint, Vergleich zweier Setups mit Rundenzeiten

**Anwendung**
- Läuft im Hintergrund mit Tray-Symbol (Windows) und verbindet sich selbst mit iRacing
- Discord (Sprachkanal des lokal laufenden Programms): Kanal, Personen und wer spricht in der Live-Ansicht, Ansage wer kommt und geht
- Alle Einstellungen im Dashboard, wirksam in der laufenden Session, gespeichert in `data/settings.json`
- Startet sich nach einem Absturz oder Hänger selbst neu, mit Ansage und Protokoll; das Dashboard bleibt offen
- Entwickler-Seite auf eigenem Port (abschaltbar): Einblick in die Anwendung, Auslöser zum Testen, gespeicherte Daten löschen
- Demo ohne iRacing: simuliertes Rennen auf einer erfundenen Strecke oder mit eigenen Aufzeichnungen, dazu kurze Abläufe (Boxenstopp, Kollision am Start, Regen, Überrundung, Strafe, Zweikampf, Flaggen, Schäden, Zieleinlauf)
- Linux: Dashboard, Demo, Analyse, Sprachausgabe und Lenkradknöpfe, aber keine Verbindung zu iRacing

## Stand

In Entwicklung. Alle Funktionen oben sind eingebaut.

**Bisher nur mit Simulator und Tests geprüft, noch nicht mit echtem iRacing:**
- [ ] Wetter und Reifenwahl
- [ ] Incident-Grenzen für Strafe und Disqualifikation
- [ ] Verkehr im Rennen, besonders mit mehreren Klassen
- [ ] Neue Live-Ansicht

**Nur mit einem nachgebauten Client geprüft:**
- [ ] Discord

**Geplant:**
- [ ] Setup-Vorschläge

## Installation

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
mre voices                       # installierte Windows-Stimmen
mre say "Box, box"               # Sprachausgabe testen
```

Ohne iRacing: In der Live-Ansicht des Dashboards startet **Demo starten** ein simuliertes Rennen (ohne Aufzeichnung).

Runden schnellerer Fahrer: Garage61-Telemetrie (CSV/JSON) in der Analyse importieren und als Live-Referenz nutzen, ohne Token.

Die vollständige Dokumentation (Deutsch/Englisch) liegt in [docs/index.html](docs/index.html).

Aufzeichnungen landen in `data/sessions/<datum>_<strecke>/`.

## Tests

```powershell
pytest
```

## Paket bauen

```powershell
pip install build
git tag -a 0.2.0 -m "myRaceEngineer 0.2.0"   # die Version kommt aus dem letzten Git-Tag
python -m build          # erzeugt dist/myraceengineer-<version>-py3-none-any.whl
```

Auf dem Zielrechner: `pip install myraceengineer-<version>-py3-none-any.whl`.
Wer dort kein Python haben möchte, baut mit PyInstaller eine `.exe`.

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
    settings.py             Einstellungen prüfen und speichern
    devtools.py             Entwickler-Seite (eigener Webserver)
    pit.py                  Boxenstopp: Zeitpunkt, Spritmenge, Position danach, Boxengasse
    watchdog.py             Wächter: Absturz und Hänger erkennen, protokollieren, neu starten
    discord.py              Sprachkanal aus dem lokalen Discord-Client
    storage.py              Gespeicherte Daten zählen und löschen
    devlog.py               Letzte Meldungen für die Entwickler-Seite
    demo.py                 Simulationsdemo (Knopf im Dashboard)
  Telemetrie
    telemetry/models.py     TelemetrySample, SessionInfo
    telemetry/source.py     Gemeinsame Schnittstelle der Quellen
    telemetry/iracing.py    Live-Quelle iRacing
    telemetry/simulated.py  Simulator
    telemetry/replay.py     Demo mit aufgezeichneten Runden
  Session
    live.py                 LiveSession (Live-Zustand fürs Dashboard)
    laps.py                 LapDetector, ReferenceLap (Delta)
    contact.py              Wer hat wen getroffen
    spotter.py              Wer neben dir fährt
    flags.py                Flaggen
    hazard.py               Gefahrenstelle bei Gelb
    damage.py               Schäden und Motorwarnungen
    progress.py             Restzeit, Platzwechsel, Zusammenfassung
    alerts.py               Warnband der Live-Ansicht
    fuel.py                 Verbrauch, Reichweite, Bedarf
    gaps.py                 Abstände und Verkehr
    commands.py             Boxenbefehle und Abfragen
    ffb.py                  FFB-Stärke aus MAIRA
    voicecmd.py             Sprachbefehle (Vosk)
    friend.py               Freund: Bestzeiten, Platz, Runden, Ereignisse
    penalties.py            Incident-Grenzen
    weather.py              Regen, Streckennässe und Reifenwahl
    briefing.py             Start-Briefing
    rivals.py               Andere Fahrer: Zeitenliste und Runden
  Renningenieur
    engineer.py             RaceEngineer (Ansagen DE/EN)
    samples.py              Beispielansagen zum Anhören
    buttons.py              Lenkradknöpfe und Tasten für Abfragen
    voice/                  Sprachausgabe und Bremssignal
  Analyse und Daten
    recorder.py             Speichern von Runden
    analysis.py             Sektoren, Rundenvergleich, Kurvenerkennung
    tracks.py               Offizielle Kurvennummern (Road America, Monza)
    setups.py               Setup und Reifenwerte aufzeichnen und vergleichen
    garage61.py             Anbindung an Garage61
    imports.py              Import heruntergeladener Runden (CSV/JSON)
  Oberfläche
    dashboard/              Webserver und Browser-Oberfläche
```
