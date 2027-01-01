# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

myRaceEngineer is a race engineer for iRacing: it reads live telemetry, speaks callouts (German/English) and serves a browser dashboard. The only required runtime dependencies are `pyirsdk`, `paho-mqtt` (team connection) and `vosk` (voice input, only on platforms with a ready-made package); the web server is Python's stdlib and the front end is plain JS without a build step.

## Commands

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"   # Python >= 3.11; extra "voice" adds Piper voices (GPL)
.venv/bin/python -m pytest                                   # all tests, 6 workers by default (pytest-xdist); -n 0 runs them serially
.venv/bin/python -m pytest tests/test_pit.py                 # one file
.venv/bin/python -m pytest tests/test_demo.py -k "scenarios and battle"
.venv/bin/ruff check && .venv/bin/mypy && .venv/bin/oxlint   # linter, type check, JavaScript linter (no Node.js needed)
.venv/bin/python -m pytest --cov                             # with coverage, least covered files first

.venv/bin/mre app --no-browser          # full application (dashboard :8765, developer page :8766 if app.developer is on)
.venv/bin/mre live --sim --fast --laps 5   # simulator without real time
.venv/bin/mre live --sim --dashboard
python -m build                         # wheel; the version comes from the last git tag (setuptools-scm)
```

Ruff, mypy and oxlint must pass; CI runs all three. oxlint checks the JavaScript, its rules are in `.oxlintrc.json`. mypy checks every module under `src`; do not exempt any in `pyproject.toml`. The iRacing connection works on Windows only; on Linux use the simulator or the demo in the live view.

## Conventions

- Code comments, docstrings, log output, error messages, README and commit messages are in German; identifiers are English.
- Everything the user sees or hears exists in German and English: dashboard strings in `dashboard/static/i18n.js`, spoken texts in `TEXT` (plus alternative wordings in `VARIANTS`) in `phrases.py`, both languages in `docs/index.html`. The developer page is German only.
- User-facing features are documented in `docs/index.html` (DE and EN) and the feature and module lists in `README.md`.

## Branches and pull requests

- One feature per branch and per pull request. If a task contains several independent features, split it into several branches and pull requests. Fixes and refactorings that the feature does not need get their own pull request too.
- Always start a new feature from the current `main`, never from another feature branch: `git fetch origin && git switch -c <feature> --no-track origin/main`.
- Do not merge other feature branches into yours. If a feature needs one that is not in `main` yet, wait until that one is merged; if that is not possible, ask the user first.
- To bring a branch up to date, merge `origin/main` into it.
- Before opening a pull request, check that `git log origin/main..HEAD` and `git diff origin/main...HEAD` show only this feature, and that all tests pass.

## Architecture

**Data flow.** `feed.py` is the loop shared by real sessions and the demo. It pulls 60 Hz `TelemetrySample`s from a source and passes them to `LiveSession.process()`; slower data (`cars()`, `pit_info()`, `track_info()`, `briefing_info()`, `setup_info()`) is polled at its own rate. These source methods are optional and looked up with `getattr`.

**Sources** (`telemetry/`): `iracing.py` is live, `simulated.py` drives an invented track, `replay.py` subclasses the simulator and drives recorded laps. New telemetry must be added to both `iracing.py` and `simulated.py` with the same shape, otherwise it cannot be demoed or tested. `Scenario`/`SCENARIOS` and `inject()` in `simulated.py` script events for demos, tests and the developer page.

**Session state and watchers.** `LiveSession` (`live.py`) holds the state under one lock and owns small, independent watchers in `watchers/` (`gaps.py`, `pit.py`, `spotter.py`, `flags.py`, `hazard.py`, `damage.py`, `progress.py`, `fuel.py`, `contact.py`, ...). A watcher takes session time and raw values and returns events (frozen dataclasses from `events.py`; flags, spotter and weather return plain names); it neither speaks nor reads the settings store. `LiveSession` hands the events to `RaceEngineer.on_*()` (`engineer.py`; it handles laps, sectors and the settings; all other topics live in `callouts/` as base classes of `RaceEngineer`, with speaking and priorities in `callouts/base.py`), which checks whether that callout kind is enabled, words it and queues it with a priority. `voice/speaker.py` speaks from a background thread and drops stale messages, so telemetry is never blocked.

**Control.** `LiveController` (`controller.py`) connects the `SettingsStore` to the running session: it applies changes immediately, picks the mode (qualifying and race from the session type, otherwise training, or coaching if it is switched on) and builds the warning band through `alerts.choose()`. `Runtime` (`runtime.py`) holds what outlives a session and is shared by the tray app (`app.py`) and `mre live`. `watchdog.py` runs the app as a child process and restarts it after a crash or hang, so expect two processes. `demo.py` runs the same pipeline with a simulated source, without recording.

**Folders** (`folders.py`): `resolve()` is the only place that decides where settings, recordings, voices, cache and log live: `data/` in the current directory or the source checkout (on Linux only if that folder exists), otherwise `%LOCALAPPDATA%\myRaceEngineer` on Windows and the XDG folders on Linux. It also moves data from the old `~/myRaceEngineer/data`. Take paths from there; on Linux they are not next to each other.

**Discord** (`discord.py`): `DiscordLink` belongs to `Runtime`, not to a session. A background thread reads the voice channel from the local Discord client (named pipe/Unix socket) and passes joins and leaves to `RaceEngineer.on_discord()`. Discord may only prompt the user after a click in the settings, never at startup. `tests/test_discord.py` contains a fake client.

**Settings** (`settings.py`): `DEFAULTS` defines every key and `validate()` rejects unknown ones; the values of each section are checked in its `_check_<section>()`. Each team has its own stint plan: `stints` is the one of the active team, the others are in `teams.plans`; `teams.edit()` (`teams.py`) swaps them when the settings page saves, and `validate()` derives `team.name` (the name on the broker) from the active team. Callout kinds are chosen per mode in the `callouts` section (`training`, `qualifying`, `race`, `coaching`). The file starts with a `version`; `migrations.py` holds one step per version, and `VERSION` is their number. A changed layout or a new callout kind needs a new step at the end of `STEPS` (never edit finished steps), otherwise existing users lose the value or have the kind switched off; a new key with a default needs none. Before migrating, the old file is copied to `settings.v<n>.json`; invalid values fall back to their defaults one by one and the original is kept as `settings.defekt-<time>.json`. All settings, including display options, live in `settings.json`, never in the browser. The Garage61 token is masked by `public_view()`.

**Dashboard** (`dashboard/`): `api.py` holds the JSON API: one small function per address, registered with `@route(method, path)` and described in the list at the top of the file. `server.py` serves the page and `/api/live/stream` (server-sent events: full `state` plus small `fast` updates from `fast_snapshot()`). Static files are read per request, so front-end edits only need a page reload, while Python changes need a restart. A newer page may therefore talk to an older server: keep `app.js` tolerant of missing fields.

**Developer page** (`devtools.py`, `dev.html`, `dev.js`): separate localhost-only server to inspect state and trigger callouts, band messages and simulator events.

## Adding a callout or warning

Tests check that these places stay in step:

- Callout kind: `CALLOUT_KINDS` and defaults in `settings.py`, `ALL_CALLOUTS` in `engineer.py`, `KINDS` in `samples.py`, a table row in `index.html`.
- Sample callout: `CALLOUTS` in `samples.py` and a button in `CALLOUTS` in `dev.js`.
- Warning band message: `SITUATIONS` in `alerts.py`, `ALERTS` in `devtools.py`, and `ALERT_ICONS`, which exists in both `app.js` and `dev.js`.
- Icons: `icons.svg` must contain exactly the icons in use, no more and no fewer (Phosphor, MIT).
- Demo scenario: `SCENARIOS`, the `demo.sc_<id>` strings in both languages, an `<option>` in `dev.html`, and `EXPECTED` in `tests/test_demo.py`.

The live view and every settings page are meant to fit on one screen without scrolling, down to 1366×768.
