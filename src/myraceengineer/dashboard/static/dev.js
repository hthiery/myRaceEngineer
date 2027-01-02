// Entwickler-Seite: eigener Server, siehe devtools.py
const $ = (id) => document.getElementById(id);

const ALERTS = { penalty: "Strafe", dq: "Disqualifikation", leader: "Führender kommt", lapping: "Du wirst überrundet",
  faster_class: "Schnellere Klasse", wrong_dry: "Falsche Reifen (nass)", wrong_wet: "Falsche Reifen (trocken)", fuel: "Sprit knapp", box: "Box diese Runde", limit: "Kurz vor Strafgrenze",
  flag_yellow: "Gelb", flag_debris: "Schmutz", flag_blue: "Blau", flag_green: "Grün", flag_white: "Letzte Runde", flag_checkered: "Zielflagge",
  flag_red: "Rot", flag_black: "Schwarz", flag_furled: "Verwarnung", flag_repair: "Reparaturflagge", flag_dq: "Schwarz (Disqualifikation)",
  car_repair: "Schaden", car_repair_opt: "Leichter Schaden", car_water: "Wasser zu heiß", car_oil: "Öl zu heiß", car_oil_pressure: "Öldruck", car_fuel_pressure: "Benzindruck" };
const CALLOUTS = {
  "Runden und Kurven": { sector: "Sektor", lap: "Neue Bestzeit", corner: "Kurven-Tipp", gear: "Falscher Gang", straight: "Tempo auf der Geraden" },
  "Spotter": { spot_left: "Links", spot_right: "Rechts", spot_both: "Drei nebeneinander", spot_left2: "Zwei links", spot_still_left: "Immer noch links", spot_clear: "Frei" },
  "Flaggen": { flag_green: "Grün, los", flag_yellow: "Gelb", flag_yellow_at: "Gelb mit Entfernung", flag_hazard: "Gefahrenstelle", flag_clear: "Strecke frei", flag_blue: "Blau", flag_white: "Letzte Runde", flag_checkered: "Zielflagge", flag_red: "Rot", flag_debris: "Schmutz", flag_black: "Schwarz", flag_furled: "Verwarnung", flag_repair: "Reparaturflagge", flag_dq: "Disqualifikation" },
  "Schäden und Motor": { car_repair: "Schaden", car_repair_opt: "Leichter Schaden", car_water: "Wasser zu heiß", car_oil: "Öl zu heiß", car_oil_pressure: "Öldruck", car_fuel_pressure: "Benzindruck" },
  "Rennverlauf": { prog_minutes: "Restzeit", prog_laps: "Restrunden", prog_half: "Halbzeit", prog_gained: "Platz gewonnen", prog_lost: "Plätze verloren", prog_summary: "Im Ziel" },
  "Setup-Assistent": { su_tip: "Vorschlag", su_better: "Hat geholfen", su_same: "Nichts gebracht", su_worse: "Schlechter", su_mixed: "Teils geholfen", su_unclear: "Unklar" },
  "Team": { tm_box: "Box diese Runde", tm_push: "Tempo machen" },
  "Stintplan": { st_plan: "Plan", st_soon: "Bald an die Box", st_box: "Diese Runde", st_late: "Überfällig", st_stop: "Pflichtstopp", st_heads_up: "Du bist bald dran", st_ready: "Mach dich bereit" },
  "Session-Dauer": { se_left_training: "Noch 10 Minuten Training", se_left_qualifying: "Noch 5 Minuten Qualifying", se_training: "Training beendet", se_qualifying: "Qualifying beendet", se_race: "Rennen beendet" },
  "Asetek": { as_mismatch: "Falsches Preset", as_needed: "Preset nicht bestätigt" },
  "Discord": { dc_joined: "Jemand kommt", dc_left: "Jemand geht" },
  "Freunde": { fr_best: "Bestzeiten beim Start", fr_here: "In der Session", fr_lap: "Runde", fr_lap_best: "Bestzeit", fr_pit_in: "An der Box", fr_pit_out: "Aus der Box", fr_off: "Neben der Strecke",
    fr_gone: "Weg", fr_back: "Wieder da", fr_up: "Platz gewonnen", fr_down: "Platz verloren" },
  "Abstände und Verkehr": { gaps: "Abstände", close_ahead: "Vordermann eingeholt", close_behind: "Hinten dran", pit_in_ahead: "Vordermann an die Box", ahead_off: "Vordermann von der Strecke", pit_in_behind: "Hintermann an die Box", leader: "Führender kommt", lapping: "Du wirst überrundet", faster_class: "Schnellere Klasse", lapped: "Überrundeter voraus", slower_class: "Langsamere Klasse" },
  "Boxenstopp und Sprit": { fuel: "Sprit", pit_window: "Boxenfenster", pit_next: "Nächste Runde Box", pit_box: "Box diese Runde", pit_box_again: "Box: Erinnerung", pit_entry_mark: "Einfahrt in 500 Metern", pit_approach: "Boxengasse voraus", pit_speeding: "Boxengasse zu schnell", pit_stall: "Meter bis zum Platz", pit_stall_mark: "Noch 50 Meter", pit_repair: "Reparatur", pit_service: "Standzeit", pit_soon: "Gleich fertig", pit_soon_optional: "Gleich fertig, Rest freiwillig", pit_go: "Stopp fertig", pit_exit: "Nach dem Stopp", pit_limiter_off: "Limiter noch an", pit_limiter_late: "Limiter zu spät aus" },
  "Boxenausfahrt": { rejoin_clear: "Frei", rejoin_again: "Jetzt frei", rejoin_car: "Auto kommt", rejoin_beside: "Auto daneben", rejoin_rival: "Hinter dir platziert", rejoin_lapping: "Überrundet dich", rejoin_lapped: "Überrundeter", rejoin_class: "Schnellere Klasse", rejoin_class_slow: "Langsamere Klasse" },
  "Incidents und Strafen": { incident: "Incident", limit: "Kurz vor Strafe", penalty: "Strafe" },
  "Kontakte": { contact_hit_dry: "Getroffen (trocken)", contact_hit_strong: "Getroffen (deftig)", contact_again_strong: "Schon wieder der (deftig)", contact_own_dry: "Selbst schuld (trocken)", contact_own_strong: "Selbst schuld (deftig)" },
  "Rennstart und Safety-Car": { start_seconds: "Noch 60 Sekunden", start_ready: "Mach dich bereit", start_formation: "Einführungsrunde", start_pace_out: "Safety-Car auf der Strecke", start_pace_speed: "Tempo des Safety-Cars", start_pace_car: "Safety-Car in die Box", start_soon: "Gleich Grün" },
  "Start und Wetter": { briefing: "Start-Briefing", wrong_dry: "Reifen falsch (nass)", wrong_wet: "Reifen falsch (trocken)", rain_start: "Regen beginnt", rain_stop: "Regen endet" },
};
const BUTTONS = { corner: "Nächste Kurve", corner_name: "Kurvennamen an/aus", coaching: "Coaching an/aus", practise: "Diese Kurve üben", ahead: "Wer ist vor mir?", behind: "Wer ist hinter mir?", quiet: "Funkstille an/aus", tyres: "Vier Reifen bestellen", no_tyres: "Reifen abbestellen", refuel: "Bis ins Ziel tanken", no_fuel: "Tanken abbestellen", tearoff: "Neue Scheibe an/aus", fast_repair: "Schnellreparatur an/aus", no_service: "Alles abbestellen" };
export const INTENTS = { fuel: "Sprit", position: "Platz", last_lap: "Letzte Runde", time_left: "Restzeit", start: "Rennstart", clock: "Uhrzeit", ahead: "Vordermann", behind: "Hintermann", corner: "Nächste Kurve",
  stint: "Fahrerwechsel", damage: "Schäden", repeat: "Wiederholen", incidents: "Incidents", weather: "Wetter", ffb: "Force Feedback", clipping: "Clipping", name: "Name", food: "Essen", everything: "Antwort auf alles", quiet_on: "Funkstille", quiet_off: "Funkstille beenden", pit: "Boxenbefehl" };
