// Personentest der Spracheingabe. Der Ablauf liegt im Server; diese Seite fragt ihn ab und hält ihn damit am Leben.
import { INTENTS } from "/dev.js";

const $ = (id) => document.getElementById(id);
const HOW = { read: "Vorlesen", word: "Vorlesen: nur dieses Wort", free: "Eigene Worte", nothing: "Vorlesen" };
const NOTE = { read: "Lies genau diesen Satz vor.", word: "Sag nur dieses eine Wort.", free: "Nicht vorlesen! Sag es so, wie du es im Rennen sagen würdest.", nothing: "Lies genau diesen Satz vor. Der Renningenieur soll darauf nicht reagieren." };
const RESULT = { ok: "Verstanden", asked: "Er würde nachfragen", wrong: "Falsch verstanden", unknown: "Nicht verstanden", silent: "Nichts gehört. Noch einmal, und die Taste bis zum Ende halten" };
const HINT = { quiet: "Du bist sehr leise: näher ans Mikrofon.", cut: "Die Taste ging zu früh hoch: bis zum Satzende halten." };
let again = false;  // am Ende kommt Übersprungenes noch einmal dran, aber nur einmal
let run = null, seen = "", advance = 0, held = false, timer = 0, shown = "", chain = Promise.resolve();

const visible = () => !$("dev-panel-persons").hidden;
const cell = (text, tag = "td") => Object.assign(document.createElement(tag), { textContent: text });

function say(text) {
  $("persons-state").textContent = text;
  if (run) $("persons-result").textContent = text;
}

/** Nacheinander, damit Loslassen nie vor dem Drücken ankommt. */
function act(action, more = {}) {
  clearTimeout(advance);
  chain = chain.then(async () => {
    const res = await fetch("/api/persons", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, ...more }) });
    say(res.ok ? "" : (await res.json()).error);
    if (action !== "press") await load();
    return res.ok;
  }).catch(() => say("Keine Verbindung zur App"));
  return chain;
}

function showRun(state) {
  const key = `${run.index}:${run.attempts.length}:${run.attempts.at(-1)?.discarded}`, last = run.attempts.at(-1);
  $("persons-step").textContent = `${run.person}: Aufgabe ${run.index + 1} von ${run.of}${again ? ", übersprungene Aufgabe" : ""}${run.audio ? ", Ton wird gespeichert" : ""}`;
  const bar = $("persons-progress");
  bar.setAttribute("aria-valuemax", run.of);
  bar.setAttribute("aria-valuenow", run.index + 1);
  if (bar.children.length !== run.of) bar.replaceChildren(...run.kinds.map(() => document.createElement("i")));
  run.kinds.forEach((kind, i) => {
    bar.children[i].className = `${kind === "free" ? "is-free" : ""} ${run.open.includes(i) ? "" : "is-done"} ${i === run.index ? "is-now" : ""}`;
  });
  $("persons-how").textContent = HOW[run.kind];
  $("persons-text").textContent = run.kind === "free" ? run.text : `„${run.text}“`;  // Anführungszeichen: genau so sprechen
  $("persons-note").textContent = NOTE[run.kind];
  $("persons-task").classList.toggle("is-free", run.kind === "free");
  $("persons-back").disabled = run.index === 0;
  $("persons-discard").disabled = !last || last.discarded;
  $("persons-talk").classList.toggle("is-active", state === "listening");
  $("persons-next").textContent = !last ? "Überspringen" : following() !== undefined ? "Weiter (Eingabetaste)" : "Fertig (Eingabetaste)";
  if (key === seen) return;
  const mark = $("persons-mark"), rated = last && !last.discarded && last.outcome !== "silent";  // nichts gehört zählt nicht
  mark.className = !rated ? "" : last.outcome === "ok" ? "is-good" : "is-bad";
  mark.textContent = !rated ? "" : last.outcome === "ok" ? "✓" : "✗";
  const spoken = seen.startsWith(`${run.index}:`);
  seen = key;
  $("persons-result").textContent = !last ? "" : last.discarded ? "Zählt nicht. Noch einmal bitte" : `${last.text ? `„${last.text}“ → ` : ""}${run.kind === "nothing" && last.outcome === "ok" ? "Richtig, löst nichts aus" : RESULT[last.outcome]}${last.outcome !== "ok" && HINT[last.hint] ? `. ${HINT[last.hint]}` : ""}`;
  if (spoken && last && !last.discarded && last.outcome === "ok") advance = setTimeout(next, 1300);
}

