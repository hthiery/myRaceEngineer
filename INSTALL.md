# myRaceEngineer installieren und einrichten

Teil 1 ist für Menschen, Teil 2 für Claude Code. Am bequemsten: Claude Code auf dem Rechner öffnen und sagen:

> Klone https://github.com/hthiery/myRaceEngineer.git und richte es nach INSTALL.md ein.

## Teil 1: Für Menschen

**Am einfachsten unter Windows: die Setup-Datei**

Von der [Release-Seite](https://github.com/hthiery/myRaceEngineer/releases) `myRaceEngineer-Setup-<version>.exe` laden und ausführen. Python, Git und Administratorrechte sind nicht nötig. Weiter mit Schritt 4.

- Die Datei ist nicht signiert. Zeigt Windows „Der Computer wurde durch Windows geschützt“: **Weitere Informationen → Trotzdem ausführen**.
- **Aktualisieren:** neue Setup-Datei ausführen. **Entfernen:** Windows-Einstellungen → Apps.
- Einstellungen und Aufzeichnungen liegen in `%LOCALAPPDATA%\myRaceEngineer` und bleiben bei beidem erhalten. Wer vorher mit dem Quellcode gearbeitet hat, kopiert bei beendeter App den Inhalt von dessen Ordner `data` dorthin.

Alles Weitere bis Schritt 3 gilt nur für die Installation aus dem Quellcode.

**Voraussetzungen**
- Windows-Rechner, auf dem iRacing läuft. Unter Linux gehen Dashboard, Demo und Analyse, aber keine Verbindung zu iRacing.
- Zugriff auf das GitHub-Repo. Es ist privat: Der Besitzer lädt dich unter *Settings → Collaborators* ein.
- Git und Python 3.11 oder neuer. Unter Windows in der PowerShell, danach ein neues Fenster öffnen:

```powershell
winget install Git.Git
winget install Python.Python.3.13
```

**1. Installieren**

Windows (PowerShell):

```powershell
git clone https://github.com/hthiery/myRaceEngineer.git
cd myRaceEngineer
py -3 -m venv .venv
.venv\Scripts\python -m pip install -e .
```

Linux:

```bash
git clone https://github.com/hthiery/myRaceEngineer.git
cd myRaceEngineer
python3 -m venv .venv
.venv/bin/python -m pip install -e .
sudo apt install espeak-ng   # einfache Stimme
```

**2. Natürliche Stimme (empfohlen)**

Am einfachsten in der laufenden App: Einstellungen → Ansagen → Stimme → **Natürliche Stimme installieren**. Ohne sie spricht die Windows-Stimme.

Von Hand geht es so. Unter Linux `.venv/bin/python` und `~/.local/share/myraceengineer/voices` schreiben (`data/voices`, wenn es im Projekt schon ein `data/` gibt). Piper steht unter der GPL-3.0. Englisch: `en_US-norman-medium`.

```powershell
.venv\Scripts\python -m pip install -e ".[voice]"
.venv\Scripts\python -m piper.download_voices de_DE-thorsten-medium --data-dir data\voices
```

**3. Starten**

```powershell
.venv\Scripts\myraceengineer
```

Unter Linux: `.venv/bin/mre`. Der Browser öffnet <http://127.0.0.1:8765>, unter Windows erscheint ein Symbol neben der Uhr.
Ohne iRacing: in der Live-Ansicht **Demo starten**. Mit iRacing verbindet sich die App von selbst, sobald du im Auto sitzt.

**4. Einrichten** (Zahnrad oben rechts, danach **Speichern**)

| Reiter | Was |
|---|---|
| Stimme | dein Name, Sprache, Stimme, Lautstärke; **Testansage** zum Prüfen |
| Ansagen | welche Ansage in Training, Coaching und Rennen kommt; Klick auf den Namen spielt ein Beispiel; darunter Kurven-Tipps, Bremspunkt-Signal und Referenz |
| Lenkradknöpfe | Knöpfe für Abfragen wie „Wer ist hinter mir?“ |
| Integrationen → Garage61 | optional: Token von <https://garage61.net/developer/applications> |
| Integrationen → Discord | optional: Client-ID und Client-Secret einer eigenen Anwendung von <https://discord.com/developers/applications>, dann **Speichern und verbinden** und in Discord zustimmen |

**Aktualisieren:** App beenden, dann im Projektordner `git pull` und den Installationsbefehl aus Schritt 1 (mit Stimme: aus Schritt 2) wiederholen. Einstellungen und Aufzeichnungen im Ordner `data` bleiben erhalten.

**Mit Windows starten:** `Win+R`, `shell:startup`, dort eine Verknüpfung auf `.venv\Scripts\myraceengineer.exe` ablegen.

**Wenn etwas nicht geht**
- *Repository not found:* Einladung fehlt oder du bist mit einem anderen GitHub-Konto angemeldet.
- *Keine Stimme:* `.venv\Scripts\mre voices` zeigt, was gefunden wird, `.venv\Scripts\mre say Test` spricht.
- *Alles andere:* Meldungen stehen in `data/app.log` (ohne Projektordner installiert: `%LOCALAPPDATA%\myRaceEngineer\app.log`; unter Linux ohne eigenes `data/`: `~/.local/state/myraceengineer/app.log`).

## Teil 2: Für Claude Code

Führe die Schritte aus Teil 1 aus, passend zum Betriebssystem. Beachte:

**Vorher prüfen**
- Python ≥ 3.11 und Git vorhanden? Frage, bevor du Programme installierst (`winget`, `apt`).
- Schlägt `git clone` mit „not found“ fehl, fehlt der Zugriff. Bitte den Benutzer, sich anzumelden; frage nicht nach Passwort oder Token.
- Nicht mit `--depth` klonen: Die Version kommt aus den Git-Tags.
- Gibt es `data/` schon, enthält es Einstellungen und Aufzeichnungen des Benutzers. Nicht löschen oder überschreiben.

**Fragen, bevor du einrichtest:** Name für die Ansprache, Sprache (Deutsch/Englisch), Piper-Stimme ja/nein, Dashboard für andere Geräte im Netz ja/nein (dann ohne Passwort erreichbar).

**Prüfen, in dieser Reihenfolge** (unter Windows `.venv\Scripts\` statt `.venv/bin/`)

```bash
.venv/bin/mre voices                                                  # gewünschte Stimme gelistet?
.venv/bin/mre live --sim --fast --laps 1 --no-voice --no-record       # endet mit einer gültigen Runde
.venv/bin/mre app --no-browser                                        # im Hintergrund starten, läuft dauerhaft
curl -s http://127.0.0.1:8765/api/live                                # "available": true
```

Läuft die App schon, meldet ein zweiter Start nur „myRaceEngineer läuft schon“. Fremde Prozesse nicht ohne Rückfrage beenden.

**Einstellungen setzen:** bei laufender App über die API, nur die Schlüssel, die sich ändern. Sie prüft die Werte und übernimmt sie sofort.

```bash
curl -s -X PUT http://127.0.0.1:8765/api/settings -H "Content-Type: application/json" \
  -d '{"voice": {"driver": "Alex", "lang": "de"}, "app": {"lan": false}}'
```

```powershell
Invoke-RestMethod -Method Put http://127.0.0.1:8765/api/settings -ContentType "application/json; charset=utf-8" `
  -Body ([Text.Encoding]::UTF8.GetBytes('{"voice": {"driver": "Alex", "lang": "de"}, "app": {"lan": false}}'))
```

- Alle Schlüssel mit Standardwert und Kommentar: `DEFAULTS` in `src/myraceengineer/settings.py`. Aktueller Stand: `GET /api/settings`.
- `data/settings.json` (unter Linux ohne eigenes `data/`: `~/.config/myraceengineer/settings.json`) nur bei beendeter App bearbeiten, sonst wird die Änderung überschrieben.
- Garage61-Token und Discord-Secret trägt der Benutzer selbst im Browser ein. Nicht im Chat danach fragen, nicht ausgeben. Auch die Zustimmung in Discord gibt nur der Benutzer.

**Zum Schluss** berichte: Version (`git describe --tags`), Adresse des Dashboards, was eingerichtet ist und was noch offen ist. Ob die Verbindung zu iRacing klappt, zeigt sich erst mit laufendem iRacing; behaupte es nicht vorher.

Zum Weiterentwickeln: `pip install -e ".[dev]"` und [CLAUDE.md](CLAUDE.md).
