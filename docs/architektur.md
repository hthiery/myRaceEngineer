# Architektur von myRaceEngineer

Für alle, die am Code arbeiten: aus welchen Teilen die Anwendung besteht, wie sie zusammenspielen und welche Regeln dabei gelten. Bedienung und Installation stehen in [index.html](index.html).

## Überblick

myRaceEngineer ist ein Renningenieur für iRacing. Die Anwendung liest während der Fahrt die Telemetrie, sagt an, was der Fahrer wissen muss, zeichnet Runden auf und zeigt alles in einem Dashboard im Browser.

![Kontext: myRaceEngineer und die Systeme ringsum](img/architektur-kontext.svg)

Diese Ziele prägen den Aufbau:

- **Die Telemetrie wartet auf niemanden.** iRacing liefert 60 Messpunkte pro Sekunde. Sprechen, Speichern und Netzwerkzugriffe laufen deshalb in eigenen Threads oder Prozessen.
- **Alles geht auch ohne iRacing.** Simulator und aufgezeichnete Runden liefern dieselben Daten wie iRacing. So lassen sich Demo und Tests auch unter Linux ausführen.
- **Wenig Abhängigkeiten.** Zur Laufzeit sind nur `pyirsdk`, `paho-mqtt` (Team-Verbindung) und `vosk` (Spracheingabe) nötig. Der Webserver stammt aus der Standardbibliothek, die Oberfläche ist JavaScript ohne Build-Schritt.
- **Ein Fehler beendet nicht die Fahrt.** Fällt ein Nebendienst aus (Stimme, Garage 61, Discord), läuft der Rest weiter. Stürzt die Anwendung ab, startet ein Wächter sie neu.

## Der Weg eines Messpunkts

![Datenfluss vom Messpunkt bis zur Ansage und zur Anzeige](img/architektur-datenfluss.svg)

1. Eine **Quelle** liefert Messpunkte (`TelemetrySample`).
2. **`feed()`** gibt jeden Messpunkt an `LiveSession.process()` weiter und fragt langsamere Daten in eigenen Abständen ab.
3. **`LiveSession`** erkennt Runden, berechnet Delta und Sprit und füttert die Beobachter.
4. **Beobachter** wie `PitWatcher` oder `FlagWatcher` machen aus Rohwerten Ereignisse.
5. **`RaceEngineer`** prüft, ob diese Art von Ansage eingeschaltet ist, formuliert den Text und gibt ihm eine Priorität.
6. Der **`Speaker`** reiht die Ansage ein und spricht sie in seinem eigenen Thread.
7. Unabhängig davon holt der **`DashboardServer`** den Zustand mit `snapshot()` ab und schickt ihn an den Browser.

So oft fragt `feed()` die Quelle ab:

| Daten | Methode der Quelle | Abstand | Wofür |
|---|---|---|---|
| Messpunkt | `samples()` | jeder, 60 pro Sekunde | Runden, Delta, Bremspunkt |
| Strecke und Flaggen | `track_info()` | 0,1 s | Spotter, Flaggen, Schäden, Rennverlauf |
| Box | `pit_info()` | 0,2 s | Boxengasse, Tempolimit, Boxenstopp |
| Autos | `cars()` | 0,25 s | Abstände, Verkehr, Freunde, Boxenausfahrt |
| Session-Daten | `briefing_info()` | 1 s | Briefing, Wetter, Incident-Grenzen |
| Setup und Reifen | `setup_info()`, `tyre_info()` | 1 s | Setup je Runde; Reifen nur in der Boxengasse |
| Sessionart | `current_session_type()` | 2 s | Moduswechsel, IDs der Freunde nachtragen |

Diese Methoden sind freiwillig: `feed()` sucht sie mit `getattr`. Fehlt eine, entfällt nur der Teil, der sie braucht. Pflicht sind `connect()`, `session_info()`, `samples()` und `close()` (`telemetry/source.py`).

## Bausteine

### Telemetriequellen

| Modul | Aufgabe |
|---|---|
| `telemetry/models.py` | Gemeinsames Datenmodell: `TelemetrySample`, `SessionInfo` |
| `telemetry/source.py` | Schnittstelle `TelemetrySource` |
| `telemetry/iracing.py` | Live-Daten aus iRacing über `pyirsdk`, nur Windows |
| `telemetry/simulated.py` | Simulator auf einer erfundenen Strecke, dazu die Abläufe (`SCENARIOS`) |
| `telemetry/replay.py` | Fährt aufgezeichnete Runden nach, baut auf dem Simulator auf |