const SIMULATE = [["incidents", 1, "Incident 1x"], ["incidents", 4, "Incident 4x"], ["fuel", 1.5, "Sprit nur noch 1,5 Runden"],
  ["beside", "left", "Auto links"], ["beside", "right", "Auto rechts"], ["beside", "both", "Auf beiden Seiten"], ["beside", "clear", "Wieder frei"],
  ["flag", "yellow", "Gelbe Flagge"], ["flag", "blue", "Blaue Flagge"], ["flag", "black", "Schwarze Flagge"], ["flag", "red", "Rote Flagge"],
  ["pace_car", "out", "Safety-Car kommt"], ["pace_car", "in", "Safety-Car in die Box"],
  ["damage", "repair", "Schaden"], ["damage", "water", "Wasser zu heiß"], ["damage", "oil_pressure", "Öldruck fällt"], ["damage", "none", "Auto wieder in Ordnung"],
  ["pit", null, "Am Rundenende zur Box"],
  ["weather", "wet", "Regen, nasse Strecke"], ["weather", "dry", "Trocken"], ["weather", null, "Wetter wie geplant"],
  ["contact", "behind", "Von hinten getroffen"], ["contact", "ahead", "Selbst aufgefahren"],
  ["car", "leader", "Führender von hinten"], ["car", "faster_class", "Schnellere Klasse von hinten"],
  ["car", "rejoin", "Gegner bei der nächsten Boxenausfahrt"],
  ["car", "catch", "Vordermann einholen"], ["car", "off_ahead", "Vordermann von der Strecke"], ["car", "pit_ahead", "Vordermann an die Box"], ["car", "pit_behind", "Hintermann an die Box"]];
