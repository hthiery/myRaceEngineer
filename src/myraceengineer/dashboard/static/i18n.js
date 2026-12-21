// Übersetzungen für das Dashboard (Deutsch / English)
export const STRINGS = {
  de: {
    "app.title": "myRaceEngineer",
    "nav.live": "Live",
    "nav.analysis": "Analyse",
    "theme.toggle": "Hell/Dunkel umschalten",
    "lang.toggle": "Sprache wechseln",

    "live.unavailable": "Keine Live-Daten. Starte die Aufzeichnung mit Dashboard:",
    "live.waiting": "Warte auf Telemetrie …",
    "live.delta": "Delta zur Bestzeit",
    "live.current": "Aktuelle Runde",
    "live.last": "Letzte Runde",
    "live.best": "Bestzeit",
    "live.speed": "Geschwindigkeit",
    "live.gear": "Gang",
    "live.throttle": "Gas",
    "live.brake": "Bremse",
    "live.deltaTrace": "Delta über die laufende Runde",
    "live.lap": "Runde",
    "live.openAnalysis": "In der Analyse öffnen",
    "live.callouts": "Ansagen des Renningenieurs",
    "live.noCallouts": "Noch keine Ansagen. Sprachansagen einschalten mit",
    "callout.lap": "Runde",
    "callout.sector": "Sektor",
    "callout.corner": "Kurve",
    "callout.info": "Info",

    "analysis.session": "Session",
    "analysis.sectors": "Sektoren",
    "analysis.noSessions": "Noch keine Aufzeichnungen. Fahre ein paar Runden mit `mre live`.",
    "analysis.bestLap": "Bestzeit",
    "analysis.theoretical": "Theoretische Bestzeit",
    "analysis.lapCount": "Runden",
    "analysis.track": "Strecke / Auto",
    "analysis.laps": "Runden",
    "analysis.compareHint": "Wähle in den Spalten A und B zwei gültige Runden für den Vergleich.",
    "analysis.compare": "Vergleich",
    "analysis.reference": "Referenz",
    "analysis.needTwo": "Für den Vergleich werden zwei gültige Runden gebraucht.",

    "table.lap": "Runde",
    "table.time": "Zeit",
    "table.status": "Status",
    "table.best": "Bestwert",
    "status.valid": "gültig",
    "status.pit": "Box",
    "status.incomplete": "unvollständig",

    "chart.delta": "Delta B gegen A (s)",
    "chart.speed": "Geschwindigkeit (km/h)",
    "chart.throttle": "Gas (%)",
    "chart.brake": "Bremse (%)",
    "chart.gear": "Gang",
    "chart.steering": "Lenkung (rad)",
    "chart.distance": "Rundendistanz",
    "chart.liveDelta": "Delta (s)",
  },
  en: {
    "app.title": "myRaceEngineer",
    "nav.live": "Live",
    "nav.analysis": "Analysis",
    "theme.toggle": "Toggle light/dark",
    "lang.toggle": "Switch language",

    "live.unavailable": "No live data. Start recording with the dashboard:",
    "live.waiting": "Waiting for telemetry …",
    "live.delta": "Delta to best lap",
    "live.current": "Current lap",
    "live.last": "Last lap",
    "live.best": "Best lap",
    "live.speed": "Speed",
    "live.gear": "Gear",
    "live.throttle": "Throttle",
    "live.brake": "Brake",
    "live.deltaTrace": "Delta over the current lap",
    "live.lap": "Lap",
    "live.openAnalysis": "Open in analysis",
    "live.callouts": "Race engineer callouts",
    "live.noCallouts": "No callouts yet. Turn on voice callouts with",
    "callout.lap": "Lap",
    "callout.sector": "Sector",
    "callout.corner": "Turn",
    "callout.info": "Info",

    "analysis.session": "Session",
    "analysis.sectors": "Sectors",
    "analysis.noSessions": "No recordings yet. Drive a few laps with `mre live`.",
    "analysis.bestLap": "Best lap",
    "analysis.theoretical": "Theoretical best",
    "analysis.lapCount": "Laps",
    "analysis.track": "Track / car",
    "analysis.laps": "Laps",
    "analysis.compareHint": "Pick two valid laps in columns A and B to compare them.",
    "analysis.compare": "Comparison",
    "analysis.reference": "Reference",
    "analysis.needTwo": "Two valid laps are needed for a comparison.",

    "table.lap": "Lap",
    "table.time": "Time",
    "table.status": "Status",
    "table.best": "Best",
    "status.valid": "valid",
    "status.pit": "pit",
    "status.incomplete": "incomplete",

    "chart.delta": "Delta B vs A (s)",
    "chart.speed": "Speed (km/h)",
    "chart.throttle": "Throttle (%)",
    "chart.brake": "Brake (%)",
    "chart.gear": "Gear",
    "chart.steering": "Steering (rad)",
    "chart.distance": "Lap distance",
    "chart.liveDelta": "Delta (s)",
  },
};

const STORAGE_KEY = "mre.lang";
let lang = localStorage.getItem(STORAGE_KEY)
  || ((navigator.language || "de").toLowerCase().startsWith("de") ? "de" : "en");
const listeners = [];

export function t(key) {
  return STRINGS[lang][key] ?? STRINGS.de[key] ?? key;
}

export function getLang() {
  return lang;
}

export function setLang(next) {
  lang = next in STRINGS ? next : "de";
  localStorage.setItem(STORAGE_KEY, lang);
  applyStatic();
  listeners.forEach((fn) => fn(lang));
}

export function onLangChange(fn) {
  listeners.push(fn);
}

// Alle Elemente mit data-i18n / data-i18n-title übersetzen
export function applyStatic(root = document) {
  document.documentElement.lang = lang;
  root.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  root.querySelectorAll("[data-i18n-title]").forEach((el) => {
    el.title = t(el.dataset.i18nTitle);
    el.setAttribute("aria-label", el.title);
  });
}
