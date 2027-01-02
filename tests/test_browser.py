"""Das Dashboard in einem echten Browser: Lädt jede Seite ohne Fehler und passt sie auf einen Bildschirm?

Braucht das Paket playwright und ein installiertes Chrome (siehe .github/workflows/browser.yml), sonst wird übersprungen:
pip install -e ".[browser]" && python -m pytest -n 0 tests/test_browser.py
"""

import os
import shutil
import sys
import threading

import pytest

from myraceengineer.garage61 import Garage61Service
from myraceengineer.imports import ImportStore
from myraceengineer.controller import LiveController
from myraceengineer.live import LiveSession
from myraceengineer.persontest import TASKS
from myraceengineer.runtime import Runtime
from myraceengineer.settings import SettingsStore
from myraceengineer.voice.speaker import NullSpeaker

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.skipif(not shutil.which("google-chrome"), reason="Chrome fehlt")

SCREEN = {"width": 1366, "height": 768}  # so klein darf der Bildschirm sein
TEAM = {"friends": {"teams": ["Team A"]}, "teams": {"active": "Team A"}}


@pytest.fixture(scope="module")
def chrome():
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        yield browser
        browser.close()


@pytest.fixture
def opened(chrome, tmp_path):
    """Öffnet das Dashboard mit diesen Einstellungen und liefert die Seite und alle Fehler der Seite."""
    runtimes, pages = [], []

    def start(changes, address="", worker=""):
        store = SettingsStore(None)
        for section, values in changes.items():
            store.update({section: values})
        rt = Runtime(store, lambda v: NullSpeaker(), Garage61Service(lambda: "", imports=ImportStore(tmp_path / "imports")), tmp_path / "sessions", tmp_path / "voices", record=False)
        runtimes.append(rt)
        if worker:
            rt.listener._installed, rt.listener._command = (lambda: True), lambda *a: [sys.executable, "-c", worker]
            (rt.listener._folder / "vosk-model-small-de-0.15").mkdir(parents=True)
            rt.listener.sync()
        url = rt.open_dashboard("127.0.0.1", 0).url
        page, errors = chrome.new_page(viewport=SCREEN, service_workers="block"), []  # er holte Antworten an page.route vorbei
        pages.append(page)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load" not in m.text else None)
        page.goto(url + address)
        return page, errors

    yield start
    for page in pages:
        page.close()
    for rt in runtimes:
        rt.close()


def developer(page):
    """Adresse der Entwicklerseite. Nicht einfach Port + 1: Den kann ein anderer Testlauf haben."""
    return page.evaluate("fetch('/api/settings').then((r) => r.json())")["dev_url"]


def test_update_on_click(opened, monkeypatch):
    """Vom Hinweis über die Nachfrage bis zum Laden; während der Fahrt gesperrt."""
    monkeypatch.setattr("myraceengineer.updates.installed", lambda: True)
    monkeypatch.setattr("myraceengineer.updates.fetch", lambda path: [])
    setup = {"name": "x.exe", "size": 25_000_000, "sha256": "", "url": ""}
    found = {"state": "outdated", "latest": "9.0.0", "release": "9.0.0", "main": {"version": "9.0.0"}, "url": "https://example.com", "setup": setup}
    monkeypatch.setattr("myraceengineer.updates.check", lambda version, ask: dict(found))
    install, started = {"step": "", "progress": None, "error": "", "blocked": "driving", "unsaved": 2, "size_mb": 25}, []
    monkeypatch.setattr("myraceengineer.update_install.SetupInstaller.status", lambda self, setup: dict(install))
    monkeypatch.setattr("myraceengineer.update_install.SetupInstaller.start", lambda self, s: started.append(s) or install.update(step="download", progress=0.4))
    page, errors = opened({"display": {"lang": "de"}}, "#settings/updates")
    button, state = page.locator("#update-install"), page.locator("#update-install-state")
    button.wait_for()
    assert button.inner_text() == "9.0.0 installieren (25 MB)" and button.is_disabled() and "fährst" in state.inner_text()
    install["blocked"] = ""
    page.wait_for_function("!document.getElementById('update-install').disabled")
    assert height(page) <= SCREEN["height"]
    button.click()
    assert "2 noch nicht gespeicherte Runden" in page.locator("#confirm-text").inner_text() and not started
    page.click("#confirm-ok")
    page.wait_for_function("document.getElementById('update-progress').value === 0.4")
    assert started == [setup] and button.is_disabled()
    install.update(step="", progress=None, error="checksum")
    page.wait_for_function("document.getElementById('update-install-state').textContent.includes('nicht ausgeführt')")
    assert not button.is_disabled() and height(page) <= SCREEN["height"] and not errors


@pytest.mark.parametrize("lang", ["de", "en"])
def test_a_failed_update_check_stands_out(opened, monkeypatch, lang):
    monkeypatch.setattr("myraceengineer.updates.Updates.status", lambda self, now=False: dict(found))
    found = {"state": "error", "busy": False, "version": "1.0.0", "checked": None, "failed": {"reason": "limit", "until": 1798806659}}
    page, errors = opened({"display": {"lang": lang}}, "#settings/updates")
    box = page.locator("#update-failed")
    box.wait_for()
    assert "60" in box.inner_text() and "{" not in box.inner_text() and ":30" in box.inner_text() and page.is_hidden("#update-state")
    found["failed"] = {"reason": "offline", "until": None}
    page.click("#update-now")
    page.wait_for_function("(text) => document.getElementById('update-failed-title').textContent.includes(text)", arg={"de": "nicht erreichbar", "en": "cannot be reached"}[lang])
    assert height(page) <= SCREEN["height"]
    found.update(state="current", failed=None)
    page.click("#update-now")
    page.wait_for_selector("#update-failed", state="hidden")
    assert page.is_visible("#update-state") and errors == []


def test_storage_note_and_tidy(opened, tmp_path, monkeypatch):
    """Hinweis auf der Live-Seite, abschaltbar; gelöscht wird erst nach der Nachfrage."""
    from test_housekeeping import session

    OLD, MID = "20260101_100000_spa", "20260110_100000_spa"

    monkeypatch.setattr("myraceengineer.housekeeping.GB", 1000)
    for name in (OLD, MID):
        session(tmp_path / "sessions", name)
    monkeypatch.setattr("myraceengineer.housekeeping.KEEP_DAYS", 0)
    page, errors = opened({"display": {"lang": "de"}, "app": {"storage_gb": 1}})
    page.wait_for_selector("#live-storage", timeout=10_000)
    assert "Warngrenze ist 1 GB" in page.inner_text("#live-storage") and height(page) <= SCREEN["height"]
    page.click("#live-storage")
    page.click("#store-tidy")
    assert "2026" in page.inner_text("#confirm-box") and "rückgängig" in page.inner_text("#confirm-box")
    page.click("#confirm-cancel")
    assert (tmp_path / "sessions" / OLD).is_dir()
    page.uncheck("[name='app.storage_notice']")
    page.wait_for_selector("#app-storage", state="hidden", timeout=5000)
    page.click("#store-tidy")
    page.click("#confirm-ok")
    page.wait_for_function("document.getElementById('store-removed').textContent.includes('2')", timeout=5000)
    assert not (tmp_path / "sessions" / OLD).exists() and height(page) <= SCREEN["height"] and errors == []


@pytest.mark.parametrize("lang, unit", [("de", "FuelLevel in „gal“ statt „l“"), ("en", "FuelLevel in “gal” instead of “l”")])
def test_note_when_iracing_delivers_something_else(opened, lang, unit):
    page, errors = opened({"display": {"lang": lang}})
    page.wait_for_function("document.getElementById('live-deviations').hidden")
    found = [{"name": "FuelLevel", "problem": "unit", "unit": "gal", "expected": "l"}] + [{"name": f"CarIdxClassPosition{i}", "problem": "missing"} for i in range(11)]
    page.route("**/api/iracing", lambda route: route.fulfill(json={"state": "garage", "steps": {"iracing": True, "sim": True, "session": True, "driving": False},
                                                                   "track": "Spa", "car": "GT3", "build": "2026.12.16.02", "deviations": found}))
    page.wait_for_selector("#live-deviations", timeout=5000)
    assert ": 12." in page.inner_text("#live-deviations") and height(page) <= SCREEN["height"]
    page.click("#live-deviations")
    text = page.inner_text("#ir-deviations")
    assert unit in text and "(+4)" in text and "iRacing 2026.12.16.02" in page.inner_text("#set-panel-iracing [data-ir-status]")
    assert height(page) <= SCREEN["height"] and errors == []