// Beispiel und Antwort für die Übersicht der Spracheingaben
const EXAMPLES = {
  fuel: ["Reicht der Sprit?", "Rest im Tank und ob er reicht"], position: ["Auf welchem Platz bin ich?", "deine Position"],
  last_lap: ["Wie war die letzte Runde?", "Rundenzeit und Abstand zur Bestzeit"], time_left: ["Wie lange noch?", "Restzeit oder Runden"],
  start: ["Wann startet das Rennen?", "Zeit bis zum Start oder die Uhrzeit aus dem Stintplan"],
  clock: ["Wie viel Uhr ist es?", "die Uhrzeit, auch ohne Session"], ahead: ["Wer ist vor mir?", "Name und Abstand"], behind: ["Wer ist hinter mir?", "Name und Abstand"],
  corner: ["Tipp für die nächste Kurve", "der Tipp, wie auf Knopfdruck"], stint: ["Wann ist Fahrerwechsel?", "nächster Stopp und Fahrer aus dem Stintplan"],
  damage: ["Was ist kaputt?", "Schäden, Motorwarnungen und Reparaturzeit"], repeat: ["Wie bitte?", "die letzte Ansage noch einmal"],
  incidents: ["Wie viele Zwischenfälle haben wir?", "Incidents und wie viele bis zur nächsten Strafe fehlen"], weather: ["Regnet es?", "Regen, Strecke, Temperatur und Reifen"],
  ffb: ["Wie stark ist das Force Feedback?", "eingestellte Stärke aus MAIRA"], clipping: ["Habe ich Clipping?", "Anteil der letzten 30 Sekunden aus MAIRA"],
  name: ["Wie heißt du?", "sein Name aus Einstellungen → Profil & Stimme"],
  food: ["Was hast du gegessen?", "Currywurst"], everything: ["Was ist die Antwort auf alles?", "42"],
  quiet_on: ["Funkstille bitte", "ab jetzt nur noch Wichtiges"], quiet_off: ["Du darfst wieder reden", "beendet die Funkstille"],
  pit: ["Vier neue Reifen bitte", "geht noch nicht, das sagt er auch"],
};

// Icons aus icons.svg; sonst heißt das Icon wie die Meldung
const ALERT_ICONS = { leader: "lapped", lapping: "lapped", wrong_dry: "tyres", wrong_wet: "tyres",
  flag_yellow: "flag", flag_debris: "flag", flag_blue: "flag", flag_green: "flag", flag_white: "flag", flag_checkered: "checkered",
  flag_red: "flag", flag_black: "flag", flag_furled: "flag", flag_repair: "damage", flag_dq: "dq", car_repair: "damage", car_repair_opt: "damage",
  car_water: "heat", car_oil: "heat", car_oil_pressure: "engine", car_fuel_pressure: "engine" };