**Regel:** Neue Telemetrie kommt in `iracing.py` und `simulated.py` in derselben Form dazu. Sonst lässt sie sich weder vorführen noch testen.

### Session und Beobachter

`LiveSession` (`live.py`) hält den Zustand einer Session und besitzt die meisten Beobachter; sie liegen in `watchers/`. Ein Beobachter bekommt Sitzungszeit und Rohwerte und liefert Ereignisse, meist als feste Klassen aus `events.py`. Er spricht nicht und liest die gespeicherten Einstellungen nicht selbst; was er braucht, bekommt er übergeben. Dadurch lässt er sich ohne iRacing, Stimme und Dateien testen.

| Modul | Beobachtet |
|---|---|
| `laps.py` | Runden erkennen, Referenzrunde und Delta |
| `watchers/fuel.py` | Verbrauch, Reichweite, Bedarf bis zum Ziel |
| `watchers/gaps.py` | Abstände, Verkehr, Nachbarn an der Box |
| `watchers/pit.py`, `watchers/stopclock.py`, `pitlanes.py` | Boxenstopp, Standzeit, Lage der Boxengasse je Strecke |
| `watchers/rejoin.py` | Boxenausfahrt: frei, oder wer kommt |
| `watchers/spotter.py` | Autos neben dir |
| `watchers/flags.py`, `watchers/hazard.py` | Flaggen und die Gefahrenstelle bei Gelb |
| `watchers/damage.py` | Schäden und Motorwarnungen |
| `watchers/contact.py` | Wer wen getroffen hat; gehört dem `RaceEngineer` |
| `watchers/progress.py` | Restzeit, Platzwechsel, Zusammenfassung |
| `watchers/weather.py`, `briefing.py`, `penalties.py` | Reifenwahl, Start-Briefing, Incident-Grenzen; nutzt der `LiveController` |
| `watchers/rivals.py`, `friends.py`, `watchers/friendwatch.py` | Andere Fahrer, Freundesliste, Freunde auf der Strecke |
| `setups.py` | Setup und Reifenwerte je Runde |

### Renningenieur und Stimme

`RaceEngineer` (`engineer.py`) entscheidet, was wann gesagt wird, und formuliert auf Deutsch oder Englisch. Runden und Sektoren sagt er selbst an, alle übrigen Ansagen liegen nach Themen getrennt im Ordner `callouts/`; `RaceEngineer` fügt sie zusammen. Die Texte stehen in `phrases.py`. Bei Funkstille kommen nur noch Spotter, Flaggen, Schäden, Box und Boxenausfahrt, dazu Antworten auf Knopfdruck.

Wartet mehr als eine Ansage, kommt die mit der höchsten Priorität zuerst:

| Priorität | Ansagen |
|---|---|
| 6 | Spotter |
| 5 | Flaggen, Boxenausfahrt |
| 4 | Box, Schäden |
| 3 | Rundenzeit, Incidents, Wetter, dichter Hintermann |
| 2 | Kurven, Sprit, Abstände, Rennverlauf |
| 1 | Sektoren, Freunde |
| 0 | Discord |

Eine laufende Ansage wird nicht unterbrochen. Was länger als 8 Sekunden wartet, verfällt. Manche Ansagen haben eine eigene Frist: beim Spotter 1,5 Sekunden, bei der Boxenausfahrt 3, bei Discord 15.

`voice/speaker.py` nimmt die erste Stimme, die zur Verfügung steht: Piper (eigener Prozess, `voice/piper_worker.py`), sonst eSpeak NG unter Linux oder die Windows-Stimme über PowerShell, sonst Text auf der Konsole. Das Bremssignal (`voice/cue.py`) umgeht die Warteschlange, denn es muss auf den Punkt kommen.

### Steuerung

| Modul | Aufgabe |
|---|---|
| `app.py`, `tray.py` | Tray-Anwendung: wartet auf iRacing, führt eine Session nach der anderen |
| `cli.py` | Kommando `mre`; `mre live` begleitet eine Session in der Konsole |
| `runtime.py` | Was einzelne Sessions überdauert: Dashboard, Demo, Knöpfe, Discord. Eine Session läuft von `begin()` bis `end()` |
| `controller.py` | `LiveController` verbindet Einstellungen und laufende Session: Stimme, Modus, Referenzrunde, Briefing |
| `alerts.py` | Wählt höchstens zwei Meldungen für das Warnband |
| `settings.py`, `migrations.py` | Einstellungen prüfen, speichern, ältere Dateien umstellen |
| `demo.py` | Dieselbe Verarbeitung mit simulierter Quelle, ohne Aufzeichnung |
| `buttons.py`, `samples.py` | Knöpfe am Lenkrad, Beispielansagen |
| `watchdog.py` | Wächter und Selbstprüfung |

