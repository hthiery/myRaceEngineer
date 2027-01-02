// Den Boxenstopp per Sprache bestellen, zum Testen, siehe tyretest.py. Bestellt wird nur in einem nachgebauten Boxenmenü.
import { INTENTS } from "/dev.js";

const $ = (id) => document.getElementById(id);
const WHEELS = { lf: "vorne links", rf: "vorne rechts", lr: "hinten links", rr: "hinten rechts" };
const PAIRS = { "lf,rf": "nur vorne", "lr,rr": "nur hinten", "lf,lr": "nur links", "rf,rr": "nur rechts" };
const EXTRA = { tearoff: "Scheibe", fast_repair: "Schnellreparatur" };
const KIND = { wet: "Regenreifen", dry: "Trockenreifen" };
const STATE = { off: "Die Spracheingabe ist aus. Einschalten: Einstellungen → Eingaben. Tippen geht trotzdem.", no_package: "Die Spracherkennung fehlt. Tippen geht trotzdem.",
  no_model: "Das Sprachmodell fehlt. Laden: Einstellungen → Eingaben. Tippen geht trotzdem.", starting: "Die Spracheingabe startet …", ready: "", listening: "Ich höre zu …", thinking: "Einen Moment …" };
const HINT = { quiet: " Du bist sehr leise: näher ans Mikrofon.", cut: " Die Taste ging zu früh hoch: bis zum Satzende halten." };
let last = null, examples = "", rows = [], chosen = -1, held = false, timer = 0, chain = Promise.resolve();

const visible = () => !$("dev-panel-tyres").hidden;
const say = (text, error = false) => { $("tyres-state").textContent = text; $("tyres-state").className = error ? "error-text" : "muted small"; };
const clearsAll = (x) => x.tyres && !x.wheels.length && x.litres === 0 && !x.full && !x.finish && Object.values(x.extras).filter((on) => !on).length === 2;
const fuelName = ({ litres, full, finish }) => (finish ? "bis zum Ziel tanken" : full ? "voll tanken" : litres ? `${litres} Liter tanken` : "nicht tanken");
const named = (x) => (x.kind === "ask" ? "sagt, was bestellt ist" : x.kind === "ask_fuel" ? "sagt, wie viel getankt wird" : x.kind === "ask_all" ? "sagt alles, was bestellt ist" : x.kind !== "order" ? "bestellt nichts"
  : clearsAll(x) ? "alles abbestellt" : [x.tyres && tyreName(x), x.litres !== null && fuelName(x), ...Object.entries(x.extras).map(([k, on]) => (on ? EXTRA[k] : `keine ${EXTRA[k]}`))].filter(Boolean).join(" + "));
const tyreName = ({ wheels, compound }) => (!wheels.length ? "keine Reifen" : wheels.length === 4 ? `alle vier${compound ? `, ${KIND[compound]}` : ""}` : PAIRS[wheels.join()] ?? `nur ${wheels.map((w) => WHEELS[w]).join(" + ")}`);
const same = (a, b) => named(a) === named(b);

/** Nacheinander, damit Loslassen nie vor dem Drücken ankommt. */
function act(action, more = {}) {
  chain = chain.then(async () => {
    const res = await fetch("/api/tyres", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, ...more }) });
    const error = res.ok ? "" : (await res.json()).error;
    await load();
    if (error) say(error, true);
  }).catch(() => say("Keine Verbindung zur App", true));
  return chain;
}

function choose(i) {
  chosen = i;
  rows.forEach(({ button }, n) => button.setAttribute("aria-pressed", n === i));
  $("tyres-task").textContent = i < 0 ? "Sag einen beliebigen Satz oder wähle rechts einen aus." : `Sprich: „${rows[i].text}“`;
}

function showExamples(list) {
  if (JSON.stringify(list) === examples) return;
  examples = JSON.stringify(list);
  rows = list.map((example, i) => {
    const button = document.createElement("button"), mark = document.createElement("b"), what = document.createElement("small");
    button.type = "button";
    button.className = "btn";
    what.textContent = named(example);
    button.append(mark, example.text, what);
    button.addEventListener("click", () => choose(chosen === i ? -1 : i));
    return { ...example, button, mark, what };
  });
  $("tyres-list").replaceChildren(...rows.map(({ button }) => { const li = document.createElement("li"); li.append(button); return li; }));
  choose(0);
}