const GROUP_ICONS = { "Runden und Kurven": "laps", "Abstände und Verkehr": "gaps", "Boxenstopp und Sprit": "line-pit", "Boxenausfahrt": "line-pit", "Incidents und Strafen": "line-incidents",
  "Kontakte": "contact", "Start und Wetter": "line-weather",
  "Spotter": "spotter", "Flaggen": "line-flags", "Schäden und Motor": "line-damage", "Rennverlauf": "progress", "Stintplan": "laps", "Team": "friends", "Setup-Assistent": "setup", "Session-Dauer": "checkered", "Rennstart": "flag", "Discord": "discord", "Freunde": "friends" };
const SIM_ICONS = { incidents: "limit", fuel: "fuel", pit: "box", contact: "contact", beside: "spotter", flag: "flag", damage: "damage", storage: "delete" };

let demoRunning = false;
let last = null; // {time, samples} für die Messrate

function message(text, error = false) {
  $("dev-message").textContent = text;
  $("dev-message").className = error ? "error-text" : "muted";
}

async function post(path, body, done) {
  try {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error);
    message(data.text ? `Angesagt: „${data.text}“${data.example ? " (Beispielrennen)" : ""}` : done);
    if (data.heard) showHeard(body.text, data);
    refresh();
    return data;
  } catch (err) {
    message(err.message || String(err), true);
  }
  refresh();
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `/icons.svg#i-${name}`);
  svg.append(use);
  return svg;
}

function button(parent, text, onClick, iconName) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn";
  b.append(...(iconName ? [icon(iconName)] : []), text);
  b.addEventListener("click", onClick);
  (typeof parent === "string" ? $(parent) : parent).append(b);
  return b;
}

for (const [kind, text] of Object.entries(ALERTS)) {
  button("dev-alerts", text, () => post("/api/alert", { kind, seconds: Number($("dev-seconds").value) }, `Im Warnband: ${text}`), ALERT_ICONS[kind] ?? kind);
}
for (const [kind, text, done] of [["crash", "Absturz auslösen", "Absturz ausgelöst, Neustart in wenigen Sekunden"],
  ["hang", "Hänger auslösen", "Hänger ausgelöst, der Wächter greift nach etwa 20 Sekunden ein"]]) {
  button("dev-faults", text, () => post("/api/fault", { kind }, done));
}
$("dev-alert-off").addEventListener("click", () => post("/api/alert", { kind: null }, "Testmeldung ausgeblendet"));
for (const [group, items] of Object.entries(CALLOUTS)) {
  const box = document.createElement("div"), head = document.createElement("h3"), row = document.createElement("div");
  head.append(icon(GROUP_ICONS[group]), group);
  row.className = "row";
  box.append(head, row);
  $("dev-callouts").append(box);
  for (const [kind, text] of Object.entries(items)) button(row, text, () => post("/api/callout", { kind }));
}
for (const [action, text] of Object.entries(BUTTONS)) button("dev-buttons", text, () => post("/api/button", { action }));
const FRIEND = { friend: "Platz eines Freundes", friend_gap: "Abstand zu einem Freund", friend_lap: "Rundenzeit eines Freundes", friend_pit: "Freund an der Box" };
const topic = (x) => INTENTS[x] ?? FRIEND[x] ?? x;  // hängt an der Freundesliste, eigene Wörter gibt es dafür nicht
function showHeard(said, { heard, text }) {
  const names = heard.intents.map(topic).join(" oder ");
  const what = { sure: `Verstanden: ${names}`, ask: `Unsicher: ${names}`, no: "Verneint", unknown: "Nicht verstanden" }[heard.kind];
  for (const id of ["dev-heard", "dev-phrase-result"]) $(id).textContent = `„${said}“ → ${what}${heard.intents.length ? ` (${Math.round(heard.confidence * 100)} %)` : ""} → „${text}“`;
}
$("dev-hear").addEventListener("submit", (e) => { e.preventDefault(); const input = e.target.elements[0]; post("/api/hear", { text: input.value }); input.select(); });
$("dev-say").addEventListener("submit", (e) => { e.preventDefault(); post("/api/callout", { text: e.target.elements[0].value }); });
const simButtons = SIMULATE.map(([event, value, text]) => button("dev-simulate", text, () => post("/api/simulate", { event, value }, `Demo: ${text}`),
  event === "weather" ? (value === "wet" ? "rain" : "sun") : event === "car" ? ({ leader: "lapped", rejoin: "line-pit" }[value] ?? value) : SIM_ICONS[event]));