Eine echte Session hat immer Vorrang: `begin()` beendet eine laufende Demo und sperrt sie bis `end()`.

### Daten und Dienste

| Modul | Aufgabe |
|---|---|
| `recorder.py` | Schreibt eine CSV-Datei je Runde und `session.json`, während der Fahrt in einem eigenen Thread (`BackgroundRecorder`) |
| `analysis.py`, `tracks.py` | Sektoren, Kurven, Rundenvergleich, offizielle Kurvennummern |
| `garage61.py`, `imports.py` | Runden von Garage 61 laden oder aus Dateien importieren |
| `discord.py` | Liest den Sprachkanal aus dem lokalen Discord-Client |
| `asetek.py`, `iracing_check.py` | Preset der Wheelbase, Prüfung der iRacing-Anbindung |
| `folders.py` | Einzige Stelle, die entscheidet, wo Dateien liegen |
| `storage.py`, `devlog.py`, `version.py`, `updates.py` | Daten zählen und löschen, letzte Meldungen, Version, neuere Version auf GitHub |

### Oberfläche

`dashboard/server.py` liefert die Seite, die JSON-API aus `dashboard/api.py` (je Adresse eine kleine Funktion) und den Datenstrom `/api/live/stream` (Server-Sent Events). Der Strom enthält drei Arten von Nachrichten:

| Nachricht | Inhalt | Wann |
|---|---|---|
| `fast` | Delta, Zeit, Geschwindigkeit und andere schnelle Werte | bis zu 30-mal pro Sekunde |
| `state` | der ganze Zustand | höchstens alle 0,25 s |
| `ping` | Lebenszeichen | nach 2 s ohne andere Nachricht |

`fast` und `state` werden nur gesendet, wenn sich etwas geändert hat. Die Liste aller API-Adressen steht am Anfang von `dashboard/api.py`.

Die Seite selbst besteht aus `index.html`, `app.js`, `i18n.js` und `style.css` unter `dashboard/static/`. Der Server liest sie bei jeder Anfrage neu: Änderungen an der Oberfläche brauchen nur ein Neuladen, Änderungen an Python einen Neustart. Eine neue Seite kann deshalb auf einen älteren Server treffen, und `app.js` muss mit fehlenden Feldern zurechtkommen.

Die Entwickler-Seite (`devtools.py`, `dev.html`, `dev.js`) ist ein eigener Server auf dem nächsten Port. Sie ist ab Werk aus.

## Prozesse und Threads

![Prozesse und Threads der Tray-Anwendung](img/architektur-prozesse.svg)

Die Tray-Anwendung läuft in zwei Prozessen: außen der Wächter, innen die eigentliche Anwendung. Dazu kommt je nach Stimme ein Sprachprozess. `mre live` läuft ohne Wächter.

**Sperren.** `LiveSession` schützt ihren Zustand mit einem einzigen Lock. Die Telemetrie-Schleife schreibt darunter, Webserver und Knöpfe lesen darunter. Auch die Ereignisse gehen unter diesem Lock an den Ingenieur. Er darf deshalb nicht warten: `say()` reiht nur ein.

**Aufzeichnung.** `LiveSession` reicht fertige Runden nur weiter, der Thread `recorder` speichert sie der Reihe nach. Danach prüft er, ob es eine neue Allzeit-Bestzeit ist. Am Ende einer Session wartet `Runtime` bis zu 10 Sekunden, bis alles gespeichert ist. Scheitert eine Runde, steht das im Protokoll, und die Aufzeichnung geht weiter.

**Einstellungen.** `SettingsStore.get()` liefert eine Kopie. `update()` prüft, speichert und ruft danach die Abonnenten auf, und zwar in dem Thread, der die Änderung ausgelöst hat. Langes wie das Laden einer Garage-61-Runde startet der `LiveController` in einem eigenen Thread.

### Wächter