function showResult(r) {
  const first = last === null;
  if (r?.id === last) return;
  last = r?.id ?? 0;
  const mark = $("tyres-mark");
  mark.textContent = mark.className = "";
  if (!r) {
    $("tyres-heard").textContent = "Noch nichts gehört";
    $("tyres-what").textContent = $("tyres-answer").textContent = "";
    return;
  }
  const topic = r.kind === "none" && r.topics.length && r.topics[0] !== "pit" ? ` (Thema: ${r.topics.map((x) => INTENTS[x]).join(" oder ")})` : "";
  $("tyres-heard").textContent = r.text ? `Gehört: „${r.text}“` : `Nichts Bekanntes gehört.${HINT[r.hint] ?? ""}`;
  $("tyres-what").textContent = r.text ? `Verstanden: ${named(r)}${topic}${r.kind === "order" && !r.done ? ", geht hier nicht" : ""}` : "";
  $("tyres-answer").textContent = r.answer ? `Antwort: „${r.answer}“` : "";
  if (first || chosen < 0 || r.kind === "silent") return;  // nichts gehört zählt nicht
  // Ein verstandener Befehl ist nie falsch: Gehört er zu einem anderen Satz, bekommt der den Haken
  const other = r.kind !== "none" && !same(rows[chosen], r), plain = (text) => text.toLowerCase().replace(/[^\p{L} ]/gu, "");
  const fitting = rows.filter((x) => same(x, r)), row = other ? fitting.find((x) => plain(x.text) === plain(r.text)) ?? fitting[0] : rows[chosen];
  const good = other || same(rows[chosen], r);
  mark.className = good ? "is-good" : "is-bad";
  mark.textContent = good ? "✓" : "✗";
  if (other) $("tyres-what").textContent += ` (angezeigt war: „${rows[chosen].text}“)`;
  if (row) {
    row.mark.className = mark.className;
    row.mark.textContent = mark.textContent;
    row.what.textContent = good ? named(row) : `gehört: „${r.text}“`;
  }
  const done = rows.filter(({ mark: m }) => m.textContent).length, right = rows.filter(({ mark: m }) => m.textContent === "✓").length;
  $("tyres-score").textContent = `${right} von ${done} richtig verstanden`;
  if (good && rows[chosen].mark.textContent === "✓") choose(rows.findIndex(({ mark: m }) => !m.textContent));  // weiter mit dem nächsten offenen
}

async function load() {
  clearTimeout(timer);
  if (visible() && !document.hidden) {
    const data = await fetch("/api/tyres").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (data) {
      showExamples(data.examples);
      showResult(data.result);
      for (const w of Object.keys(WHEELS)) {
        const on = data.menu.wheels.includes(w);
        $(`tyres-${w}`).className = on ? "is-on" : "";
        $(`tyres-${w}`).lastElementChild.textContent = on ? "✓ wechseln" : "bleibt";
      }
      const { litres, full } = data.menu;
      $("tyres-fuel").className = litres ? "is-on" : "";
      $("tyres-fuel").lastElementChild.textContent = !litres ? "nicht tanken" : full ? "✓ voll" : `✓ ${litres} Liter`;
      for (const k of Object.keys(EXTRA)) {
        const on = data.menu.extras.includes(k);
        $(`tyres-${k}`).className = on ? "is-on" : "";
        $(`tyres-${k}`).lastElementChild.textContent = on ? "✓" : "nein";
      }
      $("tyres-compound").textContent = KIND[data.menu.compound];
      $("tyres-wets").checked = data.wets;
      $("tyres-talk").classList.toggle("is-active", data.state === "listening");
      say(data.error || (STATE[data.state] ?? "") || (data.driving ? "Eine Session läuft: Die Sprechtaste am Lenkrad gilt dort, hier nur dieser Knopf." : "Die Sprechtaste am Lenkrad geht hier auch."), !!data.error);
    } else say("Keine Verbindung zur App", true);
  }
  clearTimeout(timer);
  timer = setTimeout(load, visible() ? 300 : 500);
}

function press() {
  if (held) return;
  held = true;
  act("press");
}
function release() {
  if (!held) return;
  held = false;
  act("release");
}

$("tyres-talk").addEventListener("pointerdown", (e) => { e.preventDefault(); press(); });
for (const event of ["pointerup", "pointercancel", "blur"]) window.addEventListener(event, release);
$("tyres-form").addEventListener("submit", (e) => { e.preventDefault(); const input = e.target.elements[0]; act("text", { text: input.value }); input.select(); });
$("tyres-reset").addEventListener("click", () => act("reset", { wets: $("tyres-wets").checked }));
$("tyres-wets").addEventListener("change", (e) => act("reset", { wets: e.target.checked }));
document.addEventListener("keydown", (e) => {
  if (e.key !== " " || !visible() || e.target.role === "tab" || e.target.tagName === "INPUT") return;
  e.preventDefault();
  if (!e.repeat) press();
});
document.addEventListener("keyup", (e) => {
  if (e.key !== " " || !visible() || !held) return;
  e.preventDefault();
  release();
});
load();