const rate = ([right, of] = [0, 0]) => (of ? `${right} von ${of}` : "–");
function showResults(data) {
  const text = JSON.stringify([data.runs, data.problems]);
  $("persons-results").hidden = !data.runs.length;
  if (text === shown) return;
  shown = text;
  $("persons-runs").replaceChildren(...data.runs.map((r) => {
    const row = document.createElement("tr"), tools = cell(""), save = Object.assign(document.createElement("a"), { className: "link", textContent: "Exportieren", href: `/api/persons/export?id=${r.id}`, download: `${r.id}.zip` });
    const remove = Object.assign(document.createElement("button"), { type: "button", className: "btn btn-quiet", textContent: "Löschen" });
    remove.addEventListener("click", () => {
      if (remove.classList.contains("is-danger")) return act("delete", { id: r.id, confirm: true });
      remove.classList.add("is-danger");
      remove.textContent = "Wirklich löschen?";
      setTimeout(() => { remove.classList.remove("is-danger"); remove.textContent = "Löschen"; }, 4000);
    });
    tools.append(save, " ", remove);
    row.append(cell(r.person, "th"), cell(new Date(r.started * 1000).toLocaleString("de", { dateStyle: "short", timeStyle: "short" })),
      cell(`${r.right} von ${r.done}${r.done < r.of ? ` (${r.of - r.done} offen)` : ""}`), ...["read", "word", "free", "nothing"].map((k) => cell(rate(r.score[k]))), cell(r.audio ? "ja" : "nein"), tools);
    return row;
  }));
  $("persons-problems").replaceChildren(...data.problems.map((p) => {
    const row = document.createElement("tr"), heard = cell("");
    heard.append(...p.failed.map((f) => cell(`${f.person}: ${f.heard ? `„${f.heard}“` : "nichts Bekanntes"} (${RESULT[f.outcome]})`, "div")));
    row.append(cell(`${p.text}${p.intent ? ` → ${INTENTS[p.intent]}` : ""}`, "th"), heard, cell(`${p.failed.length} von ${p.of}`));
    return row;
  }));
}

async function load() {
  clearTimeout(timer);
  if (!run && !visible()) {
    timer = setTimeout(load, 500);
    return;
  }
  const data = await fetch("/api/persons").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (data) {
    run = data.running;
    $("persons-setup").hidden = !!run;
    $("persons-run").hidden = !run;
    if (run) {
      $("persons-results").hidden = true;
      showRun(data.state);
      if (data.error) $("persons-result").textContent = data.error;
    } else {
      seen = "";
      again = false;
      showResults(data);
    }
  }
  clearTimeout(timer);
  timer = setTimeout(load, run ? 300 : 3000);
}

/** Die nächste Aufgabe; nach der letzten die erste übersprungene, undefined = fertig. */
function following() {
  const open = run.open.filter((i) => i !== run.index);
  if (again) return open.find((i) => i > run.index);
  return run.index + 1 < run.of ? run.index + 1 : open[0];
}
function next() {
  if (!run) return;
  const index = following();
  if (index === undefined) return act("stop");
  if (index < run.index) again = true;
  act("go", { index });
}
function press() {
  if (held || !run) return;
  held = true;
  act("press");
}
function release() {
  if (!held) return;
  held = false;
  act("release");
}

$("persons-start").addEventListener("submit", (e) => {
  e.preventDefault();
  const [person, audio] = e.target.elements;
  act("start", { person: person.value.trim(), audio: audio.checked }).then((ok) => {
    if (!ok) return;
    e.target.reset();  // die Zustimmung gilt nur für diese Person
    document.activeElement?.blur();
  });
});
$("persons-talk").addEventListener("pointerdown", (e) => { e.preventDefault(); press(); });
for (const event of ["pointerup", "pointercancel", "blur"]) window.addEventListener(event, release);
$("persons-next").addEventListener("click", next);
$("persons-back").addEventListener("click", () => act("go", { index: run.index - 1 }));
$("persons-discard").addEventListener("click", () => act("discard"));
$("persons-stop").addEventListener("click", () => act("stop"));
document.addEventListener("keydown", (e) => {
  if (!run || !visible() || e.target.role === "tab") return;
  if (e.key === " ") {
    e.preventDefault();
    if (!e.repeat) press();
  } else if (e.key === "Enter" && (e.target.tagName !== "BUTTON" || e.target.id === "persons-next")) {
    e.preventDefault();  // auch auf „Weiter“: Ungesprochenes überspringt nur ein Klick, sonst ginge kurz nach dem Häkchen eine Aufgabe verloren
    if (!e.repeat && run.attempts.length) next();
  }
});
document.addEventListener("keyup", (e) => {
  if (e.key !== " " || !run || !visible()) return;
  e.preventDefault();
  release();
});
load();