- Die Anwendung prüft sich alle 3 Sekunden: Läuft die Telemetrie-Schleife? Antwortet das Dashboard? Nur dann schickt sie ein Lebenszeichen.
- Bleibt es 20 Sekunden aus (beim Start 90), beendet der Wächter die Anwendung und startet sie neu.
- Zwischen Neustarts wartet er zunehmend länger, höchstens 30 Sekunden. Nach 5 Neustarts in 10 Minuten gibt er auf.
- Fällt nur die Stimme aus, startet die Anwendung sie selbst neu.

## Einstellungen und Dateien

`DEFAULTS` in `settings.py` legt jeden Schlüssel fest. `validate()` lehnt Unbekanntes ab. Beim Laden ersetzt die Anwendung ungültige Werte einzeln durch ihre Standardwerte und hebt die ursprüngliche Datei auf.

Die Datei trägt eine Version. Ändert sich ihr Aufbau, kommt in `migrations.py` ein neuer Schritt ans Ende von `STEPS`; fertige Schritte bleiben, wie sie sind. Vor der Umstellung entsteht eine Kopie (`settings.v<n>.json`).

| Inhalt | Installiert, Windows | Installiert, Linux |
|---|---|---|
| `settings.json` | `%LOCALAPPDATA%\myRaceEngineer` | `~/.config/myraceengineer` |
| `sessions/`, `imports/`, `voices/` | ebenda | `~/.local/share/myraceengineer` |
| `garage61/` (Zwischenspeicher) | ebenda | `~/.cache/myraceengineer` |
| `app.log` | ebenda | `~/.local/state/myraceengineer` |

Beim Start aus dem Quellcode liegt alles unter `data/` im Projekt, unter Linux nur, wenn es diesen Ordner gibt; sonst gelten die Benutzerordner. Eine Session ist ein Ordner `sessions/<datum>_<strecke>/` mit `session.json` und einer Datei `lap_<nummer>.csv` je Runde.

## Sicherheit und Datenschutz

- Das Dashboard ist ab Werk nur auf dem eigenen Rechner erreichbar. Die Freigabe im Netzwerk ist ein Schalter und hat **kein Passwort**.
- Schreibende Anfragen nimmt der Server nur als JSON und nur vom eigenen Ursprung an. Das hält fremde Webseiten ab.
- Die Entwickler-Seite ist nie im Netzwerk erreichbar und greift nur in die Demo ein, nicht in die Telemetrie einer echten Session.
- Der Garage-61-Token geht nur maskiert an den Browser. In `settings.json` und ihren Sicherungskopien steht er im Klartext.
- Discord fragt nur nach einem Klick in den Einstellungen um Erlaubnis, nie beim Start. Gelesen werden nur Sprachkanäle, keine Nachrichten.

## Erweitern

**Neue Ansage oder Warnung.** Mehrere Stellen müssen zusammenpassen, und Tests prüfen das. Die Liste steht in [CLAUDE.md](../CLAUDE.md) unter „Adding a callout or warning“. Der übliche Weg:

1. Rohwert in `iracing.py` und `simulated.py` liefern
2. Ereignis in `events.py` anlegen, Beobachter in `watchers/` schreiben, der es liefert, und in `LiveSession` einhängen
3. `on_…()` in `engineer.py` oder der passenden Datei in `callouts/` ergänzen, die Texte auf Deutsch und Englisch in `phrases.py`
4. Ansageart in `settings.py` eintragen, dazu ein Schritt in `migrations.py`
5. Beispielansage, Tabellenzeile im Dashboard und bei Bedarf einen Demo-Ablauf ergänzen

**Neue Quelle.** Die vier Pflichtmethoden aus `TelemetrySource` umsetzen, dann die freiwilligen, soweit Daten da sind.

**Neue Einstellung.** Ein Schlüssel mit Standardwert in `DEFAULTS` und seine Prüfung in `validate()` genügen. Einen Migrationsschritt braucht nur ein geänderter Aufbau oder eine neue Ansageart.

## Tests

`pytest` führt alle Tests parallel aus, ohne iRacing. Beobachter werden direkt mit Werten gefüttert, der Weg vom Simulator bis zur Ansage über die Demo-Abläufe (`tests/test_demo.py`). GitHub Actions wiederholt die Tests bei jedem Push unter Linux und Windows (`.github/workflows/tests.yml`) und prüft den Code mit Ruff und mypy.

## Bekannte Grenzen

- **Die letzte Runde kann bei einem Absturz fehlen:** Eine Runde wird erst nach der Ziellinie gespeichert. Stürzt die Anwendung in diesem Moment ab, geht sie verloren.
- **iRacing nur unter Windows:** Unter Linux laufen Dashboard, Demo, Analyse und Stimme.