$("dev-demo").addEventListener("click", () => post("/api/demo", { running: !demoRunning, scenario: $("dev-scenario").value }, demoRunning ? "Demo gestoppt" : "Demo gestartet"));

const STORAGE = {
  sessions: ["Aufzeichnungen", "alle Sessions mit Runden, Bestzeiten und Setups"],
  imports: ["Importierte Runden", "eingelesene Dateien und gespeicherte Runden anderer Fahrer"],
  garage61: ["Garage61-Zwischenspeicher", "wird bei Bedarf neu geladen"],
  log: ["Protokoll", "app.log und die Meldungen hier"],
  settings: ["Einstellungen", "alles auf Standard, auch Garage61-Token und Knopfbelegung"],
};
const DELETE = "Löschen", REALLY = "Wirklich löschen?";
const storageRows = Object.fromEntries(Object.entries(STORAGE).map(([kind, [name, hint]]) => {
  const tr = document.createElement("tr"), th = document.createElement("th"), amount = document.createElement("td"), cell = document.createElement("td");
  const note = document.createElement("div");
  note.className = "muted small";
  note.textContent = hint;
  th.scope = "row";
  th.append(name, note);
  let timer;
  const label = (text, danger) => {
    b.lastChild.textContent = text;
    b.setAttribute("aria-label", `${name}: ${text}`);
    b.classList.toggle("is-danger", danger);
  };
  const reset = () => { clearTimeout(timer); label(DELETE, false); };
  const b = button(cell, DELETE, () => {
    if (!b.classList.contains("is-danger")) {  // erster Klick: nur nachfragen, nach 5 s ist es wieder gesichert
      label(REALLY, true);
      timer = setTimeout(reset, 5000);
      return;
    }
    reset();
    post("/api/delete", { kind, confirm: true }, `Gelöscht: ${name}`);
  }, SIM_ICONS.storage);
  label(DELETE, false);
  tr.append(th, amount, cell);
  $("dev-storage").append(tr);
  return [kind, { amount, b }];
}));

function fillStorage(items, locked) {
  for (const { kind, count, bytes } of items) {
    const { amount, b } = storageRows[kind];
    const size = bytes < 1e6 ? `${Math.ceil(bytes / 1000)} kB` : `${(bytes / 1e6).toFixed(1).replace(".", ",")} MB`;
    const text = !count ? "nichts gespeichert" : kind === "settings" ? size : `${count}, ${size}`;
    if (amount.textContent !== text) amount.textContent = text;
    b.disabled = !count || locked;
  }
}

/** Eine Zeile je Einstellung; neu gebaut wird nur, wenn sich etwas geändert hat. */
function fillSettings(rows, path) {
  setText("dev-settings-path", path ? `Datei: ${path}` : "Keine Datei, die Werte gelten nur bis zum Beenden");
  const onlyChanged = $("dev-changed").checked;
  const key = JSON.stringify([rows, onlyChanged]);
  if ($("dev-settings").dataset.key === key) return;
  $("dev-settings").dataset.key = key;
  const show = (v) => (Array.isArray(v) ? v.join(v.some((x) => /\s/.test(x)) ? "\n" : ", ") || "(leer)"
    : v && typeof v === "object" ? JSON.stringify(v) : v === "" ? "(leer)" : v == null ? "–" : v === true ? "an" : v === false ? "aus" : String(v));
  const items = rows.map((r) => ({ ...r, changed: JSON.stringify(r.value) !== JSON.stringify(r.default) }))
    .filter((r) => r.changed || !onlyChanged);
  $("dev-settings").replaceChildren(...items.map((r) => {
    const tr = document.createElement("tr");
    tr.className = r.changed ? "is-changed" : "";
    const name = document.createElement("th");
    name.scope = "row";
    name.textContent = `${r.section}.${r.key}`;
    tr.append(name, ...[r.value, r.default].map((v) => {
      const td = document.createElement("td");
      td.textContent = show(v);
      return td;
    }));
    return tr;
  }));
}
$("dev-changed").addEventListener("change", refresh);