def height(page):
    return page.evaluate("document.documentElement.scrollHeight")


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("team", [{}, TEAM], ids=["frisch", "mit Team"])
def test_every_settings_tab_loads_and_fits(opened, lang, team):
    page, errors = opened({"display": {"lang": lang}, "voice": {"volume": 40}, **team}, "#settings")
    page.wait_for_function("document.querySelector('[name=\"voice.volume\"]').value === '40'", timeout=10_000)  # die Werte stehen in den Feldern
    seen, too_high = [], []
    for main in page.locator("[data-settings-tab]:visible").all():
        main.click()
        name = main.get_attribute("data-settings-tab")
        assert page.locator("[data-settings-panel]:visible, #tm-first:visible").count() == 1, name
        assert page.inner_text("#set-title") == main.inner_text().strip() and page.locator(".settings-head > .settings-state").count() == 1
        page.wait_for_timeout(150)  # manche Karten holen ihre Daten erst jetzt
        seen.append(page.evaluate("location.hash"))
        if height(page) > SCREEN["height"]:
            too_high.append((seen[-1], height(page)))
    assert errors == [] and too_high == []
    assert len(seen) == len(set(seen)) >= 15, seen


def test_old_addresses_and_arrow_keys_reach_the_settings_pages(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#settings/voice")
    page.wait_for_selector("#settings-form:visible")
    for old, new in {"voice": "profile", "developer": "about", "callouts": "kinds", "team": "members", "integrations": "iracing", "alerts": "dashboard"}.items():
        page.evaluate("(old) => { location.hash = `#settings/${old}`; }", old)
        page.wait_for_function("(name) => location.hash === `#settings/${name}` && !document.getElementById(`set-panel-${name}`).hidden", arg=new, timeout=5000)
    page.focus("#set-tab-dashboard")
    for key, name in (("ArrowDown", "buttons"), ("ArrowDown", "kinds"), ("ArrowUp", "buttons"), ("Home", "profile"), ("ArrowUp", "about"), ("End", "about")):
        page.keyboard.press(key)
        assert page.evaluate("document.activeElement.id") == f"set-tab-{name}"
    assert errors == []


def test_setup_folder_syncs_from_the_page(opened, tmp_path):
    own, shared = tmp_path / "setups", tmp_path / "drive"
    (own / "bmwm4gt3").mkdir(parents=True)
    shared.mkdir()
    for i in range(7):
        (own / f"bmwm4gt3/ein recht langer Name für ein Setup {i}.sto").write_text(str(i))
        os.utime(own / f"bmwm4gt3/ein recht langer Name für ein Setup {i}.sto", (1e9, 1e9))
    page, errors = opened({"display": {"lang": "de"}}, "#settings/setups")
    page.wait_for_function("document.getElementById('ss-status').textContent === 'Ausgeschaltet.'", timeout=10_000)
    page.check('[name="setups.enabled"]')
    page.fill('[name="setups.iracing"]', str(own))
    page.fill('[name="setups.folder"]', str(shared))
    page.fill("#ss-only", "bmwm4gt3; ferrari*")
    page.fill("#ss-skip", "*Setup 3")
    page.click("#ss-now")
    page.wait_for_function("document.getElementById('ss-status').textContent.includes('6 von 7 Setups')", timeout=10_000)
    assert len(list(shared.rglob("*.sto"))) == 6 and page.locator("#ss-news li").count() == 5
    page.fill("#ss-only", "*Setup 1")
    page.wait_for_function("document.getElementById('ss-preview').textContent.includes('1 von 7')", timeout=5000)
    assert page.get_attribute('[data-integration="setups"]', "data-level") == "ok" and height(page) <= SCREEN["height"]
    if shots := os.environ.get("MRE_SHOTS"):
        page.screenshot(path=f"{shots}/setup-ordner.png")
    assert errors == []


@pytest.mark.parametrize("lang", ["de", "en"])
def test_setup_folder_can_be_picked(opened, tmp_path, monkeypatch, lang):
    asked, answers = [], [str(tmp_path / "drive"), None]
    monkeypatch.setattr("myraceengineer.folderpick.available", lambda: True)
    monkeypatch.setattr("myraceengineer.folderpick._show", lambda title, start: asked.append((title, start)) or answers.pop(0))
    page, errors = opened({"display": {"lang": lang}, "setups": {"iracing": str(tmp_path)}}, "#settings/setups")
    second, own = page.locator('[data-pick="folder"]'), page.locator('[data-pick="iracing"]')
    second.wait_for()
    second.click()
    page.wait_for_function("document.querySelector('[name=\"setups.folder\"]').value !== ''")
    own.click()
    page.wait_for_function("!document.querySelector('[data-pick=\"iracing\"]').disabled")
    assert page.input_value('[name="setups.folder"]') == str(tmp_path / "drive")
    assert page.input_value('[name="setups.iracing"]') == str(tmp_path)  # abgebrochen: bleibt, wie es war
    assert asked[0] == ("Zweiten Ordner auswählen" if lang == "de" else "Choose the second folder", "") and asked[1][1] == str(tmp_path)
    assert height(page) <= SCREEN["height"]
    if shots := os.environ.get("MRE_SHOTS"):
        page.screenshot(path=f"{shots}/ordnerwahl-{lang}.png")
    assert errors == []


def test_setup_files_can_be_filtered_and_sorted(opened, tmp_path):
    own = tmp_path / "setups"
    names = ["lamborghinievogt3/sebring/26s1/GO 26S1 IMSA LamboGT3 Sebring S R.sto", "lamborghinievogt3/cda/Monza/CDA 26S3 BASE LAMGT3 MDF Q01.sto",
             "lamborghinievogt3/kopie.sto", "bmwm4gt3/Garage 61 - Team <b>A</b>/fest.sto" if os.name != "nt" else "bmwm4gt3/Garage 61 - Team A/fest.sto",
             *(f"porsche992rgt3/2025/Season 3/Week 01/All Tracks/HYMO_Baseline_25S3_992R_{i}.sto" for i in range(210))]
    for i, name in enumerate(names):
        (own / name).parent.mkdir(parents=True, exist_ok=True)
        (own / name).write_text("gleich" if i in (1, 2) else f"Setup {i}")
    page, errors = opened({"display": {"lang": "de"}, "setups": {"iracing": str(own)}}, "#setup/files")
    rows = page.locator("#sf-table tbody tr")
    page.wait_for_function("document.querySelectorAll('#sf-table tbody tr').length === 200", timeout=10_000)
    assert [page.locator(f"#sf-{key} option").count() for key in ("provider", "car", "track", "season")] == [5, 4, 4, 5]
    assert page.inner_text("#sf-count") == f"214 von 214 Setups in {own} · überzählige Kopien: 1"
    page.click("#sf-table > .btn")
    assert rows.count() == 214 and height(page) <= SCREEN["height"]
    assert page.evaluate("(() => { const t = document.getElementById('sf-table'); return t.scrollWidth <= t.clientWidth; })()")  # alle Spalten sichtbar
    page.select_option("#sf-provider", "Coach Dave")
    assert rows.count() == 1 and "Monza" in rows.first.inner_text() and "26S3" in rows.first.inner_text()
    assert page.locator("#sf-car option").count() == 2  # "Alle" und das eine Auto, für das es dann noch etwas gibt
    page.click(".sf-same")
    assert rows.count() == 2
    page.click("#sf-reset")
    page.select_option("#sf-provider", "")  # eigene und andere
    assert rows.count() == 2 and "Garage61: Team" in page.inner_text("#sf-table")
    page.click("#sf-reset")
    page.fill("#sf-search", "lambo sebring")
    assert rows.count() == 1
    page.click("#sf-reset")
    label = lambda x: page.click(f'#sf-labels [data-sf-label="{x}"]')  # noqa: E731
    label("quali")
    assert rows.count() == 1 and rows.first.locator(".sf-label").all_inner_texts() == ["Quali", "Mittlerer Abtrieb"]
    tip = page.locator("#sf-tip")
    rows.first.locator('[data-sf-label="quali"]').hover()
    assert "Qualifikation" in tip.inner_text() and "Coach Dave im Namen: Q01" in tip.inner_text() and "HYMO" not in tip.inner_text()
    page.hover('#sf-labels [data-sf-label="alternative"], #sf-labels [data-sf-label="safe"]')
    assert "Coach Dave" in tip.inner_text() and "GO Setups" in tip.inner_text()
    page.hover("#sf-count")
    assert not tip.is_visible()
    label("race")
    assert rows.count() == 2  # Quali oder Rennen
    label("safe")
    assert rows.count() == 1 and rows.first.locator(".sf-label").all_inner_texts() == ["Rennen", "Safe"]
    page.click("#sf-reset")
    page.click('[data-sf-sort="track"]')
    assert [rows.nth(i).locator("td").nth(4).inner_text() for i in range(3)] == ["Monza", "Sebring", "—"]  # ohne Angabe steht hinten
    page.check("#sf-double")
    assert rows.count() == 2
    page.click("#setup-tab-driven")
    assert page.evaluate("location.hash") == "#setup" and page.locator("#setup-panel-files:visible").count() == 0
    assert errors == []


def test_setup_assistant_shows_advice_and_comparison(opened, tmp_path):
    from test_setup_advice import SETUP, session

    session(tmp_path / "sessions", "20260101_100000_a", [{"extra": 0.8, "fuel": 60.0}] * 5, track_temp=31.0)
    changed = {**SETUP, "Chassis.FrontBrakesLights.ArbBlades": "3", "Chassis.InCarAdjustments.TcSetting": "4 (TC)"}
    session(tmp_path / "sessions", "20260102_100000_a", [{"extra": 0.5, "fuel": 30.0}] * 4 + [{"extra": 0.5, "spin": 90}], changed, track_temp=22.0)
    page, errors = opened({"display": {"lang": "de"}}, "#setup/assistant")
    page.wait_for_selector("#sa-content .card", timeout=10_000)
    text = page.inner_text("#setup-panel-assistant")
    assert all(x in text for x in ("Stabilisator vorne weicher", "3 → 2", "Untersteuern in der Mitte", "Hat es geholfen?", "besser", "Dreher", "vorher 31 °C, 60 l, jetzt 22 °C, 30 l", "2 Werte auf einmal geändert", "Regeln für Autos mit Flügel"))
    if shots := os.environ.get("MRE_SHOTS"):
        page.screenshot(path=f"{shots}/advice.png", full_page=True)
    assert "sa." not in text and page.locator("#sa-setup option").count() == 2
    assert "Gefahrenes Setup" in page.inner_text("#sa-sheet") and page.locator("#sa-sheet .plan-open").count() >= 2  # iRacing läuft nicht
    for width, beside in ((1000, False), (1366, True), (1920, True)):  # Auswahl und Vorschläge links neben dem Setup, nur schmal darüber und darunter
        page.set_viewport_size({"width": width, "height": 900})
        sheet, tips = page.locator("#sa-sheet").bounding_box(), page.locator("#sa-tips").bounding_box()
        picks = [page.locator(f"#sa-{name}").bounding_box() for name in ("combo", "setup", "against")]
        if beside:
            assert tips["x"] + tips["width"] <= sheet["x"] and picks[0]["x"] == picks[1]["x"] == picks[2]["x"] and picks[0]["y"] < picks[1]["y"] < picks[2]["y"]
            assert sheet["y"] < picks[0]["y"]  # das Setup beginnt ganz oben
        else:
            assert picks[2]["y"] < sheet["y"] < tips["y"]
    page.select_option("#sa-against", "none")
    page.wait_for_function("!document.getElementById('sa-content').textContent.includes('Hat es geholfen')", timeout=5000)
    tip = page.locator('#sa-tips [data-lever="front_arb-"]')
    tip.get_by_role("button", name="Geht nicht weiter").click()
    page.wait_for_selector("#sa-tips .sa-stop:has-text('Am Anschlag: Stabilisator vorne weicher (3)')", timeout=10_000)
    assert tip.count() == 0 and page.locator("#sa-tips [data-lever]").count() and page.input_value("#sa-against") == "none"
    page.get_by_role("button", name="Wieder vorschlagen").click()
    tip.wait_for(timeout=10_000)
    assert page.locator(".sa-stop").count() == 0
    page.click("#setup-tab-driven")
    assert page.evaluate("location.hash") == "#setup" and errors == []


def test_suggestions_turn_green_once_set_in_iracing(opened, tmp_path):
    from test_setup_advice import SETUP, session

    both = {**SETUP, "Chassis.RightRear.SpringRate": "160 N/mm", "Chassis.RightFront.RideHeight": "50.0 mm",
            "Chassis.LeftFront.SpringRate": "160 N/mm", "Chassis.RightFront.SpringRate": "160 N/mm"}
    for key in ("Chassis.Rear.ArbBlades", "Chassis.InCarAdjustments.BrakePressureBias"):  # damit auch die Federn vorgeschlagen werden
        del both[key]
    session(tmp_path / "sessions", "20260101_100000_a", [{"extra": 0.8}] * 5, both)
    page, errors = opened({"display": {"lang": "de"}}, "#setup")
    damper = ("LowSpeedCompressionDamping", "HighSpeedCompressionDamping", "LowSpeedReboundDamping", "HighSpeedReboundDamping")
    both |= {f"Dampers.{end}Dampers.{name}": "5 Klicks" for end in ("Front", "Rear") for name in damper}
    both["TiresAero.TireType.TireType"] = "Trocken"
    values = dict(both)
    page.route("**/api/setups/current*", lambda route: route.fulfill(json={
        "setup": {"name": "a.sto", "fixed": False, "modified": False, "driven": True, "values": values, "base": both, "changed_at": None},
        "car": "GT3", "track": "Teststrecke", "track_config": None, "session": "20260101_100000_a"}))
    front, rear = page.locator("#setup-now-values .garage-row:has-text('Vorschlag: 3')"), page.locator("#setup-now-values .garage-row.plan-open")
    front.wait_for(timeout=10_000)
    assert "plan-open" in front.get_attribute("class") and rear.count() >= 2 and "orange" in page.inner_text("#setup-now-plan").lower()

    def change(key, value, css):
        values[key] = value
        page.wait_for_selector(f"#setup-now-values .garage-row.{css}", timeout=5000)
        return page.inner_text(f"#setup-now-values .garage-row.{css}")

    arb = "Chassis.FrontBrakesLights.ArbBlades"
    assert "3 ✓ wie vorgeschlagen, vorher 4" in " ".join(change(arb, "3", "plan-done").split()) and "Grün" in page.inner_text("#setup-now-plan")
    tab = page.locator("#setup-now-values .garage-tab")
    assert tab.count() == 3 and page.locator("#setup-now-values .garage-dot").count() == 1
    place = """() => {
        const sheet = document.querySelector('#setup-now-values .garage:not([hidden])'), edge = (x) => x.getBoundingClientRect();
        const car = edge(sheet.querySelector('.garage-car')), values = [...sheet.querySelectorAll('.garage-row')].map(edge);
        const free = values.every((v) => v.right <= edge(sheet).right && (v.right <= car.left || v.left >= car.right || v.top >= car.bottom));
        const mirrored = [...sheet.querySelectorAll('.garage-row')].every((row) => {  // Wert zum Auto hin, Name außen
            const name = edge(row.querySelector('dt')), value = edge(row.querySelector('.garage-value, .garage-result'));
            return row.closest('.garage-controls, .garage-left') ? name.right <= value.left : value.right <= name.left;
        });
        const inner = (side) => [...sheet.querySelectorAll(`.garage-${side} :is(.garage-value, .garage-result)`)].map(edge);
        const gaps = [...inner('left').map((v) => car.left - v.right), ...inner('right').map((v) => v.left - car.right)];
        return {mirrored: mirrored && Math.max(...gaps) - Math.min(...gaps) < 1.5, free: free && document.documentElement.scrollWidth <= innerWidth, car: [car.x, car.y, car.width, car.height], bottom: edge(sheet).bottom};
    }"""
    for width, high in ((1000, 800), (1366, 768), (1920, 1080), (2560, 1440)):
        page.set_viewport_size({"width": width, "height": high})
        cars = []
        for name in ("TiresAero", "Dampers", "Chassis"):
            page.locator(f'#setup-now-values [data-garage="{name}"]').click()
            now = page.evaluate(place)
            assert now["mirrored"], (width, name)
            assert now["free"] and (width < 1366 or now["bottom"] <= high), (width, name, now)  # nichts überdeckt das Auto, alles ohne Rollen
            cars.append([*now["car"], now["bottom"]])
        assert cars[0] == cars[1] == cars[2], width  # das Auto bleibt auf jedem Reiter gleich
    page.set_viewport_size(SCREEN)
    page.locator('#setup-now-values [data-garage="Dampers"]').click()
    dampers = [page.locator(f"#setup-now-values .garage:not([hidden]) .garage-{side}").inner_text() for side in ("left", "right")]
    assert all(dampers[i].count(kind) == 4 * (i == k) for i in (0, 1) for k, kind in enumerate(("Druckstufe", "Zugstufe")))
    page.locator('#setup-now-values [data-garage="Chassis"]').click()
    shown = page.locator("#setup-now-values .garage:not([hidden])")
    assert shown.locator(".garage-tyre").count() == 4 and shown.locator(".garage-tyre.plan-open").count() >= 2
    x = {k: shown.locator(f'[data-section="{k}"]').bounding_box() for k in ("LeftFront", "RightFront", "LeftRear")}
    assert x["LeftFront"]["x"] < x["RightFront"]["x"] and x["LeftFront"]["y"] < x["LeftRear"]["y"]
    assert shown.locator('[data-section="LeftFront"] h4').inner_text().lower() == "vorne links"
    page.locator('#setup-now-values [data-garage="TiresAero"]').click()
    assert page.locator("#setup-now-values .garage-row.plan-done:visible").count() == 0
    sides = [shown.locator(f".garage-{side}").inner_text().lower() for side in ("controls", "ends")]
    assert "reifentyp" in sides[0] and "aero-rechner" in sides[1] and "aero" not in sides[0]
    values["TiresAero.AeroBalanceCalc.FrontRhAtSpeed"] = "44 mm"  # neue Werte lassen den gewählten Reiter stehen
    page.wait_for_selector("#setup-now-values .changed:visible", timeout=5000)
    page.locator('#setup-now-values .garage-tab[aria-selected="true"]').press("ArrowRight")
    page.locator('#setup-now-values .garage-tab[aria-selected="true"]').press("ArrowRight")
    assert page.locator("#setup-now-values .garage-row.plan-done:visible").count() == 1
    page.click("#setup-tab-assistant")
    page.wait_for_selector("#sa-content .garage-row.plan-done", timeout=10_000)
    assert "Geladenes Setup" in page.inner_text("#sa-sheet") and "wie vorgeschlagen, vorher 4" in page.inner_text("#sa-sheet .garage-row.plan-done")
    text = page.inner_text("#setup-panel-assistant")
    assert "4 → 3" in text and "In der Garage:" in text and "In iRacing so eingestellt" in text and "sa." not in text
    values[arb] = "4"
    page.wait_for_selector("#sa-sheet .garage-row.plan-open:has-text('Vorschlag: 3')", timeout=5000)  # auch zurück geht es live
    page.click("#setup-tab-driven")
    assert "weiter als vorgeschlagen (3)" in change(arb, "2", "plan-more")
    assert "andere Richtung" in change(arb, "5", "plan-wrong")
    assert page.locator("#setup-now-values .plan-done").count() == 0 and errors == []


@pytest.mark.parametrize("view", ["live", "map", "analysis", "setup"])
def test_views_load(opened, view):
    page, errors = opened({}, f"#{view}")
    page.wait_for_selector(f"#view-{view}:visible", timeout=10_000)
    page.wait_for_timeout(500)
    assert errors == []


def test_views_of_an_old_session_with_overwritten_laps(opened, recorded_session):
    from test_analysis import _overwrite

    base, sid, _ = recorded_session
    _overwrite(base, sid)
    (base / "sessions").mkdir()
    (base / sid).rename(base / "sessions" / sid)
    page, errors = opened({"display": {"lang": "de"}}, f"#analysis/{sid}")
    page.wait_for_selector("#an-laps tbody tr", timeout=10_000)
    lost = page.locator("#an-laps tbody tr:has-text('nur Zeit')")
    assert lost.count() == 1 and lost.locator("input:disabled").count() == 2 and lost.locator("input:checked").count() == 0
    assert page.locator("#an-laps input:checked").count() == 2  # verglichen werden zwei andere Runden
    page.wait_for_selector("#compare-charts canvas, #compare-charts svg", timeout=10_000)
    assert page.locator("#compare-error:visible").count() == 0 and errors == []


def test_live_view_of_the_demo_fits(opened):
    page, errors = opened({})
    page.evaluate("fetch('/api/demo', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'start'})})")
    page.wait_for_function("document.getElementById('live-lap').textContent !== ''", timeout=20_000)
    page.wait_for_timeout(1000)
    assert errors == [] and height(page) <= SCREEN["height"]


SPOKEN = """
import json, sys
said = iter(["reicht der sprit noch", "ganz gut hier", "wie war die letzte runde", ""])
print("READY", flush=True)
for line in sys.stdin:
    if line.strip() == "STOP":
        text = next(said)
        print("TEXT", json.dumps({"text": text, "silent": not text, "hint": "cut" if text == "ganz gut hier" else ""}), flush=True)
"""


def test_person_test_from_start_to_result(opened):
    page, errors = opened({"app": {"developer": True}, "display": {"lang": "de"}, "listen": {"enabled": True, "tones": False}}, worker=SPOKEN)
    for _ in range(100):  # wait_for_function wartet nicht auf das Ergebnis von fetch
        if page.evaluate("fetch('/api/listen').then((r) => r.json())")["state"] == "ready":
            break
        page.wait_for_timeout(100)
    page.goto(developer(page) + "#persons")
    page.fill("#persons-start input", "P1")
    page.click("#persons-start button")
    task = lambda text: page.wait_for_function("(x) => document.getElementById('persons-text').textContent.includes(x)", arg=text, timeout=5000)  # noqa: E731
    result = lambda text: page.wait_for_function("(x) => document.getElementById('persons-result').textContent.includes(x)", arg=text, timeout=5000)  # noqa: E731
    task("Wie viel Sprit")

    def speak():
        page.keyboard.down(" ")
        page.wait_for_timeout(150)
        page.keyboard.up(" ")

    speak()
    page.wait_for_selector("#persons-mark.is-good", timeout=5000)
    task("Auf welchem Platz")  # verstanden: von selbst weiter
    page.keyboard.press("Enter")  # wer da noch selbst weiterschalten will, darf die neue Aufgabe nicht überspringen
    page.wait_for_timeout(500)
    task("Auf welchem Platz")
    assert page.inner_text("#persons-mark") == ""
    speak()
    result("ganz gut hier")
    assert page.is_visible("#persons-mark.is-bad") and "bis zum Satzende halten" in page.inner_text("#persons-result")
    assert height(page) <= SCREEN["height"]
    page.keyboard.press("Enter")
    task("letzte Runde")
    assert page.inner_text("#persons-how") == "Vorlesen" and page.locator("#persons-task.is-free").count() == 0
    free = next(i for i, t in enumerate(TASKS["de"]) if t.kind == "free")
    page.evaluate("(index) => fetch('/api/persons', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'go', index})})", free)
    page.wait_for_selector("#persons-task.is-free", timeout=5000)
    assert page.inner_text("#persons-how") == "Eigene Worte" and "Nicht vorlesen" in page.inner_text("#persons-note") and height(page) <= SCREEN["height"]
    fields = page.locator("#persons-progress i")
    assert fields.count() == len(TASKS["de"]) and page.locator("#persons-progress .is-free").count() == sum(t.kind == "free" for t in TASKS["de"])
    assert page.locator("#persons-progress .is-done").count() == 2 and "is-now" in fields.nth(free).get_attribute("class")
    last = len(TASKS["de"]) - 1
    to_last = f"fetch('/api/persons', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: JSON.stringify({{action: 'go', index: {last}}})}})"
    page.evaluate(to_last)
    task(TASKS["de"][last].text)
    page.click("#persons-next")
    task("letzte Runde")  # Übersprungenes kommt am Ende noch einmal, aber nur einmal
    assert "übersprungene Aufgabe" in page.inner_text("#persons-step")
    page.evaluate(to_last)
    task(TASKS["de"][last].text)
    page.click("#persons-next")
    page.wait_for_selector("#persons-problems tr", timeout=5000)
    assert f"1 von 2 ({last - 1} offen)" in page.inner_text("#persons-runs") and "ganz gut hier" in page.inner_text("#persons-problems")
    page.click("#persons-runs button")
    page.click("#persons-runs button.is-danger")
    page.wait_for_selector("#persons-results", state="hidden", timeout=5000)
    assert errors == []


def test_pit_buttons_can_be_assigned(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#settings/buttons")
    page.wait_for_function("document.querySelector('[data-button=\"refuel\"] b').textContent === '–'", timeout=10_000)
    assert page.locator(".set-pit [data-button]:visible").count() == 7
    page.route("**/api/button/learn", lambda route: route.fulfill(status=409, content_type="application/json", body='{"error": "Kein Knopf erkannt"}'))
    page.click("[data-button='refuel'] [data-learn]")
    page.wait_for_function("document.getElementById('set-ask-hint').textContent.includes('Kein Knopf erkannt')", timeout=5000)
    assert height(page) <= SCREEN["height"] and [e for e in errors if "409" not in e] == []


def test_voice_test_learns_what_was_misheard(opened):
    page, errors = opened({"display": {"lang": "de"}, "listen": {"enabled": True, "tones": False}}, "#settings/buttons", worker=SPOKEN)
    page.wait_for_function("!document.getElementById('talk-test').disabled && !document.getElementById('talk-test').hidden", timeout=10_000)
    page.click("#talk-test")

    def speak():
        page.hover("#talk-trial-try")
        page.mouse.down()
        page.wait_for_timeout(200)
        page.mouse.up()

    sentence = lambda text: page.wait_for_function("(x) => document.getElementById('talk-trial-sentence').textContent.includes(x)", arg=text, timeout=5000)  # noqa: E731
    sentence("Reicht der Sprit")
    speak()
    sentence("Auf welchem Platz")  # richtig verstanden: von selbst weiter
    speak()
    page.wait_for_selector("#talk-trial-learn:visible", timeout=5000)
    assert "ganz gut" in page.inner_text("#talk-trial-result") and height(page) <= SCREEN["height"]
    page.click("#talk-trial-learn")
    sentence("letzte Runde")
    assert "ganz gut" in page.inner_text("#talk-own")
    speak()
    sentence("Wie lange noch")
    speak()
    page.wait_for_function("document.getElementById('talk-trial-result').textContent.length > 5", timeout=5000)
    assert not page.is_visible("#talk-trial-learn")  # nichts gehört, also auch nichts zu merken
    for _ in range(7):
        page.click("#talk-trial-next")
    sentence("3 von 10")
    page.click("#talk-own button")
    page.wait_for_selector("#talk-own", state="hidden", timeout=5000)
    page.click("#talk-trial-close")
    assert errors == []


def test_microphone_test_shows_whether_something_comes_in(opened, monkeypatch):
    from myraceengineer.dashboard import server
    from myraceengineer.voice.meter import MicrophoneMeter

    class Mic:
        def __init__(self, device):
            self.block, self.closed = (b"\x00\x20" if device == "" else b"\x00\x00") * 320, threading.Event()

        def read(self):
            return b"" if self.closed.wait(0.01) else self.block

        def close(self):
            self.closed.set()

    monkeypatch.setattr(server, "MicrophoneMeter", lambda: MicrophoneMeter(Mic))
    page, errors = opened({"display": {"lang": "de"}, "listen": {"enabled": True}}, "#settings/buttons")
    page.click("#mic-start")
    page.wait_for_selector("#mic-result.is-good", timeout=5000)
    assert page.inner_text("#mic-result") == "✓ Eingabe erkannt" and height(page) <= SCREEN["height"]
    page.wait_for_function("parseInt(document.querySelector('#mic-level i').style.width) > 50", timeout=5000)
    page.evaluate("() => { const s = document.querySelector('[name=\"listen.microphone\"]'); s.append(new Option('Stumm', 'stumm')); s.value = 'stumm'; s.dispatchEvent(new Event('change')); }")
    page.wait_for_function("document.getElementById('mic-result').textContent.startsWith('Sprich')", timeout=5000)
    page.click("#mic-start")
    page.wait_for_selector("#mic-result.is-bad", timeout=5000)
    assert "Es kommt nichts an" in page.inner_text("#mic-result") and errors == []


@pytest.mark.parametrize("team", [{}, TEAM])
def test_settings_are_saved_with_and_without_a_team(opened, team):
    page, errors = opened({"display": {"lang": "de"}, **team}, "#settings/buttons")
    page.wait_for_function("document.querySelector('[name=\"voice.engineer_name\"]').value")  # erst dann sind die Einstellungen im Formular
    with page.expect_response(lambda r: r.url.endswith("/api/settings") and r.request.method != "GET", timeout=5000) as saved:
        page.check("[name='listen.enabled']")
    assert saved.value.ok and page.evaluate("fetch('/api/settings').then((r) => r.json())")["settings"]["listen"]["enabled"]
    assert page.evaluate("document.querySelectorAll('form :invalid').length") == 0 and errors == []


def stored(page):
    return page.evaluate("fetch('/api/settings').then((r) => r.json())")["settings"]


def until_stored(page, check):
    """Warten, bis es gespeichert ist. wait_for_function() wartet nicht auf ein fetch() darin: Ein Promise gilt ihm schon als erfüllt."""
    for _ in range(100):
        if check(stored(page)):
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"nach 5 s nicht gespeichert: {stored(page)}")


def says(page, text):
    page.wait_for_function("(text) => document.getElementById('set-message').textContent.includes(text)", arg=text, timeout=5000)


def sent_settings(page):
    """Alles, was die Seite an die Einstellungen schickt."""
    sent = []
    page.on("request", lambda r: sent.append(r.post_data_json) if r.method == "PUT" and r.url.endswith("/api/settings") else None)
    return sent


def test_every_change_is_saved_at_once_and_can_be_undone(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#settings/options")
    page.wait_for_selector("#settings-form:visible")  # erst dann sind die Felder gefüllt
    sent = sent_settings(page)
    page.uncheck("[name='start.pace_car']")
    says(page, "Gespeichert")
    assert sent == [{"start": {"pace_car": False}}] and not stored(page)["start"]["pace_car"]  # nur, was sich geändert hat
    page.click("#set-undo")
    says(page, "Zurückgenommen")
    assert stored(page)["start"]["pace_car"] and page.is_checked("[name='start.pace_car']") and page.is_hidden("#set-undo")

    page.fill("[name='start.seconds']", "90, 20")
    says(page, "beim Verlassen")
    assert stored(page)["start"]["seconds"] == [60, 30]
    page.press("[name='start.seconds']", "Tab")
    says(page, "Gespeichert")
    assert stored(page)["start"]["seconds"] == [90, 20]

    page.click("#set-tab-dashboard")
    page.select_option("[name='display.lang']", "en")
    says(page, "Saved")
    page.click("#set-undo")
    says(page, "Zurückgenommen")
    assert stored(page)["display"]["lang"] == "de" and errors == []


def test_leaving_with_escape_saves_the_text_field(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#setup")
    page.evaluate("location.hash = '#settings/profile'")
    page.fill("[name='voice.driver']", "Ace")
    page.press("[name='voice.driver']", "Escape")
    page.wait_for_function("location.hash === '#setup'", timeout=3000)
    page.evaluate("location.hash = '#settings/profile'")
    until_stored(page, lambda s: s["voice"]["driver"] == "Ace")
    assert page.input_value("[name='voice.driver']") == "Ace" and errors == []


def test_a_wrong_value_is_marked_and_does_not_hold_up_the_others(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#settings/options")
    page.wait_for_selector("#settings-form:visible")  # erst dann sind die Felder gefüllt
    before = stored(page)
    for name, value in (("damage.water_max", "900"), ("start.seconds", "3, 4000")):  # einmal fällt es dem Browser auf, einmal dem Server
        page.fill(f"[name='{name}']", value)
        page.press(f"[name='{name}']", "Tab")
        page.wait_for_selector(f"[name='{name}'][aria-invalid]", timeout=5000)
        assert page.get_attribute("#set-message", "class") == "error-text" and page.is_hidden("#set-undo")
    page.uncheck("[name='spotter.clear']")
    until_stored(page, lambda s: not s["spotter"]["clear"])
    now = stored(page)
    assert now["damage"] == before["damage"] and now["start"] == before["start"]
    page.fill("[name='start.seconds']", "45")
    page.press("[name='start.seconds']", "Tab")
    page.wait_for_selector("[name='start.seconds']:not([aria-invalid])", timeout=5000)
    until_stored(page, lambda s: s["start"]["seconds"][0] == 45)
    assert [e for e in errors if not e.startswith(("400", "422"))] == []


def test_the_stint_plan_waits_for_its_button(opened):
    page, errors = opened({"display": {"lang": "de"}, **TEAM}, "#settings/stints")
    page.wait_for_selector("#sp-save:disabled")
    sent = sent_settings(page)
    team = stored(page)["teams"]["active"]
    page.fill("[name='stints.name']", "24 h Spa")
    page.wait_for_selector("#sp-save.btn-call:enabled")  # farbig, solange etwas zu speichern ist
    assert page.inner_text("#set-open") == f"Stintplan {team} nicht gespeichert"
    assert page.locator("#set-tab-stints.is-open, #settings-open.is-open").count() == 2 and height(page) <= SCREEN["height"]
    page.click("#set-tab-options")
    page.uncheck("[name='spotter.clear']")  # anderes wird trotzdem gespeichert
    says(page, "Gespeichert")
    page.click("#settings-back")
    page.evaluate("location.hash = '#settings'")
    page.wait_for_function("!document.getElementById('view-settings').hidden")
    page.click("#set-open")
    assert page.input_value("[name='stints.name']") == "24 h Spa" and sent == [{"spotter": {"clear": False}}]
    page.click("#sp-discard")
    assert page.input_value("[name='stints.name']") == "" and page.is_hidden("#set-open") and page.locator(".is-open").count() == 0
    page.fill("[name='stints.name']", "6 h Monza")
    page.click("#sp-save")
    says(page, "Gespeichert")
    page.wait_for_selector("#sp-save:disabled:not(.btn-call)")
    assert stored(page)["stints"]["name"] == "6 h Monza" and page.is_hidden("#set-open") and errors == []


def test_teams_and_friends_are_saved_at_once(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#settings/friends")
    page.click("#fr-add")
    page.keyboard.type("Maxi")
    page.keyboard.press("Tab")
    says(page, "braucht noch")
    assert stored(page)["friends"]["list"] == []
    page.keyboard.type("Max Keller")
    page.keyboard.press("Tab")
    says(page, "Gespeichert")
    assert [f["nickname"] for f in stored(page)["friends"]["list"]] == ["Maxi"]

    page.click("#set-tab-members")
    for name in ("Rot", "Blau"):
        page.fill("#tm-new", name)
        page.click("#tm-add")
        until_stored(page, lambda s, name=name: name in s["friends"]["teams"])
    page.check("#tm-members input")
    until_stored(page, lambda s: s["friends"]["list"][0]["teams"] == ["Blau"])
    page.click("#tm-activate")
    until_stored(page, lambda s: s["teams"]["active"] == "Blau")
    page.click("#set-tab-stints")
    page.fill("[name='stints.name']", "Spa")
    page.click("#set-tab-members")
    page.fill("#tm-name", "Grün")
    page.press("#tm-name", "Enter")
    until_stored(page, lambda s: s["teams"]["active"] == "Grün")
    page.click("#set-tab-stints")
    assert page.input_value("[name='stints.name']") == "Spa"  # der angefangene Plan überlebt das Umbenennen
    page.click("#sp-save")
    page.wait_for_selector("#sp-save:disabled", timeout=5000)
    now = stored(page)
    assert now["stints"]["name"] == "Spa" and now["friends"]["teams"] == ["Rot", "Grün"] and now["friends"]["list"][0]["teams"] == ["Grün"]

    page.click("#set-tab-friends")
    page.fill("[data-friend=name]", "")
    page.press("[data-friend=name]", "Tab")
    says(page, "fehlen Name und ID")
    assert len(stored(page)["friends"]["list"]) == 1 and errors == []  # nicht versehentlich gelöscht
    page.click(".friend-row .btn-delete")
    page.click("#confirm-ok")
    until_stored(page, lambda s: not s["friends"]["list"])


def test_team_name_being_typed_survives_an_earlier_save(opened):
    page, errors = opened({"display": {"lang": "de"}, "friends": {"teams": ["Rot", "Blau"]}, "teams": {"active": "Rot"}}, "#settings/members")
    page.wait_for_selector("#tm-name:visible")
    page.evaluate("""() => { const send = window.fetch;
        window.fetch = async (url, options) => {
            const answer = await send(url, options);
            if (options?.method === "PUT") { await new Promise((done) => { window.answerNow = done; }); window.answered = true; }
            return answer;
        }; }""")
    page.select_option("#tm-pick", "1")
    page.click("#tm-activate")
    page.wait_for_function("!!window.answerNow")
    page.fill("#tm-name", "Grün")
    page.evaluate("window.answerNow()")
    page.wait_for_function("window.answered")
    says(page, "Gespeichert")
    assert page.input_value("#tm-name") == "Grün"
    page.evaluate("window.answerNow = null")
    page.press("#tm-name", "Enter")
    until_stored(page, lambda s: s["friends"]["teams"] == ["Rot", "Grün"] and s["teams"]["active"] == "Grün")
    page.wait_for_function("!!window.answerNow")
    page.evaluate("window.answerNow()")
    page.fill("#tm-name", " rot ")  # gibt es schon: Der alte Name kommt zurück
    page.press("#tm-name", "Enter")
    assert page.input_value("#tm-name") == "Grün" and errors == []


def test_login_data_waits_for_its_button(opened):
    page, errors = opened({"display": {"lang": "de"}}, "#settings/connection")
    page.wait_for_function("document.querySelector('[name=\"team.port\"]').value === '8883'")
    sent = sent_settings(page)
    assert page.locator("#tl-connect.btn-call").count() == 0
    page.fill("[name='team.host']", "broker.test")
    assert page.locator("#tl-connect.btn-call").count() == 1 and page.locator("#dc-connect.btn-call").count() == 0
    page.click("#set-tab-setups")
    page.check("[name='setups.enabled']")
    page.fill("[name='setups.folder']", "C:/gibt/es/nicht")
    page.press("[name='setups.folder']", "Tab")
    page.wait_for_timeout(500)
    assert sent == [] and page.get_attribute("#set-open", "title") == "Setup-Ordner nicht gespeichert\nTeam-Zugang nicht gespeichert"
    page.uncheck("[name='setups.enabled']")  # ausschalten geht immer
    says(page, "Gespeichert")
    assert sent == [{"setups": {"enabled": False}}] and errors == []


def test_coaching_switch(opened):
    """Die Demo ist ein Rennen: Coaching lässt sich einschalten, wirkt aber erst wieder im Training."""
    page, errors = opened({"display": {"lang": "de"}}, "#live")
    button = page.locator("#mode-coaching")
    button.wait_for()
    assert page.is_hidden("#mode-now") and button.get_attribute("aria-pressed") == "false"
    button.click()
    page.wait_for_selector("#mode-coaching[aria-pressed=true]:not(.is-resting)", timeout=5000)
    assert stored(page)["mode"] == {"coaching": True}
    page.evaluate("fetch('/api/demo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'start' }) })")
    page.wait_for_selector("#mode-coaching[aria-pressed=true].is-resting", timeout=15_000)
    assert page.inner_text("#mode-now") == "Rennen"
    button.click()
    page.wait_for_selector("#mode-coaching[aria-pressed=false]:not(.is-resting)", timeout=5000)
    assert stored(page)["mode"] == {"coaching": False} and errors == []


def test_escape_leaves_the_settings_but_closes_what_is_open_first(opened):
    page, errors = opened({"display": {"lang": "de"}, "engineer": {"ask_button": "key:120"}}, "#setup")
    here = lambda: page.evaluate("location.hash")  # noqa: E731
    page.evaluate("location.hash = '#settings/buttons'")
    page.locator("#settings-back").wait_for()

    page.locator("#set-panel-buttons [data-clear]:visible").first.click()
    assert page.locator("dialog[open]").count() == 1
    page.keyboard.press("Escape")
    assert page.locator("dialog[open]").count() == 0 and here() == "#settings/buttons"

    learn = page.locator("#set-panel-buttons [data-learn]:visible").first
    learn.click()
    page.keyboard.press("Escape")
    playwright.expect(learn).to_be_enabled(timeout=3000)
    assert here() == "#settings/buttons"

    page.locator("#set-tab-about").click()
    page.locator("#set-developer .tip button").focus()
    page.keyboard.press("Escape")
    assert here() == "#settings/about"

    page.keyboard.press("Escape")
    page.wait_for_function("location.hash === '#setup'", timeout=3000)
    page.keyboard.press("Escape")
    assert here() == "#setup"
    assert [e for e in errors if not e.endswith("/api/button/learn")] == []  # abgebrochenes Anlernen meldet 409


def record_map(recorded_session, monkeypatch):
    """Aufgezeichnete Session mit Telemetrie-Datei und Fahrbahn, damit die Karte alles zeigen kann."""
    from test_trackmap import session_samples, write_ibt

    from myraceengineer import trackmap
    from myraceengineer.tracksurface import Kerb, Surface

    from test_trackmap import position

    edges = [[(i / 400, *position(i / 400, out)) for i in range(400)] for out in (-6.0, 6.0)]
    monkeypatch.setattr(trackmap.TelemetryFiles, "surface", lambda self, name, length: Surface(*edges, 12.0, 80, (Kerb("left", 10, 380, 1.0, 0.5), Kerb("right", 398, 2, 1.0, 0.1))))
    base, sid, _ = recorded_session
    write_ibt(base / "iRacing" / "telemetry" / "auto_ring 2026-12-21 20-59-00.ibt", session_samples(base, sid))
    monkeypatch.setattr(trackmap, "documents", lambda: base)
    (base / "sessions").mkdir()
    (base / sid).rename(base / "sessions" / sid)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_map_shows_both_lines_and_zooms_into_a_corner(opened, recorded_session, monkeypatch, lang):
    record_map(recorded_session, monkeypatch)
    page, errors = opened({"display": {"lang": lang}}, "#map")
    page.wait_for_selector("#map-plot svg", timeout=10_000)
    assert page.locator("#map-plot .map-line").count() == 2
    page.wait_for_selector("#map-plot .map-road", state="attached", timeout=10_000)  # kommt nach, sobald sie geschätzt ist
    assert page.locator("#map-plot .map-edge").count() == 2 and page.locator("#map-notes .notice").count() == 0
    whole = page.get_attribute("#map-plot svg", "viewBox")
    assert page.locator("#map-plot .map-kerb").count() == 6 and page.inner_text("#map-kerbs") == ""
    page.click("#map-corners tbody tr:nth-child(2) button")
    assert ("innen nicht berührt (insgesamt in 50 %" if lang == "de" else "inside not touched (overall in 50 %") in page.inner_text("#map-kerbs")
    assert float(page.get_attribute("#map-plot svg", "viewBox").split()[2]) < float(whole.split()[2]) / 2
    assert abs(float(page.get_attribute("#map-plot .map-arrow", "data-turn")) + 90) < 1  # hinein geht es nach oben
    page.click("#map-all")
    assert page.get_attribute("#map-plot svg", "viewBox") == whole
    page.mouse.move(400, 400)
    page.mouse.wheel(0, -500)
    page.wait_for_function("(w) => document.querySelector('#map-plot svg').getAttribute('viewBox') !== w", arg=whole)
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight && document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("document.getElementById('app-version').textContent = '0.10.12-dev'; document.getElementById('app-update').hidden = false")
    tabs, radio = page.locator(".topbar .tabs").bounding_box(), page.locator(".radio").bounding_box()
    assert tabs["x"] + tabs["width"] <= radio["x"]  # der Funk steht genau in der Mitte
    assert "map." not in page.inner_text("#view-map") and errors == []


@pytest.mark.parametrize("lang", ["de", "en"])
def test_map_follows_the_car(opened, recorded_session, monkeypatch, lang):
    record_map(recorded_session, monkeypatch)
    page, errors = opened({"display": {"lang": lang}}, "#map")
    page.wait_for_selector("#map-plot svg", timeout=10_000)
    assert page.is_disabled("#map-follow") and page.is_hidden("#map-navi")
    demo = "(action) => fetch('/api/demo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) })"
    page.evaluate(demo, "start")
    page.wait_for_selector("#map-navi", timeout=15_000)
    page.wait_for_selector("#map-next")
    assert page.inner_text("#map-next-name") and page.get_attribute("#map-follow", "aria-pressed") == "true"
    assert page.locator("#map-corners .is-now").count() == 1
    painted = "document.getElementById('map-navi').getContext('2d').getImageData(0, 0, innerWidth, 800).data.some((v) => v)"
    assert page.evaluate(painted) and height(page) <= SCREEN["height"]
    page.evaluate("fetch('/api/demo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'skip', seconds: 40 }) })")
    page.wait_for_function("/^\\d+ m$/.test(document.getElementById('map-next-far').textContent)", timeout=20_000)
    before = page.inner_text("#map-next-far")
    page.wait_for_function("(old) => document.getElementById('map-next-far').textContent !== old", arg=before, timeout=20_000)  # es geht voran
    page.click("#map-all")
    assert page.is_hidden("#map-navi") and page.is_hidden("#map-next") and page.is_enabled("#map-follow")
    assert page.is_visible(".map-side")
    page.click("#map-follow")
    assert page.is_visible("#map-navi") and page.is_hidden(".map-side")
    box = page.locator("#map-navi").bounding_box()
    assert abs(box["x"] + box["width"] / 2 - page.evaluate("document.documentElement.clientWidth") / 2) < 2 and box["width"] > 1200
    beside = page.evaluate("new Promise((done) => new EventSource('/api/live/stream').addEventListener('fast', (e) => { const d = JSON.parse(e.data); if (d.beside != null) done(d.beside); }))")
    assert abs(beside) < 3
    page.evaluate(demo, "stop")
    page.wait_for_selector("#map-navi", state="hidden")
    assert page.is_disabled("#map-follow") and "map." not in page.inner_text("#view-map") and errors == []


def test_corner_names_can_be_heard_on_the_developer_page(opened):
    page, errors = opened({"app": {"developer": True}, "display": {"lang": "de"}})
    page.goto(developer(page) + "#corners")
    page.wait_for_selector("#corners-list .btn")
    page.select_option("#corners-track", "nurburgring nordschleife")
    page.wait_for_selector("#corners-list .btn:has-text('Hatzenbach')")
    assert page.locator("#corners-list .btn").count() == 30 and height(page) <= SCREEN["height"]
    page.evaluate("document.getElementById('corners-title').classList.add('is-now')")
    assert page.evaluate("getComputedStyle(document.getElementById('corners-title')).outlineStyle") == "solid"  # was gerade spricht, ist zu sehen
    page.click("#corners-list .btn:has-text('Hohe Acht')")
    page.wait_for_function("() => document.getElementById('corners-stop').disabled")
    assert not errors


def test_tyre_orders_can_be_tried_on_the_developer_page(opened, tmp_path):
    page, errors = opened({"app": {"developer": True}, "display": {"lang": "de"}})
    page.goto(developer(page) + "#tyres")
    page.wait_for_selector("#tyres-list .btn")
    assert page.locator("#tyres-list .btn").count() == 33 and "Reifen wechseln" in page.inner_text("#tyres-task")

    def typed(text, heard):
        page.fill("#tyres-form input", text)
        page.keyboard.press("Enter")
        page.wait_for_function("(x) => document.getElementById('tyres-heard').textContent.includes(x)", arg=heard)

    typed("Reifen wechseln", "Reifen wechseln")
    assert page.locator("#tyres-menu .is-on").count() == 4 and "Alle Reifen" in page.inner_text("#tyres-task")  # der nächste Satz ist dran
    typed("nur links", "nur links")
    assert page.locator("#tyres-menu .is-on").count() == 2 and page.locator("#tyres-list .is-bad").count() == 0
    assert page.locator("#tyres-mark.is-good").count() == 1 and page.locator("#tyres-list .btn:has-text('Nur links') .is-good").count() == 1  # verstanden, nur nicht der angezeigte Satz
    assert "Alle Reifen" in page.inner_text("#tyres-task") and "angezeigt war" in page.inner_text("#tyres-what")
    assert page.inner_text("#tyres-score") == "2 von 2 richtig verstanden" and "Linke Reifen bestellt" in page.inner_text("#tyres-answer")
    typed("Ich will 40 tanken", "40 tanken")
    assert page.inner_text("#tyres-fuel.is-on").endswith("40 Liter") and "40 Liter bestellt" in page.inner_text("#tyres-answer")
    typed("Scheibe putzen", "Scheibe putzen")
    assert page.inner_text("#tyres-tearoff.is-on").endswith("✓") and page.locator("#tyres-fast_repair.is-on").count() == 0
    typed("Reifen", "„Reifen“")
    assert page.locator("#tyres-mark.is-bad").count() == page.locator("#tyres-list .is-bad").count() == 1  # nicht verstanden
    if folder := os.environ.get("MRE_SHOTS"):
        page.screenshot(path=f"{folder}/tyres.png")
    assert height(page) <= SCREEN["height"]
    page.uncheck("#tyres-wets")
    page.wait_for_function("() => !document.querySelector('#tyres-menu .is-on, #tyres-more .is-on')")
    page.locator("#tyres-talk").dispatch_event("pointerdown")
    page.wait_for_selector("#tyres-state.error-text")  # ohne Mikrofon sagt die Seite, was fehlt
    assert [e for e in errors if "/api/tyres" not in e] == []


def test_maira_values_in_the_live_view(opened, monkeypatch):
    values = {"strength": 55, "clipping": False, "clipping_pct": 4}
    monkeypatch.setattr("myraceengineer.demo.example", lambda position: dict(values))
    page, errors = opened({"display": {"lang": "de"}, "maira": {"enabled": True}})
    page.evaluate("fetch('/api/demo', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'start', scenario: 'battle'})})")
    page.wait_for_selector("#live-maira:visible", timeout=20_000)
    assert page.inner_text("#mr-strength") == "FFB 55 %" and page.inner_text("#mr-clipping") == "Clipping 4 %"
    assert page.locator("#mr-clipping.is-on").count() == 0 and height(page) <= SCREEN["height"]
    values["clipping"] = True
    page.wait_for_selector("#mr-clipping.is-on", timeout=5000)
    assert errors == []


@pytest.mark.parametrize("lang, words", [("de", "jetzt +8 °C, −20 l"), ("en", "now +8 °C, −20 l")])
def test_conditions_of_the_reference_are_shown(opened, monkeypatch, lang, words):
    plain = LiveSession.snapshot
    reference = {"source": "garage61", "driver": "Maximilian Mustermann-Beispiel", "lap_time": 89.529, "differs": {"temp": 8, "fuel": -20}}
    monkeypatch.setattr(LiveSession, "snapshot", lambda self: {**plain(self), "reference": dict(reference)})
    page, errors = opened({"display": {"lang": lang}})
    page.evaluate("fetch('/api/demo', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'start', scenario: 'battle'})})")
    page.wait_for_function("document.getElementById('live-reference').textContent.includes('Maximilian')", timeout=20_000)
    assert page.inner_text("#live-ref-now") == words and page.get_attribute("#live-ref-now", "title")
    assert height(page) <= SCREEN["height"]
    del reference["differs"]  # ein älterer Server schickt es nicht
    page.wait_for_selector("#live-ref-now", state="hidden", timeout=5000)
    assert errors == []


@pytest.mark.parametrize("lang, better, waiting", [("de", "0,21 s besser", "Tipps kommen nach"), ("en", "0.21 s better", "Tips come after")])
def test_coaching_in_the_live_view(opened, monkeypatch, lang, better, waiting):
    plain = LiveSession.snapshot
    coach = {"ready": True, "next": {"corner": "Kurve 3", "tip": "erst mal 3 km/h mehr am Scheitel, mit dem Gas warten, bis du nicht mehr lupfen musst"},
             "result": {"corner": "Niki Lauda Kurve", "word": "better", "gain": 0.21},
             "costly": [{"corner": "Niki Lauda Kurve", "loss": 0.52}, {"corner": "Kurve 3", "loss": 0.31}]}
    shown = {"coach": coach}
    monkeypatch.setattr(LiveSession, "snapshot", lambda self: {**plain(self), "coach": None, **shown})
    page, errors = opened({"display": {"lang": lang}})
    page.evaluate("fetch('/api/demo', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'start', scenario: 'battle'})})")
    page.wait_for_selector("#live-coach:visible", timeout=20_000)
    assert page.inner_text("#coach-tip") == coach["next"]["tip"] and page.inner_text("#coach-result.is-better b") == better
    assert page.inner_text("#live-callouts-title") == "Coaching"
    assert page.locator("#coach-costly-list li").count() == 2 and height(page) <= SCREEN["height"]
    inside = "(() => { const a = document.getElementById('live-coach').getBoundingClientRect(), b = document.getElementById('live-coach').closest('section').getBoundingClientRect(); return a.bottom <= b.bottom; })()"
    assert page.evaluate(inside)
    assert not page.is_visible("#coach-practice")  # ein älterer Server schickt die Kurven nicht
    coach |= {"corners": [{"at": 0.2, "corner": "Niki Lauda Kurve"}, {"at": 0.5, "corner": "Kurve 3"}], "practice": {"at": 0.5, "gaps": [0.31, 0.2, -0.05]}}
    page.wait_for_selector("#coach-passes:visible", timeout=5000)
    assert page.input_value("#coach-practice") == "0.5" and not page.is_visible("#coach-costly")
    assert page.inner_text("#coach-passes-list").replace(",", ".").replace("−", "-") == "0.31 · 0.20 · -0.05 s"
    assert page.evaluate(inside) and height(page) <= SCREEN["height"]
    sent = []
    page.route("**/api/practise", lambda r: (sent.append(r.request.post_data_json), r.fulfill(json={"ok": True, "text": ""})))
    page.select_option("#coach-practice", "0.2")
    page.select_option("#coach-practice", "")
    page.wait_for_function("document.activeElement.id !== 'coach-practice'")
    assert sent == [{"at": 0.2}, {"at": None}]
    shown["coach"] = {"ready": False, "next": None, "result": None, "costly": []}
    page.wait_for_function("document.getElementById('coach-next').classList.contains('is-empty')", timeout=5000)
    assert page.inner_text("#coach-tip").startswith(waiting) and not page.is_visible("#coach-result") and not page.is_visible("#coach-costly")
    shown.clear()
    page.wait_for_selector("#live-coach", state="hidden", timeout=5000)
    assert page.inner_text("#live-callouts-title") != "Coaching"
    assert errors == []


@pytest.mark.parametrize("lang, title, none", [("de", "Deine Fahrt", "Keine Kurve wurde eindeutig schneller."), ("en", "Your drive", "No corner got clearly faster.")])
def test_summary_after_the_drive(opened, monkeypatch, lang, title, none):
    plain = LiveSession.snapshot
    shown = {"debrief": {"laps": 12, "best": 90.1, "trend": True, "better": [],
                         "work": [{"corner": f"Jochen-Rindt-Kurve {n}", "loss": 0.3, "tip": "erst mal 3 km/h mehr am Scheitel, mit dem Gas warten, bis du nicht mehr lupfen musst"} for n in range(3)],
                         "spread": [{"corner": "Kurve 8", "seconds": 0.37}]}}
    monkeypatch.setattr(LiveSession, "snapshot", lambda self: {**plain(self), **shown})
    monkeypatch.setattr("myraceengineer.controller.LiveController.status", lambda self, real=LiveController.status: {k: v for k, v in real(self).items() if k != "debrief"})
    page, errors = opened({"display": {"lang": lang}})
    page.evaluate("fetch('/api/demo', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'start', scenario: 'battle'})})")
    page.wait_for_selector("#live-debrief:visible", timeout=20_000)
    text = page.inner_text("#live-debrief")
    assert title in text and none in text and ("0,37 s" if lang == "de" else "0.37 s") in text
    assert not page.is_visible(".live-track") and height(page) <= SCREEN["height"]
    shown.clear()
    page.wait_for_selector("#live-debrief", state="hidden", timeout=5000)
    assert page.is_visible(".live-track") and errors == []


def test_summary_in_the_analysis(opened, tmp_path):
    from test_debrief import _stored
    from test_engineer import run_laps

    sid = _stored(tmp_path / "sessions", run_laps(1, 4)[0])
    page, errors = opened({"display": {"lang": "de"}}, f"#analysis/{sid}")
    page.wait_for_selector("#an-debrief:visible", timeout=10_000)
    text = page.inner_text("#an-debrief")
    assert "Deine Fahrt" in text and "Kurve 3" in text and "erst ab 8 Runden" in text
    assert errors == []
