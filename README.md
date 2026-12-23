# myRaceEngineer

Live-Telemetrie-Analyse für iRacing, geschrieben in Python.

## Stand

- [x] Live-Telemetrie aus iRacing lesen (`pyirsdk`, 60 Hz)
- [x] Simulator zum Entwickeln ohne iRacing
- [x] Rundenerkennung mit interpolierter Rundenzeit, Erkennung von Out-Laps und Boxenrunden
- [x] Live-Delta zur eigenen Bestzeit
- [x] Aufzeichnung: eine CSV-Datei pro Runde und eine `session.json`
- [x] Web-Dashboard (Deutsch/Englisch): Live-Ansicht, Runden- und Sektoranalyse, Rundenvergleich
- [x] Sprachansagen (Deutsch/Englisch): Sektor-Deltas, Rundenzeiten, Kurven-Tipps vor der Kurve (später bremsen, mehr Speed am Scheitel, früher aufs Gas)
- [x] Einstellungsseite im Dashboard (wirkt sofort in der laufenden Session)
- [x] Vergleich mit Garage61 (Analyse und Live-Delta; Team, Fahrer oder feste Runde als Referenz)
- [x] Modus Training / Coaching (Kurven-Tipps zur Referenz, Ergebnis nach der Kurve, Abfrage per Lenkradknopf) / Rennen (umschaltbar oder automatisch nach Sessionart)
- [x] Persönliche Bestzeit über alle Sessions als Referenz
- [x] Sprit-Rechner (Reichweite, Bedarf bis ins Ziel) mit Ansagen
- [x] Incidents: Ansage, Runde zählt nicht als Bestzeit
- [x] Session-Statistik: Ø, Konstanz, Potenzial
- [x] Abstände zu Vorder-/Hintermann im Rennen
- [x] Start-Briefing in der Startaufstellung (Startplatz, Sprit, Fahrhilfen, Wetter)
- [x] Wetter und Reifenwahl: Urteil am Start, Warnung bei falschen Reifen, Hinweise bei Regen und Abtrocknen
- [x] Setup-Seite: geladenes Setup, Reifenwerte nach dem Stint, Vergleich zweier Setups mit Rundenzeiten
- [ ] Setup-Vorschläge

## Installation (Entwicklung)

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
python -m build          # erzeugt dist/myraceengineer-<version>-py3-none-any.whl
```

Auf dem Zielrechner: `pip install myraceengineer-<version>-py3-none-any.whl`.
Wer dort kein Python haben möchte, baut mit PyInstaller eine `.exe`.

## Aufbau

```
src/myraceengineer/
  telemetry/models.py     TelemetrySample, SessionInfo
  telemetry/iracing.py    Live-Quelle iRacing
  telemetry/simulated.py  Simulator-Quelle
  laps.py                 LapDetector, ReferenceLap (Delta)
  live.py                 LiveSession (Live-Zustand fürs Dashboard)
  recorder.py             Speichern und Laden von Runden
  analysis.py             Sektoren, Resampling, Rundenvergleich, Kurvenerkennung
  tracks.py               Offizielle Kurvennummern (Road America, Monza)
  weather.py              Regen, Streckennässe und Reifenwahl
  setups.py               Setup und Reifenwerte aufzeichnen und vergleichen
  feed.py                 Verarbeitungsschleife Telemetrie -> Session
  buttons.py              Lenkradknopf/Taste für die Abfrage der nächsten Kurve
  imports.py              Import heruntergeladener Runden (CSV/JSON)
  demo.py                 Simulationsdemo (Knopf im Dashboard)
  engineer.py             RaceEngineer (Ansagen DE/EN)
  voice/                  Sprachausgabe über Windows-Stimmen
  dashboard/              Webserver und Oberfläche
  runtime.py              Gemeinsamer Kern von Tray-Anwendung und `mre live`
  app.py                  Tray-Anwendung (Sessions, Menü)
  tray.py                 Windows-Tray-Symbol
  cli.py                  Kommando `mre`
```