/** Nur bei Änderung schreiben: Auswahl und Scrollposition bleiben erhalten. */
function setText(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}

function fillList(id, data) {
  const list = $(id);
  const entries = Object.entries(data ?? { "": "Keine Session" });
  if (list.children.length !== entries.length * 2) {
    list.replaceChildren(...entries.flatMap(() => [document.createElement("dt"), document.createElement("dd")]));
  }
  entries.forEach(([key, value], i) => {
    const shown = value == null ? "–" : typeof value === "number" && !Number.isInteger(value) ? value.toFixed(3) : String(value);
    if (list.children[2 * i].textContent !== key) list.children[2 * i].textContent = key;
    if (list.children[2 * i + 1].textContent !== shown) list.children[2 * i + 1].textContent = shown;
  });
}

const clock = (s) => new Date(s * 1000).toLocaleTimeString("de");
const lines = (items) => items.map((x) => `${clock(x.time)}  ${x.kind ? `[${x.kind}] ` : ""}${x.text}`).join("\n") || "–";

async function refresh() {
  let d;
  try {
    d = await (await fetch("/api/overview")).json();
  } catch {
    $("dev-state").textContent = "Anwendung antwortet nicht";
    return;
  }
  const now = performance.now();
  const rate = last && d.samples > last.samples ? Math.round((d.samples - last.samples) / ((now - last.time) / 1000)) : 0;
  last = { time: now, samples: d.samples };
  demoRunning = d.demo.running;
  const source = { demo: "Demo läuft", iracing: "iRacing verbunden" }[d.source];
  $("dev-state").textContent = source ? source + (rate ? `, ${rate} Messpunkte/s` : "") : "Keine Session";
  $("dev-dashboard").href = `${d.app.Dashboard}#live`;
  $("dev-demo").textContent = demoRunning ? "Demo stoppen" : "Demo starten";
  $("dev-demo").disabled = !d.demo.available;
  $("dev-scenario").disabled = demoRunning;
  simButtons.forEach((b) => { b.disabled = !demoRunning; });
  fillList("dev-app", d.app);
  fillList("dev-session", d.session);
  fillList("dev-sample", d.sample);
  setText("dev-history", lines(d.callouts));
  showLastHeard(d.live?.listen?.heard);
  if (!$("dev-panel-speech").hidden) loadSpeech();
  fillSettings(d.settings, d.app.Einstellungen);
  fillStorage(d.storage ?? [], d.source === "iracing");
  const log = $("dev-log");
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 5;
  setText("dev-log", lines(d.log));
  if (atEnd) log.scrollTop = log.scrollHeight;
  for (const [id, data] of [["dev-live", d.live], ["dev-raw", d.raw]]) {
    if ($(id).parentElement.open) setText(id, JSON.stringify(data, null, 2));
  }
}

// Spracheingabe: Übersicht und eigene Wörter
const phraseInput = $("dev-phrase").elements[0];
let speech = null, lastHeard = "";

function wordTag({ text, missing }, className = "") {
  const tag = document.createElement("span");
  tag.className = `${className}${missing.length ? " is-missing" : ""}`;
  tag.textContent = text;
  if (missing.length) tag.title = `Das Sprachmodell kennt nicht: ${missing.join(", ")}`;
  return tag;
}

function speechRow({ intent, hints, own }) {
  const tr = document.createElement("tr"), name = document.createElement("th"), known = document.createElement("td"), mine = document.createElement("td");
  const note = document.createElement("div"), [example, answer] = EXAMPLES[intent] ?? ["", ""];
  name.scope = "row";
  note.className = "muted small";
  note.textContent = `${speech.lang === "de" ? `„${example}“ → ` : ""}${answer}`;
  name.append(INTENTS[intent] ?? intent, note);
  const words = document.createElement("div"), added = document.createElement("div");
  words.className = added.className = "dev-words";
  words.append(...[...hints].sort((a, b) => b.weight - a.weight).flatMap(({ weight, phrases }) => phrases.map((p) => wordTag(p, weight < 1 ? "is-weak" : ""))));
  added.append(...own.map((p) => {
    const tag = wordTag(p, "is-own"), remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Entfernen: ${p.text}`);
    remove.addEventListener("click", () => post("/api/phrase", { intent, text: p.text, remove: true }, `Entfernt: ${p.text}`).then(loadSpeech));
    tag.append(remove);
    return tag;
  }));
  known.append(words);
  mine.append(added);
  tr.append(name, known, mine);
  return tr;
}

async function loadSpeech() {
  const data = await fetch("/api/speech").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!data || JSON.stringify(data) === JSON.stringify(speech)) return;
  speech = data;
  $("dev-speech").replaceChildren(...data.intents.map(speechRow));
  $("dev-speech-hint").textContent = "Gestrichelt: nur ein Anhaltspunkt, allein fragt er höchstens nach. "
    + (data.checked ? "Durchgestrichen: Das Sprachmodell kennt ein Wort davon nicht. Zusammengesetztes hört es oft getrennt („Fahrer Wechsel“), das klappt trotzdem; anderes wirkt nur getippt." : "Welche Wörter das Sprachmodell kennt, steht hier, sobald die Spracheingabe läuft.");
  $("dev-phrase-copy").disabled = !Object.values(data.own).some((x) => Object.keys(x).length);
}

function showLastHeard(heard) {
  lastHeard = heard?.text ?? "";
  const names = heard?.intents?.map(topic).join(" oder ");
  const [line, take] = $("dev-last-heard").children;
  const text = lastHeard ? `Zuletzt gehört: „${lastHeard}“ → ${names || "nicht verstanden"}` : "";
  if (line.textContent !== text) line.textContent = text;
  take.hidden = !lastHeard;
}
$("dev-last-heard").querySelector("button").addEventListener("click", () => { phraseInput.value = lastHeard.slice(0, 60); phraseInput.focus(); });
$("dev-phrase-intent").append(...Object.entries(INTENTS).map(([intent, name]) => new Option(name, intent)));
$("dev-phrase").addEventListener("submit", async (e) => {
  e.preventDefault();
  const intent = $("dev-phrase-intent").value;
  const data = await post("/api/phrase", { intent, text: phraseInput.value }, "Hinzugefügt");
  if (!data) return;
  const others = data.others.map((x) => INTENTS[x] ?? x).join(" oder ");
  $("dev-phrase-result").textContent = `„${data.added}“ gehört jetzt zu ${INTENTS[intent]}.${others ? ` Es klingt aber auch nach ${others}, dann fragt er nach oder versteht das.` : ""}`;
  phraseInput.value = "";
  loadSpeech();
});
$("dev-phrase-try").addEventListener("click", () => { if (phraseInput.reportValidity()) post("/api/hear", { text: phraseInput.value }); });
$("dev-phrase-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(JSON.stringify(speech.own, null, 2));
    message("Eigene Wörter kopiert");
  } catch {
    message("Kopieren nicht erlaubt. Sie stehen auch unter „Gespeicherte Daten“ bei listen.phrases.", true);
  }
});
for (const x of document.querySelectorAll("details")) x.addEventListener("toggle", refresh);

// Reiter; der gewählte steht in der Adresse und bleibt so beim Neuladen
const tabs = [...document.querySelectorAll("[data-tab]")];
function showTab(name, focus = false) {
  const tab = tabs.find((x) => x.dataset.tab === name) || tabs[0];
  for (const x of tabs) {
    x.setAttribute("aria-selected", x === tab);
    x.tabIndex = x === tab ? 0 : -1;
    $(x.getAttribute("aria-controls")).hidden = x !== tab;
  }
  history.replaceState(null, "", `#${tab.dataset.tab}`);
  if (tab.dataset.tab === "speech") loadSpeech();
  if (tab.dataset.tab === "log") $("dev-log").scrollTop = $("dev-log").scrollHeight;  // neueste Zeile
  if (focus) tab.focus();
}
tabs.forEach((tab, i) => {
  tab.addEventListener("click", () => showTab(tab.dataset.tab));
  tab.addEventListener("keydown", (e) => {
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1 + tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    showTab(tabs[next % tabs.length].dataset.tab, true);
  });
});
window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));
showTab(location.hash.slice(1));

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 1000);
