// myRaceEngineer Dashboard – Live-Ansicht und Rundenanalyse (ohne externe Bibliotheken)
import { applyStatic, display, getLang, onLangChange, setLang, t } from "/i18n.js";

// ---------- Formatierung ---------------------------------------------------------

const decimal = (text) => (getLang() === "de" ? text.replace(".", ",") : text);
function fmtTime(s) {
  if (s == null || !isFinite(s)) return "—";
  s = Math.round(s * 1000) / 1000;  // zuerst runden, sonst wird aus 59,9996 „0:60,000“
  const m = Math.floor(s / 60);
  const sec = s - m * 60;
  return decimal(`${m}:${sec.toFixed(3).padStart(6, "0")}`);
}
function fmtSector(s) {
  if (s == null) return "—";
  return s >= 60 ? fmtTime(s) : decimal(s.toFixed(3));
}
function fmtDelta(d, digits = 3) {
  if (d == null || !isFinite(d)) return "—";
  return (d > 0 ? "+" : d < 0 ? "−" : "±") + decimal(Math.abs(d).toFixed(digits));
}
function fmtNumber(v, digits = 0) {
  if (v == null || !isFinite(v)) return "—";
  return v.toLocaleString(getLang(), { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function cssVar(name) {
  return getComputedStyle(document.body).getPropertyValue(name).trim();
}
function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of [].concat(children)) if (c != null) node.append(c);
  return node;
}
/** Nachfrage in der Mitte der Seite; liefert true nur beim Klick auf `ok`. Der erste Absatz ist die Frage, der Rest die Erklärung. */
function askConfirm(question, ok) {
  const box = document.getElementById("confirm-box");
  if (box.open) return Promise.resolve(false);
  const [title, ...rest] = question.split("\n\n");
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-text").textContent = rest.join("\n\n");
  document.getElementById("confirm-text").hidden = !rest.length;
  document.getElementById("confirm-ok").textContent = ok;
  box.returnValue = "";
  box.showModal();
  return new Promise((resolve) => box.addEventListener("close", () => resolve(box.returnValue === "ok"), { once: true }));
}
{
  const box = document.getElementById("confirm-box");
  document.getElementById("confirm-ok").addEventListener("click", () => box.close("ok"));
  document.getElementById("confirm-cancel").addEventListener("click", () => box.close(""));
  box.addEventListener("keydown", (e) => {  // Tab und Enter kann der Browser selbst
    const id = { ArrowLeft: "confirm-cancel", ArrowUp: "confirm-cancel", ArrowRight: "confirm-ok", ArrowDown: "confirm-ok" }[e.key];
    if (!id) return;
    e.preventDefault();
    document.getElementById(id).focus();
  });
  box.addEventListener("click", (e) => {  // daneben geklickt: wie Abbrechen
    const r = box.getBoundingClientRect();
    if (e.target === box && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) box.close("");
  });
}
async function getJSON(url, options = {}) {
  let res;
  try {
    res = await fetch(url, options);
  } catch (err) {
    if (err instanceof TypeError || err.name === "TimeoutError") setAppDown(true);  // keine Antwort
    throw err;
  }
  setAppDown(false);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.error || res.statusText), { status: res.status });
  return body;
}
// Die Seite läuft ohne Hauptanwendung weiter, sagt das deutlich und verbindet sich von selbst wieder.
// Kurz weg (Neustart nach einem Fehler): alles bleibt stehen, auch Eingaben; nur ein Banner sagt Bescheid.
let appDown = false, downSince = 0, downTimer = null;
const DOWN_LONG = 90000;  // ms, danach läuft sie wohl wirklich nicht
const UPDATE_LONG = 240000;  // ms, so lange darf ein Update dauern
const update = { from: "", last: null };  // from: Version, die gerade ersetzt wird

function showDown(title, hint) {
  document.getElementById("app-down").hidden = !title;
  setText("down-title", title || "");
  setText("down-hint", hint || "");
}
function setAppDown(down) {
  if (down === appDown) return;
  appDown = down;
  clearTimeout(downTimer);
  document.body.classList.toggle("is-down", down);
  document.body.classList.toggle("has-live", !!live.last?.connected);  // letzte Werte stehen lassen
  document.getElementById("app-down").classList.toggle("is-back", !down);
  if (down) {
    downSince = Date.now();
    const known = performance.now() > 10000 || !!live.last?.available;  // sonst war die App nie da
    const off = () => showDown(t("down.title"), t("down.hint"));
    if (update.from) {  // das Setup ersetzt gerade die App
      showDown(t("update.step_install"), t("update.stepHint"));
      downTimer = setTimeout(() => showDown(t("update.lost"), t("update.lostHint")), UPDATE_LONG);
      return;
    }
    if (!known) return off();
    showDown(t("down.lostTitle"), t("down.lostHint"));
    downTimer = setTimeout(off, DOWN_LONG);
    return;
  }
  const seconds = Math.max(1, Math.round((Date.now() - downSince) / 1000));
  // iRacing braucht nach dem Neustart einen Moment; so lange nicht auf „Warte auf Telemetrie“ springen
  if (live.last?.connected && !live.last.demo?.running) live.holdUntil = Date.now() + 20000;
  showDown(t("down.backTitle"), t("down.backHint").replace("{n}", seconds));
  if (update.from) afterUpdate();
  getJSON("/api/live").then((s) => {
    if (s.restarted && !appDown) setText("down-title", t("down.backError"));
  }).catch(() => {});
  downTimer = setTimeout(() => showDown(), 8000);
  loadMode();
  const view = location.hash.slice(1).split("/")[0];
  const intact = view === "settings" ? settingsUI.loaded && !form.hidden
    : view === "analysis" && analysis.detail && document.getElementById("no-sessions").hidden;
  if (!intact) route();
}
// Prüft die Verbindung; ein hängender Server nimmt sie noch an, antwortet aber nicht
let checking = false;
setInterval(async () => {
  if (live.stream && Date.now() - live.heard > 6000) dropStream();
  if (document.hidden || live.stream || checking) return;
  checking = true;
  await checkQuiet();
  checking = false;
}, 1000);

function sendJSON(url, method, payload) {
  return getJSON(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
}

// ---------- Diagramme --------------------------------------------------------------

function niceTicks(min, max, count = 4) {
  if (min === max) { min -= 1; max += 1; }
  const raw = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(10));
  // so viele Nachkommastellen, dass benachbarte Ticks unterscheidbar sind (0,025 → 3)
  let digits = 0;
  while (digits < 6 && Math.abs(step * 10 ** digits - Math.round(step * 10 ** digits)) > 1e-6) digits++;
  return { lo, hi, ticks, step, digits };
}

function nearestIndex(xs, x) {
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] < x) lo = mid; else hi = mid;
  }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

class ChartGroup {
  constructor() { this.charts = []; this.hover = null; }
  add(chart) { this.charts.push(chart); chart.group = this; }
  clear() { this.charts.forEach((c) => c.destroy()); this.charts = []; this.hover = null; hideTooltip(); }
  setHover(x, evt, source) {
    this.hover = x;
    this.charts.forEach((c) => c.draw());
    showTooltip(source.tooltipRows(x), evt);
  }
  clearHover() { this.hover = null; this.charts.forEach((c) => c.draw()); hideTooltip(); }
  redraw() { this.charts.forEach((c) => c.draw()); }
}

class LineChart {
  // opts: title, height, digits, yMin, yMax, zeroLine, xDomain [0,1], markers [pct], showXAxis
  constructor(container, opts) {
    this.opts = { height: 140, digits: 0, xDomain: [0, 1], markers: [], showXAxis: true, ...opts };
    this.root = el("div", { class: "chart" }, [
      el("div", { class: "chart-title", text: this.opts.title }),
    ]);
    this.canvas = el("canvas", { role: "img", "aria-label": this.opts.title });
    this.root.append(this.canvas);
    container.append(this.root);
    this.x = [];
    this.series = [];
    this.canvas.addEventListener("mousemove", (e) => this.onMove(e));
    this.canvas.addEventListener("mouseleave", () => this.group?.clearHover());
    this.resizeObserver = new ResizeObserver(() => this.draw());
    this.resizeObserver.observe(this.root);
  }
  destroy() { this.resizeObserver.disconnect(); this.root.remove(); }
  setData(x, series) { this.x = x; this.series = series; this.draw(); }

  layout() {
    const w = this.root.clientWidth;
    const h = this.opts.height;
    return { w, h, left: 52, right: 12, top: 8, bottom: this.opts.showXAxis ? 22 : 8 };
  }
  xToPx(x, L) {
    const [a, b] = this.opts.xDomain;
    return L.left + ((x - a) / (b - a)) * (L.w - L.left - L.right);
  }
  pxToX(px, L) {
    const [a, b] = this.opts.xDomain;
    return a + ((px - L.left) / (L.w - L.left - L.right)) * (b - a);
  }
  yRange() {
    let min = Infinity, max = -Infinity;
    for (const s of this.series) for (const v of s.values) {
      if (v == null) continue;
      if (v < min) min = v;
      if (v > max) max = v;
    }
    if (!isFinite(min)) { min = 0; max = 1; }
    if (this.opts.yMin != null) min = Math.min(min, this.opts.yMin);
    if (this.opts.yMax != null) max = Math.max(max, this.opts.yMax);
    if (this.opts.zeroLine) { min = Math.min(min, 0); max = Math.max(max, 0); }
    return niceTicks(min, max, Math.max(2, Math.round(this.opts.height / 40)));
  }

  draw() {
    const L = this.layout();
    if (L.w <= 0) return;
    const dpr = window.devicePixelRatio || 1;
    const c = this.canvas;
    c.width = Math.round(L.w * dpr);
    c.height = Math.round(L.h * dpr);
    c.style.height = `${L.h}px`;
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, L.w, L.h);

    const { lo, hi, ticks, digits } = this.yRange();
    const y = (v) => L.top + (1 - (v - lo) / (hi - lo)) * (L.h - L.top - L.bottom);
    const font = `12px Barlow, system-ui, -apple-system, "Segoe UI", sans-serif`;
    const ink2 = cssVar("--text-secondary");

    // Gitter + y-Achse
    g.font = font;
    g.textAlign = "right";
    g.textBaseline = "middle";
    g.lineWidth = 1;
    for (const tv of ticks) {
      const py = Math.round(y(tv)) + 0.5;
      g.strokeStyle = cssVar("--grid");
      g.beginPath(); g.moveTo(L.left, py); g.lineTo(L.w - L.right, py); g.stroke();
      g.fillStyle = ink2;
      g.fillText(fmtNumber(tv, digits), L.left - 8, py);
    }
    if (this.opts.zeroLine) {
      g.strokeStyle = cssVar("--axis");
      const py = Math.round(y(0)) + 0.5;
      g.beginPath(); g.moveTo(L.left, py); g.lineTo(L.w - L.right, py); g.stroke();
    }

    // Sektorgrenzen
    g.setLineDash([3, 4]);
    g.strokeStyle = cssVar("--axis");
    for (const m of this.opts.markers) {
      const px = Math.round(this.xToPx(m, L)) + 0.5;
      g.beginPath(); g.moveTo(px, L.top); g.lineTo(px, L.h - L.bottom); g.stroke();
    }
    g.setLineDash([]);

    // x-Achse
    if (this.opts.showXAxis) {
      g.textBaseline = "top";
      g.fillStyle = ink2;
      for (const p of [0, 0.25, 0.5, 0.75, 1]) {
        g.textAlign = p === 0 ? "left" : p === 1 ? "right" : "center";
        g.fillText(`${Math.round(p * 100)} %`, this.xToPx(p, L), L.h - L.bottom + 6);
      }
    }

    // Linien
    g.save();
    g.beginPath();
    g.rect(L.left, L.top - 2, L.w - L.left - L.right, L.h - L.top - L.bottom + 4);
    g.clip();
    g.lineWidth = 2;
    g.lineJoin = "round";
    g.lineCap = "round";
    for (const s of this.series) {
      g.strokeStyle = cssVar(s.color);
      g.beginPath();
      let started = false;
      for (let i = 0; i < this.x.length; i++) {
        const v = s.values[i];
        if (v == null) { started = false; continue; }
        const px = this.xToPx(this.x[i], L), py = y(v);
        if (!started) { g.moveTo(px, py); started = true; }
        else if (this.opts.step) { g.lineTo(px, y(s.values[i - 1])); g.lineTo(px, py); }
        else g.lineTo(px, py);
      }
      g.stroke();
    }
    g.restore();

    // Fadenkreuz
    const hx = this.group?.hover;
    if (hx != null && this.x.length) {
      const px = Math.round(this.xToPx(hx, L)) + 0.5;
      g.strokeStyle = cssVar("--text-secondary");
      g.lineWidth = 1;
      g.beginPath(); g.moveTo(px, L.top); g.lineTo(px, L.h - L.bottom); g.stroke();
      const i = nearestIndex(this.x, hx);
      for (const s of this.series) {
        const v = s.values[i];
        if (v == null) continue;
        g.beginPath();
        g.arc(this.xToPx(this.x[i], L), y(v), 4, 0, Math.PI * 2);
        g.fillStyle = cssVar(s.color);
        g.strokeStyle = cssVar("--surface-1");
        g.lineWidth = 2;
        g.fill();
        g.stroke();
      }
    }
  }

  onMove(e) {
    if (!this.x.length || !this.group) return;
    const L = this.layout();
    const rect = this.canvas.getBoundingClientRect();
    const px = e.clientX - rect.left;
    if (px < L.left || px > L.w - L.right) { this.group.clearHover(); return; }
    this.group.setHover(this.pxToX(px, L), e, this);
  }

  tooltipRows(x) {
    const i = nearestIndex(this.x, x);
    const rows = this.series.map((s) => {
      const v = s.values[i];
      const val = this.opts.format ? this.opts.format(v) : fmtNumber(v, this.opts.digits);
      return el("div", { class: "tt-row" }, [
        el("span", { class: "tt-name" }, [el("span", { class: "legend-swatch", style: `background:${cssVar(s.color)}` }), s.name]),
        el("span", { text: val })]);
    });
    return [el("div", { class: "tt-head", text: `${this.opts.title} · ${(this.x[i] * 100).toFixed(1)} %` }), ...rows];
  }
}

const tooltip = document.getElementById("tooltip");
function showTooltip(rows, evt) {
  tooltip.replaceChildren(...rows);  // kein innerHTML: Fahrernamen kommen von Garage61 oder aus Dateinamen
  tooltip.hidden = false;
  const pad = 14;
  const { width, height } = tooltip.getBoundingClientRect();
  let left = evt.clientX + pad;
  let top = evt.clientY + pad;
  if (left + width > window.innerWidth - 8) left = evt.clientX - width - pad;
  if (top + height > window.innerHeight - 8) top = evt.clientY - height - pad;
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;
}
function hideTooltip() { tooltip.hidden = true; }

// ---------- Rundentabelle ------------------------------------------------------------

const TYRE_SETS = [["lf,rf,lr,rr", "all"], ["lf,rf", "front"], ["lr,rr", "rear"], ["lf,lr", "left"], ["rf,rr", "right"]];
/** Arbeiten beim Boxenstopp als [Text, fertig]; stop fehlt bei einem älteren Server. */
function stopJobs(stop) {
  if (!stop) return [];
  const jobs = [], past = stop.state === "done", litres = (n) => `${fmtNumber(n, 1)} l`;
  if (stop.repair) jobs.push([`${t("stop.repair")} ${fmtNumber(stop.repair)} s`, false]);
  else if (stop.repaired) jobs.push([t("stop.repair"), true]);
  const f = stop.fuel, tyres = Object.keys(stop.tyres);
  if (f && (!past || f.added > 0)) jobs.push([f.done || past ? `+${litres(f.added)}` : f.added > 0 && f.amount ? `${fmtNumber(f.added, 1)} / ${litres(f.amount)}` : `${t("stop.fuel")} ${litres(f.amount)}`, f.done || past]);
  const worked = tyres.filter((k) => stop.tyres[k]), shown = past ? worked : tyres;
  if (shown.length) {
    const set = TYRE_SETS.find(([keys]) => keys === shown.join(","))?.[1], done = worked.length === shown.length;
    const name = set ? t(`stop.tyres_${set}`) : `${t("stop.tyres")} ${shown.map((k) => t(`stop.${k}`)).join(", ")}`;
    jobs.push([done || !worked.length ? name : `${name} ${worked.length}/${shown.length}`, done]);
  }
  for (const [k, done] of Object.entries(stop.extras)) if (done || !past) jobs.push([t(`stop.${k}`), done]);
  if (stop.repair_opt) jobs.push([t(past ? "stop.optLeft" : "stop.opt").replace("{s}", fmtNumber(stop.repair_opt)), false, "is-optional"]);
  return jobs;
}
function renderStop(id, stop) {
  const list = document.getElementById(id), jobs = stopJobs(stop), key = JSON.stringify([getLang(), jobs]);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...jobs.map(([text, done, cls]) => el("li", { class: `num ${done ? "is-done" : cls ?? ""}`, text: done ? `✓ ${text}` : text })));
}
const fmtStand = (s) => `${Math.floor(s / 60)}:${String(Math.round(s) % 60).padStart(2, "0")}`;
/** Text unter dem Fahrer in der Warteansicht: der laufende Stopp oder der letzte; genauer mit den Daten der Team-Verbindung. */
function whereText(w, stop) {
  const seen = w.in_pits ? w.pit_seconds : w.last_pit?.seconds;
  if (!w.on_track && !w.in_pits && w.pit_seconds == null) return t("team.notOnTrack");
  if (stop?.state === "now") return [t("stop.standing").replace("{t}", fmtStand(stop.seconds ?? 0)), stop.remaining ? t("stop.left").replace("{s}", fmtNumber(stop.remaining)) : ""].filter(Boolean).join(" · ");
  if (w.in_pits || w.pit_seconds != null) return [t("team.inPits"), seen ?? w.pit_seconds].filter((x) => x != null).map((x, i) => (i ? fmtStand(x) : x)).join(" · ");
  if (stop?.state === "done" && stop.seconds != null) return `${t("team.onTrack")} · ${t("stop.last").replace("{n}", stop.lap).replace("{t}", fmtStand(stop.seconds))}`;
  return seen == null ? t("team.onTrack") : `${t("team.onTrack")} · ${t("stop.lastLane").replace("{t}", fmtStand(seen))}`;
}

// In der Boxengasse ersetzt der Weg zum Standplatz das Delta; beide liegen übereinander, damit nichts springt.
// Abstände und Verkehr bleiben daneben sichtbar
function renderPit(pit, stop) {
  renderStop("pit-jobs", pit && stop?.state !== "done" ? stop : null);
  setClass("live-delta-box", pit ? "is-off" : "");
  setClass("live-pit", pit ? "" : "is-off");
  if (!pit) return;
  const big = (id, value, label) => document.getElementById(id).replaceChildren(value, el("small", { text: label }));
  if (pit.distance != null) big("pit-main", `${fmtNumber(pit.distance)} m`, t(pit.phase === "exit" ? "pit.toExit" : "pit.toStall"));
  else if (pit.phase === "stall" && pit.remaining) big("pit-main", `${fmtNumber(pit.remaining)} s`, t("pit.remaining"));  // fehlt bei einem älteren Server
  else if (pit.phase === "stall" && pit.repair) big("pit-main", `${fmtNumber(pit.repair)} s`, t("pit.repair"));
  else big("pit-main", t(`pit.${pit.phase}`), "");
  setText("pit-limit", pit.limit ? `${fmtNumber(pit.limit)} ${t("pit.limit")}` : "");
  setClass("pit-limit", pit.speeding ? "error-text" : "");
  setText("pit-stall", t("pit.box"));
  setText("pit-me", t("live.you"));
  document.getElementById("pit-me").style.setProperty("--way", pit.way);
  document.getElementById("pit-stall").style.setProperty("--way", pit.box);
  const exit = pit.phase === "exit" ? pit.rejoin : null;  // ein älterer Server prüft die Ausfahrt noch nicht
  setText("pit-state", exit ? (exit.clear ? t("pit.clear") : `${t(exit.role ? `pit.${exit.role}` : "pit.car")} ${fmtNumber(exit.gap, 1)} s`)
    : pit.phase !== "stall" ? "" : t(pit.service ? "pit.service" : pit.serviced ? "pit.done" : "pit.waiting"));
  setClass("pit-state", exit ? (exit.clear ? "is-clear" : "error-text") : "");
  setText("pit-limiter", pit.limiter == null ? "" : t(pit.limiter ? "pit.limiterOn" : "pit.limiterOff"));
}

/** Weitere Gegner um deine Position als Rechtecke, alle anderen als Kreise; Elemente bleiben je Auto bestehen, damit sie gleiten. */
function renderNearby(cars, scale) {
  const line = document.getElementById("live-gap-line");
  const shown = new Map(cars.map((c) => [String(c.idx), c]));
  for (const dot of line.querySelectorAll("u")) if (!shown.has(dot.dataset.idx)) dot.remove();
  for (const [idx, car] of shown) {
    let dot = line.querySelector(`u[data-idx="${idx}"]`);
    if (!dot) { dot = el("u", {}); dot.dataset.idx = idx; line.prepend(dot); }
    dot.className = `is-${car.side}${car.role ? ` is-${car.role}` : car.position ? " is-rival" : ""}`;
    dot.style.zIndex = car.position ? 100 - Math.round(car.gap * 5) : 300;  // das nähere Auto liegt oben
    dot.style.setProperty("--way", Math.min(1, car.gap / scale));
    dot.textContent = car.position ? `P${car.position}` : "";
  }
}

const GAP_WINDOW = 10;  // s: weiter entfernte Autos stehen nicht auf der Linie, siehe NEARBY_S in watchers/gaps.py

function renderGaps(g) {
  const cars = [g?.behind, g?.ahead];
  document.getElementById("live-gaps").hidden = !g || !(g.position || cars.some(Boolean));
  if (!g) return;
  setText("live-pos", g.position ? `${t("live.position")} ${g.position}` : t("live.gapTitle"));
  setText("live-me-mark", g.position ? `P${g.position}` : t("live.you"));
  // Du stehst in der Mitte; der Weg zum anderen Auto entspricht den Sekunden
  const near = (c) => c && !c.laps && c.gap <= GAP_WINDOW;
  const scale = Math.max(g.nearby?.length ? GAP_WINDOW : 3, ...cars.filter(near).map((c) => c.gap));
  renderNearby(g.nearby ?? [], scale);
  for (const key of ["ahead", "behind"]) {
    const car = g[key];
    const way = near(car) ? Math.max(0, car.gap) / scale : 0;
    const mark = document.getElementById(`live-${key}-mark`);
    mark.hidden = !near(car);
    mark.style.setProperty("--way", way);
    mark.textContent = g.race && car?.position ? `P${car.position}` : "";
    document.getElementById(`live-${key}`).replaceChildren(...(!car ? [] : [car.laps
      ? (car.laps === 1 ? t("live.laps1") : t("live.lapsN").replace("{n}", car.laps)) : fmtNumber(car.gap, 1),
      el("small", { text: t(`live.${key}`) })]));
    const close = key === "behind" && car && !car.laps && car.gap <= 1;
    setClass(`live-${key}`, close ? "error-text" : "");
    setClass(`live-${key}-mark`, close ? "is-close" : "");
    const name = car ? `#${car.number} ${car.name}`.trim() : "";
    let trend = null;
    if (car && car.trend != null && Math.abs(car.trend) >= 0.05 && !car.laps) {
      const closer = car.trend < 0;
      trend = el("small", { class: (key === "ahead") === closer ? "good-text" : "error-text",
        text: t(closer ? "live.gapCloser" : "live.gapAway").replace("{n}", fmtNumber(Math.abs(car.trend), 1)) });
    }
    document.getElementById(`live-${key}-sub`).replaceChildren(name, ...(trend ? [trend] : []));
  }
}

// Im Rennen: nahe Autos außerhalb des Positionskampfs. Die Zeile behält ihren Platz, damit nichts springt
function renderTraffic(traffic) {
  document.getElementById("live-traffic").hidden = !traffic;
  for (const key of ["behind", "ahead"]) {
    const car = traffic?.[key];
    setText(`traffic-${key}`, car ? `${t(`traffic.${car.kind}`)} ${fmtNumber(car.gap, 1)} s` : "");
    document.getElementById(`traffic-${key}`).title = car ? `#${car.number} ${car.name}`.trim() : "";
  }
}

// Punktestand gegen die nächste Grenze (Strafe oder Disqualifikation); in Teams zählt das ganze Team
function renderIncidents(s) {
  const lim = s.incident_limit;
  document.getElementById("live-inc-row").hidden = s.incidents == null;
  if (s.incidents == null) return;
  const count = lim?.count ?? s.incidents;
  setText("live-inc", lim?.at ? `${count} / ${lim.at}` : `${count}x`);
  setText("live-inc-sub", !lim ? "" : lim.at ? t("penalty.at").replace("{what}", t(`penalty.${lim.kind}`)).replace("{n}", lim.at)
    : t("penalty.given").replace("{n}", lim.given));
  const close = lim?.at != null && lim.left <= 5;
  setClass("live-inc", close ? "error-text" : "");
  setClass("live-inc-sub", close ? "error-text" : "");
}

function renderFuel(fuel) {
  const row = document.getElementById("live-fuel-row");
  row.hidden = !fuel;
  row.classList.toggle("is-low", fuel?.warn === "low");
  row.classList.toggle("is-last", fuel?.warn === "last");
  if (!fuel) return;
  const { laps_left: left, laps_to_go: goal, to_add: add } = fuel;
  const known = left != null, target = known && goal != null;
  setText("live-fuel", `${t("live.fuel")} ${fmtNumber(fuel.level, 1)} l`);
  document.getElementById("live-fuel-bar").hidden = !target;
  const short = add > 0 || (known && left < 2.5 && !(target && add === 0));
  setText("live-fuel-left", known ? t("live.fuelLaps").replace("{n}", fmtNumber(left, 1)) : "");
  setClass("live-fuel-left", !target && short ? "error-text" : "");
  if (target) {
    const max = Math.max(left, goal, 0.1);
    const bar = document.getElementById("live-fuel-bar");
    bar.children[0].style.width = `${(left / max) * 100}%`;
    bar.children[1].style.left = `${(goal / max) * 100}%`;
    bar.classList.toggle("is-short", short);
  }
  setText("live-fuel-use", known ? t("live.fuelPerLap").replace("{n}", fmtNumber(fuel.per_lap, 2)) : t("live.fuelMeasuring"));
  setText("live-fuel-sub", [target ? t("live.fuelGoal").replace("{n}", fmtNumber(goal, 1)) : "",
    add == null ? "" : add > 0 ? t("live.fuelAdd").replace("{n}", fmtNumber(add, 1)) : t("live.fuelOk")].filter(Boolean).join(", "));
  setClass("live-fuel-sub", short ? "error-text" : "good-text");
}

// Rundenband: Delta über die Strecke, oben schneller. Der Strich zeigt, wo du gerade bist.
function renderStrip(s) {
  const box = document.getElementById("live-strip");
  const trace = s.delta_trace || [];
  const values = trace.map((p) => p[1]);
  const up = Math.max(0.2, ...values.map((v) => -v)), down = Math.max(0.1, ...values);
  const y = (v) => ((v + up) / (up + down) * 92 + 4).toFixed(2);
  const zero = y(0);
  const line = trace.map((p) => `${(p[0] * 1000).toFixed(1)} ${y(p[1])}`).join(" L");
  const area = trace.length ? `M${(trace[0][0] * 1000).toFixed(1)} ${zero} L${line} L${(trace.at(-1)[0] * 1000).toFixed(1)} ${zero} Z` : "";
  const cuts = s.sector_cuts.map((c) => `M${(c * 1000).toFixed(1)} 0V100`).join("");
  // nur Zahlen, kein fremder Text
  box.innerHTML = `<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
    <clipPath id="strip-up"><rect width="1000" height="${zero}"/></clipPath>
    <clipPath id="strip-down"><rect y="${zero}" width="1000" height="100"/></clipPath>
    <path class="strip-zero" d="M0 ${zero}H1000"/><path class="strip-cut" d="${cuts}"/>
    ${["up", "down"].map((k) => `<g class="strip-${k}" clip-path="url(#strip-${k})"><path class="strip-area" d="${area}"/>${line ? `<path class="strip-line" d="M${line}"/>` : ""}</g>`).join("")}
    </svg><i id="live-here"></i>${trace.length ? `<span class="strip-top num">${fmtDelta(-up, 1)}</span><span class="strip-bottom num">${fmtDelta(down, 1)}</span>` : ""}`;
  box.classList.toggle("is-late", s.pct > 0.85);  // Skala weicht dem Strich aus
  box.setAttribute("aria-label", `${t("live.deltaTrace")}: ${fmtDelta(s.delta, 2)}`);
}

function deltaAt(trace, pct) {
  if (!trace.length || pct > trace.at(-1)[0] + 0.02 || pct < trace[0][0] - 0.02) return null;
  return trace[nearestIndex(trace.map((p) => p[0]), pct)][1];
}

function renderSectors(s) {
  const n = s.sector_count, cuts = [...s.sector_cuts, 1], trace = s.delta_trace || [], splits = s.splits || [];
  const now = s.pct == null || s.elapsed == null ? -1 : s.sector_cuts.filter((c) => s.pct >= c).length;
  document.getElementById("live-sectors").replaceChildren(...Array.from({ length: n }, (_, i) => {
    const from = i === 0 ? 0 : deltaAt(trace, cuts[i - 1]);
    const to = i < now ? deltaAt(trace, cuts[i]) : i === now ? s.delta : null;
    const diff = from == null || to == null ? null : to - from;
    return el("div", {}, [
      el("span", { class: "muted", text: `${t("live.sector")} ${i + 1}` }),
      el("b", { text: i < now ? fmtSector(splits[i]) : i === now ? t("live.running") : "" }),
      diff == null ? null : el("b", { class: deltaClass(diff), text: fmtDelta(diff, 2) }),
    ]);
  }));
}

/** Restzeit oder Restrunden der Session: [Beschriftung, Wert], null ohne Grenze. */
function sessionRemain(s) {
  if (s.session_laps_remain != null) return [t("live.remainLaps"), String(s.session_laps_remain)];
  if (s.session_time_remain == null) return null;
  const sec = Math.floor(s.session_time_remain), two = (v) => String(v).padStart(2, "0");
  const h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60;
  return [t("live.remainTime"), h ? `${h}:${two(m)}:${two(sec % 60)}` : `${m}:${two(sec % 60)}`];
}

/** Vor dem Rennstart steht anstelle des Deltas, wie lange es noch dauert; die Sekunden zählt die Seite zwischen den Meldungen selbst weiter. */
function renderStart() {
  const st = live.start, counting = st?.seconds != null;
  document.getElementById("live-start").hidden = !st;
  document.getElementById("live-delta-box").toggleAttribute("data-start", !!st);
  if (!st) return;
  const sec = counting ? Math.max(0, Math.ceil(st.seconds - (Date.now() - live.startAt) / 1000)) : 0;
  setText("live-start-label", t(counting ? st.standing ? "start.toStart" : "start.toFormation" : "start.beforeStart"));
  setText("live-start-time", counting ? `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}` : t(`start.${st.phase}`));
  setClass("live-start-time", counting ? "num" : "is-text");
}
setInterval(() => { if (live.start && !document.hidden) renderStart(); }, 200);

/** Uhrzeit dieses Rechners, nicht die Tageszeit in iRacing. */
function renderClock() {
  const text = t("live.clock").replace("{n}", new Date().toLocaleTimeString(getLang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }));
  setText("live-clock", text);
  setText("wait-clock", text);
  setText("start-clock", text);
  setText("team-clock", text);
}
setInterval(() => { if (!document.hidden) renderClock(); }, 1000);

/** Wetter als Satz und das passende Zeichen. */
function weatherText(w) {
  const parts = [];
  if (w?.rain) parts.push(t("weather.rain"));
  if (w?.wetness) parts.push(t("weather.track").replace("{state}", t(`weather.wet${w.wetness}`)));
  if (w?.track_temp != null) parts.push(t("weather.temps").replace("{t}", fmtNumber(w.track_temp, 0)).replace("{a}", fmtNumber(w.air_temp, 0)));
  return [parts.join(", "), w?.rain ? "/icons.svg#i-rain" : w?.wetness >= 3 ? "/icons.svg#i-wet" : "/icons.svg#i-sun"];
}

function renderWeather(w) {
  const [text, icon] = weatherText(w), row = document.getElementById("live-weather-row");
  setText("live-weather", text);
  row.hidden = !text;
  setIcon(row.querySelector("use"), icon);
}

/** Eigene Allzeit-Bestzeit und die der Freunde (Garage61) mit diesem Auto auf dieser Strecke, die schnellste zuerst. */
function bestTimes(s) {
  const own = s.alltime_best;
  return [...(own ? [{ name: t("best.me"), lap_time: own.lap_time, me: true, started: own.started }] : []), ...(s.friend_times || [])]
    .sort((a, b) => a.lap_time - b.lap_time);
}

function renderBestTimes(container, rows) {
  const own = rows.find((r) => r.me);
  container.replaceChildren(el("table", { class: "best-times" }, [
    el("thead", {}, el("tr", {}, [el("th", { text: t("best.driver") }), el("th", { text: t("table.time") }), el("th", { text: own ? t("best.gap") : "" })])),
    el("tbody", {}, rows.map((r) => el("tr", { class: r.me ? "row-me" : "" }, [
      el("td", { text: r.me && r.started ? `${r.name} (${new Date(r.started).toLocaleDateString(getLang())})` : r.name }),
      el("td", { class: "time", text: fmtTime(r.lap_time) }),
      el("td", { class: "time", text: own && !r.me ? fmtDelta(r.lap_time - own.lap_time) : "" })]))),
  ]));
}

/** Die Session ist verbunden, aber es kam noch keine Telemetrie. */
const beforeDriving = (s) => !!(s?.available && !s.connected && s.track && !s.demo?.running && !s.waiting);

/** Art der Session in der eigenen Sprache; was iRacing sonst noch kennt, bleibt, wie es heißt. */
function sessionTypeText(type) {
  const mode = /race/i.test(type) ? "race" : /qual/i.test(type) ? "qualifying" : /practice/i.test(type) ? "training" : null;
  return mode ? t(`mode.${mode}`) : type || "—";
}

/** Live-Ansicht vor der Fahrt: was über die Session schon bekannt ist. */
function renderStartSession(s) {
  const card = document.getElementById("start-session");
  const wasHidden = card.hidden;
  card.hidden = !beforeDriving(s);
  if (card.hidden) return;
  if (wasHidden) loadRivals();
  const remain = sessionRemain(s);
  setText("start-type", sessionTypeText(s.session_type));
  setText("start-remain-label", remain?.[0] ?? t("live.remainTime"));
  setText("start-remain", remain?.[1] ?? "—");
  renderCallouts("start-callouts", s.callouts || []);
  document.getElementById("start-said").hidden = !s.callouts?.length;
  setText("start-session-title", [s.track, s.car].filter(Boolean).join(", "));
  const [text, icon] = weatherText(s.weather), row = document.getElementById("start-weather");
  row.hidden = !text;
  setIcon(row.querySelector("use"), icon);
  row.querySelector("span").textContent = text;
  const rows = bestTimes(s), key = JSON.stringify([getLang(), rows]), box = document.getElementById("start-bests");
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  if (rows.length) renderBestTimes(box, rows);
  else box.replaceChildren(el("p", { class: "muted", text: t("best.none") }));
}

/** Fahrerliste vor der Fahrt; Freunde sind markiert, du selbst hervorgehoben. */
function renderStartDrivers() {
  const rows = rivals.rows, others = rows.filter((r) => !r.me), friends = others.filter((r) => r.friend);
  setText("start-count", rows.length || "—");
  setText("start-on-track", rows.length ? t("start.onTrack").replace("{n}", rows.filter((r) => r.on_track).length) : "");
  setText("start-friends", friends.map((r) => r.nickname || r.name).join(", ") || t("start.noFriends"));
  const mine = rows.find((r) => r.me)?.best, box = document.getElementById("start-drivers");
  const key = JSON.stringify([getLang(), rows]);
  if (key === box.dataset.key) return;
  box.dataset.key = key;
  if (!rows.length) return void box.replaceChildren(el("p", { class: "muted", text: t("start.noDrivers") }));
  box.replaceChildren(el("table", {}, [
    el("thead", {}, el("tr", {}, [el("th", { text: t("best.driver") }), el("th", { text: t("rivals.best") }), el("th", { text: t("best.gap") }), el("th", { text: t("rivals.last") })])),
    el("tbody", {}, rows.map((r) => el("tr", { class: r.me ? "row-me" : "" }, [
      el("td", {}, driverCell(r)),
      el("td", { class: "time", text: fmtTime(r.best) }),
      el("td", { class: "time", text: r.me || !mine || !r.best ? "—" : fmtDelta(r.best - mine) }),
      el("td", { class: "time", text: fmtTime(r.last) })])))]));
}

/** Warnband: bis zu zwei Meldungen, die wichtigere zuerst; slot = Platz auch ohne Meldung freihalten, sonst spränge die Seite. */
function renderAlerts(alerts, slot) {
  const box = document.getElementById("live-warning");
  box.hidden = !alerts.length && !slot;
  box.classList.toggle("has-slot", !!slot);
  [...box.children].forEach((item, i) => renderAlert(item, alerts[i], i > 0));
}

const fmtMetres = (m) => `${fmtNumber(Math.round(m / 10) * 10)} m`;

function renderAlert(item, a, optional) {
  const [icon, title, text, gap] = item.children;
  item.hidden = !a && optional;
  const now = a?.metres != null ? fmtMetres(a.metres) : a?.gap != null ? `${fmtNumber(a.gap, 1)} s` : "";
  if (gap.textContent !== now) gap.textContent = now;
  const key = JSON.stringify([getLang(), a && { ...a, gap: null, metres: a.metres != null, laps_left: a.laps_left?.toFixed(1), laps_to_go: a.laps_to_go?.toFixed(1) }]);
  if (key === item.dataset.key) return;  // sonst liest ein Screenreader die Warnung ständig neu vor
  item.dataset.key = key;
  item.className = `alert-item ${a ? `is-${a.level}` : "is-empty"}`;
  const [head, rest] = a ? alertText(a) : ["\u00a0", ""];
  setIcon(icon.firstElementChild, a ? `/icons.svg#i-${ALERT_ICONS[a.kind] ?? a.kind}` : "");
  title.textContent = head;
  text.textContent = rest;
}

// sonst heißt das Symbol wie die Meldung
const ALERT_ICONS = { leader: "lapped", lapping: "lapped", wrong_dry: "tyres", wrong_wet: "tyres",
  flag_yellow: "flag", flag_debris: "flag", flag_blue: "flag", flag_green: "flag", flag_white: "flag", flag_checkered: "checkered",
  flag_red: "flag", flag_black: "flag", flag_furled: "flag", flag_repair: "damage", flag_dq: "dq", car_repair: "damage", car_repair_opt: "damage",
  car_water: "heat", car_oil: "heat", car_oil_pressure: "engine", car_fuel_pressure: "engine" };

function alertText(a) {
  const reached = () => t("alert.reached").replace("{n}", a.count);
  switch (a.kind) {
    case "dq": return [t("penalty.dq"), reached()];
    case "penalty": return [t(`penalty.${a.penalty}`), reached()];
    case "limit": return [t(a.left === 1 ? "alert.left1" : "alert.leftN").replace("{n}", a.left), t("alert.until").replace("{what}", t(`penalty.${a.penalty}`))];
    case "box": return [t("alert.box"), [a.full ? t("alert.boxFull") : t("alert.boxFuel").replace("{n}", a.litres),
      a.position ? t("alert.boxPos").replace("{p}", a.position) : null].filter(Boolean).join(", ")];
    case "fuel": return [t("alert.fuel"), t(a.laps_to_go == null ? "alert.fuelLeft" : "alert.fuelLaps").replace("{n}", fmtNumber(a.laps_left, 1)).replace("{m}", fmtNumber(a.laps_to_go, 1))];
    case "wrong_dry": case "wrong_wet":
      return [t("weather.wrongTitle"), t(`weather.${a.kind}`).replace("{state}", t(`weather.wet${a.wetness}`))];
    case "car_water": case "car_oil": return [t(`alert.${a.kind}`), a.value == null ? "" : `${fmtNumber(a.value, 0)} °C`];
    case "flag_yellow": return [t("alert.flag_yellow"), a.hazard ? `#${a.number} ${a.name} ${t(`alert.hz_${a.hazard}`)}` : t("alert.flag_yellow_sub")];
    case "flag_blue": return [t("alert.flag_blue"), a.name ? `#${a.number} ${a.name}` : t("alert.flag_blue_sub")];
    case "flag_black": case "flag_repair": return [t(`alert.${a.kind}`), t(a.metres != null ? "alert.pitEntry" : `alert.${a.kind}_sub`)];
    default: if (/^(flag|car)_/.test(a.kind)) return [t(`alert.${a.kind}`), t(`alert.${a.kind}_sub`)];
      return [t(`alert.${a.kind}`), `#${a.number} ${a.name}`.trim()];
  }
}

/** Lässt sich die Runde auswerten? In alten Aufzeichnungen kann eine spätere Runde ihre Datei überschrieben haben. */
const hasTrace = (lap) => lap.valid && !lap.overwritten;

function statusText(lap) {
  if (lap.valid && lap.overwritten) return t("status.overwritten");
  if (lap.valid) return t("status.valid");
  if (lap.incidents > 0) return t("status.incident").replace("{n}", lap.incidents);
  if (lap.pit) return t("status.pit");
  return t("status.incomplete");
}

function renderLapTable(container, data, opts = {}) {
  const { pickable = false, selA = null, selB = null, onPick = null } = opts;
  const n = data.sector_count;
  const bestLap = data.laps.filter((l) => l.valid).reduce((b, l) => (!b || l.lap_time < b.lap_time ? l : b), null);
  const head = el("tr", {}, [
    pickable ? el("th", { class: "pick", text: "A" }) : null,
    pickable ? el("th", { class: "pick", text: "B" }) : null,
    el("th", { class: "lapno", text: t("table.lap") }),
    el("th", { text: t("table.time") }),
    ...Array.from({ length: n }, (_, i) => el("th", { text: `S${i + 1}` })),
    el("th", { class: "status", text: t("table.status") }),
  ]);
  const rows = [...data.laps].reverse().map((lap) => {
    const tr = el("tr", { class: [lap.valid ? "" : "invalid", lap === bestLap ? "best-lap" : ""].join(" ").trim() });
    if (pickable) {
      for (const [key, sel] of [["a", selA], ["b", selB]]) {
        tr.append(el("td", { class: "pick" }, [
          el("input", {
            type: "radio", name: `pick-${key}`, class: `pick-${key}`, value: lap.number,
            "aria-label": `${key.toUpperCase()} ${t("table.lap")} ${lap.number}`,
            disabled: !hasTrace(lap), checked: hasTrace(lap) && lap.number === sel,
            onchange: () => onPick?.(key, lap.number),
          }),
        ]));
      }
    }
    tr.append(el("td", { class: "lapno", text: String(lap.number) }));
    tr.append(el("td", { class: "time", text: fmtTime(lap.lap_time) }));
    for (let i = 0; i < n; i++) {
      const v = lap.sectors ? lap.sectors[i] : null;
      const best = v != null && data.best_sectors[i] != null && Math.abs(v - data.best_sectors[i]) < 1e-9;
      tr.append(el("td", { class: best ? "best-sector" : "", text: fmtSector(v) }));
    }
    tr.append(el("td", { class: "status", text: statusText(lap) }));
    return tr;
  });
  const foot = el("tr", {}, [
    pickable ? el("td", { class: "pick" }) : null,
    pickable ? el("td", { class: "pick" }) : null,
    el("td", { class: "best-row lapno", text: t("table.best") }),
    el("td", { class: "best-row", text: fmtTime(data.theoretical_best) }),
    ...data.best_sectors.map((v) => el("td", { class: "best-row", text: fmtSector(v) })),
    el("td"),
  ]);
  container.replaceChildren(el("div", { class: "table-wrap" }, [
    el("table", {}, [el("thead", {}, head), el("tbody", {}, rows), el("tfoot", {}, foot)]),
  ]));
}

// ---------- Analyse ----------------------------------------------------------------

const analysis = {
  sessions: [],
  sessionId: null,
  detail: null,
  a: null,
  b: null,
  group: new ChartGroup(),
  compareData: null,
  g61: null,      // gewählte Garage61-Runde als A
  imports: null,  // importierte Runden für Auto/Strecke der aktuellen Session
  g61List: null,  // Ergebnis von /api/garage61/laps für die aktuelle Session
};

async function loadSessions(preferId) {
  const known = analysis.sessions.map((s) => s.id);
  const sessions = await getJSON("/api/sessions");
  if (!analysisOpen()) return;
  analysis.sessions = sessions;
  // Inzwischen eine neue Session (z. B. neue Strecke)? Dann diese zeigen statt der alten Auswahl.
  const newest = analysis.sessions[0]?.id;
  if (known.length && preferId === analysis.sessionId && newest && !known.includes(newest)) preferId = newest;
  const select = document.getElementById("session-select");
  select.replaceChildren(...analysis.sessions.map((s) =>
    el("option", { value: s.id, text: `${s.started?.replace("T", " ") ?? s.id} · ${s.track} · ${s.car}` })));
  const empty = analysis.sessions.length === 0;
  document.getElementById("no-sessions").hidden = !empty;
  const content = document.getElementById("analysis-content");
  content.hidden = false;
  content.classList.toggle("only-import", empty);  // ohne Session geht nur der Import
  if (empty) { analysis.sessionId = null; await loadImports(); return; }
  const id = analysis.sessions.some((s) => s.id === preferId) ? preferId : analysis.sessions[0].id;
  select.value = id;
  await loadSession(id);
}

/** Was erst nach dem Verlassen der Ansicht ankommt, darf weder Adresse noch Anzeige ändern. */
const analysisOpen = () => location.hash.startsWith("#analysis");

async function loadSession(id) {
  analysis.sessionId = id;
  const select = document.getElementById("sector-select");
  const wanted = analysis.sectors || "";  // leer: Sektoren der Strecke
  const detail = await getJSON(`/api/sessions/${encodeURIComponent(id)}${wanted && `?sectors=${wanted}`}`);
  if (analysis.sessionId !== id || (analysis.sectors || "") !== wanted || !analysisOpen()) return;  // inzwischen anders gewählt
  select.options[0].disabled = !detail.sector_starts;
  select.value = wanted || (detail.sector_starts ? "" : String(detail.sector_count));
  analysis.detail = detail;
  const valid = detail.laps.filter(hasTrace);
  const keep = (n) => valid.some((l) => l.number === n);
  const switched = analysis.g61Session !== id;  // Rundennummern gelten nur in ihrer Session
  if (switched || !keep(analysis.a) || !keep(analysis.b) || analysis.a === analysis.b) {
    const best = valid.reduce((b, l) => (!b || l.lap_time < b.lap_time ? l : b), null);
    const other = [...valid].reverse().find((l) => l !== best);
    analysis.a = best?.number ?? null;
    analysis.b = other?.number ?? null;
  }
  if (location.hash !== `#analysis/${id}`) history.replaceState(null, "", `#analysis/${id}`);
  if (switched) {
    analysis.g61Session = id;
    analysis.g61 = null;
    analysis.g61List = null;
    analysis.imports = null;
    document.getElementById("imp-status").hidden = true;
    loadImports();
  }
  renderAnalysis();
  renderG61Laps();
  loadDebrief(id);
  await loadCompare();
}

/** Liest alle Runden der Session und dauert deshalb etwas; ein älterer Server kennt es nicht. */
async function loadDebrief(id) {
  const box = document.getElementById("an-debrief"), lang = getLang();
  if (box.dataset.session !== id) renderDebrief(box, null);
  box.dataset.session = id;
  const d = await getJSON(`/api/sessions/${encodeURIComponent(id)}/debrief?lang=${lang}`).catch(() => null);
  if (analysis.sessionId === id && getLang() === lang) renderDebrief(box, d);
}

function renderAnalysis() {
  const d = analysis.detail;
  if (!d) return;
  document.getElementById("an-best").textContent = fmtTime(d.best_lap);
  document.getElementById("an-theoretical").textContent = fmtTime(d.theoretical_best);
  document.getElementById("an-count").textContent = String(d.laps.length);
  const st = d.stats || {};
  document.getElementById("an-average").textContent = fmtTime(st.average);
  document.getElementById("an-consistency").textContent = st.consistency == null ? "—" : `± ${fmtNumber(st.consistency, 3)} s`;
  document.getElementById("an-potential").textContent = st.potential == null ? "—" : `${fmtNumber(st.potential, 3)} s`;
  document.getElementById("an-fuel").textContent = st.fuel_per_lap == null ? "—" : `${fmtNumber(st.fuel_per_lap, 2)} l`;
  document.getElementById("an-incidents").textContent = st.incidents == null ? "—" : `${st.incidents}x`;
  document.getElementById("an-track").textContent = `${d.track} · ${d.car}`;
  renderLapTable(document.getElementById("an-laps"), d, {
    pickable: true, selA: analysis.g61 ? null : analysis.a, selB: analysis.b,
    onPick: (key, n) => { analysis[key] = n; if (key === "a") analysis.g61 = null; renderG61Laps(); loadCompare(); },
  });
}

async function loadCompare() {
  const request = analysis.request = {};  // nur die neueste Anfrage zählt, auch wenn eine ältere später fertig wird
  const { sessionId: id, a, b, g61 } = analysis;
  const chartsEl = document.getElementById("compare-charts");
  const errEl = document.getElementById("compare-error");
  errEl.hidden = true;
  const ok = b != null && (g61 ? true : a != null && a !== b);
  document.getElementById("compare-empty").hidden = ok;
  const clear = () => {
    analysis.group.clear();
    analysis.compareData = null;
    document.getElementById("compare-legend").replaceChildren();
  };
  if (!ok) { clear(); return; }
  const sid = encodeURIComponent(id);
  const base = `/api/sessions/${sid}/laps`;
  try {
    let la, lb, cmp;
    if (g61) {
      const q = `lap_time=${g61.lap_time}&points=600`;
      [la, lb, cmp] = await Promise.all([
        getJSON(`/api/garage61/laps/${encodeURIComponent(g61.id)}?${q}`),
        getJSON(`${base}/${b}?points=600`),
        getJSON(`/api/garage61/compare?session=${sid}&b=${b}&lap=${encodeURIComponent(g61.id)}&${q}`),
      ]);
    } else {
      [la, lb, cmp] = await Promise.all([
        getJSON(`${base}/${a}?points=600`),
        getJSON(`${base}/${b}?points=600`),
        getJSON(`/api/compare?session=${sid}&a=${a}&b=${b}&points=600`),
      ]);
    }
    if (request !== analysis.request) return;
    analysis.compareData = { la, lb, cmp };
    renderCompare(chartsEl);
  } catch (err) {
    if (request !== analysis.request) return;
    clear();
    errEl.textContent = String(err.message || err);
    errEl.hidden = false;
  }
}

// ---------- Garage61 in der Analyse ---------------------------------------------------

// Eingestellte Live-Referenz; bei eigener Bestzeit ist keine der Runden hier gemeint
function liveRefId(cur) {
  const g = cur?.settings.garage61;
  return g?.reference === "garage61" ? g.lap_id || null : null;
}
// Überall gleich: Zeile mit .row-ref und dieses Schild
function refBadge(loading = false) {
  return el("span", { class: "ref-badge", text: loading ? t("g61.refLoading") : `★ ${t("g61.isLive")}` });
}

async function loadG61Laps() {
  const id = analysis.sessionId;
  const status = document.getElementById("g61-status");
  status.hidden = false;
  status.className = "notice";
  status.textContent = t("g61.loading");
  try {
    const data = await getJSON(`/api/garage61/laps?session=${encodeURIComponent(id)}`);
    const cur = await getJSON("/api/settings").catch(() => null);
    analysis.g61LiveId = liveRefId(cur);
    analysis.g61List = { session: id, ...data };
    status.hidden = true;
  } catch (err) {
    analysis.g61List = null;
    status.className = "notice notice-error";
    status.textContent = String(err.message || err);
  }
  renderG61Laps();
}

async function loadImports() {
  const id = analysis.sessionId;
  const [data, cur] = await Promise.all([
    getJSON(id ? `/api/imports?session=${encodeURIComponent(id)}` : "/api/imports").catch(() => null),
    getJSON("/api/settings").catch(() => null),
  ]);
  if (analysis.sessionId !== id) return;
  analysis.g61LiveId = liveRefId(cur);
  analysis.imports = data ? { session: id, laps: data.laps, imported: true } : null;
  renderG61Laps();
}

async function importFiles(files) {
  const driver = document.getElementById("imp-driver");
  await runImport(files, analysis.sessionId || "", driver.value, document.getElementById("imp-status"),
    document.getElementById("imp-pick"), async (target) => {
      driver.value = "";
      if (target) await loadSessions(target).catch(showError);
      else await loadImports();
    });
}

// done(target): nach dem Import; target = andere Session, falls die Datei laut Name dorthin gehört
async function runImport(files, session, driver, status, button, done) {
  const lines = [];
  let target = null;  // Session, zu der die Datei laut Dateiname gehört
  let failed = false;
  button.disabled = true;
  status.hidden = false;
  status.className = "notice";
  status.textContent = t("g61.loading");
  for (const file of files) {
    try {
      const lap = await sendJSON("/api/imports", "POST",
        { session, filename: file.name, text: await file.text(), driver });
      lines.push(`${t("imp.done")}: ${lap.driver} · ${fmtTime(lap.lap_time)}`
        + (lap.lap_time_source === "computed" ? ` (${t("imp.computed")})` : "")
        + ` · ${lap.track}` + (lap.track_only ? ` – ${t("imp.later")}` : ""));
      if (lap.session && lap.session !== session) target = lap.session;
    } catch (err) {
      failed = true;
      lines.push(`${file.name}: ${err.message || err}`);
    }
  }
  button.disabled = false;
  await done(target);
  status.hidden = false;
  status.className = `notice ${failed ? "notice-error" : "notice-ok"}`;
  status.replaceChildren(...lines.map((l) => el("div", { text: l })));
}

// × zum Löschen einer gespeicherten Runde; die Beschriftung steht im Tooltip und für Vorleseprogramme
function deleteButton(lap, statusId) {
  const label = `${t("imp.delete")}: ${lap.driver || "—"} · ${fmtTime(lap.lap_time)}`;
  return el("button", { type: "button", class: "btn btn-small btn-delete", text: "×", title: label, "aria-label": label,
    onclick: () => deleteImport(lap, statusId) });
}

async function deleteImport(lap, statusId) {
  const status = document.getElementById(statusId);
  try {
    const isRef = liveRefId(await getJSON("/api/settings")) === lap.id;
    const question = t("imp.confirm").replace("{name}", `${lap.driver || "—"} · ${fmtTime(lap.lap_time)}`);
    if (!await askConfirm(isRef ? `${question}\n\n${t("imp.confirmRef")}` : question, t("imp.delete"))) return;
    await sendJSON("/api/imports/delete", "POST", { id: lap.id });
    // Ohne Runde zählt wieder die eigene Bestzeit, nicht irgendeine andere fremde Runde
    if (isRef) await sendJSON("/api/settings", "PUT", { garage61: { reference: "own", lap_id: "" } });
    if (analysis.g61?.id === lap.id) { analysis.g61 = null; renderAnalysis(); loadCompare(); }
    status.hidden = true;
  } catch (err) {
    status.className = "notice notice-error";
    status.textContent = String(err.message || err);
    status.hidden = false;
  }
  if (live.refsSession) loadLiveRefs(live.refsSession);
  loadRivals();
  if (analysis.imports) await loadImports();
}

async function useAsLiveReference(lap, list) {
  const status = document.getElementById(list.imported ? "imp-status" : "g61-status");
  try {
    await sendJSON("/api/settings", "PUT", { garage61: {
      reference: "garage61", lap_id: lap.id, lap_time: lap.lap_time, lap_driver: lap.driver || "",
      lap_car: list.car_id || 0, lap_track: list.track_id || 0,
    } });
    analysis.g61LiveId = lap.id;
    status.className = "notice notice-ok";
    status.textContent = t("g61.liveSet");
  } catch (err) {
    status.className = "notice notice-error";
    status.textContent = String(err.message || err);
  }
  status.hidden = false;
  renderG61Laps();
}

function renderG61Laps() {
  renderExternalLaps(document.getElementById("g61-laps"), analysis.g61List);
  renderExternalLaps(document.getElementById("imp-laps"), analysis.imports);
}

function renderExternalLaps(box, list) {
  if (!list || list.session !== analysis.sessionId) { box.replaceChildren(); return; }
  if (!list.laps.length) { box.replaceChildren(el("p", { class: "muted", text: t(list.imported ? "imp.none" : "g61.none") })); return; }
  const best = list.laps[0].lap_time;
  const head = el("tr", {}, [
    el("th", { class: "pick", text: "A" }),
    el("th", { text: t("g61.driver") }),
    el("th", { text: t("table.time") }),
    el("th", { text: "Δ" }),
    el("th", { text: t("g61.date") }),
    el("th", { class: "status", text: t("g61.telemetry") }),
    el("th"),
  ]);
  const rows = list.laps.map((lap) => el("tr", { class: !lap.telemetry ? "invalid" : analysis.g61LiveId === lap.id ? "row-ref" : "" }, [
    el("td", { class: "pick" }, [el("input", {
      type: "radio", name: "pick-a", class: "pick-a", "aria-label": `A ${lap.driver}`,
      disabled: !lap.telemetry, checked: analysis.g61?.id === lap.id,
      onchange: () => {
        analysis.g61 = lap;
        renderAnalysis();
        loadCompare();
      },
    })]),
    el("td", {}, [lap.driver || "—",
      lap.file_car ? el("div", { class: "muted small", text: lap.file_car + (list.session ? "" : ` · ${lap.track}`) }) : null]),
    el("td", { class: "time", text: fmtTime(lap.lap_time) }),
    el("td", { class: "time", text: lap.lap_time === best ? "" : fmtDelta(lap.lap_time - best) }),
    el("td", { text: lap.date ? new Date(lap.date).toLocaleDateString(getLang()) : "—" }),
    el("td", { class: "status", text: lap.telemetry ? "✓" : t("g61.noTelemetry") }),
    el("td", {}, [lap.telemetry ? (analysis.g61LiveId === lap.id
      ? refBadge()
      : el("button", { type: "button", class: "btn btn-small", text: t("g61.useLive"),
          onclick: () => useAsLiveReference(lap, list) })) : null,
      list.imported ? deleteButton(lap, "imp-status") : null]),
  ]));
  box.replaceChildren(
    ...(list.imported ? [] : [el("p", { class: "muted small", text: `${t("g61.total")}: ${list.total}` })]),
    el("div", { class: "table-wrap" }, [el("table", {}, [el("thead", {}, head), el("tbody", {}, rows)])]),
  );
}

function renderCompare(chartsEl) {
  const data = analysis.compareData;
  if (!data) return;
  const { la, lb, cmp } = data;
  const { a, b } = analysis;
  const markers = analysis.detail.sector_cuts;
  const g61 = analysis.g61;
  const nameA = g61 ? `A · Garage61 · ${g61.driver || "?"}` : `A · ${t("table.lap")} ${a}`;
  const nameB = `B · ${t("table.lap")} ${b}`;

  document.getElementById("compare-legend").replaceChildren(
    ...[["--series-1", `${nameA} · ${fmtTime(la.lap_time)} (${t("analysis.reference")})`],
        ["--series-2", `${nameB} · ${fmtTime(lb.lap_time)} (${fmtDelta(lb.lap_time - la.lap_time)})`]]
      .map(([c, label]) => el("span", { class: "legend-item" }, [
        el("span", { class: "legend-swatch", style: `background:${cssVar(c)}` }), label,
      ])));

  const group = analysis.group;
  group.clear();
  const defs = [
    { key: "delta", title: t("chart.delta"), height: 120, zeroLine: true, format: fmtDelta },
    { key: "speed_kmh", title: t("chart.speed"), height: 170, digits: 0 },
    { key: "throttle", title: t("chart.throttle"), height: 90, yMin: 0, yMax: 100 },
    { key: "brake", title: t("chart.brake"), height: 90, yMin: 0, yMax: 100 },
    { key: "gear", title: t("chart.gear"), height: 90, step: true, yMin: 0 },
    { key: "steering", title: t("chart.steering"), height: 90, digits: 2, zeroLine: true },
  ];
  defs.forEach((def, idx) => {
    const chart = new LineChart(chartsEl, { ...def, markers, showXAxis: idx === defs.length - 1 });
    group.add(chart);
    if (def.key === "delta") {
      chart.setData(cmp.pct, [{ name: `B − A`, values: cmp.delta, color: "--series-2" }]);
    } else {
      chart.setData(la.pct, [
        { name: nameA, values: la[def.key], color: "--series-1" },
        { name: nameB, values: lb[def.key], color: "--series-2" },
      ]);
    }
  });
}

// ---------- Live ----------------------------------------------------------------------

const live = { stream: null, timer: null, frame: 0, lapsKey: null, last: null, heard: 0, holdUntil: 0 };

async function pollLive() {
  let s;
  try {
    s = await getJSON("/api/live", { signal: AbortSignal.timeout(4000) });
  } catch {
    if (live.last?.connected) return;  // letzte Werte stehen lassen
    s = { available: false };
  }
  showLive(s);
}

function showLive(s) {
  if (s.available && !s.connected && live.last?.connected && Date.now() < live.holdUntil) return;
  const joined = s.connected && !live.last?.connected;
  live.last = s;
  renderSides(s.connected && !s.waiting ? s.side : null);
  renderOnAir(s.on_air);
  renderTalk(s.listen);
  renderQuiet(s);
  if (joined) loadRivals();
  if (s.mode || modeUI.effective) {
    modeUI.effective = s.mode || null;
    if (s.mode) modeUI.coaching = s.coaching ?? s.mode_setting === "coaching";
    renderMode();
  }
  renderLive();
}

/** Nur bei einem anderen Symbol setzen: der Browser lädt es sonst jedes Mal neu, und es flackert. */
function setIcon(use, href) {
  if (use.getAttribute("href") !== href) use.setAttribute("href", href);
}

function setText(id, text) {
  const node = document.getElementById(id);
  if (node.textContent !== String(text)) node.textContent = text;
}

function setClass(id, cls) {
  const node = document.getElementById(id);
  if (node.className !== cls) node.className = cls;
}
function deltaClass(d) {
  return d == null ? "" : d <= 0 ? "delta-faster" : "delta-slower";
}

// Werte, die sich ständig ändern; läuft höchstens einmal pro Bild
/** Spotter: Balken am Bildschirmrand, auf der Seite des anderen Autos. */
function renderSides(side) {
  for (const x of ["left", "right"]) {
    document.getElementById(`live-side-${x}`).hidden = !(side === "both" || side?.startsWith(x));
  }
}

/** Funk-Anzeige in der Mitte der Kopfzeile: grau, und bewegt, solange eine Ansage zu hören ist. */
function renderOnAir(on) {
  document.getElementById("on-air").classList.toggle("is-on", !!on);
}

/** Funkstille (nur noch Wichtiges) oder Sprachansagen ausgeschaltet; in der Kopfzeile auf jeder Seite, auch in der Box, solange noch keine Telemetrie kommt. */
function renderQuiet(s) {
  const mute = s?.voice === false;  // ältere Anwendungen melden das nicht
  document.getElementById("voice-off").hidden = !mute;
  document.getElementById("quiet-now").hidden = mute || !s?.quiet;
}
/** Außerhalb der Live-Ansicht läuft der Datenstrom nicht. */
async function checkQuiet() {
  const s = await getJSON("/api/live", { signal: AbortSignal.timeout(4000) }).catch(() => null);
  renderQuiet(s);
  if (!live.stream) renderOnAir(s?.on_air);
  if (!live.stream) renderTalk(s?.listen);
}
/** Klick auf „Funk“: Funkcheck mit der eingestellten Stimme. Solange etwas zu hören ist, zählt der Klick nicht. */
let radioCheckAt = 0;
document.getElementById("on-air").addEventListener("click", async (e) => {
  if (e.currentTarget.classList.contains("is-on") || Date.now() - radioCheckAt < 3000) return;
  radioCheckAt = Date.now();
  await sendJSON("/api/voice-test", "POST", {}).catch((err) => console.warn("Funkcheck:", err));
  if (live.stream) return;
  for (let i = 0; i < 20; i++) {  // ohne Datenstrom kommt der Zustand sonst nur jede Sekunde
    await new Promise((done) => setTimeout(done, 250));
    await checkQuiet();
  }
});
document.getElementById("quiet-now").addEventListener("click", async () => {
  await sendJSON("/api/button", "POST", { action: "quiet" }).catch(() => {});  // ohne Session ist sie ohnehin vorbei
  await checkQuiet();
});

function renderFast() {
  live.frame = 0;
  const s = live.last;
  renderSides(s?.connected && !s.waiting ? s.side : null);
  renderOnAir(s?.on_air);
  renderTalk(s?.listen);
  if (!s?.connected || s.waiting) return;
  const flag = (s.alerts ?? []).findIndex((a) => a.kind.startsWith("flag_") && a.metres != null);
  if (flag >= 0 && s.flag_metres != null) document.getElementById("live-warning").children[flag].lastElementChild.textContent = fmtMetres(s.flag_metres);
  setText("live-delta", fmtDelta(s.delta, 2));
  setClass("live-delta", s.delta == null ? "is-empty" : deltaClass(s.delta));
  setText("live-delta-best", fmtDelta(s.delta_best));
  setClass("live-delta-best", "num " + deltaClass(s.delta_best));
  const here = document.getElementById("live-here");
  if (here) { here.hidden = s.pct == null; here.style.left = `${(s.pct ?? 0) * 100}%`; }
  setText("live-lap", s.lap ?? "");
  setText("live-elapsed", fmtTime(s.elapsed));
}

/** h:mm seit dem Start */
const fmtHours = (sec) => `${Math.floor(Math.round(sec / 60) / 60)}:${String(Math.round(sec / 60) % 60).padStart(2, "0")}`;

/** Rennstart als "HH:MM", auch aus "1930", "19.30" oder "9:05"; "" solange er fehlt oder unvollständig ist.
 *  Kein type="time": das zeigt je nach Sprache des Browsers AM/PM. */
function stintStart() {
  const hit = /^\s*([01]?\d|2[0-3])[:.]?([0-5]\d)\s*$/.exec(field("stints.start_time").value);
  return hit ? `${hit[1].padStart(2, "0")}:${hit[2]}` : "";
}
/** Mit eingetragenem Rennstart die Uhrzeit, sonst h:mm seit dem Start */
let stintGreen = null;  // Zeitpunkt (ms), zu dem das laufende Rennen begann: dann gilt der, nicht die eingetragene Uhrzeit
function fmtStint(sec) {
  if (stintGreen != null) return new Date(stintGreen + sec * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const [h, m] = stintStart().split(":").map(Number);
  if (m == null) return fmtHours(sec);
  const at = (h * 60 + m + Math.round(sec / 60)) % 1440;
  return `${String(Math.floor(at / 60)).padStart(2, "0")}:${String(at % 60).padStart(2, "0")}`;
}

/** Uhrzeit zu einer Rennzeit des Stintplans. */
const planClock = (plan, sec) => new Date(Date.now() + (sec - plan.at) * 1000)
  .toLocaleTimeString(getLang() === "de" ? "de-DE" : "en-GB", { hour: "2-digit", minute: "2-digit" });

/** Rufname aus der Freundesliste, sonst der volle Name; der Rufname fehlt bei einem älteren Server. */
const calledName = (r) => r.nickname || r.driver;
const pictureOf = (s, name) => s.pictures?.[name];

const TURN_SOON_MIN = 10;  // ab hier ist die Kachel hervorgehoben, wie bei der ersten Ansage

/** Warteansicht: Ein Teamkollege fährt, oder du bist laut Stintplan noch nicht dran. */
function renderTeam(s) {
  const w = s.available ? s.waiting : null, box = document.getElementById("live-team");
  box.hidden = !w;
  if (!w) return;
  setText("team-session", [s.track, s.car].filter(Boolean).join(", "));
  const [weather, icon] = weatherText(s.weather);
  document.getElementById("team-weather-row").hidden = !weather;
  setIcon(document.querySelector("#team-weather-row use"), icon);
  setText("team-weather", weather);
  const ahead = s.stints ? null : s.stints_ahead;  // fehlt bei einem älteren Server
  if (ahead) renderTurnAhead(ahead, s);
  else renderTurn(s.stints, s);
  setText("team-plan-name", [ahead ? t("team.fromRace") : "", s.stints?.name ?? ahead?.name].filter(Boolean).map((x) => ` · ${x}`).join(""));
  const face = document.getElementById("team-face"), src = pictureOf(s, w.driver) ?? "";
  if (face.dataset.src !== src) {
    face.dataset.src = src;
    face.replaceChildren(...(src ? [avatarImg(src)] : []));
  }
  setText("team-driver", w.driver ? t("team.drives").replace("{name}", () => calledName(w)) : t("team.nobody"));
  // Beim Fahrerwechsel enden die Daten mitten im Stopp: dann gilt nur noch die Zeit in der Boxengasse
  const stop = w.car?.stop?.state === "done" || w.car?.age <= 5 && w.in_pits ? w.car.stop : null;
  setText("team-where", whereText(w, stop));
  renderStop("team-stop", stop);
  setText("team-pos", w.position ? `P${w.position}${w.field ? ` / ${w.field}` : ""}` : "—");
  const remain = sessionRemain(s);
  setText("team-remain-label", remain?.[0] ?? t("live.remainTime"));
  setText("team-remain", remain?.[1] ?? "—");
  for (const side of ["ahead", "behind"]) renderTeamGap(side, w[side]);
  renderTeamCar(w);
  setText("team-laps-title", [t("team.laps"), w.best ? `★ ${fmtTime(w.best)}` : ""].filter(Boolean).join(" · "));
  // Ein älterer Server kennt den Fahrer der Runde nicht: dort sind es nur die des jetzigen
  const timed = w.laps.filter((l) => !l.approx);
  const bests = {};  // schnellste Runde je Fahrer
  for (const l of timed) bests[l.driver] = Math.min(l.time, bests[l.driver] ?? Infinity);
  renderRows("team-laps", w.laps.map((l) => [l.time === w.best ? "is-best" : "", String(l.lap), calledName(l) || (l.me ? t("best.me") : w.nickname || w.driver),
    `${l.time === w.best ? "★ " : ""}${lapTime(l)}`, pictureOf(s, l.driver ?? w.driver) ?? "", l.approx ? "" : fmtDelta(l.time - bests[l.driver], 2)]), t("team.noLaps"));
  renderTrend(w);
  renderCallouts("team-callouts", s.callouts || []);
}

const lapTime = (l) => (l.approx ? `~${fmtStand(l.time)}` : fmtTime(l.time));  // ungefähr: von iRacing nicht gewertet
const lapDriver = (w, l) => calledName(l) || (l.me ? t("best.me") : w.nickname || w.driver);  // ein älterer Server kennt den Fahrer der Runde nicht
const TREND_FLOOR = 14;  // % der Höhe: so hoch ist der Balken der schnellsten Runde, jeder andere ist um seinen Rückstand höher
const TREND_SLOT = 5;  // px, schmaler werden die Balken nicht; dann fallen die ältesten Runden weg
/** Rundenverlauf als Balken, älteste links, je Stint beschriftet. Boxenstopps und Ausritte ragen über die Skala und sind dort unterbrochen. */
function renderTrend(w) {
  const card = document.getElementById("team-trend"), bars = document.getElementById("team-trend-bars");
  const timed = w.laps.filter((l) => !l.approx);
  card.hidden = !timed.length;
  if (card.hidden) return;
  const best = timed.reduce((a, b) => (b.time <= a.time ? b : a)), room = Math.max(20, Math.floor((bars.clientWidth || 750) / TREND_SLOT));
  const laps = w.laps.slice(0, room).reverse();
  const key = JSON.stringify([getLang(), laps, best]);
  if (bars.dataset.key === key) return;
  bars.dataset.key = key;
  const behind = laps.map((l) => l.time - best.time), sorted = [...behind].sort((a, b) => a - b);
  const top = Math.max(2, Math.ceil(sorted[Math.floor(sorted.length / 2)] * 2.5));  // s am oberen Rand: die üblichen Runden füllen die Höhe
  setText("team-trend-best", t("team.fastest").replace("{t}", fmtTime(best.time)).replace("{name}", () => lapDriver(w, best)).replace("{n}", best.lap));
  setText("team-trend-scale", `+${top} s`);
  bars.setAttribute("aria-label", `${t("team.trend")}: ${document.getElementById("team-trend-best").textContent}`);
  const stints = [];
  laps.forEach((l, i) => {
    const name = lapDriver(w, l), last = stints.at(-1);
    if (last?.name === name) last.end = i; else stints.push({ name, start: i, end: i });
  });
  bars.style.gridTemplateColumns = `repeat(${laps.length}, minmax(0, 28px))`;
  bars.replaceChildren(
    ...laps.map((l, i) => {
      const kind = [l.time === best.time ? "is-best" : l.me ? "is-me" : "", behind[i] > top ? "is-cut" : ""].filter(Boolean).join(" ");
      const slot = el("div", { class: `trend-lap ${kind}` }, el("i"));
      slot.style.gridColumn = i + 1;
      slot.firstChild.style.height = `${TREND_FLOOR + (100 - TREND_FLOOR) * Math.min(1, behind[i] / top)}%`;
      slot.addEventListener("pointermove", (e) => showTooltip([el("div", { class: "tt-head", text: `${t("live.lap")} ${l.lap} · ${lapDriver(w, l)}` }),
        el("div", { class: "tt-row" }, [el("b", { class: "num", text: lapTime(l) }), el("span", { class: "num", text: l.approx ? "" : l.time === best.time ? "★" : fmtDelta(behind[i]) })])], e));
      return slot;
    }),
    ...stints.map((x) => {
      const label = el("span", { class: "trend-stint", text: x.name });
      label.style.gridColumn = `${x.start + 1} / ${x.end + 2}`;
      return label;
    }));
}
document.getElementById("team-trend-bars").addEventListener("pointerleave", hideTooltip);

const teamList = (d) => [{ name: d.me || "?", me: true, driving: d.sending }, ...d.peers];
const teamLevel = (state) => state === "ok" || state === "off" ? state : ["denied", "no_rights", "error", "no_package"].includes(state) ? "bad" : "wait";
/** Team-Verbindung in der Live-Ansicht, solange sie eingeschaltet ist und du nicht im Auto sitzt. */
function renderTeamLink(d) {
  const box = document.getElementById("live-mates");
  box.hidden = !d || d.state === "off";  // fehlt bei einem älteren Server
  if (box.hidden) return;
  const level = teamLevel(d.state);
  box.classList.toggle("is-bad", level === "bad");
  setText("live-mates-team", level === "ok" ? d.team ?? "" : "");
  setText("live-mates-state", level === "ok" ? t("tl.title") : `${[t("tl.title"), d.team].filter(Boolean).join(" ")}: ${t(level === "bad" ? "tl.down" : `tl.${d.state}`)}`);
  box.title = level === "bad" ? t(`tl.${d.state}`) : "";
  showPeers(document.getElementById("live-mates-list"), level === "ok" ? teamList(d) : []);
}
/** Verbundene Teammitglieder; wer fährt, ist hervorgehoben. */
function showPeers(list, peers) {
  const key = JSON.stringify([getLang(), peers]);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...peers.map((p) => el("li", { class: p.driving ? "is-driving" : "", title: p.name,
    text: [p.name, p.me ? t("sp.isYou") : "", p.driving ? `– ${t(p.me ? "tl.sending" : "tl.driving")}` : ""].filter(Boolean).join(" ") })));
}

/** Tank und Schäden vom Fahrer, über den Broker des Teams; ein älterer Server kennt sie nicht. */
function renderTeamCar(w) {
  document.getElementById("team-car").hidden = !w.team || !w.driver;
  if (!w.team || !w.driver) return;
  const c = w.car, f = c?.fuel, unit = (n, digits, text) => `${fmtNumber(n, digits)} ${text}`;
  const rows = !c ? [] : [
    ["", t("live.fuel"), !f ? "—" : [unit(f.level, 1, "l"), f.laps_left != null ? t("live.lapsN").replace("{n}", fmtNumber(f.laps_left, 1)) : ""].filter(Boolean).join(" · "), ""],
    ["", t("team.usage"), f?.per_lap ? unit(f.per_lap, 2, t("team.perLap")) : "—", ""],
    ...(f?.to_add == null ? [] : [["", t("team.toFinish"), f.to_add > 0 ? t("team.missing").replace("{n}", fmtNumber(f.to_add, 1)) : t("team.enough"), ""]]),
    [c.damage?.length ? "is-bad" : "", t("team.damage"), !c.damage ? "—" : c.damage.map((kind) => t(`team.dmg_${kind}`)).join(", ") || t("team.noDamage"), ""],
    ...(c.incidents ? [["", "Incidents", [c.incidents.count, c.incidents.limit].filter((n) => n != null).join(" / "), ""]] : [])];
  renderRows("team-car-rows", rows, t("team.noCar").replace("{name}", () => calledName(w)));
  setText("team-car-note", c?.age > 5 ? t("team.carAge").replace("{s}", c.age) : "");
}

const TEAM_PLAN_ROWS = 6;
/** Wann du dran bist, und der Plan: gefahrene Stints, wie sie wirklich waren, der laufende und die nächsten. */
function renderTurn(plan, s) {
  const now = plan ? plan.rows.findIndex((r) => r.state === "now") : -1, rows = plan?.rows.slice(now) ?? [];
  const known = rows.some((r) => r.driver), mine = rows.find((r, i) => i && r.me), turn = known && rows[0].me;
  const min = mine ? Math.ceil((mine.start - plan.at) / 60) : null;
  document.getElementById("team-turn").classList.toggle("is-soon", turn || min != null && min <= TURN_SOON_MIN);
  setText("team-turn-label", !known ? t("team.noPlan") : turn || mine ? t("team.yourTurn") : t("team.noTurn"));
  setText("team-turn-in", turn ? t("team.turnNow") : !mine ? "—" : min <= 0 ? t("team.anyMoment")
    : min < 60 ? t("team.inMin").replace("{m}", min) : t("team.inHours").replace("{h}", Math.floor(min / 60)).replace("{m}", String(min % 60).padStart(2, "0")));
  setText("team-turn-at", !turn && min > 0 ? t("team.around").replace("{t}", planClock(plan, mine.start)) : "");
  document.getElementById("team-plan").hidden = !plan;
  if (!plan) return;
  // Reicht der Platz nicht für alle, bleiben mindestens die letzten zwei gefahrenen stehen
  const from = Math.max(0, Math.min(now - 2, plan.rows.length - TEAM_PLAN_ROWS));
  renderRows("team-plan-rows", plan.rows.slice(from, from + TEAM_PLAN_ROWS).map((r) => {
    const done = r.state === "done", current = r.state === "now";
    return [[r.me ? "is-me" : "", done ? "is-done" : ""].filter(Boolean).join(" "), current ? t("sp.now") : planClock(plan, r.start), calledName(r) || t("sp.stop"),
      done ? t("team.drove").replace("{m}", Math.round((r.end - r.start) / 60)) : current ? t("team.since").replace("{t}", planClock(plan, r.start)) : "", pictureOf(s, r.driver) ?? ""];
  }), "");
}

/** Vor dem Rennen: wann dein erster Stint ist, und der ganze Plan. Uhrzeiten nur, wenn der Rennstart eingetragen ist. */
function renderTurnAhead(plan, s) {
  const clock = (sec) => new Date((plan.starts + sec) * 1000).toLocaleTimeString(getLang() === "de" ? "de-DE" : "en-GB", { hour: "2-digit", minute: "2-digit" });
  const after = (sec) => { const min = Math.round(sec / 60); return `+${Math.floor(min / 60)}:${String(min % 60).padStart(2, "0")}`; };
  const when = (sec) => plan.starts != null ? clock(sec) : sec ? after(sec) : t("team.start");
  const mine = plan.rows.find((r) => r.me);
  document.getElementById("team-turn").classList.remove("is-soon");
  setText("team-turn-label", t(mine ? "team.firstStint" : "team.notInPlan"));
  setText("team-turn-in", mine ? when(mine.start) : "—");
  setText("team-turn-at", !mine ? "" : !mine.start ? t("team.youStart") : t("team.afterStart").replace("{m}", Math.round(mine.start / 60)));
  document.getElementById("team-plan").hidden = false;
  renderRows("team-plan-rows", plan.rows.slice(0, 6).map((r) => [r.me ? "is-me" : "", when(r.start), calledName(r) || t("sp.stop"), "", pictureOf(s, r.driver) ?? ""]), "");
}

function renderTeamGap(side, car) {
  setText(`team-${side}`, !car ? "—" : car.laps ? (car.laps === 1 ? t("live.laps1") : t("live.lapsN").replace("{n}", car.laps)) : `${fmtNumber(car.gap, 1)} s`);
  const moving = car && !car.laps && car.trend != null && Math.abs(car.trend) >= 0.05, closer = moving && car.trend < 0;
  const trend = moving ? el("small", { class: (side === "ahead") === closer ? "good-text" : "error-text",
    text: ` ${t(closer ? "live.gapCloser" : "live.gapAway").replace("{n}", fmtNumber(Math.abs(car.trend), 1))}` }) : null;
  document.getElementById(`team-${side}-sub`).replaceChildren(...(car ? [`#${car.number} ${car.name}`, trend].filter(Boolean) : []));
}

/** Zeilen [Klasse, links, Mitte, rechts, Profilbild vor der Mitte ("" = nur Platz dafür), ganz rechts (kann fehlen)]; neu gebaut nur, wenn sich etwas geändert hat. */
function renderRows(id, rows, empty) {
  const list = document.getElementById(id), key = JSON.stringify([getLang(), rows]);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...(rows.length ? rows.map(([cls, a, b, c, src, d]) => el("li", { class: cls }, [
    el("span", { class: "num", text: a }), el("span", { class: "num" }, [src ? avatarImg(src) : src === "" ? el("span", { class: "no-avatar" }) : null, b]), el("span", { class: "num", text: c }), d == null ? null : el("span", { class: "num", text: d })]))
    : [el("li", { class: "is-empty", text: empty })]));
}

/** Stintplan im Rennen: wer fährt, wer als Nächstes, und in wie vielen Minuten. Steht auch da, während man auf seinen Stint wartet. */
function renderStints(s) {
  const box = document.getElementById("live-stints"), plan = s.stints;
  box.hidden = !plan || !!s.waiting;  // die Warteansicht zeigt ihn selbst
  if (box.hidden) return;
  const home = document.querySelector(s.connected ? "#live-content > .live-info" : "#start-session > .live-info");
  if (home.nextElementSibling !== box) home.after(box);
  const now = plan.rows.findIndex((r) => r.state === "now");
  const minutes = plan.next_in == null ? null : Math.ceil(plan.next_in / 60);
  const swap = plan.rows[now + 1]?.swap;
  const text = minutes == null ? t("sp.last") : t(minutes < 0 ? "sp.overdue" : swap ? "sp.nextIn" : "sp.stopIn").replace("{m}", minutes);
  setText("live-stints-next", text);
  box.title = plan.name ?? "";
  box.classList.toggle("is-due", minutes != null && minutes <= 2);
  const list = document.getElementById("live-stints-rows"), rows = plan.rows.slice(now, now + 4);
  const clock = (sec) => planClock(plan, sec);
  const key = JSON.stringify([getLang(), rows.map((r) => [calledName(r), pictureOf(s, r.driver), r.me, r.state, clock(r.start)])]);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...rows.map((r) => el("li", { class: `is-${r.state}${r.me ? " is-me" : ""}` }, [
    el("span", { class: "num", text: r.state === "now" ? t("sp.now") : clock(r.start) }), " ", pictureOf(s, r.driver) ? avatarImg(pictureOf(s, r.driver)) : null, calledName(r) || t("sp.stop")])));
}

/** Ihr seid in einer Session des Events aus dem Stintplan; event fehlt bei einem älteren Server. */
function renderEvent(event) {
  document.getElementById("live-event").hidden = !event;
  if (event) setText("live-event-name", event.name || `ID ${event.id}`);
}

/** Zeile mit Sprachkanal und Personen; nur solange Discord verbunden ist. */
function renderDiscord(d) {
  const box = document.getElementById("live-discord");
  box.hidden = d?.state !== "ok";
  const key = box.hidden ? "" : `${getLang()}|${JSON.stringify(d)}`;
  if (key === live.discordKey) return;
  live.discordKey = key;
  if (box.hidden) return;
  document.getElementById("dc-channel").textContent = discordChannel(d);
  document.getElementById("dc-members").replaceChildren(...d.members.map((m) => {
    const state = m.speaking ? t("dc.speaking") : m.muted ? t("dc.muted") : "";
    const li = el("li", { class: m.speaking ? "is-speaking" : m.muted ? "is-muted" : "", title: state }, m.avatar ? avatarImg(m.avatar) : null);
    li.append(m.name);
    if (m.muted) li.insertAdjacentHTML("beforeend", '<svg class="icon" aria-hidden="true"><use href="/icons.svg#i-mic-off"></use></svg>');
    if (state) li.append(el("span", { class: "sr-only", text: ` ${state}` }));
    return li;
  }));
}
/** Im Coaching über den Ansagen: nächster Tipp, letztes Ergebnis, teuerste Kurven. Fehlt bei einem älteren Server. */
function renderCoach(c) {
  document.getElementById("live-coach").hidden = !c;
  setText("live-callouts-title", t(c ? "coach.title" : "live.callouts"));
  renderPractice(c);
  if (!c) return;
  setText("coach-corner", c.next?.corner ?? "");
  setText("coach-tip", c.next?.tip ?? t(c.ready ? "coach.none" : "coach.waiting"));
  document.getElementById("coach-next").classList.toggle("is-empty", !c.next);
  const r = c.result;
  document.getElementById("coach-result").hidden = !r;
  setText("coach-result-corner", r?.corner ?? "");
  setText("coach-result-text", r ? t(`coach.${r.word}`).replace("{s}", fmtNumber(Math.abs(r.gain), 2)) : "");
  document.getElementById("coach-result").className = r ? `is-${r.word}` : "";
  document.getElementById("coach-costly").hidden = !c.costly.length || !!c.practice;
  const key = `${getLang()}|${JSON.stringify(c.costly)}`;
  if (key === live.coachKey) return;
  live.coachKey = key;
  document.getElementById("coach-costly-list").replaceChildren(...c.costly.map((x) =>
    el("li", {}, [`${x.corner} `, el("b", { class: "num", text: `${fmtNumber(x.loss, 2)} s` })])));
}
/** Zusammenfassung nach der Fahrt: was besser wurde, wo noch Zeit liegt, wo die Runden schwanken. */
function renderDebrief(box, d) {
  box.hidden = !d;
  const key = d ? `${getLang()}|${JSON.stringify(d)}` : "";
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  if (!d) return box.replaceChildren();
  const seconds = (v) => el("b", { class: "num", text: `${fmtNumber(v, 2)} s` });
  const part = (title, rows, empty) => el("div", {}, [
    el("h3", { text: t(title) }),
    rows.length ? el("ol", {}, rows) : el("p", { class: "muted", text: t(empty) })]);
  box.replaceChildren(
    el("div", { class: "live-caption" }, [
      el("h2", { text: t("db.title") }),
      el("span", { class: "muted", text: t(d.reference ? "db.basis" : "db.basisLive").replace("{n}", d.laps).replace("{time}", fmtTime(d.reference?.lap_time)) })]),
    el("div", { class: "debrief-parts" }, [
      part("db.better", d.better.map((x) => el("li", { class: "is-better" }, [`${x.corner} `, seconds(x.gain)])), d.trend ? "db.noneBetter" : "db.tooFew"),
      part("db.work", d.work.map((x) => el("li", {}, [`${x.corner} `, seconds(x.loss), x.tip && el("span", { class: "muted", text: ` ${x.tip}` })].filter(Boolean))), "db.noneWork"),
      part("db.spread", d.spread.map((x) => el("li", {}, [`${x.corner} `, seconds(x.seconds)])), "db.noneSpread")]));
}
/** Auswahl der Kurve zum Üben und der Rückstand je Durchfahrt; beides fehlt bei einem älteren Server. */
function renderPractice(c) {
  const select = document.getElementById("coach-practice"), corners = c?.corners ?? [], gaps = c?.practice?.gaps ?? [];
  select.hidden = !corners.length;
  document.getElementById("coach-passes").hidden = !gaps.length;
  setText("coach-passes-list", `${gaps.map((g) => fmtNumber(g, 2)).join(" · ")} s`);
  const key = `${getLang()}|${JSON.stringify(corners)}`;
  if (key !== live.practiceKey) {
    live.practiceKey = key;
    select.replaceChildren(el("option", { value: "", text: t("coach.all") }), ...corners.map((x) => el("option", { value: String(x.at), text: x.corner })));
  }
  if (document.activeElement !== select) select.value = String(c?.practice?.at ?? "");
}
document.getElementById("coach-practice").addEventListener("change", async (e) => {
  const select = e.target, box = document.getElementById("live-ask-text");
  try {
    await sendJSON("/api/practise", "POST", { at: select.value ? Number(select.value) : null });
    box.hidden = true;
  } catch (err) {
    box.hidden = false;
    box.textContent = String(err.message || err);
  }
  select.blur(); // ab jetzt zeigt sie wieder, was der Server meldet
});
/** Stärke und Clipping aus MAIRA; fehlt bei einem älteren Server. */
function renderMaira(m) {
  document.getElementById("live-maira").hidden = !m;
  if (!m) return;
  setText("mr-strength", t("mr.strength").replace("{n}", m.strength));
  setText("mr-clipping", t("mr.clipping").replace("{n}", m.clipping_pct));
  document.getElementById("mr-clipping").classList.toggle("is-on", m.clipping);
}
/** Profilbild eines Freundes oder das eigene; der Name steht immer daneben. */
function avatarImg(src) { return el("img", { class: "dc-avatar", src, alt: "", width: 24, height: 24, onerror: (e) => { e.target.hidden = true; } }); }
function discordChannel(d) { return !d.in_channel ? t("dc.none") : d.channel || t("dc.call"); }

function renderLive() {
  const s = live.last;
  if (!s) return;
  document.getElementById("live-unavailable").hidden = s.available;
  const waiting = document.getElementById("live-waiting"), wasHidden = waiting.hidden;
  waiting.hidden = !s.available || s.connected || !!s.waiting;
  if (wasHidden && !waiting.hidden) loadIracing();
  renderClock();
  document.getElementById("live-content").hidden = !(s.available && s.connected) || !!s.waiting;
  const demo = s.demo || { available: false, running: false };
  document.getElementById("demo-running").textContent = t(demo.recorded ? "demo.runningRecorded" : "demo.running")
    + (demo.scenario && demo.scenario !== "race" ? ` ${t("demo.scenario")}: ${t(`demo.sc_${demo.scenario}`)}` : "");
  document.getElementById("demo-banner").hidden = !demo.running;
  renderWeather(s.connected ? s.weather : null);
  renderStartSession(s);
  renderTeam(s);
  const inSession = s.connected || beforeDriving(s) || !!s.waiting;
  renderPresetWarning(inSession ? s.asetek : null);
  renderEvent(inSession ? s.event : null);
  renderDiscord(s.available && (inSession || s.discord?.in_channel) ? s.discord : null);  // vor der Session nur, wer im Kanal ist
  renderStints(s);
  const driving = s.connected && !s.waiting;  // beim Warten sind die Warnungen fürs Auto veraltet
  renderMaira(driving ? s.maira : null);
  renderTeamLink(s.available && !driving ? s.team_link : null);
  const messages = s.connected || s.waiting ? [] : s.team_messages ?? [];  // in der Session stehen sie bei den letzten Ansagen
  document.getElementById("live-messages").hidden = !messages.length;
  renderCallouts("live-messages", messages);
  renderAlerts((driving || s.alert_test) && s.alerts || [], driving && s.alert_slot);
  if (s.connected !== live.wasConnected) { live.wasConnected = s.connected; loadIracing(); }
  renderStage();
  if (!s.available || !driving) return;

  document.getElementById("live-session").textContent = [s.track, s.car].filter(Boolean).join(", ");
  const remain = sessionRemain(s);
  document.getElementById("live-remain-row").hidden = !remain || !!s.start;  // vor dem Start wäre es die Restzeit der Aufstellung
  if (s.start?.seconds !== live.start?.seconds) live.startAt = Date.now();
  live.start = s.start;
  renderStart();
  setText("live-remain-label", remain?.[0] ?? "");
  setText("live-remain", remain?.[1] ?? "");
  const link = document.getElementById("live-open-analysis");
  link.hidden = !s.session_id;
  if (s.session_id) link.href = `#analysis/${s.session_id}`;

  renderStrip(s);
  renderSectors(s);
  renderFast();
  const ref = s.reference, differs = ref?.differs || {};
  const now = [["temp", "°C"], ["fuel", "l"]].filter(([k]) => k in differs).map(([k, unit]) => `${differs[k] > 0 ? "+" : "−"}${Math.abs(differs[k])} ${unit}`);
  // Ist die eigene Bestzeit schon die Referenz, wäre es zweimal dieselbe Zahl
  document.getElementById("live-delta-best-row").hidden = !ref || ref.source === "own" || !("delta_best" in s);
  document.getElementById("live-reference").classList.toggle("is-ref", !!ref && ref.source !== "own");
  document.getElementById("live-reference").textContent = !ref ? ""
    : ref.source === "garage61" ? `${t("live.refG61")} · ${ref.driver || ""} · ${fmtTime(ref.lap_time)}`
    : ref.source === "rival" ? `${t("live.refRival")} · ${ref.driver || ""} · ${fmtTime(ref.lap_time)}`
    : ref.source === "alltime" ? `${t("live.refAlltime")} · ${fmtTime(ref.lap_time)}`
    : `${t("live.refOwn")} · ${fmtTime(ref.lap_time)}`;
  const refNow = document.getElementById("live-ref-now");
  refNow.hidden = !now.length;
  refNow.textContent = `${t("live.refNow")} ${now.join(", ")}`;
  refNow.title = t("live.refNowTip");
  document.getElementById("live-last").textContent = fmtTime(s.last_lap);
  document.getElementById("live-best").textContent = fmtTime(s.best_lap);
  const alltime = s.alltime_best;
  document.getElementById("live-alltime-row").hidden = !alltime;
  if (alltime) {
    document.getElementById("live-alltime").textContent = fmtTime(alltime.lap_time);
    document.getElementById("live-alltime-sub").textContent = alltime.new ? `★ ${t("live.alltimeNew")}`
      : alltime.started ? new Date(alltime.started).toLocaleDateString(getLang()) : "";
  }

  renderGaps(s.gaps);
  renderTraffic(s.traffic);
  renderPit(s.pit, s.stop);
  renderLiveRefs(s);
  document.getElementById("live-refs").classList.toggle("is-first", s.mode !== "race");  // im Rennen zählen die Gegner
  document.getElementById("live-briefing").hidden = !s.briefing_text;
  setText("live-briefing-text", s.briefing_text || "");
  renderIncidents(s);
  renderFuel(s.fuel);

  const callouts = s.callouts || [];
  document.getElementById("live-no-callouts").hidden = callouts.length > 0 || !!s.coach;
  renderCoach(s.coach);
  renderDebrief(document.getElementById("live-debrief"), s.debrief);
  renderCallouts("live-callouts", callouts);

  // Bis zur ersten Rundenzeit wäre die Tabelle leer: solange stehen dort die Bestzeiten
  const bests = s.laps.some((l) => l.lap_time != null) ? [] : bestTimes(s);
  const key = `${getLang()}|${s.laps.length}|${s.sector_cuts}|${JSON.stringify(bests)}`;
  if (key !== live.lapsKey) {
    live.lapsKey = key;
    setText("live-laps-title", t(bests.length ? "best.title" : "analysis.laps"));
    if (bests.length) renderBestTimes(document.getElementById("live-laps"), bests);
    else renderLapTable(document.getElementById("live-laps"), s);
  }
}

// Vergleichsdaten zur aktuellen Strecke: importierte Runden und eigene Bestzeit aus früheren Sessions
async function loadLiveRefs(session) {
  const data = await getJSON(`/api/imports?session=${encodeURIComponent(session)}`).catch(() => null);
  if (live.refsSession !== session) return;
  live.refs = data;
  live.refsKey = null;
  renderLive();
}

function renderLiveRefs(s) {
  const card = document.getElementById("live-refs");
  const session = s.session_id || null;
  if (session !== live.refsSession) {
    live.refsSession = session;
    live.refs = null;
    document.getElementById("live-imp-status").hidden = true;
    if (session) loadLiveRefs(session);
  }
  card.hidden = !session || !live.refs;
  if (card.hidden) return;
  const status = s.reference_status || {};
  // Gerade gewählt und noch nicht geladen: schon markieren, damit der Klick sofort sichtbar ist
  const current = status.state !== "ok" ? null : status.source === "alltime" ? "alltime" : status.lap_id;
  const waited = Date.now() - live.refSince;
  if (current === live.refChosen || waited > 15000 || (status.state === "error" && waited > 1500)) live.refChosen = null;
  const loading = live.refChosen != null;
  const active = loading ? live.refChosen : current;
  const key = `${getLang()}|${session}|${active}|${loading}|${s.mode}|${s.best_lap}`;
  if (key === live.refsKey) return;
  live.refsKey = key;
  const pb = live.refs.personal_best;
  const rows = live.refs.laps.map((lap) => ({
    id: lap.id, lap, name: lap.driver, sub: lap.file_car, time: lap.lap_time,
    settings: { reference: "garage61", lap_id: lap.id, lap_time: lap.lap_time, lap_driver: lap.driver || "",
      lap_car: 0, lap_track: 0 },
  }));
  if (pb) rows.push({ id: "alltime", name: t("live.refsOwn"), sub: pb.started?.slice(0, 10), time: pb.lap_time,
    settings: { reference: "alltime" } });
  rows.sort((a, b) => a.time - b.time);
  document.getElementById("live-refs-title").textContent = t("live.refs").replace("{track}", s.track ?? "");
  document.getElementById("live-refs-hint").textContent =
    t(!rows.length ? "live.refsNone" : s.mode === "race" ? "live.refsRace" : s.mode === "training" || s.mode === "qualifying" ? "live.refsTraining" : "live.refsHint");
  document.getElementById("live-refs-laps").replaceChildren(...(rows.length ? [el("div", { class: "table-wrap" }, [el("table", {}, [
    el("thead", {}, el("tr", {}, [el("th", { text: t("g61.driver") }), el("th", { text: t("table.time") }),
      el("th", { text: t("live.refsGap") }), el("th")])),
    el("tbody", {}, rows.map((r) => el("tr", { class: active === r.id ? "row-ref" : "" }, [
      el("td", {}, [r.name || "—", r.sub ? el("div", { class: "muted small", text: r.sub }) : null]),
      el("td", { class: "time", text: fmtTime(r.time) }),
      el("td", { class: "time", text: s.best_lap ? fmtDelta(s.best_lap - r.time) : "—" }),
      el("td", {}, el("div", { class: "row-actions" }, [active === r.id ? refBadge(loading)
        : el("button", { type: "button", class: "btn btn-small", text: t("g61.useLive"), onclick: () => chooseLiveRef(r.settings, r.id) }),
        r.lap ? deleteButton(r.lap, "live-imp-status") : el("span", { class: "btn-delete-gap" })])),
    ]))),
  ])])] : []));
}

// Andere Fahrer der Session. Runden und Auswahl bleiben im Speicher der App, bis man sie speichert.
const rivals = { timer: null, rows: [], error: "" };

function renderCallouts(id, callouts) {
  const list = document.getElementById(id), key = `${getLang()}|${callouts.length}|${callouts[0]?.time ?? ""}`;
  if (key === list.dataset.key) return;
  list.dataset.key = key;
  list.replaceChildren(...callouts.map((c) => el("li", { class: c.text.length > 140 ? "is-long" : "" }, [
    el("span", { class: "callout-time num", text: new Date(c.time * 1000).toLocaleTimeString(getLang(), { hour12: false }) }),
    el("span", { class: "callout-text", text: c.text }),
  ])));
}

async function loadRivals() {
  clearTimeout(rivals.timer);
  if (!live.active || document.hidden) return;
  if (live.last?.connected || beforeDriving(live.last)) {
    // ein älterer Server kennt die Liste nicht: dann bleibt sie verborgen
    rivals.rows = (await getJSON("/api/rivals").catch(() => ({ drivers: [] }))).drivers;
    if (live.last?.connected) renderRivals(); else renderStartDrivers();
  }
  clearTimeout(rivals.timer);
  rivals.timer = setTimeout(loadRivals, 3000);
}

/** Name mit Auto und iRating; davor das Zeichen für Freunde oder der Knopf, der den Fahrer dazu macht. */
function driverCell(r) {
  return [
    // nur wenn der Server die Freundesliste kennt und der Fahrer noch nicht darin steht
    r.friend === null ? el("button", { type: "button", class: "friend-add", title: t("fr.remember"), "aria-label": `${t("fr.remember")}: ${r.name}`,
      onclick: () => rivalAction("friend", r.idx) }, friendIcon()) : r.friend ? friendIcon() : null,
    r.me ? `${r.name} (${t("rivals.me")})` : r.name,
    el("div", { class: "muted small", text: [r.friend ? t(`fr.is_${r.friend}`) : null, r.nickname, r.car, r.irating ? `iR ${r.irating}` : null].filter(Boolean).join(" · ") })];
}

function renderRivals() {
  const s = live.last || {};
  document.getElementById("live-rivals").hidden = !rivals.rows.some((r) => !r.me);
  const status = document.getElementById("live-rivals-status");
  status.hidden = !rivals.error;
  status.textContent = rivals.error;
  const filter = document.getElementById("live-rivals-filter").value;
  const rows = rivals.rows.filter((r) => r.me || filter === "all"
    || (r.best != null && (filter === "car" ? r.same_car : r.same_class)));  // ohne Zeit nur unter „Alle“
  const mine = rivals.rows.find((r) => r.me)?.best ?? s.best_lap;
  const ref = s.reference_status || {};
  const active = ref.state === "ok" && ref.source === "rival" ? ref.lap_id : null;
  const key = JSON.stringify([getLang(), active, mine, rows]);
  if (key === rivals.key) return;  // sonst verlöre ein Knopf alle 3 s den Fokus
  rivals.key = key;
  const button = (label, onclick) => el("button", { type: "button", class: "btn btn-small", text: label, onclick });
  document.getElementById("live-rivals-table").replaceChildren(el("div", { class: "table-wrap" }, [el("table", {}, [
    el("thead", {}, el("tr", {}, [el("th", { text: t("g61.driver") }), el("th", { text: t("rivals.best") }),
      el("th", { text: t("live.refsGap") }), el("th", { text: t("rivals.last") }), el("th", { text: t("rivals.recorded") }), el("th")])),
    el("tbody", {}, rows.map((r) => el("tr", { class: active === `rival-${r.idx}` ? "row-ref" : r.me ? "row-me" : "" }, [
      el("td", {}, driverCell(r)),
      el("td", { class: "time", text: fmtTime(r.best) }),
      el("td", { class: "time", text: r.me || !mine || !r.best ? "—" : fmtDelta(mine - r.best) }),
      el("td", { class: "time", text: fmtTime(r.last) }),
      el("td", { class: "time", text: r.me ? "" : fmtTime(r.recorded) }),
      el("td", {}, r.recorded == null ? [] : el("div", { class: "row-actions" }, [
        active === `rival-${r.idx}` ? refBadge() : null,
        active === `rival-${r.idx}` ? button(t("rivals.stop"), () => rivalAction("reference", null))
          : button(t("g61.useLive"), () => rivalAction("reference", r.idx)),
        r.saved_id ? el("span", { class: "muted small", text: t("rivals.saved") })
          : button(t("rivals.save"), () => rivalAction("save", r.idx)),
      ])),
    ]))),
  ])]));
}

function friendIcon() {
  const box = el("span", { class: "friend-icon" });
  box.innerHTML = '<svg class="icon" aria-hidden="true"><use href="/icons.svg#i-friends"></use></svg>';
  return box;
}

async function rivalAction(action, idx) {
  try {
    await sendJSON(`/api/rivals/${action}`, "POST", { idx });
    rivals.error = "";
    if (action === "save" && live.refsSession) loadLiveRefs(live.refsSession);
  } catch (err) {
    rivals.error = String(err.message || err);
  }
  loadRivals();
}

document.getElementById("live-rivals-filter").addEventListener("change", renderRivals);

async function chooseLiveRef(garage61, id) {
  const status = document.getElementById("live-imp-status");
  live.refChosen = id;
  live.refSince = Date.now();
  if (live.last) renderLiveRefs(live.last);
  try {
    // Dieselbe Runde kann schon eingestellt sein; dann ändert erst das Beenden etwas
    if (live.last?.reference_status?.source === "rival") await sendJSON("/api/rivals/reference", "POST", { idx: null });
    await sendJSON("/api/settings", "PUT", { garage61 });
    status.hidden = true;
  } catch (err) {
    live.refChosen = null;
    status.className = "notice notice-error";
    status.textContent = String(err.message || err);
    status.hidden = false;
  }
  if (live.last) renderLiveRefs(live.last);
}

document.getElementById("live-imp-pick").addEventListener("click", () => document.getElementById("live-imp-file").click());
document.getElementById("live-imp-file").addEventListener("change", async (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  const session = live.refsSession;
  if (files.length && session) await runImport(files, session, "", document.getElementById("live-imp-status"),
    document.getElementById("live-imp-pick"), () => loadLiveRefs(session));
});

function startLive() {
  live.refsSession = null;  // beim Zurückkehren neu laden (in der Analyse importiert oder gelöscht)
  live.active = true;
  openStream();
  loadRivals();
}
function stopLive() {
  live.active = false;
  closeStream();
}

function openStream() {
  if (live.stream || document.hidden) return;
  clearTimeout(live.timer);
  const stream = live.stream = new EventSource("/api/live/stream");
  live.heard = Date.now();
  stream.addEventListener("state", (e) => {
    live.heard = Date.now();
    setAppDown(false);
    showLive(JSON.parse(e.data));
  });
  stream.addEventListener("ping", () => { live.heard = Date.now(); });
  stream.addEventListener("fast", (e) => {
    live.heard = Date.now();
    if (!live.last?.connected) return;
    Object.assign(live.last, JSON.parse(e.data));
    live.frame ||= requestAnimationFrame(renderFast);
  });
  stream.addEventListener("error", () => { if (live.stream === stream) dropStream(); });
}
async function dropStream() {
  closeStream();
  await pollLive();  // zeigt auch, ob der Server überhaupt noch da ist
  clearTimeout(live.timer);
  if (live.active) live.timer = setTimeout(openStream, appDown ? 1000 : 250);
}
function closeStream() {
  renderOnAir(false);
  live.stream?.close();
  live.stream = null;
  clearTimeout(live.timer);
}
// Im Hintergrund nichts übertragen
document.addEventListener("visibilitychange", () => {
  if (document.hidden) closeStream();
  else if (live.active) { openStream(); loadRivals(); }
});

// ---------- Einstellungen -------------------------------------------------------------

const settingsUI = { data: null, voices: null, loaded: false };
const form = document.getElementById("settings-form");

const OPTION_SECTIONS = ["spotter", "flags", "damage", "progress", "briefing", "start"];

function field(name) { return form.elements.namedItem(name); }

const settingsTabs = [...document.querySelectorAll("[data-settings-tab]")];
const tabName = (tab) => tab.dataset.settingsTab;
const TEAM_PAGES = ["members", "stints", "connection"];  // gelten für das oben gewählte Team
const SERVICE_PAGES = ["iracing", "garage61", "discord", "asetek", "maira", "setups"];

function selectTab(tabs, tab) {
  for (const x of tabs) {
    x.setAttribute("aria-selected", x === tab);
    x.tabIndex = x === tab ? 0 : -1;
    document.getElementById(x.getAttribute("aria-controls")).hidden = x !== tab;
  }
}
const selectedTab = (tabs) => tabs.find((x) => x.getAttribute("aria-selected") === "true");

const MOVED_TABS = { reference: "garage61", alerts: "dashboard", voice: "profile", developer: "about", callouts: "kinds", team: "members", integrations: "iracing" };  // alte Adressen

function showPageTitle() {
  const tab = selectedTab(settingsTabs);
  if (tab) setText("set-title", tab.textContent.trim());
}
/** Seite zeigen; ohne gültigen Namen bleibt die bisherige. Die Adresse ändert sich ohne hashchange, sonst würden die Einstellungen neu geladen. */
function showSettingsTab(wanted, focus = false) {
  const usable = settingsTabs.filter((tab) => !tab.hidden), find = (x) => usable.find((tab) => tabName(tab) === x);
  const tab = find(MOVED_TABS[wanted] ?? wanted) || usable.find((x) => x === selectedTab(settingsTabs)) || usable[0], name = tabName(tab);
  selectTab(settingsTabs, tab);
  showPageTitle();
  for (const tip of document.querySelectorAll("[data-page-tip]")) tip.hidden = tip.dataset.pageTip !== name;
  document.getElementById("team-top").hidden = !TEAM_PAGES.includes(name);
  if (TEAM_PAGES.includes(name)) showTeam();
  if (location.hash.startsWith("#settings")) history.replaceState(null, "", `#settings/${name}`);
  if (SERVICE_PAGES.includes(name)) loadIracing();
  if (name === "buttons") pollTalk(true);
  if (name === "about") loadAbout();
  tab.scrollIntoView({ block: "nearest", inline: "nearest" });  // am Handy ist das Menü eine Zeile zum Wischen
  if (focus) tab.focus();
}
for (const tab of settingsTabs) {
  tab.addEventListener("click", () => showSettingsTab(tabName(tab)));
  tab.addEventListener("keydown", (e) => {
    const usable = settingsTabs.filter((x) => !x.hidden), i = usable.indexOf(tab), before = i - 1 + usable.length;
    const next = { ArrowDown: i + 1, ArrowRight: i + 1, ArrowUp: before, ArrowLeft: before, Home: 0, End: usable.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    showSettingsTab(tabName(usable[next % usable.length]), true);
  });
}

/** Esc: erst schließen oder abbrechen, was offen ist, sonst in den Einstellungen wie „Zurück“. */
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.repeat || e.isComposing) return;
  const tip = document.activeElement.closest?.(".tip");
  if (tip) tip.firstElementChild.blur();
  else if (keyUI.learning) sendJSON("/api/button/learn", "POST", { cancel: true }).catch(() => {});
  else if (location.hash.startsWith("#settings") && !document.querySelector("dialog[open]")
    && !(CSS.supports("selector(:open)") && document.querySelector("select:open"))) document.getElementById("settings-back").click();
});

async function loadSettings(tab) {
  let data;
  await saveNow();  // eine Änderung von eben soll nicht wieder verschwinden
  try {
    data = await getJSON("/api/settings");
  } catch {
    document.getElementById("set-unavailable").hidden = false;
    form.hidden = true;
    return;
  }
  if (!settingsUI.voices) settingsUI.voices = await getJSON("/api/voices").catch(() => []);
  settingsUI.data = data;
  settingsUI.loaded = true;
  if (data.settings.garage61.token_set && !settingsUI.teams) {
    const st = await getJSON("/api/garage61/status").catch(() => null);
    if (st?.ok) settingsUI.teams = st.teams || [];
  }
  document.getElementById("set-unavailable").hidden = true;
  await saveNow();  // während des Ladens umgestellt
  form.hidden = false;
  fillSettings();
  showSettingsTab(tab);
}

// Urheber und Lizenzen
const aboutBox = document.getElementById("about-box");

async function loadAbout() {
  const data = settingsUI.about ??= await getJSON("/api/about").catch(() => null);
  if (!data) return;  // älterer Server
  document.getElementById("about-name").textContent = `${data.name} ${data.version}`;
  document.getElementById("about-copyright").textContent = data.copyright;
  const own = document.getElementById("about-own");
  own.textContent = data.license;
  own.onclick = () => showLicense({ ...data, holder: data.copyright });
  for (const [id, optional] of [["about-parts", false], ["about-optional", true]]) {
    document.getElementById(id).replaceChildren(...data.parts.filter((p) => p.optional === optional).map((p) => el("li", {}, [
      el("button", { type: "button", class: "link", text: `${p.name} ${p.version}`.trim(), onclick: () => showLicense({ ...p, holder: `© ${p.holder}` }) }),
      el("span", { class: "small", text: p.license }),
      el("span", { class: "small muted", text: `© ${p.holder}`, title: p.holder }),
    ])));
  }
}

async function showLicense(part) {
  document.getElementById("about-title").textContent = `${part.name}: ${part.license}`;
  document.getElementById("about-holder").textContent = part.holder;
  const link = document.getElementById("about-link"), text = document.getElementById("about-text");
  link.href = link.textContent = part.url;
  text.textContent = "";
  aboutBox.showModal();
  const { text: found } = await getJSON(`/api/about/license?part=${encodeURIComponent(part.name)}`).catch(() => ({ text: "" }));
  if (link.textContent === part.url) text.textContent = found || t("about.noText");
  text.scrollTop = 0;
}
document.getElementById("about-close").addEventListener("click", () => aboutBox.close());

function fillVoiceOptions(current) {
  const sel = document.getElementById("set-voice-name");
  const lang = field("voice.lang").value;
  const voices = (settingsUI.voices || []).filter((v) => !v.culture || v.culture.toLowerCase().startsWith(lang));
  sel.replaceChildren(
    el("option", { value: "", text: t("set.voiceAuto") }),
    ...voices.map((v) => el("option", { value: v.name, text: v.label || `${v.name} (${v.culture})` })),
  );
  if (current && !voices.some((v) => v.name === current)) sel.append(el("option", { value: current, text: current }));
  sel.value = current || "";
}

// Natürliche Stimme auf Klick installieren; gefragt wird nur, solange die Karte offen ist und eine Stimme fehlt oder gerade kommt
const piper = { status: null, missing: false, lang: "", done: "" };

async function loadPiper() {
  if (piper.asking || piper.missing || !panelShown("set-voice")) return;
  const lang = field("voice.lang").value;
  if (piper.status && piper.lang === lang && !piper.status.step && piper.status.voices[lang].installed) return;
  piper.asking = true;
  try {
    await takePiper(await getJSON("/api/piper"));
  } catch {
    piper.missing = !piper.status;  // älterer Server ohne diese Adresse
  } finally {
    piper.asking = false;
  }
}
setInterval(loadPiper, 1000);

async function takePiper(status) {
  const before = piper.status;
  piper.status = status;
  piper.lang = field("voice.lang").value;
  if (before?.step && !status.step && !status.error) {
    settingsUI.voices = await getJSON("/api/voices").catch(() => settingsUI.voices);
    piper.done = piper.wanted;
    fillVoiceOptions(document.getElementById("set-voice-name").value);
  }
  renderPiper();
}

function renderPiper() {
  const s = piper.status, lang = field("voice.lang").value, voice = s?.voices[lang];
  if (!voice) return;
  document.getElementById("voice-install").hidden = voice.installed && !s.step;
  const button = document.getElementById("voice-install-start"), progress = document.getElementById("voice-install-progress");
  button.textContent = t("set.piperInstall").replace("{name}", voice.label).replace("{mb}", voice.size_mb);
  button.disabled = Boolean(s.step || s.obstacle);
  progress.hidden = !s.step;
  if (s.progress == null) progress.removeAttribute("value");  // ohne Wert läuft der Balken nur hin und her
  else progress.value = s.progress;
  const text = s.step ? t(`set.piper_${s.step}`) : s.error ? t("set.piperError").replace("{e}", () => s.error)
    : voice.installed ? (piper.done === lang ? t("set.piperDone") : "") : s.obstacle ? t(`set.piperNo_${s.obstacle}`) : "";
  setText("voice-install-state", text);
  document.getElementById("voice-install-state").hidden = !text;
}
document.getElementById("voice-install-start").addEventListener("click", async () => {
  const lang = piper.wanted = field("voice.lang").value;
  piper.done = "";
  try {
    await takePiper(await sendJSON("/api/piper", "POST", { lang }));
  } catch (err) {
    showError(err);
  }
});
field("voice.lang").addEventListener("change", () => { renderPiper(); loadPiper(); });

function fillSettings() {
  const { settings: st, live: isLive, path, voice_test: canTest } = settingsUI.data, kept = openFields();
  document.getElementById("set-offline").hidden = isLive;
  loadDemoTracks();
  field("voice.enabled").checked = st.voice.enabled;
  field("voice.lang").value = st.voice.lang;
  fillVoiceOptions(st.voice.name);
  field("voice.rate").value = st.voice.rate;
  field("voice.volume").value = st.voice.volume;
  field("voice.engineer_name").value = st.voice.engineer_name ?? "";
  field("voice.engineer_name").closest("label").hidden = !("engineer_name" in st.voice);
  field("voice.driver").value = st.voice.driver || "";
  document.getElementById("set-profile").querySelectorAll("[name^=profile]").forEach((input) => { input.disabled = !st.profile; });
  field("profile.name").value = st.profile?.name || "";
  field("profile.iracing_id").value = st.profile?.iracing_id || "";
  showProfile();
  field("voice.varied").checked = st.voice.varied !== false;
  field("voice.radio").checked = !!st.voice.radio;
  for (const [mode, kinds] of Object.entries(calloutsOf(st)))
    form.querySelectorAll(`input[name="callouts.${mode}"]`).forEach((cb) => { cb.checked = (kinds || []).includes(cb.value); });
  for (const [key, value] of Object.entries(st.alerts ?? {})) {
    const boxes = [...form.querySelectorAll(`input[name="alerts.${key}"][type=checkbox]`)];
    if (Array.isArray(value)) for (const cb of boxes) cb.checked = value.includes(cb.value);
    else if (typeof value === "boolean") {  // älterer Server: ein Schalter je Meldung, er steht in der Spalte Rennen
      for (const cb of form.querySelectorAll(`.alert-table input[value="${key}"]`)) { cb.checked = value; cb.disabled = cb.name !== "alerts.race"; }
    } else field(`alerts.${key}`).value = value;
  }
  fillDisplay();
  document.getElementById("set-talk").hidden = !st.listen;  // ältere Anwendung
  field("listen.enabled").checked = !!st.listen?.enabled;
  field("listen.tones").checked = !!st.listen?.tones;
  field("listen.tones").parentElement.hidden = st.listen?.tones === undefined;  // älterer Server
  field("listen.mute_discord").checked = !!st.listen?.mute_discord;
  document.getElementById("talk-mute").hidden = st.listen?.mute_discord === undefined;  // älterer Server
  if (st.listen && field("listen.microphone").options.length) field("listen.microphone").value = st.listen.microphone;
  for (const section of OPTION_SECTIONS) {
    for (const [key, value] of Object.entries(st[section] ?? {})) {
      const input = field(`${section}.${key}`);
      if (input.type === "checkbox") input.checked = value; else input.value = Array.isArray(value) ? value.join(", ") : value;
    }
  }
  document.getElementById("set-briefing").hidden = !st.briefing;  // älterer Server
  document.getElementById("set-start").hidden = !st.start;  // älterer Server
  field("engineer.contact_comments").value = st.engineer.contact_comments ?? "dry";
  field("engineer.contact_texts").value = (st.engineer.contact_texts ?? []).join("\n");
  field("engineer.traffic_gap").value = st.engineer.traffic_gap ?? 3;
  field("engineer.penalty_at").value = st.engineer.penalty_at ?? 0;
  field("engineer.penalty_every").value = st.engineer.penalty_every ?? 0;
  field("engineer.penalty_kind").value = st.engineer.penalty_kind ?? "drive_through";
  field("engineer.min_corner_loss").value = st.engineer.min_corner_loss;
  field("engineer.corner_timing").value = st.engineer.corner_timing;
  field("engineer.corner_tips").value = st.engineer.corner_tips;
  field("engineer.brake_cue").value = st.engineer.brake_cue ?? "voice";
  field("engineer.brake_lead").value = st.engineer.brake_lead ?? 0.3;
  field("engineer.brake_feedback").checked = st.engineer.brake_feedback !== false;
  field("engineer.gear_feedback").checked = !!st.engineer.gear_feedback;
  field("engineer.gear_feedback").disabled = !("gear_feedback" in st.engineer);  // älterer Server
  field("engineer.straight_feedback").checked = !!st.engineer.straight_feedback;
  field("engineer.straight_min_diff").value = st.engineer.straight_min_diff ?? 3;
  for (const key of ["straight_feedback", "straight_min_diff"]) field(`engineer.${key}`).disabled = !(key in st.engineer);
  field("engineer.debrief").checked = !!st.engineer.debrief;
  field("engineer.debrief").disabled = !("debrief" in st.engineer);
  field("engineer.corner_names").checked = !!st.engineer.corner_names;
  field("engineer.pit_orders").checked = !!st.engineer.pit_orders;
  field("engineer.pit_orders").disabled = !("pit_orders" in st.engineer);
  field("engineer.corner_names").disabled = !("corner_names" in st.engineer);
  document.getElementById("set-tab-buttons").hidden = !settingsUI.data.buttons;
  renderButtons();
  document.getElementById("set-ask-hint").textContent = buttonHint();
  const token = field("garage61.token");
  token.value = "";
  token.placeholder = st.garage61.token_set ? `${t("set.g61TokenSet")} ${st.garage61.token_hint}` : t("set.g61TokenNew");
  document.getElementById("set-g61-clear").hidden = !st.garage61.token_set;
  field("garage61.reference").value = st.garage61.reference;
  field("garage61.drivers").value = st.garage61.drivers;
  field("garage61.fair").checked = !!st.garage61.fair;
  field("garage61.fair").disabled = !("fair" in st.garage61);  // ein älterer Server kennt es nicht
  fillTeams(st.garage61.team);
  const lapBox = document.getElementById("set-g61-lap");
  lapBox.hidden = !st.garage61.lap_id;
  document.getElementById("set-g61-lap-text").textContent = st.garage61.lap_id
    ? `${st.garage61.lap_driver || "?"} · ${fmtTime(st.garage61.lap_time)}` : "";
  const testBtn = document.getElementById("set-voice-test");
  testBtn.disabled = !canTest;
  testBtn.title = canTest ? "" : t("set.voiceTestNA");
  document.getElementById("set-contact-play").disabled = !canTest;
  for (const b of form.querySelectorAll("[data-callout]")) { b.disabled = !canTest; b.title = t(canTest ? "set.testCallout" : "set.voiceTestNA"); }
  for (const input of document.querySelectorAll("input[value=friends]")) input.disabled = !friendCallouts();
  for (const input of document.querySelectorAll("input[value=rejoin]")) input.disabled = !(calloutsVersion() >= 8);
  for (const input of document.querySelectorAll("input[value=start], [data-callout=start]")) input.disabled = !settingsUI.data.callout_kinds?.includes("start");
  const knowsEnd = !!settingsUI.data.callout_kinds?.includes("session");  // ein älterer Server würde die Auswahl ablehnen
  for (const input of document.querySelectorAll("input[value=session], [data-callout=session]")) input.disabled = !knowsEnd;
  if (!settingsUI.data.callout_kinds?.includes("setup")) for (const input of document.querySelectorAll("input[value=setup], [data-callout=setup]")) input.disabled = true;  // ebenso
  if (!calloutsOf(st).qualifying) for (const input of form.querySelectorAll('input[name="callouts.qualifying"]')) input.disabled = true;  // älterer Server
  const perMode = st.asetek && !("announce" in st.asetek);  // bei einem älteren Server gilt noch ein Schalter für alle Modi
  for (const input of document.querySelectorAll("input[value=asetek]")) input.disabled = !perMode;
  if (!perMode) document.querySelector("[data-callout=asetek]").disabled = true;
  fillMasters(st.engineer.muted);
  const dc = st.discord;  // ein älterer Server kennt es noch nicht
  for (const input of document.querySelectorAll("#set-panel-discord :is(input, button), input[value=discord]")) input.disabled = !dc;
  field("discord.enabled").checked = !!dc?.enabled;
  field("discord.display").checked = dc?.display !== false;
  field("discord.client_id").value = dc?.client_id ?? "";
  field("discord.client_secret").value = "";
  field("discord.client_secret").placeholder = dc?.client_secret_set ? `${t("dc.secretSet")} ${dc.client_secret_hint}` : "";
  document.getElementById("dc-clear").hidden = !dc?.client_id && !dc?.client_secret_set;
  loadDiscord();
  const team = st.team;  // fehlt bei einem älteren Server
  for (const input of document.querySelectorAll("#set-panel-connection :is(input, button.btn)")) input.disabled = !team;
  field("team.enabled").checked = !!team?.enabled;
  for (const key of ["host", "user"]) field(`team.${key}`).value = team?.[key] ?? "";
  field("team.port").value = team?.port ?? 8883;
  field("team.password").value = "";
  field("team.password").placeholder = team?.password_set ? t("dc.secretSet") : "";
  document.getElementById("tl-clear").hidden = !team?.host && !team?.password_set;
  loadTeamLink();
  loadTeams(st);
  fillFriends(st.friends);
  fillAsetek(st.asetek);
  field("maira.enabled").disabled = !st.maira;  // älterer Server
  field("maira.enabled").checked = !!st.maira?.enabled;
  loadMaira();
  fillSetupSync(st.setups);
  viewTeam(viewed);
  for (const input of document.querySelectorAll("input[value=stints], [data-callout=stints]")) if (!st.stints) input.disabled = true;
  field("app.developer").checked = !!st.app.developer;
  field("app.update_check").checked = !!st.app.update_check;
  field("app.update_voice").checked = !!st.app.update_voice;
  field("app.update_voice").closest("label").hidden = !("update_voice" in st.app);
  updateVoiceUsable();
  document.getElementById("set-tab-data").hidden = !("storage_gb" in st.app);
  field("app.storage_gb").value = st.app.storage_gb ?? 0;
  for (const key of ["storage_notice", "storage_voice", "storage_cleanup"]) field(`app.${key}`).checked = !!st.app[key];
  storageUsable();
  loadStorage();
  document.getElementById("set-tab-about").hidden = false;
  document.getElementById("set-tab-updates").hidden = !("update_check" in st.app);  // fehlt bei einem älteren Server
  checkUpdate();
  showDependents();
  showPageTitle();
  document.getElementById("set-path").textContent = path ? `${t("set.file")} ${path}` : "";
  const { version } = settingsUI.data;  // fehlt bei einem älteren Server
  document.getElementById("set-version").textContent = version ? t("set.version").replace("{version}", version) : "";
  updateOutputs();
  startSaving(kept);
}
/** Was sich auch ohne neues Füllen nach den gespeicherten Werten richtet. */
function showDependents() {
  const { settings: st, dev_url: url } = settingsUI.data, devLink = document.getElementById("set-dev-link");
  for (const link of document.querySelectorAll("[data-integration-off]")) link.hidden = !!st[link.dataset.integrationOff]?.enabled;
  devLink.parentElement.hidden = !url;
  devLink.href = devLink.textContent = url || "";
}

/** Wer in iRacing angemeldet ist. Leere Felder füllt die App selbst, Abweichungen übernimmt nur der Knopf. */
let iracingUser = null;
function showProfile() {
  const user = iracingUser;
  const name = field("profile.name"), id = field("profile.iracing_id"), take = document.getElementById("pf-take");
  const typing = [name, id].includes(document.activeElement);
  if (user?.id && settingsUI.data?.settings.profile && !typing && !name.value.trim() && !id.value.trim()) [name.value, id.value] = [user.name, user.id];
  const differs = !!user?.id && (Number(id.value) !== user.id || !!user.name && name.value.trim() !== user.name);
  setText("pf-note", !user?.id ? t("pf.hint") : t("pf.seen").replace("{who}", () => [user.name, user.id].filter(Boolean).join(", ")));
  take.hidden = !differs;
  take.textContent = t("pf.take");
}
document.getElementById("pf-take").addEventListener("click", () => {
  const user = iracingUser;
  if (!user) return;
  field("profile.name").value = user.name || field("profile.name").value;
  field("profile.iracing_id").value = user.id;
  showProfile();
  autosave();
});
/** Plan ins Formular; er gehört immer zum gezeigten Team. */
function fillStints(st) {
  field("stints.enabled").checked = st.enabled;
  fillStintNames([...new Set(st.drivers)]);
  for (const key of ["stint_minutes", "stops", "window_laps", "race_minutes"]) field(`stints.${key}`).value = st[key];
  field("stints.name").value = st.name;
  field("stints.change_minutes").value = st.change_minutes.join(", ");
  field("stints.event_id").value = st.event_id || "";
  field("stints.start_time").value = st.start_time;
  field("stints.stint_by").value = st.stint_by;
  document.getElementById("sp-rows").replaceChildren(...st.rows.map(stintRow));
  setOwnStints(!!st.rows.length);
}
/** Was am Plan für alle gilt; enabled und window_laps stellt jeder selbst ein. */
function sharedStints(stints = collectStints()) {
  const { enabled, window_laps, for_team, ...plan } = stints;
  return JSON.stringify(plan);
}
/** Ungespeicherte Änderungen am Plan dieses Teams? Was nie im Formular stand, ist unverändert. */
const stintsDirty = (team) => !!team && team.loaded !== null && sharedStints(team === viewed ? collectStints() : team.draft) !== team.loaded;

const wholePlan = (team) => { const { for_team, ...plan } = team === viewed ? collectStints() : team.draft; return JSON.stringify(plan); };
/** Steht irgendetwas im Formular, das noch nicht gespeichert ist, auch der eigene Schalter und das Boxenfenster? */
const planOpen = (team) => !!team && team.full !== null && wholePlan(team) !== team.full;

/** Stintplan im Team: Kommt ein neuer, steht er gleich im Formular; Ungespeichertes bleibt, bis du dich entscheidest. */
let teamLink = null;
/** Mit diesem Team ist die App verbunden: das aktive, wie es gespeichert ist. */
const linkedTeam = () => teams.find((x) => x.saved && x.saved === settingsUI.data?.settings.teams?.active);
const planIsNewer = () => teamLink?.plan != null && !!linkedTeam() && teamLink.plan.changed !== linkedTeam().plan.changed;
async function takeTeamPlan(force = false) {
  const data = await getJSON("/api/settings").catch(() => null), team = linkedTeam();
  if (!data || !team || data.settings.teams.active !== team.saved || !force && stintsDirty(team)) return;
  const old = team.plan, own = team === viewed ? collectStints() : team.draft;
  settingsUI.data.settings.stints = team.plan = data.settings.stints;
  team.draft = team.loaded = team.full = null;
  if (team !== viewed) return;
  viewed = null;
  viewTeam(team);
  if (own.enabled !== old.enabled) field("stints.enabled").checked = own.enabled;
  if (own.window_laps !== old.window_laps) field("stints.window_laps").value = own.window_laps;
}
function showTeamPlan() {
  const linked = viewed === linkedTeam(), d = teamLink, plan = linked ? d?.plan : null, on = !!d && d.state !== "off", newer = linked && planIsNewer();
  document.getElementById("sp-share-link").hidden = on;
  const when = plan?.changed ? new Date(plan.changed).toLocaleString(getLang(), { dateStyle: "short", timeStyle: "short" }) : "";
  setText("sp-share-hint", [t(!on ? "sp.shareHint" : !linked ? "sp.shareInactive" : d.state === "ok" ? "sp.shareAuto" : "sp.shareLater"),
    on && when ? t(plan.by ? "sp.changedBy" : "sp.changedYou").replace("{who}", () => plan.by).replace("{when}", when) : "",
    on && plan?.kept ? t("sp.kept").replace("{file}", plan.kept) : ""].filter(Boolean).join(" "));
  const box = document.getElementById("sp-newer");
  box.hidden = !newer || !stintsDirty(viewed);
  showOpen();
  if (!box.hidden) setText("sp-newer-text", t("sp.newer").replace("{who}", () => plan.by || t("sp.someone")));
}
function syncTeamPlan(d) {
  teamLink = d;
  if (!viewed) return;
  if (planIsNewer() && !stintsDirty(linkedTeam())) takeTeamPlan();
  showTeamPlan();
}
document.querySelector("#sp-newer button").addEventListener("click", () => takeTeamPlan(true));
/** Vor dem Speichern: Hat inzwischen jemand anders den Plan geändert? */
async function mayReplacePlan(payload) {
  const team = linkedTeam();
  if (!team || team !== activeTeam || !("drivers" in (payload.teams?.plans[team.name] ?? {}))) return true;
  teamLink = await getJSON("/api/team").catch(() => teamLink);
  return !planIsNewer() || askConfirm(t("sp.confirmReplace").replace("{who}", () => teamLink.plan.by || t("sp.someone")), t("sp.replace"));
}
const stintNames = () => [...document.querySelectorAll("#sp-drivers input:checked")].map((input) => input.value);
const plainName = (name) => name.trim().replace(/\s+/g, " ").replace(/\d+$/, "").toLowerCase();  // iRacing nummeriert Namensvettern
/** So heißen die Fahrer in Liste und Tabelle: Rufname, sonst der volle Name. Gespeichert und weitergegeben wird immer der volle. */
function stintLabels(names) {
  const key = (name) => name.trim().replace(/\s+/g, " ").toLowerCase(), me = field("profile.name").value;
  const known = new Map(collectFriends().filter((f) => f.iracing_name && f.nickname).map((f) => [key(f.iracing_name), f.nickname]));
  const labels = names.map((name) => (me.trim() && plainName(name) === plainName(me) ? field("voice.driver").value.trim() : known.get(key(name))) || name);
  return new Map(names.map((name, i) => [name, labels.filter((label) => label === labels[i]).length > 1 ? name : labels[i]]));  // zwei mit demselben Rufnamen
}
/** Profilbild zum Fahrer in data-name, sobald es eins gibt. */
function showStintAvatar(box) {
  const name = box.dataset.name, me = field("profile.name").value, key = (text) => text.trim().replace(/\s+/g, " ").toLowerCase();
  const id = [...document.querySelectorAll(".friend-row")].find((row) => key(row.querySelector('[data-friend="name"]').value) === key(name))?.dataset.discordId;
  const src = (!name ? "" : me.trim() && plainName(name) === plainName(me) ? settingsUI.ownPicture : settingsUI.discordAvatars?.[id]) || "";
  if ((box.dataset.src ?? "") === src) return;
  box.dataset.src = src;
  box.replaceChildren(...(src ? [avatarImg(src)] : []));
}
function stintAvatar(name) {
  const box = el("span", { class: "sp-avatar", "data-name": name });
  showStintAvatar(box);
  return box;
}
/** Zur Wahl stehen du selbst, die Mitglieder des Teams und wer schon im Plan steht. Oben die Gewählten in ihrer Reihenfolge. */
function fillStintNames(chosen = stintNames()) {
  const me = field("profile.name").value.trim().replace(/\s+/g, " "), isMe = (name) => !!me && plainName(name) === plainName(me);
  const team = friendRows().filter((row) => row.teams.has(viewed)).map(friendName).filter(Boolean);
  const others = [...(me && !chosen.some(isMe) ? [me] : []), ...team].filter((name) => !chosen.includes(name));
  const labels = stintLabels([...new Set([...chosen, ...others])]);
  const row = (name, checked) => {
    const label = labels.get(name);
    const input = el("input", { type: "checkbox", value: name, checked });
    const button = (text, hint, step) => el("button", { type: "button", class: "btn btn-move", text, title: t(hint), "aria-label": `${t(hint)}: ${label}`, onclick: () => {
      const names = stintNames(), at = names.indexOf(name);
      names.splice(at + step, 0, ...names.splice(at, 1));
      fillStintNames(names);
      const moved = [...document.querySelectorAll("#sp-drivers li")][at + step].querySelectorAll("button");
      (moved[step < 0 ? 0 : 1].disabled ? moved[step < 0 ? 1 : 0] : moved[step < 0 ? 0 : 1]).focus();
      previewStints();
    } });
    const at = chosen.indexOf(name), up = button("↑", "sp.up", -1), down = button("↓", "sp.down", 1);
    up.disabled = at === 0;
    down.disabled = at === chosen.length - 1;
    return el("li", {}, [el("label", {}, [input, stintAvatar(name), el("span", { text: label, title: name }), label !== name && !isMe(name) ? el("span", { class: "muted small sp-full", text: name }) : "", isMe(name) ? el("span", { class: "muted small", text: t("sp.isYou") }) : ""]), ...(checked ? [up, down] : [])]);
  };
  document.getElementById("sp-drivers").replaceChildren(...chosen.map((name) => row(name, true)), ...[...new Set(others)].map((name) => row(name, false)));
  for (const select of document.querySelectorAll("#sp-rows [data-stint=driver]")) fillStintDrivers(select, select.value);
}
function collectStints() {
  return { enabled: field("stints.enabled").checked, for_team: viewed.name, name: field("stints.name").value.trim(), event_id: Number(field("stints.event_id").value), stint_by: field("stints.stint_by").value,
    drivers: stintNames(), start_time: stintStart(), rows: ownStints ? readStintRows() : [], change_minutes: field("stints.change_minutes").value.split(/[\s,;]+/).filter(Boolean).map(Number),
    ...Object.fromEntries(["stint_minutes", "stops", "window_laps", "race_minutes"].map((key) => [key, Number(field(`stints.${key}`).value)])) };
}
/** Eigene Tabelle (true) oder vom Server berechnet. Die Zeilen im Dokument sind der Stand, jede Änderung daran macht sie zur eigenen. */
let ownStints = false;
const MAX_PLAN_BYTES = 12000;  // der Server nimmt höchstens 16 kB an
function setOwnStints(own) {
  ownStints = own;
  for (const key of ["stint_by", "change_minutes", "stops"]) field(`stints.${key}`).disabled = own;
  document.getElementById("sp-auto").hidden = !own;
  document.getElementById("sp-mode").textContent = t(own ? "sp.own" : "sp.calculated");
  showStintBy();
  showStintButtons();
}
function fillStintDrivers(select, driver) {
  const names = [...new Set([...stintNames(), driver])].filter(Boolean), labels = stintLabels(names);
  select.replaceChildren(el("option", { value: "", text: "–" }), ...names.map((value) => el("option", { value, text: labels.get(value), title: value })));
  select.value = driver;
  const box = select.previousElementSibling;
  if (box) { box.dataset.name = driver; showStintAvatar(box); }
}
/** minutes 0 = bis der Tank leer ist */
function stintRow({ driver = "", minutes = 60 } = {}) {
  const select = el("select", { "data-stint": "driver", "aria-label": t("sp.driver") });
  fillStintDrivers(select, driver);
  const face = stintAvatar(driver);
  select.addEventListener("input", () => { face.dataset.name = select.value; showStintAvatar(face); });
  const by = el("select", { "data-stint": "by", "aria-label": t("sp.length") }, [el("option", { value: "time", text: t("sp.rowTime") }), el("option", { value: "fuel", text: t("sp.rowFuel") })]);
  const length = el("input", { type: "number", min: 1, max: 600, required: true, "data-stint": "minutes", "aria-label": t("sp.rowMinutes"), value: minutes || Number(field("stints.stint_minutes").value) || 60 });
  const showLength = () => { length.hidden = length.disabled = by.value === "fuel"; };
  by.value = minutes ? "time" : "fuel";
  by.addEventListener("input", showLength);
  showLength();
  const button = (cls, text, label, onclick) => el("button", { type: "button", class: `btn ${cls}`, text, title: t(label), "aria-label": t(label), onclick });
  const move = (step) => (e) => {
    const other = step < 0 ? row.previousElementSibling : row.nextElementSibling, pressed = e.currentTarget;
    if (!other) return;
    if (step < 0) other.before(row); else other.after(row);
    stintsEdited();
    (pressed.disabled ? row.querySelector(".btn-move:not(:disabled)") : pressed).focus();
  };
  const remove = () => {
    const next = row.nextElementSibling ?? row.previousElementSibling;
    row.remove();
    stintsEdited();
    (next?.querySelector(".btn-delete:not(:disabled)") ?? document.getElementById("sp-add")).focus();
  };
  const row = el("tr", {}, [el("td", { class: "num" }), el("td", { class: "num" }), el("td", {}, el("div", { class: "sp-driver" }, [face, select])), el("td", {}, [by, " ", length]),
    el("td", {}, [button("btn-move", "↑", "sp.up", move(-1)), " ", button("btn-move", "↓", "sp.down", move(1)), " ", button("btn-delete", "×", "sp.remove", remove)])]);
  return row;
}
const readStintRows = () => [...document.querySelectorAll("#sp-rows tr")].map((row) => {
  if (row.planned) return row.planned;  // gefahren: zu sehen ist, wie es war, gespeichert bleibt, was geplant war
  const get = (key) => row.querySelector(`[data-stint="${key}"]`).value;
  return { driver: get("driver"), minutes: get("by") === "fuel" ? 0 : Number(get("minutes")) || 1 };
});
/** Gefahrene Stints sperren und so zeigen, wie sie waren. */
let stintsDriven = 0;
function lockDriven(rows) {
  [...document.querySelectorAll("#sp-rows tr")].slice(0, stintsDriven).forEach((row, i) => {
    row.planned ??= readStintRows()[i];
    fillStintDrivers(row.querySelector("[data-stint=driver]"), rows[i].driver);
    const by = row.querySelector("[data-stint=by]"), length = row.querySelector("[data-stint=minutes]");
    by.value = "time";
    length.hidden = false;
    length.value = Math.max(1, Math.round((rows[i].end - rows[i].start) / 60));
    for (const control of row.querySelectorAll("select, input")) control.disabled = true;
  });
}
/** Ist seit der letzten Vorschau ein Stint zu Ende gegangen, wird auch er gesperrt. */
setInterval(async () => {
  if (!viewed || !panelShown("set-panel-stints")) return;
  try {
    if (((await sendJSON("/api/stints/preview", "POST", collectStints())).driven ?? 0) !== stintsDriven) previewStints();
  } catch { /* unvollständige Eingabe oder App beendet: beim nächsten Mal */ }
}, 5000);
/** Die letzte Zeile bleibt: ohne Zeilen gälte wieder der berechnete Plan. */
function showStintButtons() {
  const rows = [...document.querySelectorAll("#sp-rows tr")];
  rows.forEach((row, i) => {
    const [up, down, remove] = row.querySelectorAll("button");
    up.disabled = i <= stintsDriven;
    down.disabled = i < stintsDriven || i === rows.length - 1;
    remove.disabled = i < stintsDriven || rows.length < 2;
  });
  document.getElementById("sp-add").disabled = rows.length >= 40;
}
function stintsEdited() {
  setOwnStints(true);
  previewStints();
}
/** Nach Tankfüllung ist die Länge nur eine Schätzung, und feste Wechsel gibt es nicht. */
function showStintBy() {
  const fuel = ownStints || field("stints.stint_by").value === "fuel", label = document.getElementById("sp-minutes");
  label.dataset.i18n = fuel ? "sp.estimate" : "sp.minutes";
  label.textContent = t(label.dataset.i18n);
  field("stints.change_minutes").closest("label").hidden = fuel;
}
let stintTimer, stintRequest;
/** Der Server rechnet: so zeigt die Vorschau genau den Plan, der im Rennen gilt. */
async function previewStints() {
  const request = stintRequest = {}, note = document.getElementById("sp-note");
  showOpen();
  let data, problem = "";
  try { data = await sendJSON("/api/stints/preview", "POST", collectStints()); } catch (err) { problem = String(err.message || err); }
  if (request !== stintRequest) return;
  const rows = data?.stints ?? [];
  if (!problem) document.getElementById("sp-me").hidden = !!(data.me || field("profile.name").value.trim());
  const take = document.getElementById("sp-event");
  take.hidden = !data?.event_id || data.event_fits && Number(field("stints.event_id").value) > 0;
  take.dataset.id = data?.event_id ?? "";
  take.textContent = t("sp.eventTake").replace("{id}", take.dataset.id);
  note.textContent = problem || (data.event_fits === false ? t("sp.eventOther") : ownStints ? ownStintsNote(rows, data.total) : !Number(field("stints.race_minutes").value) && !data.race_length ? t("sp.noLength") : !rows.length ? t("sp.nothing")
    : !Number(field("stints.race_minutes").value) ? t("sp.fromSim").replace("{t}", fmtHours(data.race_length)) : "");
  if (!problem && rows.length && data.tank_time) note.textContent += ` ${t("sp.tank").replace("{m}", Math.round(data.tank_time / 60))}`;
  note.className = problem ? "error-text" : "muted";
  if (problem) return;
  stintGreen = data.race_time == null ? null : Date.now() - data.race_time * 1000;  // fehlt bei einem älteren Server
  stintsDriven = data.driven ?? 0;
  setText("sp-mode", [t(ownStints ? "sp.own" : "sp.calculated"), stintsDriven ? t("sp.driven") : ""].filter(Boolean).join(" "));
  const body = document.getElementById("sp-rows"), byFuel = field("stints.stint_by").value === "fuel";
  if (!ownStints) {
    body.replaceChildren(...rows.map((r) => stintRow({ driver: r.driver, minutes: byFuel ? 0 : Math.max(1, Math.round((r.end - r.start) / 60)) })));
  }
  lockDriven(rows);
  showStintButtons();
  [...body.rows].forEach((row, i) => {
    const r = rows[i], after = !!data.total && r?.start >= data.total;
    row.className = `${r?.me ? "row-ref" : ""}${after ? " is-after" : ""}${i < stintsDriven ? " is-driven" : ""}`;
    row.title = after ? t("sp.after") : i < stintsDriven ? t("sp.drivenRow") : "";
    row.cells[0].textContent = r && !after ? fmtStint(r.start) : "–";
    row.cells[1].textContent = r && !after ? fmtStint(Math.min(r.end, data.total || Infinity)) : "–";
  });
}
/** Passt die eigene Tabelle zur Rennlänge? */
function ownStintsNote(rows, total) {
  const last = rows.at(-1);
  if (!last || !total) return t("sp.ownNoLength");
  if (last.end < total - 30) return t(readStintRows().at(-1)?.minutes === 0 ? "sp.goesOn" : "sp.short").replace("{t}", fmtStint(last.end)).replace("{e}", fmtStint(total));
  return rows.some((r) => r.start >= total) ? t("sp.long").replace("{e}", fmtStint(total)) : "";
}
document.getElementById("set-panel-stints").addEventListener("input", (e) => {
  if (e.target.closest("#sp-rows")) setOwnStints(true);
  if (e.target === field("stints.stint_by")) showStintBy();
  if (e.target.closest("#sp-drivers")) {
    const name = e.target.value;
    fillStintNames();
    [...document.querySelectorAll("#sp-drivers input")].find((input) => input.value === name)?.focus();
  }
  clearTimeout(stintTimer);
  stintTimer = setTimeout(previewStints, 250);
});
document.getElementById("sp-add").addEventListener("click", () => {
  const names = stintNames(), rows = readStintRows(), last = rows.at(-1);
  const driver = names[(names.lastIndexOf(last?.driver ?? "") + 1) % (names.length || 1)] ?? "";  // der Nächste in der Reihe
  const row = stintRow({ driver, minutes: last ? last.minutes : field("stints.stint_by").value === "fuel" ? 0 : Number(field("stints.stint_minutes").value) || 60 });
  document.getElementById("sp-rows").append(row);
  stintsEdited();
  row.scrollIntoView({ block: "nearest" });
  row.querySelector("select").focus();
});
document.getElementById("sp-auto").addEventListener("click", () => {
  setOwnStints(false);
  previewStints();
  document.getElementById("sp-add").focus();  // der Knopf verschwindet gleich
});
for (const link of document.querySelectorAll("#settings-form a[href^='#settings/']")) link.addEventListener("click", (e) => {
  e.preventDefault();  // nur die Seite wechseln: über die Adresse würde neu geladen, und Ungespeichertes wäre weg
  showSettingsTab(link.hash.split("/")[1]);
});
function showShared(text, error = false) {
  const note = document.getElementById("sp-shared");
  note.textContent = text;
  note.className = error ? "error-text" : "muted";
}
/** Was gerade im Formular steht, auch ungespeichert, als Datei für die anderen im Team. */
document.getElementById("sp-export").addEventListener("click", async () => {
  try {
    const plan = await sendJSON("/api/stints/export", "POST", collectStints());
    const url = URL.createObjectURL(new Blob([JSON.stringify(plan, null, 2)], { type: "application/json" })), now = new Date();
    const day = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
    const link = el("a", { href: url, download: `${plan.stints.name?.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "") || t("sp.fileName")}-${day}.json` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    showShared(t("sp.exported"));
  } catch (err) {
    showShared(String(err.message || err), true);
  }
});
document.getElementById("sp-import").addEventListener("click", () => document.getElementById("sp-file").click());
document.getElementById("sp-file").addEventListener("change", async (e) => {
  const [file] = e.target.files;
  if (!file) return;
  try {
    if (file.size > MAX_PLAN_BYTES) throw new Error("zu groß");
    const { stints, me } = await sendJSON("/api/stints/import", "POST", { text: await file.text() });
    fillStints(stints);
    viewed.loaded = viewed.full = "";  // noch nicht gespeichert
    showTeamPlan();
    previewStints();
    showShared(`${t("sp.imported")}${me ? "" : ` ${t("sp.importedNotYou")}`}`);
  } catch {
    showShared(t("sp.importBad").replace("{file}", file.name), true);
  }
  e.target.value = "";  // dieselbe Datei lässt sich noch einmal wählen
});
field("stints.start_time").addEventListener("change", (e) => { e.target.value = stintStart() || e.target.value.trim(); });
document.getElementById("sp-event").addEventListener("click", (e) => {
  field("stints.event_id").value = e.currentTarget.dataset.id;
  field("stints.event_id").focus();  // der Knopf verschwindet gleich
  previewStints();
});

/** Hauptschalter je Ansageart als erste Spalte der Tabellen; `muted` fehlt bei einem älteren Server. */
function fillMasters(muted) {
  for (const button of form.querySelectorAll(".callout-table [data-callout]")) {
    const kind = button.dataset.callout, row = button.closest("tr"), head = row.closest("table").tHead.rows[0];
    if (!head.querySelector(".co-master")) head.cells[0].after(el("th", { scope: "col", class: "co-master" }));
    let input = row.querySelector("[data-master]");
    if (!input) {
      input = el("input", { type: "checkbox", "data-master": kind, "aria-describedby": "tip-driving" });
      input.addEventListener("change", () => showMaster(input));
      row.cells[0].after(el("td", { class: "co-master" }, el("label", {}, input)));
    }
    input.setAttribute("aria-label", `${document.getElementById(`co-${kind}`).textContent}: ${t("set.masterLabel")}`);
    input.checked = !muted?.includes(kind);
    showMaster(input);
  }
  for (const head of form.querySelectorAll("th.co-master")) { head.textContent = t("set.master"); head.title = t("set.masterLabel"); }
  for (const cell of form.querySelectorAll(".co-master")) cell.hidden = !muted;
}

/** Ausgeschaltet: die Auswahl je Modus bleibt sichtbar, zählt aber nicht und lässt sich nicht ändern. */
function showMaster(input) {
  const own = input.closest("td");
  for (const cell of input.closest("tr").querySelectorAll("td")) if (cell !== own) cell.inert = !input.checked;
}

function fillTeams(current) {
  const sel = document.getElementById("set-team");
  const teams = settingsUI.teams || [];
  sel.replaceChildren(...(teams.length
    ? teams.map((tm) => el("option", { value: tm.slug, text: tm.name }))
    : [el("option", { value: "", text: t("set.teamNone") })]));
  if (current && !teams.some((tm) => tm.slug === current)) sel.append(el("option", { value: current, text: current }));
  sel.value = current || (teams[0]?.slug ?? "");
  document.getElementById("set-team-wrap").hidden = field("garage61.drivers").value !== "team";
}

// Freundesliste: gespeichert wird jede Änderung sofort, ein neuer Eintrag mit dem Namen oder der ID
/** Ein älterer Server kennt die Ansagen zu Freunden noch nicht und würde sie ablehnen. */
const friendCallouts = () => calloutsVersion() >= 7;
/** Ein älterer Server hat die Ansagen in "voice" und "mode" statt in "callouts". */
const calloutsVersion = () => (settingsUI.data.settings.callouts ? Infinity : settingsUI.data.settings.mode.callouts_version);
const calloutsOf = (st) => st.callouts ?? { training: st.voice.callouts, qualifying: st.mode.qualifying_callouts, race: st.mode.race_callouts, coaching: st.mode.coaching_callouts };

/** Ein älterer Server kennt die Zuordnung zu Discord noch nicht und würde sie ablehnen. */
const friendDiscord = () => !!settingsUI.discordPeople || (settingsUI.data.settings.friends?.list ?? []).some((f) => "discord" in f);

/** Wer seit dem Start im Sprachkanal war, als Vorschläge; bei einem eindeutigen Namen ist auch die ID bekannt. */
async function loadDiscordPeople() {
  const d = await getJSON("/api/discord").catch(() => null);
  if (!d?.people) return;
  settingsUI.discordPeople = d.people;
  settingsUI.discordAvatars = d.avatars ?? {};
  settingsUI.ownPicture = d.own_picture ?? "";
  document.querySelectorAll(".friend-row").forEach(showAvatar);
  document.querySelectorAll(".sp-avatar").forEach(showStintAvatar);
  const names = [...new Set(d.people.map((p) => p.name))], list = document.getElementById("fr-discord");
  if (list.dataset.key !== names.join("\n")) {
    list.dataset.key = names.join("\n");
    list.replaceChildren(...names.map((value) => el("option", { value })));
  }
  for (const input of document.querySelectorAll('[data-friend="discord"]')) input.disabled = false;
}

function discordId(name) {
  const hits = (settingsUI.discordPeople ?? []).filter((p) => p.name === name.trim());
  return hits.length === 1 ? hits[0].id : "";  // sonst trägt die Anwendung sie später nach
}

/** Profilbild vor dem Discord-Namen; es kommt erst, wenn der Freund gespeichert ist. */
function showAvatar(row) {
  const box = row.querySelector(".fr-avatar"), src = settingsUI.discordAvatars?.[row.dataset.discordId] ?? "";
  if (box.dataset.src === src) return;
  box.dataset.src = src;
  box.replaceChildren(...(src ? [avatarImg(src)] : []));
}

function friendRow(friend = {}) {
  const input = (key, label, attrs) => el("input", { type: "text", autocomplete: "off", spellcheck: "false", "data-friend": key, "aria-label": t(label), ...attrs });
  const nickname = input("nickname", "fr.nickname", { maxlength: 30, value: friend.nickname || "" });
  // ohne Rufnamen gilt der Vorname: als Platzhalter zeigen
  const suggest = (name) => { nickname.placeholder = name.trim().split(/\s+/)[0] || ""; };
  suggest(friend.iracing_name || "");
  const remove = async () => {
    const [nick, name, uid] = ["nickname", "name", "id"].map((key) => row.querySelector(`[data-friend="${key}"]`).value.trim());
    const who = nick && name ? `${nick} (${name})` : nick || name || uid;
    if (who && !await askConfirm(t("fr.confirm").replace("{name}", () => who), t("fr.remove"))) return;  // leere Zeilen ohne Nachfrage
    row.remove();
    renderFriendsEmpty();
    document.getElementById("fr-add").focus();
    autosave();
  };
  const row = el("tr", { class: "friend-row" }, [
    el("td", {}, nickname),
    el("td", {}, input("name", "fr.name", { maxlength: 60, list: "fr-names", value: friend.iracing_name || "",
      oninput: (e) => suggest(e.target.value), onchange: () => linkFriend(row, true) })),
    el("td", {}, input("id", "fr.id", { maxlength: 10, inputmode: "numeric", class: "num", placeholder: t("fr.idAuto"), value: friend.iracing_id || "",
      onchange: () => { delete row.dataset.autoId; linkFriend(row, true); } })),
    el("td", { class: "fr-g61 muted" }),
    el("td", {}, el("div", { class: "fr-discord" }, [el("span", { class: "fr-avatar" }), input("discord", "fr.discord", { maxlength: 60, list: "fr-discord", value: friend.discord || "", disabled: !friendDiscord(),
      title: t("fr.discordHint"), onchange: (e) => { row.dataset.discordId = discordId(e.target.value); showAvatar(row); } })])),
    el("td", {}, el("span", { class: "fr-member" })),
    el("td", {}, el("label", {}, el("input", { type: "checkbox", "data-friend": "callouts", "aria-label": t("fr.callouts"), checked: friend.callouts !== false,
      disabled: !friendCallouts() }))),
    el("td", {}, el("button", { type: "button", class: "btn btn-delete", title: t("fr.remove"), "aria-label": `${t("fr.remove")}: ${friend.nickname || friend.iracing_name || ""}`,
      text: "×", onclick: remove })),
  ]);
  row.teams = new Set(teams.filter((x) => friend.teams?.some((name) => sameTeam(x.name, name))));
  showFriendTeams(row);
  row.before = friend;
  row.dataset.g61 = friend.garage61 || "";
  row.dataset.discordId = friend.discord_id || "";
  showAvatar(row);
  linkFriend(row);
  return row;
}

/** Fahrer aus den Garage61-Teams zuordnen: über die iRacing-ID, ohne ID über den genauen iRacing-Namen.
 *  `edited`: Name oder ID wurden gerade geändert, die bisherige Zuordnung gilt dann nicht mehr. */
function linkFriend(row, edited = false) {
  const input = (key) => row.querySelector(`[data-friend="${key}"]`);
  const same = (a, b) => a.trim().replace(/\s+/g, " ").toLowerCase() === b.trim().replace(/\s+/g, " ").toLowerCase();
  if (edited) {
    row.dataset.g61 = "";
    if (row.dataset.autoId && input("id").value === row.dataset.autoId) input("id").value = "";  // gehörte zum alten Namen
    delete row.dataset.autoId;
  }
  const name = input("name").value.trim(), id = input("id").value.trim(), drivers = settingsUI.g61Drivers;
  const hits = (drivers ?? []).flatMap((d) => d.accounts.filter((a) => (id ? String(a.id) === id : name && same(a.name, name))).map((a) => [d, a]));
  const [driver, account] = hits.length === 1 ? hits[0] : [];
  if (driver) {
    row.dataset.g61 = driver.slug;
    if (!id) input("id").value = row.dataset.autoId = String(account.id);
    if (!name) { input("name").value = account.name; input("name").dispatchEvent(new Event("input", { bubbles: true })); }
  }
  const cell = row.querySelector(".fr-g61");
  cell.textContent = driver ? driver.name : row.dataset.g61 || (drivers && (name || id) ? t("fr.g61None") : "—");
  cell.title = driver ? driver.teams.join(", ") : "";
  cell.classList.toggle("muted", !driver);
}

/** Fahrer der eigenen Garage61-Teams einmal je Token laden; die Tabelle ist bis dahin schon benutzbar. */
async function loadG61Drivers() {
  const { token_set: hasToken, token_hint: hint } = settingsUI.data.settings.garage61;
  const status = document.getElementById("fr-g61");
  const key = hasToken ? `token ${hint}` : "";
  if (!hasToken) {
    settingsUI.g61Key = "";
    settingsUI.g61Drivers = null;
    status.textContent = t("fr.g61NoToken");
  } else if (settingsUI.g61Key !== key) {
    settingsUI.g61Key = key;
    settingsUI.g61Drivers = null;
    status.textContent = t("g61.loading");
    try {
      const { drivers, hidden_teams: hidden } = await getJSON("/api/garage61/drivers");
      if (settingsUI.g61Key !== key) return;
      settingsUI.g61Drivers = drivers;
      settingsUI.g61Hidden = hidden;
    } catch (err) {
      if (settingsUI.g61Key === key) { settingsUI.g61Key = null; status.textContent = `Garage61: ${err.message || err}`; }  // beim nächsten Öffnen neu versuchen
      return;
    }
    document.querySelectorAll(".friend-row").forEach((row) => linkFriend(row));
  }
  const drivers = settingsUI.g61Drivers;
  document.getElementById("fr-names").replaceChildren(...[...new Set((drivers ?? []).flatMap((d) => d.accounts.map((a) => a.name)))].map((value) => el("option", { value })));
  if (drivers) {
    status.textContent = t("fr.g61Count").replace("{n}", drivers.length)
      + (settingsUI.g61Hidden.length ? ` ${t("fr.g61Hidden").replace("{teams}", () => settingsUI.g61Hidden.join(", "))}` : "");
  }
}

/** Teams: Anlegen, Umbenennen, Löschen und die Mitglieder werden sofort gespeichert, der Stintplan mit seinem Knopf.
 *  Je Team: name, saved = gespeicherter Name ("" = übernimmt den Plan aus der Zeit ohne Team, null = neu), plan = gespeicherter Stintplan,
 *  draft = Formular, während ein anderes Team gezeigt wird, loaded = der Plan, wie er ins Formular kam, full = dasselbe mit den eigenen Einstellungen. Mitglieder stehen in row.teams der Freundesliste. */
const MAX_TEAMS = 20;
const EMPTY_PLAN = { enabled: false, name: "", drivers: [], stint_by: "time", stint_minutes: 60, change_minutes: [], rows: [], stops: 0, window_laps: 2, event_id: 0, start_time: "", race_minutes: 0, changed: 0 };
let teams = [], activeTeam = null, viewed = null;
const newTeam = (name, saved, plan) => ({ name, saved, plan: plan ?? EMPTY_PLAN, draft: null, loaded: null, full: null });
const sameTeam = (a, b) => a.toLowerCase() === b.toLowerCase();
const cleanTeam = (name) => name.trim().replace(/\s+/g, " ");
const friendRows = () => [...document.querySelectorAll(".friend-row")];
const friendInput = (row, key) => row.querySelector(`[data-friend="${key}"]`);
const friendName = (row) => friendInput(row, "name").value.trim().replace(/\s+/g, " ");
function showFriendTeams(row) {
  const box = row.querySelector(".fr-member"), own = teams.filter((x) => row.teams.has(x));
  box.replaceChildren(...own.map((x) => el("span", { class: `fr-pick fr-hue-${teams.indexOf(x) % 5}`, title: x.name, text: x.name })));
  if (!own.length) box.append(el("span", { class: "muted", text: "–" }));
}
/** Teamname der Verbindung: Er steht im Thema auf dem Broker, dort gehen nur einfache Zeichen; wie slug() in friends.py. */
const teamSlug = (name) => name.toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  .replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

function loadTeams(st) {
  const shown = viewed?.name, known = !!st.teams;  // ein älterer Server kennt noch keine Pläne je Team
  const open = teams.filter(planOpen).map((x) => ({ name: x.name, draft: x === viewed ? collectStints() : x.draft, loaded: x.loaded, full: x.full }));
  teams = known ? st.friends.teams.map((name) => newTeam(name, name, name === st.teams.active ? st.stints : st.teams.plans[name])) : [];
  activeTeam = teams.find((x) => x.name === st.teams?.active) ?? teams[0] ?? null;
  viewed = teams.find((x) => x.name === shown) ?? activeTeam;
  for (const { name, ...draft } of open) Object.assign(teams.find((x) => x.name === name) ?? {}, draft);  // Ungespeichertes am Plan bleibt
}
/** Ein Team zeigen; was beim bisherigen im Formular steht, bleibt gemerkt. */
function viewTeam(team) {
  if (viewed && viewed !== team && teams.includes(viewed)) viewed.draft = collectStints();
  viewed = team;
  if (team) {
    fillStints({ ...team.plan, ...team.draft });
    team.loaded ??= sharedStints();
    team.full ??= wholePlan(team);
    previewStints();
  } else fillStints(EMPTY_PLAN);  // leere Pflichtfelder ließen den Browser gar nichts speichern
  showTeam();
}
/** Alles auf den Seiten zum Team, was von Teams und Freunden abhängt. */
function showTeam() {
  const known = !!settingsUI.data?.settings.teams, pick = document.getElementById("tm-pick"), hide = (id, on) => { document.getElementById(id).hidden = on; };
  hide("tm-old", known);
  pick.replaceChildren(...teams.map((x, i) => el("option", { value: i, text: x === activeTeam ? `${x.name} (${t("tm.active")})` : x.name })));
  pick.value = teams.indexOf(viewed);
  hide("tm-pick-wrap", !viewed);
  hide("tm-activate", !viewed || viewed === activeTeam);
  hide("tm-active", !viewed || viewed !== activeTeam);
  setText("tm-active", activeTeam === linkedTeam() ? t("tm.isActive") : t("tm.afterSave"));
  hide("tm-first", !known || !!viewed || document.getElementById("set-tab-stints").getAttribute("aria-selected") !== "true");
  document.getElementById("set-panel-stints").classList.toggle("is-empty", !viewed);
  const nameField = document.getElementById("tm-name");
  if (document.activeElement !== nameField) nameField.value = viewed?.name ?? "";  // gerade getippt: Die Antwort auf ein früheres Speichern darf es nicht überschreiben
  hide("tm-edit", !viewed);
  hide("tm-none", !!viewed);
  hide("tm-friends", !viewed);
  for (const id of ["tm-new", "tm-add"]) document.getElementById(id).disabled = !known || teams.length >= MAX_TEAMS;
  const labels = stintLabels(friendRows().map(friendName).filter(Boolean));
  document.getElementById("tm-members").replaceChildren(...(!viewed ? [] : friendRows().filter(friendName).map((row) => {
    const name = friendName(row), label = labels.get(name);
    return el("li", {}, el("label", {}, [el("input", { type: "checkbox", checked: row.teams.has(viewed), onchange: (e) => {
      row.teams[e.target.checked ? "add" : "delete"](viewed);
      showFriendTeams(row);
    } }), stintAvatar(name), el("span", { text: label }), label !== name ? el("span", { class: "muted small", text: name }) : ""]));
  })));
  setText("tl-topic", activeTeam && teamSlug(activeTeam.name) ? t("tl.topic").replace("{team}", () => activeTeam.name).replace("{topic}", () => `myraceengineer/1/${teamSlug(activeTeam.name)}/…`) : "");
  if (viewed) { fillStintNames(); showTeamPlan(); loadDiscordPeople(); }
}
document.getElementById("tm-pick").addEventListener("change", (e) => { viewTeam(teams[e.target.value]); });
document.getElementById("tm-activate").addEventListener("click", () => {
  activeTeam = viewed;
  showTeam();
  autosave();
  document.getElementById("tm-pick").focus();  // der Knopf verschwindet gleich
});
document.getElementById("tm-name").addEventListener("change", (e) => {
  const to = cleanTeam(e.target.value);
  if (to && !teams.some((x) => x !== viewed && sameTeam(x.name, to))) viewed.name = to;  // leer oder doppelt: alter Name
  e.target.value = viewed.name;
  friendRows().forEach(showFriendTeams);
  showTeam();
});
document.getElementById("tm-remove").addEventListener("click", async () => {
  const team = viewed;
  if (!await askConfirm(t("tm.confirm").replace("{name}", () => team.name), t("tm.remove"))) return;
  teams = teams.filter((x) => x !== team);
  if (activeTeam === team) activeTeam = teams[0] ?? null;
  for (const row of friendRows()) { row.teams.delete(team); showFriendTeams(row); }
  viewTeam(activeTeam);
  document.getElementById("tm-new").focus();
  autosave();
});
function addTeam() {
  const input = document.getElementById("tm-new"), name = cleanTeam(input.value), { teams: saved, stints } = settingsUI.data.settings;
  if (name && teams.length < MAX_TEAMS && !teams.some((x) => sameTeam(x.name, name))) {
    const first = !teams.length && !saved.active;
    const team = newTeam(name, first ? "" : null, first ? stints : null);
    teams.push(team);
    activeTeam ??= team;
    viewTeam(team);
    autosave();
  }
  input.value = "";
  input.focus();
}
document.getElementById("tm-add").addEventListener("click", addTeam);
for (const id of ["tm-new", "tm-name"]) document.getElementById(id).addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  e.preventDefault();
  if (id === "tm-new") addTeam(); else e.target.blur();
});
/** Fürs Speichern: Unverändertes nicht mitschicken, vielleicht hat das Team inzwischen einen neueren Plan. */
function collectTeams() {
  const plans = {};
  for (const team of teams.filter((x) => x.loaded !== null)) {
    const { for_team, ...plan } = team === viewed ? collectStints() : team.draft;
    plans[team.name] = stintsDirty(team) ? plan : { enabled: plan.enabled, window_laps: plan.window_laps };
  }
  return { active: activeTeam?.name ?? "", was: Object.fromEntries(teams.map((x) => [x.name, x.saved])), plans };
}

function renderFriendsEmpty() {
  const any = !!document.getElementById("fr-list").children.length;
  document.getElementById("fr-empty").hidden = any;
  document.getElementById("fr-table").hidden = !any;
}

function fillFriends(friends) {
  document.getElementById("set-tab-friends").hidden = !friends;  // ein älterer Server kennt sie noch nicht
  document.getElementById("fr-list").replaceChildren(...(friends?.list ?? []).map((f) => friendRow(f)));
  renderFriendsEmpty();
  if (friends) { loadG61Drivers(); loadDiscordPeople(); }
}

function collectFriends() {
  return [...document.querySelectorAll(".friend-row")].map((row) => {
    const input = (key) => row.querySelector(`[data-friend="${key}"]`);
    const own = teams.filter((x) => row.teams.has(x)).map((x) => x.name);
    return { nickname: input("nickname").value.trim(), iracing_name: input("name").value.trim(), iracing_id: Number(input("id").value.trim()),
      garage61: row.dataset.g61, ...(settingsUI.data.settings.teams ? { team: own.length > 0, teams: own }
        : { team: !!row.before.team, ...(row.before.teams && { teams: row.before.teams }) }),  // älterer Server: lassen, wie es war
      ...(friendDiscord() ? { discord: input("discord").value.trim(), discord_id: row.dataset.discordId } : {}),
      ...(friendCallouts() ? { callouts: input("callouts").checked } : {}) };
  }).filter((f) => f.nickname || f.iracing_name || f.iracing_id !== 0);  // leere Zeilen weglassen
}

setInterval(() => { if (panelShown("set-panel-friends") || panelShown("set-panel-stints") || panelShown("set-panel-members")) loadDiscordPeople(); }, 3000);
document.getElementById("fr-add").addEventListener("click", () => {
  const row = friendRow();
  document.getElementById("fr-list").append(row);
  renderFriendsEmpty();
  row.querySelector("input").focus();
});

function updateOutputs() {
  document.getElementById("out-rate").textContent = field("voice.rate").value;
  document.getElementById("out-volume").textContent = `${field("voice.volume").value} %`;
}

/** Sprache und Farben des Dashboards. */
function fillDisplay() {
  document.getElementById("set-display").hidden = !("lang" in display);  // älterer Server
  field("display.lang").value = getLang();
  field("display.theme").value = display.theme || "";
}
/** Nur, was geändert wurde: sonst legte jedes Speichern die Sprache fest, die nur vom Browser kommt. */
function changedDisplay() {
  const lang = field("display.lang").value, theme = field("display.theme").value;
  return { ...(lang !== getLang() ? { lang } : {}), ...(theme !== (display.theme || "") ? { theme } : {}) };
}

function collectSettings() {
  const newer = !!settingsUI.data.settings.callouts, { listen } = settingsUI.data.settings;
  const chosen = Object.fromEntries(["training", "qualifying", "race", "coaching"].map((mode) =>
    [mode, [...form.querySelectorAll(`input[name="callouts.${mode}"]:checked`)].map((cb) => cb.value)]));
  const payload = {
    voice: {
      enabled: field("voice.enabled").checked,
      lang: field("voice.lang").value,
      name: field("voice.name").value,
      rate: Number(field("voice.rate").value),
      volume: Number(field("voice.volume").value),
      // ein älterer Server kennt die beiden Felder noch nicht
      ...("varied" in settingsUI.data.settings.voice
        ? { varied: field("voice.varied").checked, radio: field("voice.radio").checked } : {}),
      ...("driver" in settingsUI.data.settings.voice ? { driver: field("voice.driver").value.trim() } : {}),
      ...("engineer_name" in settingsUI.data.settings.voice ? { engineer_name: field("voice.engineer_name").value.trim() } : {}),
      ...(newer ? {} : { callouts: chosen.training }),
    },
    ...(newer ? { callouts: chosen } : { mode: { race_callouts: chosen.race, coaching_callouts: chosen.coaching,
      ...(settingsUI.data.settings.mode.qualifying_callouts ? { qualifying_callouts: chosen.qualifying } : {}) } }),
    engineer: {
      min_corner_loss: Number(field("engineer.min_corner_loss").value),
      corner_timing: field("engineer.corner_timing").value,
      corner_tips: Number(field("engineer.corner_tips").value),
      ...("contact_comments" in settingsUI.data.settings.engineer ? { contact_comments: field("engineer.contact_comments").value } : {}),
      ...("contact_texts" in settingsUI.data.settings.engineer ? { contact_texts: field("engineer.contact_texts").value.split("\n") } : {}),
      ...("traffic_gap" in settingsUI.data.settings.engineer ? { traffic_gap: Number(field("engineer.traffic_gap").value) } : {}),
      ...("muted" in settingsUI.data.settings.engineer ? {
        muted: [...form.querySelectorAll("[data-master]:not(:checked)")].map((cb) => cb.dataset.master) } : {}),
      ...("penalty_at" in settingsUI.data.settings.engineer ? {
        penalty_at: Number(field("engineer.penalty_at").value),
        penalty_every: Number(field("engineer.penalty_every").value),
        penalty_kind: field("engineer.penalty_kind").value,
      } : {}),
      ...("brake_cue" in settingsUI.data.settings.engineer ? {
        brake_cue: field("engineer.brake_cue").value,
        brake_lead: Number(field("engineer.brake_lead").value),
        brake_feedback: field("engineer.brake_feedback").checked,
      } : {}),
      ...("gear_feedback" in settingsUI.data.settings.engineer ? { gear_feedback: field("engineer.gear_feedback").checked } : {}),
      ...("straight_feedback" in settingsUI.data.settings.engineer ? {
        straight_feedback: field("engineer.straight_feedback").checked,
        straight_min_diff: Number(field("engineer.straight_min_diff").value),
      } : {}),
      ...("debrief" in settingsUI.data.settings.engineer ? { debrief: field("engineer.debrief").checked } : {}),
      // nur wenn hier geändert: der Knopf am Lenkrad kann es inzwischen umgeschaltet haben
      ...(field("engineer.pit_orders").checked !== !!settingsUI.data.settings.engineer.pit_orders ? { pit_orders: field("engineer.pit_orders").checked } : {}),
      ...(field("engineer.corner_names").checked !== !!settingsUI.data.settings.engineer.corner_names ? { corner_names: field("engineer.corner_names").checked } : {}),
    },
    ...("alerts" in settingsUI.data.settings ? { alerts: Object.fromEntries(Object.entries(settingsUI.data.settings.alerts).map(([key, old]) => [key,
      Array.isArray(old) ? [...form.querySelectorAll(`input[name="alerts.${key}"]:checked`)].map((cb) => cb.value)
        : typeof old === "boolean" ? form.querySelector(`input[name="alerts.race"][value="${key}"]`).checked
          : Number(field(`alerts.${key}`).value)])) } : {}),
    ...(listen ? { listen: { enabled: field("listen.enabled").checked, microphone: field("listen.microphone").options.length ? field("listen.microphone").value : listen.microphone,
      ...(listen.tones === undefined ? {} : { tones: field("listen.tones").checked }),
      ...(listen.mute_discord === undefined ? {} : { mute_discord: field("listen.mute_discord").checked }) } } : {}),
    ...Object.fromEntries(OPTION_SECTIONS.filter((x) => x in settingsUI.data.settings).map((section) => [section,
      Object.fromEntries(Object.keys(settingsUI.data.settings[section]).map((key) => {
        const input = field(`${section}.${key}`);
        return [key, input.type === "checkbox" ? input.checked
          : "list" in input.dataset ? input.value.split(/[\s,;]+/).filter(Boolean).map(Number) : Number(input.value)];
      }))])),
    ...("developer" in settingsUI.data.settings.app ? { app: { developer: field("app.developer").checked,
      ...("update_check" in settingsUI.data.settings.app ? { update_check: field("app.update_check").checked } : {}),
      ...("update_voice" in settingsUI.data.settings.app ? { update_voice: field("app.update_voice").checked } : {}),
      ...("storage_gb" in settingsUI.data.settings.app ? { storage_gb: Number(field("app.storage_gb").value), storage_notice: field("app.storage_notice").checked, storage_voice: field("app.storage_voice").checked, storage_cleanup: field("app.storage_cleanup").checked } : {}) } } : {}),
    garage61: {
      reference: field("garage61.reference").value,
      ...("fair" in settingsUI.data.settings.garage61 ? { fair: field("garage61.fair").checked } : {}),
      drivers: field("garage61.drivers").value,
      team: field("garage61.drivers").value === "team" ? field("garage61.team").value : "",
    },
  };
  const shown = "lang" in display ? changedDisplay() : {};
  if (Object.keys(shown).length) payload.display = shown;
  if (settingsUI.data.settings.profile) payload.profile = { name: field("profile.name").value.trim(), iracing_id: Number(field("profile.iracing_id").value) };
  if (settingsUI.data.settings.asetek) payload.asetek = collectAsetek();
  if (settingsUI.data.settings.maira) payload.maira = { enabled: field("maira.enabled").checked };
  if (settingsUI.data.settings.setups) payload.setups = { enabled: field("setups.enabled").checked, folder: field("setups.folder").value.trim(), iracing: field("setups.iracing").value.trim(), ...setupFilter() };
  if (settingsUI.data.settings.friends) payload.friends = { list: collectFriends() };
  if (settingsUI.data.settings.teams) {
    payload.friends.teams = teams.map((x) => x.name);
    payload.teams = collectTeams();
  }
  const token = field("garage61.token").value.trim();
  if (token) payload.garage61.token = token;  // leeres Feld = gespeicherten Token behalten
  if (settingsUI.data.settings.discord) {
    const secret = field("discord.client_secret").value.trim();
    payload.discord = { enabled: field("discord.enabled").checked, display: field("discord.display").checked,
      client_id: field("discord.client_id").value.trim(), ...(secret ? { client_secret: secret } : {}) };
  }
  if (settingsUI.data.settings.team) {
    const password = field("team.password").value;
    payload.team = { enabled: field("team.enabled").checked, port: Number(field("team.port").value),
      ...Object.fromEntries(["host", "user"].map((key) => [key, field(`team.${key}`).value.trim()])), ...(password ? { password } : {}) };
  }
  return payload;
}

function setMessage(text, error = false) {
  const msg = document.getElementById("set-message");
  msg.textContent = msg.title = text;
  msg.className = error ? "error-text" : "muted";
  offerUndo(null);
}

/* Jede Änderung wird sofort gespeichert: Schalter und Listen beim Umstellen, Regler beim Loslassen, Textfelder beim Verlassen.
   Geschickt wird nur, was sich geändert hat. Ausnahmen mit eigenem Knopf: was erst vollständig einen Sinn ergibt. */
const OWN_BUTTON = {  // Seite -> Felder, die sein Knopf speichert
  garage61: ["garage61.token"],
  discord: ["discord.enabled", "discord.client_id", "discord.client_secret"],
  setups: ["setups.enabled", "setups.folder", "setups.iracing", "ss-only", "ss-skip"],
  connection: ["team.host", "team.port", "team.user", "team.password"],
};
const SAVE_BUTTON = { garage61: "set-g61-check", discord: "dc-connect", setups: "ss-now", connection: "tl-connect" };
const ownField = (name) => document.getElementById(name) ?? field(name);
const ownValue = (name) => { const input = ownField(name); return input.type === "checkbox" ? input.checked : input.value; };
const saving = { base: null, own: {}, timer: 0, queue: Promise.resolve(), refused: new Map(), undo: null, undoTimer: 0 };

/** Ungespeichertes in den Feldern mit eigenem Knopf: Name -> Wert. */
const openFields = () => Object.fromEntries(Object.keys(saving.own).filter((name) => ownValue(name) !== saving.own[name]).map((name) => [name, ownValue(name)]));
/** Diese Felder gelten ab jetzt als gespeichert. */
const ownSaved = (tab) => { for (const name of OWN_BUTTON[tab]) saving.own[name] = ownValue(name); };

/** Nach dem Füllen: Das ist der gespeicherte Stand. kept: Eingaben, die noch auf ihren Knopf warten. */
function startSaving(kept) {
  saving.base = autoValues();
  saving.refused.clear();
  for (const input of form.querySelectorAll("[aria-invalid]")) input.removeAttribute("aria-invalid");
  Object.keys(OWN_BUTTON).forEach(ownSaved);
  for (const [name, value] of Object.entries(kept)) { const input = ownField(name); if (input.type === "checkbox") input.checked = value; else input.value = value; }
  showOpen();
}

/** Alles, was von selbst gespeichert wird. */
function autoValues() {
  const values = collectSettings(), { engineer } = settingsUI.data.settings;
  for (const key of ["team", "setups"]) delete values[key];
  delete values.garage61.token;
  if (values.discord) values.discord = { display: values.discord.display };
  for (const key of ["pit_orders", "corner_names"]) if (key in engineer) values.engineer[key] = field(`engineer.${key}`).checked;
  if ("lang" in display) values.display = { lang: field("display.lang").value, theme: field("display.theme").value };
  if (values.friends) values.friends.list = values.friends.list.filter((f) => f.iracing_name || f.iracing_id);  // der Rest ist noch nicht fertig
  if (values.teams) values.teams = { active: values.teams.active };
  return values;
}
const inputsOf = (path) => [...form.querySelectorAll(`[name="${path}"]`)];
/** Ein gespeicherter Freund, dem gerade Name und ID fehlen: lieber nichts speichern als ihn löschen. */
const friendLost = () => friendRows().some((row) => (row.before.iracing_name || row.before.iracing_id) && !friendName(row) && !friendInput(row, "id").value.trim());
const friendUnfinished = () => friendRows().some((row) => !friendName(row) && !friendInput(row, "id").value.trim() && friendInput(row, "nickname").value.trim());

function autosave(delay = 200) {
  clearTimeout(saving.timer);
  saving.timer = setTimeout(saveNow, delay);
}
/** Liefert false, wenn etwas nicht gespeichert werden konnte. */
function saveNow() {
  clearTimeout(saving.timer);
  return saving.queue = saving.queue.then(saveChanges);
}
const ROSTER = new Set(["friends", "teams"]);  // gehören zusammen: In der Freundesliste stehen die Namen der Teams
function changedValues() {
  const now = autoValues(), changes = [];
  for (const [section, values] of Object.entries(now)) for (const [key, value] of Object.entries(values)) {
    const path = `${section}.${key}`, old = saving.base[section]?.[key], json = JSON.stringify(value);
    if (json !== JSON.stringify(old)) changes.push({ section, key, path, value, old, json });
    else { saving.refused.delete(path); inputsOf(path).forEach((input) => input.removeAttribute("aria-invalid")); }
  }
  return changes;
}
function changesPayload(changes) {
  const payload = {};
  for (const { section, key, value } of changes) (payload[section] ??= {})[key] = value;
  if (payload.friends || payload.teams) {
    payload.friends = { list: autoValues().friends.list, ...(settingsUI.data.settings.teams ? { teams: teams.map((x) => x.name) } : {}), ...payload.friends };
    if (settingsUI.data.settings.teams) payload.teams = { active: activeTeam?.name ?? "", was: Object.fromEntries(teams.map((x) => [x.name, x.saved])) };
  }
  return payload;
}
function markRefused({ path, json }) {
  saving.refused.set(path, json);
  inputsOf(path).forEach((input) => input.setAttribute("aria-invalid", "true"));
}
async function saveChanges() {
  if (!saving.base) return true;
  const changes = changedValues(), done = [];
  let problem = "";
  const good = changes.filter((change) => {
    const wrong = inputsOf(change.path).find((input) => !input.validity.valid);
    if (wrong) problem = t("set.invalid").replace("{field}", () => (wrong.closest("label")?.querySelector("span")?.textContent ?? "").trim()).replace("{why}", () => wrong.validationMessage);
    else if (ROSTER.has(change.section) && friendLost()) problem = t("set.friendLost");
    if (wrong) markRefused(change);
    return !wrong && !(ROSTER.has(change.section) && friendLost()) && saving.refused.get(change.path) !== change.json;
  });
  const send = async (group) => {
    const roster = group.some((x) => ROSTER.has(x.section)), sent = roster ? teams.map((x) => [x, x.name]) : [];
    settingsUI.data = await sendJSON("/api/settings", "PUT", changesPayload(group));
    for (const { section, key, path, value } of group) {
      (saving.base[section] ??= {})[key] = value;
      saving.refused.delete(path);
      inputsOf(path).forEach((input) => input.removeAttribute("aria-invalid"));
    }
    if (roster) rosterSaved(sent);
    done.push(...group);
  };
  if (good.length) {
    try {
      await send(good);
    } catch (err) {
      problem = String(err.message || err);
      if (err.status >= 400 && err.status < 500) {  // ein falscher Wert soll die anderen nicht aufhalten
        const groups = [...good.filter((x) => !ROSTER.has(x.section)).map((x) => [x]), good.filter((x) => ROSTER.has(x.section))].filter((x) => x.length);
        for (const group of groups) await send(group).catch((why) => { problem = String(why.message || why); group.forEach(markRefused); });
      } else problem = t("set.noAnswer");
    }
  }
  if (done.length) showSavedChanges(done);
  if (problem) setMessage(problem, true);
  else if (done.length) {
    setMessage(friendUnfinished() ? t("set.friendOpen") : settingsUI.data.live ? t("set.savedLive") : t("set.saved"));
    offerUndo(done);
  } else if (friendUnfinished()) setMessage(t("set.friendOpen"));
  else if (!good.length && document.getElementById("set-message").dataset.typing) setMessage("");  // doch nichts geändert
  delete document.getElementById("set-message").dataset.typing;
  return !problem;
}
/** sent: [Team, Name beim Senden] */
function rosterSaved(sent) {
  const { stints, teams: saved } = settingsUI.data.settings;
  for (const row of friendRows()) if (friendName(row) || friendInput(row, "id").value.trim()) row.before = { ...row.before, iracing_name: friendName(row), iracing_id: Number(friendInput(row, "id").value) };
  if (!saved) return;
  for (const [team, name] of sent) {
    const fresh = !team.saved;
    team.saved = name;
    if (fresh || !planOpen(team)) team.plan = (name === saved.active ? stints : saved.plans[name]) ?? team.plan;
  }
  showTeam();
}
/** Folgen auf dieser Seite, ohne das Formular neu zu füllen. */
function showSavedChanges(changes) {
  const has = (...names) => changes.some((x) => names.includes(x.section)), shown = Object.fromEntries(changes.filter((x) => x.section === "display").map((x) => [x.key, x.value]));
  showDependents();
  Object.assign(display, shown);
  if ("theme" in shown) applyTheme(display.theme);
  if ("lang" in shown) setLang(display.lang);  // füllt auch die Einstellungen neu
  else if (has("garage61", "discord", "asetek", "friends", "teams")) markIntegrations();
  if (has("app")) { loadStorage(); checkUpdate(); }
  if (has("asetek")) loadAsetek();
  if (has("maira")) loadMaira();
}

const UNDO_MS = 20000;
function offerUndo(changes) {
  const button = document.getElementById("set-undo");
  clearTimeout(saving.undoTimer);
  const teamsChanged = changes?.some((x) => x.section === "teams" || x.path === "friends.teams");  // der Plan eines gelöschten Teams ist weg
  saving.undo = changes && !teamsChanged ? changes : null;
  button.hidden = !saving.undo;
  if (saving.undo) saving.undoTimer = setTimeout(() => offerUndo(null), UNDO_MS);
}
document.getElementById("set-undo").addEventListener("click", async () => {
  const last = saving.undo;
  offerUndo(null);
  if (!last) return;
  await (saving.queue = saving.queue.then(async () => {
    try {
      const back = last.map((x) => ({ ...x, value: x.old }));
      settingsUI.data = await sendJSON("/api/settings", "PUT", changesPayload(back));
      showSavedChanges(back);
      fillSettings();
      setMessage(t("set.undone"));
    } catch (err) {
      setMessage(String(err.message || err), true);
    }
    return true;
  }));
  selectedTab(settingsTabs)?.focus();  // der Knopf ist verschwunden
});

/** Was noch auf seinen Knopf wartet: [Seite, Text]. */
function openDrafts() {
  const names = Object.keys(openFields());
  const found = Object.entries(OWN_BUTTON).filter(([, fields]) => fields.some((name) => names.includes(name))).map(([tab]) => [tab, t(`set.open_${tab}`)]);
  const team = teams.find(planOpen);
  return team ? [...found, ["stints", t("set.open_stints").replace("{team}", () => team.name)]] : found;
}
function showOpen() {
  if (!saving.base) return;
  const open = openDrafts(), note = document.getElementById("set-open"), tabs = new Set(open.map(([tab]) => tab));
  note.hidden = !open.length;
  if (open.length) {
    setText("set-open", open[0][1]);
    note.title = open.map(([, text]) => text).join("\n");
    note.dataset.tab = open[0][0];
  }
  for (const tab of settingsTabs) tab.classList.toggle("is-open", tabs.has(tabName(tab)));
  const gear = document.getElementById("settings-open");
  gear.classList.toggle("is-open", !!open.length);
  gear.title = [t("nav.settings"), ...open.map(([, text]) => text)].join("\n");
  for (const [tab, id] of Object.entries(SAVE_BUTTON)) document.getElementById(id).classList.toggle("btn-call", tabs.has(tab));
  for (const id of ["sp-save", "sp-discard"]) document.getElementById(id).disabled = !planOpen(viewed);
  document.getElementById("sp-save").classList.toggle("btn-call", planOpen(viewed));
}
document.getElementById("set-open").addEventListener("click", (e) => {
  const { tab } = e.currentTarget.dataset;
  if (tab === "stints" && !planOpen(viewed)) viewTeam(teams.find(planOpen));
  showSettingsTab(tab, true);
});
window.addEventListener("beforeunload", (e) => {
  if (!saving.leaving && settingsUI.loaded && openDrafts().length) e.preventDefault();
});

/** Seite zu, während noch etwas aussteht: im Hintergrund hinterherschicken. */
window.addEventListener("pagehide", () => {
  if (!saving.base) return;
  const changes = changedValues().filter((x) => inputsOf(x.path).every((input) => input.validity.valid) && saving.refused.get(x.path) !== x.json && !(ROSTER.has(x.section) && friendLost()));
  if (changes.length) fetch("/api/settings", { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(changesPayload(changes)) }).catch(() => {});
});

/** Alle Felder einer Karte gültig? Sonst zeigt der Browser, welches nicht. */
const panelValid = (id) => [...document.querySelectorAll(`#${id} :is(input, select)`)].every((input) => input.reportValidity());
/** Ein Schalter ohne den Rest seiner Karte: aus geht immer, an nur, wenn schon alles gespeichert ist. */
for (const [tab, needed] of [["discord", "client_id"], ["setups", "folder"]]) field(`${tab}.enabled`).addEventListener("change", async (e) => {
  const value = e.target.checked, name = `${tab}.enabled`, others = Object.keys(openFields()).some((x) => x !== name && OWN_BUTTON[tab].includes(x));
  if (value && (others || !settingsUI.data.settings[tab][needed])) return;
  await saveNow();
  try {
    settingsUI.data = await sendJSON("/api/settings", "PUT", { [tab]: { enabled: value } });
    saving.own[name] = value;
    showDependents();
    markIntegrations();
    setMessage(t("set.saved"));
  } catch (err) {
    setMessage(String(err.message || err), true);
  }
  showOpen();
  if (tab === "discord") loadDiscord(); else loadSetupSync();
});
document.getElementById("sp-save").addEventListener("click", async () => {
  if (!panelValid("set-panel-stints")) return;
  await saveNow();  // das Team selbst könnte neu sein
  const team = viewed, { for_team, ...plan } = collectStints();
  const saved = await saveSettings({ teams: { plans: { [team.name]: stintsDirty(team) ? plan : { enabled: plan.enabled, window_laps: plan.window_laps } } } },
    () => { team.draft = team.loaded = team.full = null; });
  if (saved) document.getElementById("set-tab-stints").focus();
});
document.getElementById("sp-discard").addEventListener("click", () => {
  const team = viewed;
  team.draft = team.loaded = team.full = null;
  viewTeam(team);
  showShared("");
  document.getElementById("set-tab-stints").focus();
});

/** Für die Karten mit eigenem Knopf. done: läuft nach dem Speichern und vor dem neuen Füllen. */
async function saveSettings(payload, done) {
  if (!await mayReplacePlan(payload)) return false;
  await saveNow();
  try {
    settingsUI.data = await sendJSON("/api/settings", "PUT", payload);
    done?.();
    fillSettings();
    readMode(settingsUI.data.settings);
    renderMode();
    markIntegrations();
    showShared("");
    setMessage(settingsUI.data.live ? t("set.savedLive") : t("set.saved"));
    return true;
  } catch (err) {
    setMessage(String(err.message || err), true);
    return false;
  }
}

async function checkG61() {
  const box = document.getElementById("set-g61-status");
  box.hidden = false;
  box.className = "notice";
  box.textContent = t("g61.loading");
  let st;
  try {
    st = await getJSON("/api/garage61/status?refresh=1");
  } catch (err) {
    st = { configured: true, ok: false, error: String(err.message || err) };
  }
  if (!st.configured) { box.className = "notice notice-error"; box.textContent = t("g61.noToken"); return; }
  if (!st.ok) { box.className = "notice notice-error"; box.textContent = st.error; return; }
  settingsUI.teams = st.teams || [];
  fillTeams(field("garage61.team").value || settingsUI.data?.settings.garage61.team);
  box.className = st.driving_data ? "notice notice-ok" : "notice notice-error";
  const lines = [
    `${t("set.g61Ok")} ${st.user} · ${t("set.g61Plan")}: ${st.plan ?? "—"}`,
    `${t("set.g61Perms")}: ${st.permissions.length ? st.permissions.join(", ") : "—"}`,
  ];
  if (!st.driving_data) lines.push(t("set.g61NoDriving"));
  box.replaceChildren(...lines.map((l) => el("div", { text: l })));
}

// Stand der Verbindung, solange die Seite offen ist
async function loadDiscord() {
  const box = document.getElementById("dc-status");
  if (!settingsUI.data?.settings.discord) { box.className = "notice"; box.textContent = t("dc.restart"); return; }
  const d = await getJSON("/api/discord").catch(() => null);
  if (!d) return;
  showDiscord(box, d);
}
const discordLevel = (d) => d.state === "ok" || d.state === "off" ? d.state : ["error", "denied", "login"].includes(d.state) ? "bad" : "wait";
function discordText(d) {
  const people = d.in_channel ? `: ${d.members.map((m) => m.name).join(", ")}` : "";
  return [t(`dc.${d.state}`), d.state === "error" ? d.message : d.state === "ok" ? discordChannel(d) + people : ""].filter(Boolean).join(" ");
}
/** Symbol in der Titelleiste; im Sprachkanal ist es ausgefüllt. */
function markDiscordState(d) {
  markIntegration("discord", discordLevel(d), discordText(d));
  document.querySelector('[data-integration="discord"]').toggleAttribute("data-in-channel", d.state === "ok" && !!d.in_channel);
}
function showDiscord(box, d) {
  const level = discordLevel(d), text = discordText(d);
  box.className = `notice ${level === "ok" ? "notice-ok" : level === "bad" ? "notice-error" : ""}`;
  if (box.textContent !== text) box.textContent = text;
  markDiscordState(d);
}
/** Kommen Werte aus MAIRA an? */
async function loadMaira() {
  const box = document.getElementById("mr-status"), m = settingsUI.data?.settings.maira ? await getJSON("/api/maira").catch(() => null) : { state: "restart" };
  if (!m) return;
  box.className = `notice ${m.state === "ok" ? "notice-ok" : m.state === "version" ? "notice-error" : ""}`;
  const text = t(m.state === "restart" ? "dc.restart" : `mr.${m.state}`).replace("{s}", m.strength).replace("{c}", m.clipping_pct);
  if (box.textContent !== text) box.textContent = text;
}
/** Stand der Verbindung zum Broker und wer sonst verbunden ist. */
async function loadTeamLink() {
  const box = document.getElementById("tl-status"), d = await getJSON("/api/team").catch(() => null);
  if (!d) {  // älterer Server
    markIntegration("team", "off", t("dc.restart"));
    box.className = "notice";
    box.textContent = t("dc.restart");
    return;
  }
  syncTeamPlan(d);
  const level = teamLevel(d.state);
  const text = [t(`tl.${d.state}`), d.state === "error" ? t(`tl.err_${d.error}`) : "",
    d.state === "ok" ? (d.peers.length ? t("tl.connected") + ":" : t("tl.alone")) : ""].filter(Boolean).join(" ");
  box.className = `notice ${level === "ok" ? "notice-ok" : level === "bad" ? "notice-error" : ""}`;
  if (box.textContent !== text) box.textContent = text;
  markIntegration("team", level, [text, d.peers.map((p) => p.name + (p.driving ? ` (${t("tl.driving")})` : "")).join(", ")].filter(Boolean).join(" "));
  document.querySelector('[data-integration="team"]').toggleAttribute("data-mates", d.state === "ok" && d.peers.length > 0);  // ausgefüllt: du bist nicht allein
  showPeers(document.getElementById("tl-peers"), d.state === "ok" && (d.peers.length || d.sending) ? teamList(d) : []);
}
const panelShown = (id) => !document.hidden && !form.hidden && document.getElementById(id).offsetParent;
setInterval(() => { if (panelShown("set-panel-discord")) loadDiscord(); }, 1000);
setInterval(() => { if (panelShown("set-panel-maira")) loadMaira(); }, 1000);
setInterval(() => { if (panelShown("set-panel-connection") || panelShown("set-panel-stints")) loadTeamLink(); }, 1000);
async function loadIracingUser() {
  try { iracingUser = (await getJSON("/api/live")).user ?? null; } catch { return; }  // Anwendung gerade nicht da: Anzeige stehen lassen
  showProfile();
}
setInterval(() => { if (settingsUI.data && panelShown("set-panel-profile")) loadIracingUser(); }, 1000);

/** iRacing braucht keine Einstellungen: nur prüfen, wie weit die Verbindung ist. Die Startseite zeigt die Leiste und nur Fehler als Text. */
const IR_STEPS = ["iracing", "sim", "session", "driving"];
const IR_STATES = ["waiting", ...IR_STEPS];
/** Die Zustände über der Live-Ansicht, bis Telemetrie kommt; hervorgehoben ist der jetzige.
 *  #view-live[data-stage] (Zahl der erreichten Schritte) steuert, was dazu passt.
 *  Ohne Windows gibt es keine Schritte: dann steht vorn der Grund, der Rest ist ausgegraut. */
function renderStage() {
  const s = live.last, bar = document.getElementById("live-stage");
  const usable = s?.available && !s.demo?.running;
  const stage = usable ? live.stage : null;
  const unsupported = Boolean(usable && live.unsupported && !s.connected);
  document.getElementById("view-live").dataset.stage = stage ?? "";
  bar.hidden = !!s?.waiting || !unsupported && (stage == null || stage >= IR_STEPS.length || (s.connected && stage < 3));  // eine der Antworten ist veraltet
  const key = `${getLang()}|${unsupported ? "unsupported" : stage}`;
  if (bar.hidden || bar.dataset.key === key) return;
  bar.dataset.key = key;
  bar.setAttribute("aria-label", t("ir.stages"));
  if (unsupported) {
    bar.replaceChildren(...IR_STATES.map((name, i) => el("li", { class: i ? "off" : "blocked" }, [
      el("b", { "aria-hidden": "true", text: i ? "–" : "!" }),
      el("span", { text: t(i ? `ir.step_${name}` : "ir.windowsOnly") }),
      i > 0 && el("span", { class: "sr-only", text: ` ${t("ir.notHere")}` })].filter(Boolean))));
    return;
  }
  bar.replaceChildren(...IR_STATES.map((name, i) => {
    const li = el("li", { class: i < stage ? "done" : i === stage ? "now" : "" }, [
      el("b", { "aria-hidden": "true", text: i < stage ? "✓" : String(i + 1) }),
      el("span", { text: t(`ir.step_${name}`) }),
      i !== stage && el("span", { class: "sr-only", text: ` ${t(i < stage ? "ir.done" : "ir.open")}` })].filter(Boolean));
    if (i === stage) li.setAttribute("aria-current", "step");
    return li;
  }));
}
/** Was iRacing seit einem Update anders liefert: kurz in der Live-Ansicht, einzeln in den Einstellungen. */
function renderDeviations(list = []) {
  const note = document.getElementById("live-deviations"), box = document.getElementById("ir-deviations");
  note.hidden = box.hidden = !list.length;
  if (!list.length) return;
  const text = (d) => t(`ir.dev_${d.problem}`).replace("{name}", d.name).replace("{unit}", d.unit || "–").replace("{expected}", d.expected || "–");
  const shown = list.slice(0, 8).map(text).join(", ") + (list.length > 8 ? ` … (+${list.length - 8})` : "");
  setText("live-deviations-text", t("ir.devLive").replace("{n}", list.length));
  setText("ir-deviations", `${t("ir.devTitle")} ${shown}. ${t("ir.devHelp")}`);
}
async function loadIracing() {
  const c = await getJSON("/api/iracing").catch(() => null);
  const state = c?.state || "restart";  // Anwendung antwortet nicht oder ist älter als diese Seite
  const connected = state === "driving" || state === "garage";
  renderDeviations(c?.deviations);
  const text = [connected ? `${t("ir.ok")} ${[c.track, c.car, c.build && `iRacing ${c.build}`].filter(Boolean).join(", ")}.` : "", t(`ir.${state}`)].filter(Boolean).join(" ");
  for (const box of document.querySelectorAll("[data-ir-status]")) {
    box.className = `notice ${connected ? "notice-ok" : ["service", "library"].includes(state) ? "notice-error" : ""}`;
    if (box.textContent !== text) box.textContent = text;
  }
  document.getElementById("start-ir").hidden = !["service", "library"].includes(state);  // alles andere zeigt die Leiste darüber
  const steps = c?.steps;
  live.unsupported = state === "unsupported";
  live.stage = steps ? Object.values(steps).filter(Boolean).length : null;
  renderStage();
  const key = JSON.stringify([steps, document.documentElement.lang]);
  for (const list of document.querySelectorAll("[data-ir-steps]")) {
    list.hidden = !steps;
    if (!steps || list.dataset.key === key) continue;
    list.dataset.key = key;
    list.replaceChildren(...Object.values(steps).map((done, i) => el("li", { class: done ? "done" : "" }, [
      el("span", { class: "mark", role: "img", "aria-label": t(done ? "ir.done" : "ir.open"), text: done ? "✓" : "–" }),
      el("span", { text: t(`ir.step_${IR_STEPS[i]}`) })])));
  }
}
/** Asetek: RaceHub verrät das aktive Preset nicht, deshalb bestätigt es der Fahrer. */
const asText = (key, c) => t(key).replace("{preset}", () => c.preset).replace("{loaded}", () => c.loaded).replace("{car}", () => c.car);
async function loadAsetek() {
  renderAsetek(await getJSON("/api/asetek").catch(() => null));
}
function renderAsetek(a) {
  const check = a?.check;
  const missing = a?.enabled ? [a.wheelbase === false && t("as.noWheelbase"), a.racehub === false && t("as.noRacehub")].filter(Boolean) : [];
  const text = !a ? t("dc.restart") : !a.enabled ? t("dc.off") : [asText(`as.${check.state}`, check), ...missing].join(" ");
  const level = !a?.enabled ? "off" : check.state === "mismatch" || missing.length ? "bad" : ["ok", "idle"].includes(check.state) ? "ok" : "wait";
  markIntegration("asetek", level, text);
  for (const box of document.querySelectorAll("[data-as-status]")) {
    box.className = `notice ${level === "bad" ? "notice-error" : check?.state === "ok" ? "notice-ok" : ""}`;
    if (box.textContent !== text) box.textContent = text;
  }
  const key = JSON.stringify([a?.names, a?.loaded, getLang()]);
  for (const label of document.querySelectorAll("[data-as-loaded]")) {
    label.hidden = !a?.enabled || !a.names.length;
    const select = label.querySelector("select");
    if (!a || select.dataset.key === key) continue;
    select.dataset.key = key;
    select.replaceChildren(...["", ...a.names].map((value) => el("option", { value, text: value || t("as.unknown") })));
    select.value = a.loaded;
  }
}
async function confirmPreset(loaded) {
  const a = await sendJSON("/api/asetek", "POST", { loaded }).catch(() => null);
  if (a) renderAsetek(a);
}
for (const select of document.querySelectorAll("[data-as-select]")) select.addEventListener("change", () => confirmPreset(select.value));
document.querySelector("#live-asetek button").addEventListener("click", () => {
  const c = live.last?.asetek;
  if (c) confirmPreset(c.preset);
});
/** Hinweis über der Live-Ansicht, bis das passende Preset bestätigt ist. */
function renderPresetWarning(c) {
  const box = document.getElementById("live-asetek");
  box.hidden = !["mismatch", "unconfirmed"].includes(c?.state);
  if (box.hidden) return;
  const [text, button] = box.children;
  for (const [node, key] of [[text, `as.${c.state}`], [button, "as.confirm"]]) {
    const value = asText(key, c);
    if (node.textContent !== value) node.textContent = value;
  }
}
function carRow(car = "", preset = "") {
  const input = (label, attrs) => el("input", { type: "text", autocomplete: "off", spellcheck: "false", "aria-label": t(label), placeholder: t(label), ...attrs });
  const row = el("div", { class: "as-car" }, [
    input("as.car", { value: car, maxlength: 80, list: "as-car-names" }), input("as.preset", { value: preset, maxlength: 40, list: "as-names" }),
    el("button", { type: "button", class: "btn btn-delete", text: "×", title: t("fr.remove"), "aria-label": `${t("fr.remove")}: ${car}`, onclick: () => { row.remove(); autosave(); } })]);
  return row;
}
document.getElementById("as-add").addEventListener("click", () => {
  const row = carRow();
  document.getElementById("as-cars").append(row);
  row.querySelector("input").focus();
});
const AS_KINDS = ["formula", "gt", "prototype", "cup", "oval"];
function fillAsetek(a) {
  for (const input of document.querySelectorAll("#set-panel-asetek :is(input, button, select)")) input.disabled = !a;  // ältere App läuft noch
  field("asetek.enabled").checked = !!a?.enabled;
  for (const kind of AS_KINDS) field(`asetek.presets.${kind}`).value = a?.presets[kind] ?? "";
  document.getElementById("as-cars").replaceChildren(...Object.entries(a?.cars ?? {}).map(([car, preset]) => carRow(car, preset)));
  document.getElementById("as-names").replaceChildren(...[...new Set([...Object.values(a?.presets ?? {}), ...Object.values(a?.cars ?? {})])].filter(Boolean)
    .map((value) => el("option", { value })));
  getJSON("/api/sessions").catch(() => []).then((list) => document.getElementById("as-car-names").replaceChildren(
    ...[...new Set(list.map((s) => s.car).filter(Boolean))].map((value) => el("option", { value }))));
  loadAsetek();
}
function collectAsetek() {
  return { enabled: field("asetek.enabled").checked,
    presets: Object.fromEntries(AS_KINDS.map((kind) => [kind, field(`asetek.presets.${kind}`).value.trim()])),
    cars: Object.fromEntries([...document.querySelectorAll(".as-car")].map((row) => [...row.querySelectorAll("input")].map((x) => x.value.trim()))
      .filter(([car, preset]) => car && preset)) };
}
/** Abgleich des Setup-Ordners */
function fillSetupSync(s) {
  for (const input of document.querySelectorAll("#set-panel-setups :is(input, button.btn)")) input.disabled = !s;  // ältere App läuft noch
  field("setups.enabled").checked = !!s?.enabled;
  field("setups.folder").value = s?.folder ?? "";
  field("setups.iracing").value = s?.iracing ?? "";
  for (const key of ["only", "skip"]) document.getElementById(`ss-${key}`).value = (s?.[key] ?? []).join("; ");
  if (s) previewSetups();
  loadSetupSync();
}
const setupFilter = () => Object.fromEntries(["only", "skip"].map((key) => [key, document.getElementById(`ss-${key}`).value.split(";").map((x) => x.trim()).filter(Boolean)]));
let previewTimer, previewAsked = 0;
/** Auf wie viele Setups der Filter passt, auch schon vor dem Speichern. */
async function previewSetups() {
  const asked = ++previewAsked, p = await sendJSON("/api/setup-sync/preview", "POST", setupFilter()).catch(() => null);
  if (asked !== previewAsked) return;  // inzwischen weitergetippt
  setText("ss-preview", p?.total ? [t("ss.preview").replace("{n}", p.count).replace("{all}", p.total), p.count && p.count < p.total ? `${t("ss.examples")} ${p.examples.join(", ")}` : ""].filter(Boolean).join(" ") : "");
  setClass("ss-preview", p?.total && !p.count ? "small error-text" : "small");
}
for (const id of ["ss-only", "ss-skip"]) document.getElementById(id).addEventListener("input", () => { clearTimeout(previewTimer); previewTimer = setTimeout(previewSetups, 400); });
async function loadSetupSync() {
  renderSetupSync(await getJSON("/api/setup-sync").catch(() => null));
}
function renderSetupSync(s) {
  const failed = s?.state === "ok" && s.failed_count ? `${t("ss.failed").replace("{n}", s.failed_count)} ${s.failed.map((f) => `${f.name} (${f.error})`).join(", ")}` : "";
  const text = !s ? t("dc.restart") : s.progress && s.state !== "off" ? t("ss.busy").replace("{i}", s.progress[0]).replace("{n}", s.progress[1])
    : [t(`ss.${s.state}`).replace("{n}", s.count).replace("{all}", s.total).replace("{t}", () => (s.last ? new Date(s.last * 1000).toLocaleTimeString(getLang(), { timeStyle: "short" }) : "–")), s.error, failed].filter(Boolean).join(" ");
  const level = !s || s.state === "off" ? "off" : failed || ["missing", "empty", "nested", "no_iracing", "error"].includes(s.state) ? "bad" : s.state === "unset" ? "wait" : "ok";
  markIntegration("setups", level, text);
  document.getElementById("ss-status").className = `notice ${level === "bad" ? "notice-error" : s?.state === "ok" ? "notice-ok" : ""}`;
  setText("ss-status", text);
  field("setups.iracing").placeholder = s?.found ?? "";
  document.getElementById("ss-refill").hidden = s?.state !== "empty";
  for (const button of document.querySelectorAll("[data-pick]")) button.hidden = !s?.pick;  // nur am Rechner der App
  const news = s && s.state !== "off" ? s.news : [], list = document.getElementById("ss-news"), key = JSON.stringify([news, getLang()]);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...news.map((n) => el("li", { text: `${new Date(n.time * 1000).toLocaleTimeString(getLang(), { timeStyle: "short" })} · ${n.folder ? `${n.folder}/` : ""}${n.name} ${t(n.to === "own" ? "ss.toOwn" : "ss.toShared")}${n.conflict ? ` ${t("ss.conflict")}` : ""}` })));
}
/** Das Fenster gehört Windows und nicht dem Browser: Nur so kommt der ganze Pfad an. */
for (const button of document.querySelectorAll("[data-pick]")) button.addEventListener("click", async () => {
  const input = field(`setups.${button.dataset.pick}`);
  button.disabled = true;
  try {
    const { folder } = await sendJSON("/api/pick-folder", "POST", { title: t(`ss.pick_${button.dataset.pick}`), folder: input.value.trim() || (button.dataset.pick === "iracing" ? input.placeholder : "") });
    if (folder) {
      input.value = folder;
      input.dispatchEvent(new Event("input", { bubbles: true }));  // wie getippt
    }
  } catch (err) {
    setMessage(String(err.message || err), true);
  }
  button.disabled = false;
  button.focus();
});
document.getElementById("ss-now").addEventListener("click", async () => {
  if (!panelValid("set-panel-setups") || !(await saveSettings({ setups: collectSettings().setups }, () => ownSaved("setups")))) return;
  await sendJSON("/api/setup-sync", "POST", {}).catch((err) => setMessage(String(err.message || err), true));
  loadSetupSync();
});
document.getElementById("ss-refill").addEventListener("click", async () => {
  await sendJSON("/api/setup-sync", "POST", { refill: true }).catch((err) => setMessage(String(err.message || err), true));
  loadSetupSync();
});
setInterval(() => { if (panelShown("set-panel-setups")) loadSetupSync(); }, 1500);

const liveShown = () => !document.hidden && document.getElementById("view-live").offsetParent;
setInterval(() => { if (panelShown("set-panel-iracing") || liveShown()) loadIracing(); }, 2000);

/** Symbole in der Titelleiste. level: ok = verbunden, wait = es fehlt noch etwas, bad = Fehler, off = ausgeschaltet. */
function markIntegration(name, level, text) {
  const link = document.querySelector(`[data-integration="${name}"]`), title = { garage61: "Garage61", discord: "Discord", asetek: "Asetek", setups: t("ss.title"), team: t("tl.title") }[name];
  link.dataset.level = level;
  link.title = `${title}: ${text}`;
  link.setAttribute("aria-label", link.title);
}
async function markG61() {  // der Server fragt Garage61 höchstens alle 5 Minuten
  const st = await getJSON("/api/garage61/status").catch(() => null);
  if (!st) markIntegration("garage61", "off", t("dc.restart"));
  else if (!st.configured) markIntegration("garage61", "off", t("start.g61None"));
  else if (!st.ok) markIntegration("garage61", "bad", st.error);
  else markIntegration("garage61", st.driving_data ? "ok" : "bad", `${t("set.g61Ok")} ${st.user}.${st.driving_data ? "" : ` ${t("set.g61NoDriving")}`}`);
}
async function markDiscord() {
  const d = await getJSON("/api/discord").catch(() => null);
  if (d?.state) markDiscordState(d);
  else markIntegration("discord", "off", t("dc.restart"));
}
function markIntegrations() {
  markG61();
  markDiscord();
  loadAsetek();
  loadSetupSync();
  loadTeamLink();
}
setInterval(() => { if (!document.hidden && !appDown) markDiscord(); }, 3000);
setInterval(() => { if (!document.hidden && !appDown) loadTeamLink(); }, 3000);
setInterval(() => { if (!document.hidden && !appDown) loadAsetek(); }, 5000);
setInterval(() => { if (!document.hidden && !appDown) loadSetupSync(); }, 10000);
setInterval(() => { if (!document.hidden && !appDown) markG61(); }, 60000);

/** Ohne die Prüfung gibt es nichts anzusagen. */
function updateVoiceUsable() { field("app.update_voice").disabled = !field("app.update_check").checked; }
field("app.update_check").addEventListener("change", updateVoiceUsable);

/** Ohne Grenze gibt es nichts zu melden und nichts aufzuräumen. */
function storageUsable() {
  for (const key of ["storage_notice", "storage_voice", "storage_cleanup"]) field(`app.${key}`).disabled = !(Number(field("app.storage_gb").value) > 0);
}
field("app.storage_gb").addEventListener("input", storageUsable);

const fmtBytes = (n) => (n < 1e9 ? `${fmtNumber(n / 1e6)} MB` : `${fmtNumber(n / 1e9, 1)} GB`);
let storage = null;
/** Datenmenge der Aufzeichnungen; ein älterer Server kennt die Adresse nicht. */
async function loadStorage(request = getJSON("/api/storage")) {
  const s = storage = await request.catch(() => null);
  const old = s?.removable, fill = (key, n, bytes) => sfText(key, { n, size: fmtBytes(bytes), limit: s.limit_gb, days: s.keep_days });
  for (const id of ["app-storage", "live-storage"]) document.getElementById(id).hidden = !(s?.over && s.notice);
  document.getElementById("store-tidy").hidden = !old?.count;
  if (!s) return;
  setText("store-state", !s.limit_gb ? t("store.off") : !s.over ? fill("store.ok", 0, 0) : old.count ? fill("store.over", old.count, old.bytes) : fill("store.overYoung", 0, 0));
  setClass("store-state", s.over ? "error-text" : s.limit_gb ? "good-text" : "");
  setText("live-storage-text", fill("store.live", 0, s.bytes));
  setText("store-size", fmtBytes(s.bytes));
  setText("store-sessions", String(s.sessions));
  setText("store-removed", s.removed ? fill("store.removed", s.removed.count, s.removed.bytes) : "");
}
document.getElementById("store-tidy").addEventListener("click", async () => {
  const { count, bytes, until } = storage.removable;
  const text = sfText("store.confirm", { n: count, size: fmtBytes(bytes), day: new Date(`${until}T12:00`).toLocaleDateString(getLang(), { dateStyle: "medium" }) });
  if (!await askConfirm(text, t("store.confirmOk"))) return;
  try {
    await loadStorage(Promise.resolve(await sendJSON("/api/storage", "POST", {})));
  } catch (err) { showError(err); }
});
setInterval(() => { if (!document.hidden && !appDown) loadStorage(); }, 30 * 60000);

/** Läuft die neueste Version? Der Server fragt GitHub höchstens alle paar Stunden. */
let updateTimer;
async function checkUpdate(now = false) {
  clearTimeout(updateTimer);
  const up = await (now ? sendJSON("/api/update", "POST", {}) : getJSON("/api/update")).catch(() => null);
  clearTimeout(updateTimer);
  if (up?.busy || up?.install?.step) updateTimer = setTimeout(checkUpdate, 1000);
  if (up) update.last = up;
  renderInstall(up);
  const badge = document.getElementById("app-update"), link = document.getElementById("update-link");
  const outdated = up?.state === "outdated";
  const text = !up || up.busy && !outdated ? t("update.busy")
    : outdated ? (up.latest ? t("update.release").replace("{v}", up.latest) : t(up.commits === 1 ? "update.commit" : "update.commits").replace("{n}", up.commits))
      : t(`update.${up.state}`);
  badge.hidden = !outdated;
  badge.title = outdated ? text : "";
  document.getElementById("live-update").hidden = !outdated;
  setText("live-update-text", text);
  setText("update-state", text);
  setClass("update-state", outdated ? "error-text" : up?.state === "current" ? "good-text" : "");
  const failed = !up || up.busy ? null : up.failed ?? (up.state === "error" ? { reason: "offline" } : null);
  document.getElementById("update-failed").hidden = !failed;
  document.getElementById("update-state").hidden = !!failed && up.state === "error";  // dasselbe steht schon im Kasten
  if (failed) {
    const until = failed.until ? new Date(failed.until * 1000).toLocaleTimeString(getLang(), { timeStyle: "short" }) : "";
    setText("update-failed-title", t(failed.reason === "limit" ? "update.limit" : "update.error"));
    setText("update-failed-text", failed.reason !== "limit" ? t("update.errorHint") : `${t("update.limitHint")} ${until ? t("update.limitUntil").replace("{time}", until) : ""}`.trim());
  }
  link.hidden = !outdated;
  if (outdated) link.href = up.url;
  const day = (when) => (when ? new Date(when).toLocaleString(getLang(), { dateStyle: "medium", timeStyle: "short" }) : "");
  setText("update-how", up ? t(up.install ? "update.howClick" : up.installed ? "update.howInstaller" : "update.howGit") : "");
  setText("update-mine", up?.version ?? "–");
  setText("update-mine-date", day(up?.date));
  setText("update-main", up?.main?.version ?? "–");
  setText("update-main-date", day(up?.main?.date));
  setText("update-main-title", up?.main?.title ?? "");
  setText("update-release", up?.release ?? "–");
  setText("update-checked", up?.checked ? day(up.checked * 1000) : t("update.never"));
}
setInterval(() => { if (!document.hidden && !appDown) checkUpdate(); }, 30 * 60000);
setInterval(() => { if (!appDown && update.last?.install && !update.last.install.step && panelShown("set-panel-updates")) checkUpdate(); }, 3000);  // ob gerade jemand fährt

/** Installieren auf Klick; install fehlt, wenn die App nicht mit dem Windows-Installer eingerichtet ist oder nichts Neues da ist. */
function renderInstall(up) {
  const s = up?.install, button = document.getElementById("update-install"), progress = document.getElementById("update-progress");
  if (!s) {
    if (up) { button.hidden = progress.hidden = true; setText("update-install-state", ""); }  // ohne Antwort bleibt der letzte Stand stehen
    return;
  }
  if (s.step === "install") update.from ||= up.version;
  else if (s.error) update.from = "";
  button.hidden = false;
  button.textContent = t("update.install").replace("{v}", up.latest).replace("{mb}", s.size_mb);
  button.disabled = Boolean(s.step || s.blocked);
  progress.hidden = !s.step;
  if (s.progress == null) progress.removeAttribute("value");
  else progress.value = s.progress;
  setText("update-install-state", s.step ? t(`update.step_${s.step}`) : s.error ? t(`update.err_${s.error}`) : s.blocked ? t(`update.block_${s.blocked}`) : "");
  setClass("update-install-state", s.error && !s.step ? "error-text" : "muted");
}
document.getElementById("update-install").addEventListener("click", async () => {
  const { latest, version, install } = update.last, n = install.unsaved;
  const laps = n ? `\n\n${t(n === 1 ? "update.confirmLap" : "update.confirmLaps").replace("{n}", n)}` : "";
  if (!await askConfirm(t("update.confirm").replace("{v}", latest) + laps, t("update.confirmOk"))) return;
  update.from = version;
  try {
    const up = await sendJSON("/api/update/install", "POST", {});
    if (!up.install?.step) update.from = "";
    await checkUpdate();
  } catch (err) {
    update.from = "";
    showError(err);
  }
});
/** Nach dem Neustart: Eine neue Version bringt eine neue Seite mit. */
async function afterUpdate() {
  const before = update.from;
  update.from = "";
  const up = await getJSON("/api/update").catch(() => null);
  saving.leaving = !!up && up.version !== before;  // vor dem Update wurde schon gefragt
  if (saving.leaving) location.reload();
  else checkUpdate();
}
document.getElementById("update-now").addEventListener("click", () => checkUpdate(true));
for (const [id, tab] of [["app-update", "updates"], ["app-storage", "data"]]) document.getElementById(id).addEventListener("click", (e) => {
  if (!location.hash.startsWith("#settings") || form.hidden) return;
  e.preventDefault();  // Eingaben bleiben erhalten
  showSettingsTab(tab);
});
for (const link of document.querySelectorAll("[data-integration]")) link.addEventListener("click", (e) => {
  if (!location.hash.startsWith("#settings") || form.hidden) return;
  e.preventDefault();  // sonst würden die Einstellungen neu geladen
  showSettingsTab(link.hash.split("/")[1]);
});
document.getElementById("dc-connect").addEventListener("click", async () => {
  field("discord.enabled").checked = true;
  if (!panelValid("set-panel-discord") || !(await saveSettings({ discord: collectSettings().discord }, () => ownSaved("discord")))) return;
  await sendJSON("/api/discord", "POST", {}).catch((err) => setMessage(String(err.message || err), true));
  loadDiscord();
});
/** Der Schalter wirkt sofort, mit dem, was in der Karte steht; Ungespeichertes auf anderen Seiten bleibt stehen. */
field("team.enabled").addEventListener("change", async (e) => {
  const box = e.target, on = box.checked;
  box.disabled = true;
  try {
    const { settings } = await sendJSON("/api/settings", "PUT", { team: collectSettings().team });
    settingsUI.data.settings.team = settings.team;
    if (settings.team.password_set) {
      field("team.password").value = "";
      field("team.password").placeholder = t("dc.secretSet");
    }
    ownSaved("connection");
    document.getElementById("tl-clear").hidden = !settings.team.host && !settings.team.password_set;
    setMessage(t("set.saved"));
  } catch (err) {
    box.checked = !on;
    setMessage(String(err.message || err), true);
  }
  box.disabled = false;
  box.focus();
  loadTeamLink();
});
document.getElementById("tl-connect").addEventListener("click", async () => {
  field("team.enabled").checked = true;
  if (panelValid("set-panel-connection") && await saveSettings({ team: collectSettings().team }, () => ownSaved("connection"))) loadTeamLink();
});
document.getElementById("tl-clear").addEventListener("click", async () => {
  if (await askConfirm(t("tl.confirmClear"), t("ask.clear"))) saveSettings({ team: { enabled: false, host: "", user: "", password: "" } }, () => ownSaved("connection"));
});
document.getElementById("dc-clear").addEventListener("click", async () => {
  if (await askConfirm(t("dc.confirmClear"), t("ask.clear"))) saveSettings({ discord: { enabled: false, client_id: "", client_secret: "" } }, () => ownSaved("discord"));
});

// Ungültige Eingabe in einer verdeckten Seite: diese zeigen, sonst bliebe der Knopf ohne Wirkung und Meldung
form.addEventListener("invalid", (e) => {
  showSettingsTab(e.target.closest("[data-settings-panel]").dataset.settingsPanel);
}, true);
form.addEventListener("submit", (e) => { e.preventDefault(); saveNow(); });
form.addEventListener("change", (e) => {
  if (!Object.values(OWN_BUTTON).flat().includes(e.target.name || e.target.id) && !e.target.closest("#set-panel-stints")) autosave();
  showOpen();
});
form.addEventListener("input", (e) => {
  if (e.target.type === "range") updateOutputs();
  const own = Object.values(OWN_BUTTON).flat().includes(e.target.name || e.target.id) || e.target.closest("#set-panel-stints") || e.target.id === "tm-new";
  const typing = !own && e.target.matches("textarea, input:not([type=checkbox], [type=range])");
  setMessage(typing ? t("set.typing") : "");
  document.getElementById("set-message").dataset.typing = typing ? "1" : "";
  showOpen();
});
field("voice.lang").addEventListener("change", () => fillVoiceOptions(""));
field("garage61.drivers").addEventListener("change", () => fillTeams(field("garage61.team").value));
document.getElementById("set-g61-lap-clear").addEventListener("click", () => saveSettings({ garage61: { lap_id: "" } }));
const demoTrack = document.getElementById("demo-track");
const demoScenario = document.getElementById("demo-scenario");
let demoTracks = [], demoScenarios = [];
/** Demo in den Einstellungen; ohne laufende Anwendung (nur Dashboard) gibt es keine. */
async function loadDemoTracks() {
  const offer = await getJSON("/api/demo").catch(() => ({ tracks: [], scenarios: [] }));
  demoTracks = offer.tracks;
  demoScenarios = offer.scenarios || ["race"];
  document.getElementById("set-demo").hidden = !demoScenarios.length;
  if (!demoScenarios.length) return;
  renderDemoTracks();
  await checkDemo();
}
/** Starten geht nur, wenn weder eine Demo noch eine echte Session läuft; sonst steht der Grund da. */
async function checkDemo() {
  const demo = (await getJSON("/api/live").catch(() => null))?.demo;
  document.getElementById("demo-start").disabled = !demo?.available || demo.running;
  setText("demo-hint", t(!demo ? "demo.hint" : demo.running ? "demo.already" : demo.available ? "demo.hint" : "demo.blocked"));
}
setInterval(() => { if (panelShown("set-demo")) checkDemo(); }, 2000);
function renderDemoTracks() {
  const ids = [...demoTracks.map((d) => d.id), ""];
  const keep = demoTrack.options.length ? demoTrack.value : display.demo_track;
  demoTrack.replaceChildren(...demoTracks.map((d) => {
    const name = [d.track, d.config].filter(Boolean).join(", ");
    return el("option", { value: d.id, text: `${name} · ${d.car} · ${fmtTime(d.best)}` });
  }), el("option", { value: "", text: t("demo.invented") }));
  demoTrack.value = ids.includes(keep) ? keep : ids[0]; // sonst die zuletzt gefahrene Strecke
  const chosen = demoScenario.value || display.demo_scenario;
  demoScenario.replaceChildren(...demoScenarios.map((id) => el("option", { value: id, text: t(`demo.sc_${id}`) })));
  demoScenario.value = demoScenarios.includes(chosen) ? chosen : demoScenarios[0];
}
demoTrack.addEventListener("change", () => {
  saveDisplay({ demo_track: demoTrack.value });
});
demoScenario.addEventListener("change", () => saveDisplay({ demo_scenario: demoScenario.value }));
async function setDemo(action, button) {
  const error = document.getElementById(action === "start" ? "demo-start-error" : "demo-error");
  error.hidden = true;
  button.disabled = true;
  let started = false;
  try {
    await sendJSON("/api/demo", "POST", action === "start"
      ? { action, scenario: demoScenario.value || "race", ...(demoTrack.value ? { track: demoTrack.value } : {}) } : { action });
    await pollLive();
    started = action === "start";
  } catch (err) {
    error.textContent = String(err.message || err);
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
  if (started) location.hash = "#live";
}
for (const action of ["start", "stop"]) {
  const button = document.getElementById(`demo-${action}`);
  button.addEventListener("click", () => setDemo(action, button));
}
for (const button of document.querySelectorAll("[data-demo-skip]")) {
  button.addEventListener("click", async () => {
    const error = document.getElementById("demo-error");
    error.hidden = true;
    try {
      await sendJSON("/api/demo", "POST", { action: "skip", seconds: Number(button.dataset.demoSkip) });
    } catch (err) {
      error.textContent = String(err.message || err);
      error.hidden = false;
    }
  });
}
document.getElementById("live-ask-btn").addEventListener("click", async () => {
  const box = document.getElementById("live-ask-text");
  box.hidden = false;
  try {
    box.textContent = (await sendJSON("/api/next-corner", "POST", {})).text;
  } catch (err) {
    box.textContent = String(err.message || err);
  }
});
const BUTTON_ROWS = [...document.querySelectorAll("#set-panel-buttons [data-button]")];
const BUTTON_SETTINGS = { corner: "ask_button", corner_name: "corner_name_button", coaching: "coaching_button", practise: "practise_button", ahead: "ahead_button", behind: "behind_button", quiet: "quiet_button", tyres: "tyres_button", no_tyres: "no_tyres_button", refuel: "refuel_button", no_fuel: "no_fuel_button",
  tearoff: "tearoff_button", fast_repair: "fast_repair_button", no_service: "no_service_button", talk: "talk_button" };
const buttonHint = () => t(settingsUI.data.button_keys === false ? "ask.buttonHintJoy" : "ask.buttonHint");

function renderButtons() {
  useKeys(settingsUI.data);
  const labels = settingsUI.data.button_labels || { corner: settingsUI.data.ask_button_label };
  for (const row of BUTTON_ROWS) {
    const action = row.dataset.button;
    row.hidden = !(action in labels); // ältere App läuft noch: nur der Kurven-Knopf
    row.querySelector("b").textContent = labels[action] || t("ask.none");
    const clear = row.querySelector("[data-clear]");
    clear.hidden = !labels[action];
    clear.setAttribute("aria-label", `${t("ask.clear")}: ${row.querySelector(".field-label").textContent}`);
  }
}

// Tasten: Unter Windows liest sie die Anwendung, sonst diese Seite, solange sie im Vordergrund ist.
// F5 und F11 bleiben dem Browser. Die Zahlen sind die Tastencodes aus buttons.py.
const KEY_CODES = {
  ...Object.fromEntries(Array.from({ length: 24 }, (_, i) => [`F${i + 1}`, 0x70 + i]).filter(([k]) => k !== "F5" && k !== "F11")),
  ...Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`Numpad${i}`, 0x60 + i])),
  NumpadMultiply: 0x6A, NumpadAdd: 0x6B, NumpadSubtract: 0x6D, NumpadDecimal: 0x6E, NumpadDivide: 0x6F,
  PageUp: 0x21, PageDown: 0x22, End: 0x23, Home: 0x24, Insert: 0x2D, Pause: 0x13, ScrollLock: 0x91,
};
const keyUI = { actions: {}, learning: false }; // actions: "key:120" -> Abfrage

function useKeys(data) {
  keyUI.actions = data?.button_keys === false
    ? Object.fromEntries(Object.entries(BUTTON_SETTINGS).map(([action, key]) => [data.settings.engineer[key] ?? "", action])
      .filter(([binding]) => binding.startsWith("key:"))) : {};
}

const keyBinding = (e) => (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey || !(e.code in KEY_CODES) ? null : `key:${KEY_CODES[e.code]}`);

document.addEventListener("keydown", (e) => {
  const action = keyUI.actions[keyBinding(e)];
  const typing = e.target.matches?.("input:not([type=checkbox]), select, textarea") && !/^F\d/.test(e.code);
  if (!action || keyUI.learning || typing) return;
  e.preventDefault();
  if (e.repeat) return;
  if (action === "talk") {
    startTalk();
    return;
  }
  sendJSON("/api/button", "POST", { action }).catch((err) => {
    document.getElementById("set-ask-hint").textContent = `${err.message || err}.`;
  });
});

document.addEventListener("keyup", (e) => { if (`key:${KEY_CODES[e.code]}` === talk.key) stopTalk(); });

// Spracheingabe: Sprechtaste im Dashboard, Anzeige in der Kopfzeile, Karte in den Einstellungen
const TALK_SHOWN_MS = 5000;
const talk = { key: null, down: false, id: undefined, until: 0, timer: 0, poll: 0, sending: Promise.resolve() };

/** Der Reihe nach senden: Das Loslassen darf das Drücken nicht überholen. */
function sendTalk(action) {
  talk.sending = talk.sending.then(() => sendJSON("/api/listen", "POST", { action })).then(renderTalkStatus)
    .catch((err) => console.warn("Spracheingabe:", err));
}
function startTalk() {
  if (talk.down) return;
  talk.down = true;
  talk.key = Object.keys(keyUI.actions).find((k) => keyUI.actions[k] === "talk") ?? null;
  sendTalk("press");
}
function stopTalk() {
  if (!talk.down) return;
  talk.down = false;
  sendTalk("release");
}
window.addEventListener("blur", stopTalk); // das Loslassen käme sonst nicht mehr an

const talkText = (h) => h.kind === "silent" ? t("talk.silent") : h.text ? (getLang() === "de" ? `„${h.text}“` : `“${h.text}”`) : t("talk.unknown");

/** Kopfzeile: "Hört zu", danach ein paar Sekunden, was gehört wurde. */
function renderTalk(s) {
  const box = document.getElementById("talk-now"), id = s?.heard?.id ?? 0;
  if (talk.id !== undefined && id !== talk.id && id) {
    talk.until = Date.now() + TALK_SHOWN_MS;
    clearTimeout(talk.timer);
    talk.timer = setTimeout(() => { box.hidden = true; }, TALK_SHOWN_MS);
  }
  talk.id = id;
  const busy = s?.state === "listening" ? t("talk.listening") : s?.state === "thinking" ? t("talk.thinking") : "";
  const text = busy || (s?.heard && Date.now() < talk.until ? talkText(s.heard) : "");
  box.hidden = !text;
  if (text && box.lastElementChild.textContent !== text) box.lastElementChild.textContent = text;
}

/** Karte in den Einstellungen. */
function renderTalkStatus(s) {
  renderTalk(s.state === "off" ? null : s);
  document.getElementById("talk-model").hidden = s.model;
  const button = document.getElementById("talk-download"), progress = document.getElementById("talk-progress");
  button.textContent = t("talk.download").replace("{mb}", s.size_mb);
  button.disabled = s.progress != null;
  progress.hidden = s.progress == null;
  progress.value = s.progress ?? 0;
  const error = s.download_error || s.error;
  setText("talk-state", error ? `${error}.` : t(`talk.state_${!s.package ? "no_package" : !s.model ? "no_model" : s.state}`)
    + (s.unknown_names?.length ? ` ${t("talk.unknownNames").replace("{names}", () => s.unknown_names.join(", "))}` : ""));
  setText("talk-mute-state", ["no_discord", "consent"].includes(s.mute) ? t(`talk.mute_${s.mute}`) : "");
  document.getElementById("talk-try").disabled = ["off", "no_package", "no_model", "starting"].includes(s.state);
  const h = s.heard, meant = h?.intents?.map((i) => t(`talk.i_${i}`)).join(` ${t("talk.or")} `);
  trial.heard = h;
  renderFix(h);
  document.getElementById("talk-test").disabled = document.getElementById("talk-try").disabled;
  if (h && h.id !== trial.seen) {
    trial.seen = h.id;
    if (trialBox.open) trialHeard(h);
  }
  setText("talk-heard", !h ? "" : h.kind === "silent" || !h.text ? talkText(h) : `${talkText(h)} → ${meant || t("talk.unknown")}${h.answer ? `: ${h.answer}` : ""}`);
}

// Falsch Verstandenes zuordnen und Sprachtest. phrases = GET /api/phrases, bei einem älteren Server null
const trial = { phrases: null, step: 0, done: [], heard: null, seen: 0, alive: 0, timer: 0 };
const intentName = (i) => t(`talk.i_${i}`);

async function loadPhrases() {
  takePhrases(await getJSON("/api/phrases").catch(() => null));
}
function takePhrases(data) {
  trial.phrases = data;
  document.getElementById("talk-test").hidden = !data;
  if (!data) return;
  document.getElementById("talk-mean").replaceChildren(new Option(t("talk.choose"), ""), ...data.intents.filter((i) => i !== "pit").map((i) => new Option(intentName(i), i)));
  const own = Object.entries(data.own).flatMap(([intent, texts]) => texts.map((text) => ({ intent, text })));
  document.getElementById("talk-own").hidden = !own.length;
  document.querySelector("#talk-own ul").replaceChildren(...own.map(({ intent, text }) => el("li", { text: `${talkText({ text })} → ${intentName(intent)}` }, [
    el("button", { type: "button", text: "×", "aria-label": `${t("ask.clear")}: ${text}`, onclick: () => changePhrase({ intent, text, remove: true }) })])));
}
/** Liefert, ob es geklappt hat; sonst steht der Grund in der Meldung. */
async function changePhrase(change) {
  try {
    takePhrases(await sendJSON("/api/phrases", "POST", change));
    return true;
  } catch (err) {
    setText("talk-trial-result", `${err.message || err}.`);
    setMessage(String(err.message || err), true);
    return false;
  }
}

/** Unter dem Gehörten: „Falsch verstanden?“, auch wenn er sich sicher war. */
function renderFix(h) {
  const row = document.getElementById("talk-fix"), select = document.getElementById("talk-mean");
  row.hidden = !trial.phrases || !h?.text || row.dataset.fixed === String(h.id);
  if (row.dataset.id === String(h?.id)) return;
  row.dataset.id = h?.id;
  select.value = "";
}
document.getElementById("talk-mean").addEventListener("change", async (e) => {
  const row = document.getElementById("talk-fix"), intent = e.target.value, h = trial.heard;
  if (!intent || !h) return;
  if ((h.kind === "sure" && h.intents[0] === intent) || await changePhrase({ intent, text: h.text })) {
    row.dataset.fixed = h.id;
    row.hidden = true;
    setMessage(t("talk.learned").replace("{text}", () => talkText(h)).replace("{name}", intentName(intent)));
  }
});

const trialBox = document.getElementById("talk-trial");
function renderTrial() {
  const { sentences } = trial.phrases, now = sentences[trial.step], result = trial.done[trial.step];
  document.getElementById("talk-trial-steps").replaceChildren(...sentences.map((s, i) => el("li", {
    class: `${i === trial.step ? "is-now" : ""} ${trial.done[i] === true ? "is-good" : trial.done[i] === false ? "is-bad" : ""}`,
    "aria-label": `${s.text}: ${trial.done[i] === true ? t("talk.good") : trial.done[i] === false ? t("talk.bad") : "–"}` })));
  const good = trial.done.filter((x) => x === true).length;
  setText("talk-trial-sentence", now ? talkText(now) : t("talk.score").replace("{n}", good).replace("{of}", sentences.length));
  setText("talk-trial-hint", now ? t("talk.testHint").replace("{key}", () => settingsUI.data.button_labels?.talk || t("talk.below")) : t(good >= sentences.length - 1 ? "talk.scoreGood" : "talk.scoreBad"));
  document.getElementById("talk-trial-try").hidden = !now;
  document.getElementById("talk-trial-learn").hidden = !now || result !== false || !trial.heard?.text;
  document.getElementById("talk-trial-next").textContent = now ? t(result === undefined ? "talk.skip" : "talk.next") : t("talk.again");
}
function trialStep(step) {
  clearTimeout(trial.timer);
  if (step === 0) trial.done = [];
  trial.step = step;
  setText("talk-trial-result", "");
  renderTrial();
}
function trialHeard(h) {
  const now = trial.phrases.sentences[trial.step];
  if (!now) return;
  clearTimeout(trial.timer);
  const good = h.kind === "sure" && h.intents[0] === now.intent;
  trial.done[trial.step] = good;
  const meant = h.intents.map(intentName).join(` ${t("talk.or")} `);
  setText("talk-trial-result", good ? `✓ ${t("talk.good")}` : h.kind === "silent" || !h.text ? `${talkText(h)}. ${t("talk.checkMic")}` : `${talkText(h)} → ${meant || t("talk.unknown")}. ${t("talk.wrong")}`);
  renderTrial();
  if (good) trial.timer = setTimeout(() => trialStep(trial.step + 1), 1200);
}
document.getElementById("talk-test").addEventListener("click", async () => {
  await loadPhrases();
  if (!trial.phrases) return;
  const keep = () => sendJSON("/api/listen", "POST", { action: "trial" }).catch(() => {});  // läuft sonst nach 5 s ab
  await keep();
  trial.alive = setInterval(keep, 2000);
  trialStep(0);
  trialBox.showModal();
});
trialBox.addEventListener("close", () => {
  clearInterval(trial.alive);
  clearTimeout(trial.timer);
  sendJSON("/api/listen", "POST", { action: "trial_end" }).catch(() => {});
});
document.getElementById("talk-trial-close").addEventListener("click", () => trialBox.close());
document.getElementById("talk-trial-next").addEventListener("click", () => trialStep(trial.phrases.sentences[trial.step] ? trial.step + 1 : 0));
document.getElementById("talk-trial-learn").addEventListener("click", async () => {
  const now = trial.phrases.sentences[trial.step];
  if (!await changePhrase({ intent: now.intent, text: trial.heard.text })) return;
  trial.done[trial.step] = true;
  trialStep(trial.step + 1);
});

// Mikrofontest: Pegel des gewählten Mikrofons, auch vor dem Speichern und ohne Sprachmodell
const mic = { running: false, timer: 0 };
function renderMic(s) {
  mic.running = s.running;
  const bar = document.getElementById("mic-level"), text = document.getElementById("mic-result");
  document.getElementById("mic-test").hidden = false;
  document.getElementById("mic-start").textContent = t(s.running ? "talk.micStop" : "talk.micTest");
  bar.firstElementChild.style.width = `${s.level}%`;
  bar.setAttribute("aria-valuenow", s.level);
  bar.className = `mic-level ${s.result === "loud" ? "is-loud" : s.result === "good" ? "" : "is-quiet"}`;
  const waiting = s.running && ["silent", "quiet"].includes(s.result);  // Grundrauschen ist noch keine Sprache
  setText("mic-result", s.error ? `✗ ${s.error}` : !s.result ? "" : waiting ? t("talk.micSpeak") : `${s.result === "good" ? "✓" : s.result === "silent" ? "✗" : "!"} ${t(`talk.mic_${s.result}`)}`);
  text.className = s.error || (s.result === "silent" && !waiting) ? "is-bad" : s.result === "good" ? "is-good" : "";
}
async function pollMic() {
  clearTimeout(mic.timer);
  const s = await getJSON("/api/microphone").catch(() => null);  // ein älterer Server kennt den Test nicht
  if (!s) mic.running = false;
  else renderMic(s);
  clearTimeout(mic.timer);
  if (!mic.running) return;
  if (document.getElementById("set-talk").offsetParent) mic.timer = setTimeout(pollMic, 80);
  else testMic({ stop: true });
}
async function testMic(body) {
  clearTimeout(mic.timer);
  try {
    renderMic(await sendJSON("/api/microphone", "POST", body));
    pollMic();
  } catch (err) {
    setText("mic-result", String(err.message || err));
  }
}
document.getElementById("mic-start").addEventListener("click", () => testMic(mic.running ? { stop: true } : { microphone: field("listen.microphone").value }));
field("listen.microphone").addEventListener("change", (e) => { if (mic.running) testMic({ microphone: e.target.value }); });

/** Läuft nur, solange die Karte zu sehen ist. */
async function pollTalk(first = false) {
  clearTimeout(talk.poll);
  const card = document.getElementById("set-talk");
  if (card.hidden || !card.offsetParent) return;
  if (first) {
    loadPhrases();
    pollMic();
  }
  const s = await getJSON(`/api/listen${first ? "?microphones=1" : ""}`).catch(() => null);
  if (s) renderTalkStatus(s);
  if (s?.microphones) fillMicrophones(s.microphones);
  clearTimeout(talk.poll);
  talk.poll = setTimeout(pollTalk, s && ["listening", "thinking", "starting"].includes(s.state) || s?.progress != null ? 250 : 1000);
}

function fillMicrophones(found) {
  const select = field("listen.microphone"), chosen = select.options.length ? select.value : settingsUI.data.settings.listen.microphone;
  const list = found.some((m) => m.id === chosen) || !chosen ? found : [...found, { id: chosen, label: `${chosen} (${t("talk.micGone")})` }];
  select.replaceChildren(el("option", { value: "", text: t("talk.micDefault") }), ...list.map((m) => el("option", { value: m.id, text: m.label })));
  select.value = chosen;
}

document.getElementById("talk-download").addEventListener("click", () => sendTalk("download"));
for (const id of ["talk-try", "talk-trial-try"]) document.getElementById(id).addEventListener("pointerdown", (e) => { e.preventDefault(); startTalk(); });
for (const type of ["pointerup", "pointercancel"]) window.addEventListener(type, () => { if (!talk.key) stopTalk(); });

/** Wartet auf eine erlaubte Taste; null nach Ablauf der Zeit oder stop(). */
function waitForKey(ms) {
  let stop;
  const promise = new Promise((resolve) => {
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();  // sonst ist das Anlernen schon vorbei und Esc verlässt auch noch die Einstellungen
        stop();
        return;
      }
      const binding = keyBinding(e);
      if (!binding || e.repeat) return;
      e.preventDefault();
      stop(binding);
    };
    const timer = setTimeout(() => stop(null), ms);
    stop = (result = null) => {
      clearTimeout(timer);
      document.removeEventListener("keydown", onKey, true);
      resolve(result);
    };
    document.addEventListener("keydown", onKey, true);
  });
  return { promise, stop: () => stop() };
}

/** Knopf am Lenkrad oder Taste auf dieser Seite, was zuerst kommt; liefert die neuen Einstellungen. */
async function learnButton(action) {
  const wheel = sendJSON("/api/button/learn", "POST", { action });
  if (settingsUI.data.button_keys !== false) return wheel;
  const key = waitForKey(10000);
  try {
    const noWheel = new Promise(() => {}); // kein Lenkrad: weiter auf die Taste warten
    const first = await Promise.race([key.promise, wheel.catch((err) => (err.status === 422 ? noWheel : Promise.reject(err)))]);
    if (first === null) {
      sendJSON("/api/button/learn", "POST", { cancel: true }).catch(() => {});
      throw new Error(t("ask.nothing"));
    }
    if (typeof first !== "string") return first;
    await sendJSON("/api/button/learn", "POST", { cancel: true });
    await wheel.catch(() => {});
    const { engineer } = settingsUI.data.settings;
    const freed = Object.values(BUTTON_SETTINGS).filter((k) => engineer[k] === first).map((k) => [k, ""]);
    return await sendJSON("/api/settings", "PUT", { engineer: { ...Object.fromEntries(freed), [BUTTON_SETTINGS[action]]: first } });
  } finally {
    key.stop();
  }
}

/** Nur die Knöpfe übernehmen: alles andere im Formular ist vielleicht noch nicht gespeichert. */
function takeButtons(data) {
  for (const key of Object.values(BUTTON_SETTINGS)) settingsUI.data.settings.engineer[key] = data.settings.engineer[key];
  settingsUI.data.button_labels = data.button_labels;
  settingsUI.data.ask_button_label = data.ask_button_label;
  renderButtons();
}

for (const row of BUTTON_ROWS) row.querySelector("[data-learn]").addEventListener("click", async () => {
  const hint = document.getElementById("set-ask-hint");
  const buttons = BUTTON_ROWS.map((r) => r.querySelector("[data-learn]"));
  buttons.forEach((b) => { b.disabled = true; });
  keyUI.learning = true;
  hint.textContent = t(settingsUI.data.button_keys === false ? "ask.pressAny" : "ask.press");
  try {
    const data = await learnButton(row.dataset.button);
    takeButtons(data);
    hint.textContent = t("ask.saved");
  } catch (err) {
    hint.textContent = `${err.message || err}.${err.status === 409 ? ` ${t("ask.failed")}` : ""}`; // 409: nichts erkannt
  }
  keyUI.learning = false;
  buttons.forEach((b) => { b.disabled = false; });
});
for (const row of BUTTON_ROWS) {
  row.querySelector("[data-clear]").addEventListener("click", async () => {
    if (!await askConfirm(t("ask.confirmClear").replace("{name}", () => row.querySelector("b").textContent), t("ask.clear"))) return;
    try {
      takeButtons(await sendJSON("/api/settings", "PUT", { engineer: { [BUTTON_SETTINGS[row.dataset.button]]: "" } }));
    } catch (err) {
      setMessage(String(err.message || err), true);
    }
  });
}
document.getElementById("live-briefing-repeat").addEventListener("click", async () => {
  try {
    await sendJSON("/api/briefing", "POST", {});
  } catch (err) {
    alert(String(err.message || err));
  }
});
document.getElementById("set-voice-test").addEventListener("click", async () => {
  if (!(await saveNow())) return;
  try {
    const { busy } = await sendJSON("/api/voice-test", "POST", {});
    if (busy) setMessage(t("set.voiceBusy"));
  } catch (err) {
    setMessage(String(err.message || err), true);
  }
});
/** Was gerade gesagt wird, höchstens eine Zeile lang: sonst bekommt die Seite einen Rollbalken. */
function showPlaying(text, busy) {
  const short = text?.length > 90 ? `${text.slice(0, 90).trimEnd()} …` : text;
  setMessage(busy ? t("set.voiceBusy") : t("set.contactPlaying").replace("{text}", () => short));
}
/** Beispiel zu einer Ansage; jeder weitere Klick spielt das nächste. */
form.addEventListener("click", async (e) => {
  const button = e.target.closest("[data-callout]");
  if (!button) return;
  try {
    const { text, busy } = await sendJSON("/api/voice-test", "POST", { callout: button.dataset.callout });
    showPlaying(text, busy);
  } catch (err) {
    setMessage(String(err.message || err), true);
  }
});
/** Den eigenen Text abspielen, in dessen Zeile der Cursor steht (sonst den nächsten), auch ungespeichert. */
document.getElementById("set-contact-play").addEventListener("click", async () => {
  const area = field("engineer.contact_texts");
  const lines = area.value.split("\n");
  const at = area.value.slice(0, area.selectionStart).split("\n").length - 1;
  let i = lines.findIndex((line, n) => n >= at && line.trim());
  if (i < 0) i = lines.findIndex((line) => line.trim());
  if (i < 0) {
    setMessage(t("set.contactPlayEmpty"), true);
    area.focus();
    return;
  }
  const start = lines.slice(0, i).join("\n").length + (i ? 1 : 0);
  area.focus();
  area.setSelectionRange(start, start + lines[i].length);  // zeigen, welcher Text gerade läuft
  const text = lines[i].trim().replaceAll("{nummer}", "9").replaceAll("{number}", "9").replaceAll("{name}", "Sommer");
  try {
    const { busy } = await sendJSON("/api/voice-test", "POST", { text, upset: field("engineer.contact_comments").value === "strong" });
    showPlaying(text, busy);
  } catch (err) {
    setMessage(String(err.message || err), true);
  }
});
document.getElementById("set-g61-check").addEventListener("click", async () => {
  const token = field("garage61.token").value.trim();
  if (token && !(await saveSettings({ garage61: { token } }, () => ownSaved("garage61")))) return;
  checkG61();
});
document.getElementById("set-g61-clear").addEventListener("click", async () => {
  if (!await askConfirm(t("set.g61ConfirmClear"), t("imp.delete"))) return;
  await saveSettings({ garage61: { token: "", reference: "own" } }, () => ownSaved("garage61"));
  document.getElementById("set-g61-status").hidden = true;
});

// ---------- Modus: folgt der Session in iRacing; von Hand nur das Coaching im Training ----

const modeUI = { coaching: null, effective: null, older: false };  // older: Server, der noch eine Auswahl erwartet
const modeCoaching = document.getElementById("mode-coaching");

function readMode({ mode }) {
  modeUI.older = !("coaching" in mode);
  modeUI.coaching = mode.coaching ?? mode.active === "coaching";
}
function renderMode() {
  if (modeUI.coaching === null) return;
  const { coaching, effective } = modeUI, resting = coaching && ["qualifying", "race"].includes(effective);
  document.getElementById("mode-switch").hidden = false;
  document.getElementById("mode-now").hidden = !effective;
  if (effective) setText("mode-now", t(`mode.${effective === "coaching" ? "training" : effective}`));
  modeCoaching.setAttribute("aria-pressed", coaching);
  modeCoaching.classList.toggle("is-resting", resting);
  modeCoaching.title = t(resting ? "mode.resting" : "mode.title");
}

async function loadMode() {
  const data = await getJSON("/api/settings").catch(() => null);
  useKeys(data);
  if (!data) return;
  readMode(data.settings);
  renderMode();
}
modeCoaching.addEventListener("click", async () => {
  const on = !modeUI.coaching;
  try {
    const data = await sendJSON("/api/settings", "PUT", { mode: modeUI.older ? { active: on ? "coaching" : "auto" } : { coaching: on } });
    readMode(data.settings);
    if (settingsUI.loaded) settingsUI.data = data;  // nicht neu füllen: Da tippt vielleicht gerade jemand
  } catch (err) {
    console.error(err);
  }
  renderMode();
});

// ---------- Setup-Ansicht ------------------------------------------------------------

const setupUI = { data: null, a: null, b: null, cmp: null, now: null, nowKey: null, nowText: "", base: "", session: null, plan: null, planText: "" };

// "Chassis.LeftFront.SpringRate" → "Vorne links" / "Federrate"; Unbekanntes bleibt lesbar auf Englisch
function setupLabel(word) {
  const key = `setup.k.${word}`;
  const known = t(key);  // Bezeichnungen gibt es nur auf Deutsch, iRacing nennt sie englisch
  return getLang() === "de" && known !== key ? known : word.replace(/([a-z])([A-Z])/g, "$1 $2");
}
function setupName(key) {
  const parts = key.split(".");
  return { group: parts.slice(parts.length > 2 ? 1 : 0, -1).map(setupLabel).join(" · "), name: setupLabel(parts[parts.length - 1]) };
}
function setupTitle(s) {
  return (s.name || t("setup.unnamed")).replace(/\.sto$/i, "") + (s.fixed ? ` (${t("setup.fixed")})` : s.modified ? ` (${t("setup.modified")})` : "");
}
function simpleTable(heads, rows) {
  return el("div", { class: "table-wrap" }, [el("table", {}, [
    el("thead", {}, [el("tr", {}, heads.map((h) => el("th", { text: h })))]),
    el("tbody", {}, rows),
  ])]);
}

async function loadSetups(session) {
  const request = setupUI.request = {};
  const box = document.getElementById("setup-empty");
  const content = document.getElementById("setup-content");
  try {
    const data = await getJSON("/api/setups" + (session ? `?session=${encodeURIComponent(session)}` : ""));
    if (request !== setupUI.request) return;  // inzwischen anders gewählt
    setupUI.data = data;
  } catch (err) {
    if (request !== setupUI.request) return;
    content.hidden = true;
    box.hidden = false;
    box.textContent = String(err.message || err);
    return;
  }
  const list = setupUI.data.setups;
  setupUI.b = list[0]?.id ?? null;
  setupUI.a = list.find((s) => s.id !== setupUI.b && s.laps)?.id ?? list[1]?.id ?? null;
  await compareSetups();
}

async function compareSetups() {
  const { a, b, data } = setupUI;
  setupUI.cmp = null;
  if (a && b && a !== b) {
    const q = new URLSearchParams({ session: data.selected, a, b });
    const cmp = await getJSON(`/api/setups/compare?${q}`).catch((err) => { console.error(err); return null; });
    if (a !== setupUI.a || b !== setupUI.b) return;  // inzwischen anders gewählt
    setupUI.cmp = cmp;
  }
  renderSetups();
}

function renderSetups() {
  const data = setupUI.data;
  if (!data) return;
  const has = data.setups.length > 0;
  document.getElementById("setup-content").hidden = !has;
  const box = document.getElementById("setup-empty");
  box.hidden = has;
  box.textContent = t("setup.none");
  if (!has) return;

  const combo = document.getElementById("setup-combo");
  combo.replaceChildren(...data.combos.map((c) => el("option", {
    value: c.id, selected: c.id === data.selected,
    text: [c.car, c.track, c.track_config].filter(Boolean).join(" · "),
  })));

  const pick = (slot, s) => el("td", { class: "pick" }, [el("input", {
    type: "radio", name: `setup-${slot}`, class: `pick-${slot}`, checked: setupUI[slot] === s.id,
    "aria-label": `${slot.toUpperCase()}: ${setupTitle(s)}`,
    onchange: () => { setupUI[slot] = s.id; compareSetups(); },
  })]);
  const temp = (s) => !s.track_temp ? "—"
    : [...new Set(s.track_temp.map((v) => fmtNumber(v)))].join("–") + " °C";
  document.getElementById("setup-list").replaceChildren(el("div", { class: "table-wrap" }, [el("table", {}, [
    el("thead", {}, [el("tr", {}, [
      el("th", { class: "pick", text: "A" }), el("th", { class: "pick", text: "B" }),
      el("th", { class: "lapno", text: t("setup.name") }),
      ...["lastUsed", "laps", "best", "median", "trackTemp"].map((k) => el("th", { text: t(`setup.${k}`) })),
    ])]),
    el("tbody", {}, data.setups.map((s) => el("tr", {}, [
      pick("a", s), pick("b", s),
      el("td", { class: "lapno", text: setupTitle(s) }),
      el("td", { text: s.last_used ? new Date(s.last_used).toLocaleString(getLang(), { dateStyle: "short", timeStyle: "short" }) : "—" }),
      el("td", { text: s.laps }),
      el("td", { class: "time", text: fmtTime(s.best) }),
      el("td", { text: fmtTime(s.median) }),
      el("td", { text: temp(s) }),
    ]))),
  ])]));

  renderSetupCompare();
  const chosen = data.setups.find((s) => s.id === setupUI.b);
  document.getElementById("setup-detail-title").textContent = `${data.setups.length > 1 ? "B: " : ""}${setupTitle(chosen)}`;
  renderSetupTyres(chosen.tyres);
  document.getElementById("setup-incar").replaceChildren(chosen.in_car.length ? simpleTable(
    [t("setup.bias"), "ABS", "TC", t("setup.laps"), t("setup.best"), t("setup.median")],
    chosen.in_car.map((c) => el("tr", {}, [
      el("td", { text: c.brake_bias == null ? "—" : `${fmtNumber(c.brake_bias, 1)} %` }),
      el("td", { text: fmtNumber(c.abs) }), el("td", { text: fmtNumber(c.tc) }), el("td", { text: c.laps }),
      el("td", { class: "time", text: fmtTime(c.best) }), el("td", { text: fmtTime(c.median) }),
    ]))) : el("p", { class: "muted", text: t("setup.noLaps") }));
  document.getElementById("setup-values").replaceChildren(setupValues("detail", chosen.values));
}

const PLAN_MS = 20_000;  // so oft nach neuen Vorschlägen zum geladenen Setup fragen
async function loadPlan() {
  setupUI.planAt = Date.now();
  if (!setupUI.session) return;
  try {
    const { tips = [], state } = await getJSON(`/api/setup-advice?session=${encodeURIComponent(setupUI.session)}`);
    setupUI.plan = tips.some((x) => x.parts) ? { tips, state } : null;
  } catch {
    setupUI.plan = null;  // ältere App läuft noch
  }
}

const setupNumber = (text) => parseFloat(String(text).replace(",", "."));

/** Wie steht das geladene Setup zu diesem Vorschlag? open, done, more (weiter als vorgeschlagen), wrong (andere Richtung), partly (nur eine Seite) */
function tipState(tip, values) {
  const moves = (tip.parts ?? []).map(({ key, from, to }) => {
    const now = setupNumber(values[key]), old = setupNumber(from);
    if (from == null || isNaN(now) || isNaN(old)) return "open";
    const way = (now - old) * (tip.way === "+" ? 1 : -1);
    if (Math.abs(way) < (key.endsWith("RideHeight") ? 1 : 0.001)) return "open";  // Fahrhöhe: bis 1 mm macht der Sprit aus
    return way < 0 ? "wrong" : to != null && way > Math.abs(to - old) + 0.001 ? "more" : "done";
  });
  if (!moves.length || moves.every((m) => m === "open")) return "open";
  return ["wrong", "more"].find((m) => moves.includes(m)) ?? (moves.includes("open") ? "partly" : "done");
}
const tipNote = (tip, part, state) => tip.lever.endsWith("_camber") && ["open", "partly"].includes(state) ? t(`sa.now.camber${tip.way}`) : sfText(`sa.now.${state === "partly" ? "open" : state}${part.to == null && ["open", "partly", "done"].includes(state) ? (state === "done" ? "Way" : tip.way === "+" ? "Up" : "Down") : ""}`,
  { from: part.from ?? "", to: part.to ?? "" });

/** Vorschläge am geladenen Setup: Schlüssel -> { state, note }. */
function planMarks(values, tips = setupUI.plan?.tips ?? []) {
  const marks = {};
  for (const tip of tips) {
    const all = tipState(tip, values);
    for (const part of tip.parts ?? []) {
      const state = all === "partly" ? tipState({ ...tip, parts: [part] }, values) : all;
      marks[part.key] = { state, note: tipNote(tip, part, state) };
    }
  }
  return marks;
}

// Das in iRacing geladene Setup, auch in der Garage; fragt jede Sekunde nach, solange die Seite offen ist
async function loadSetupNow() {
  if (document.hidden || document.getElementById("view-setup").hidden || setupUI.asking) return;
  setupUI.asking = true;
  try {
    let now = await getJSON("/api/setups/current");
    const key = now.setup ? [now.car, now.track, now.track_config].join("|") : null;
    if (key && key !== setupUI.nowKey) {  // neues Auto oder neue Strecke: passende Aufzeichnungen dazu zeigen
      now = await getJSON("/api/setups/current?find=1");
      setupUI.base = "";
      Object.assign(setupUI, { session: now.session, plan: null, planAt: 0 });
      if (now.session && now.session !== setupUI.data?.selected) await loadSetups(now.session);
    }
    setupUI.nowKey = key;
    setupUI.now = now.setup ? now : null;
    if (key && Date.now() - (setupUI.planAt ?? 0) > PLAN_MS) await loadPlan();
    const text = JSON.stringify([now, setupUI.plan]);
    if (text !== setupUI.nowText) {
      renderSetupNow();
      if (advice.data) renderAdvice();
    }
    setupUI.nowText = text;
  } catch {  // Server beendet oder noch ohne diese Adresse
    setupUI.now = setupUI.nowKey = null;
    setupUI.nowText = "";
    renderSetupNow();
  } finally {
    setupUI.asking = false;
  }
}
setInterval(loadSetupNow, 1000);

function renderSetupNow() {
  const { now, data } = setupUI;
  document.getElementById("setup-now").hidden = !now;
  if (!now) return;
  const { setup } = now;
  document.getElementById("setup-now-title").textContent = `${t("setup.now")}: ${setupTitle(setup)}`;
  setText("setup-now-combo", [now.car, now.track, now.track_config].filter(Boolean).join(" · "));
  const combo = data?.combos.find((c) => c.id === data.selected);
  const others = combo?.car === now.car ? data.setups : [];
  const base = others.find((s) => s.id === setupUI.base);
  const place = combo && combo.track !== now.track ? ` · ${combo.track}` : "";
  document.getElementById("setup-now-base").replaceChildren(
    el("option", { value: "", selected: !base, text: t(setup.driven ? "setup.nowDriven" : "setup.nowFirst") }),
    ...others.map((s) => el("option", { value: s.id, selected: s === base,
      text: `${setupTitle(s)}${place}${s.best ? ` · ${fmtTime(s.best)}` : ""}` })));
  const before = base ? base.values : setup.base;
  const count = Object.keys(setup.values).filter((k) => k in before && before[k] !== setup.values[k]).length;
  setText("setup-now-state", (count ? t("setup.nowCount").replace("{n}", count) : t("setup.nowSame"))
    + (setup.changed_at ? ` ${t("setup.nowChanged").replace("{t}", new Date(setup.changed_at * 1000).toLocaleTimeString(getLang()))}` : ""));
  const steps = setupUI.plan?.tips ?? [];
  document.getElementById("setup-now-plan").hidden = !steps.length;
  setText("setup-now-plan", t(steps.some((x) => tipState(x, setup.values) === "done") ? "sa.planDone" : "sa.planOpen"));
  document.getElementById("setup-now-values").replaceChildren(setupValues("now", setup.values, before, planMarks(setup.values)));
}
document.getElementById("setup-now-base").addEventListener("change", (e) => { setupUI.base = e.target.value; renderSetupNow(); });

function renderSetupCompare() {
  const cmp = setupUI.cmp;
  document.getElementById("setup-compare").hidden = !cmp;
  if (!cmp) return;
  document.getElementById("setup-verdict").textContent = t(`setup.v.${cmp.verdict}`)
    .replace("{d}", fmtNumber(Math.abs(cmp.median_diff ?? 0), 2)).replace("{n}", cmp.min_laps);
  const rows = cmp.rows.filter((r) => r.changed && r.setting);
  document.getElementById("setup-diff").replaceChildren(rows.length ? el("div", { class: "table-wrap" }, [el("table", { class: "setup-table" }, [
    el("thead", {}, [el("tr", {}, [el("th", { text: t("setup.value") }), el("th", { text: "A" }), el("th", { text: "B" })])]),
    el("tbody", {}, rows.map((r) => {
      const { group, name } = setupName(r.key);
      return el("tr", {}, [el("td", {}, [name, el("span", { class: "muted small", text: ` ${group}` })]),
        el("td", { text: r.a ?? "—" }), el("td", { text: r.b ?? "—" })]);
    })),
  ])]) : el("p", { class: "muted", text: t("setup.noDiff") }));
}

function renderSetupTyres(tyres) {
  const hint = document.getElementById("setup-tyres-hint");
  const box = document.getElementById("setup-tyres");
  if (!tyres) {
    hint.textContent = t("setup.noTyres");
    box.replaceChildren();
    return;
  }
  hint.textContent = t("setup.tyresHint").replace("{n}", tyres.laps);
  const pressure = Object.values(tyres.wheels).some((w) => w.hot_pressure != null);
  box.replaceChildren(simpleTable(
    [t("setup.wheel"), t("setup.outer"), t("setup.middle"), t("setup.inner"), t("setup.spread"), t("setup.tread"),
      ...(pressure ? [t("setup.hot")] : [])],
    ["LF", "RF", "LR", "RR"].map((w) => {
      const { temps, tread, hot_pressure: hot } = tyres.wheels[w];
      const diff = temps[2] - temps[0];
      return el("tr", {}, [
        el("td", { text: t(`setup.w.${w}`) }),
        ...temps.map((v) => el("td", { text: `${fmtNumber(v)} °C` })),
        el("td", { text: `${diff > 0 ? "+" : ""}${fmtNumber(diff)} °C` }),
        el("td", { text: tread.map((v) => fmtNumber(v)).join(" / ") + " %" }),
        ...(pressure ? [el("td", { text: hot == null ? "—" : `${fmtNumber(hot)} kPa` })] : []),
      ]);
    })));
}

// Ergeben sich aus den übrigen Werten; die Garage zeigt sie ohne Eingabefeld
const SETUP_RESULTS = /^(CornerWeight|FWtdist|FrontWeight|NoseWeight|CrossWeight|FrontSplitterHeight|FrontDownforce|NetToeIn)$/;
const setupTab = {};  // zuletzt gewählter Reiter je Karte
const setupPage = (key) => key.split(".")[0];

/**
 * Setup-Blatt mit den Reitern der iRacing-Garage: in der Mitte das Auto von oben, daneben die Räder, ganz außen
 * Bedienung und Getriebe sowie Front und Heck. Beide Seiten sind gespiegelt: Werte zum Auto hin, Namen außen.
 * before: Werte, von denen Abweichungen markiert werden; marks: Vorschläge dazu; card: merkt sich den Reiter.
 */
function setupValues(card, values, before = {}, marks = {}) {
  const pages = new Map();  // Reiter -> Abschnitt -> Werte
  for (const [key, value] of Object.entries(values)) {
    const page = setupPage(key), section = key.split(".").slice(1, -1).join(".") || page;
    if (!pages.has(page)) pages.set(page, new Map());
    if (!pages.get(page).has(section)) pages.get(page).set(section, []);
    pages.get(page).get(section).push({ key, value, old: key in before && before[key] !== value ? before[key] : null, mark: marks[key] });
  }
  const names = [...pages.keys()];
  const everything = [...pages.values()].flatMap((x) => [...x.values()].flat());
  const has = (page, what) => [...pages.get(page).values()].flat().some(what);
  // Von selbst der Reiter, auf dem es etwas zu tun oder zu sehen gibt
  const shown = names.includes(setupTab[card]) ? setupTab[card]
    : names.find((p) => has(p, (r) => r.mark)) ?? names.find((p) => has(p, (r) => r.old != null && !SETUP_RESULTS.test(r.key.split(".").pop()))) ?? names[0];
  const panels = names.map((page) => el("div", { class: "garage", role: "tabpanel", "aria-label": setupLabel(page), hidden: page !== shown }, garagePage(pages.get(page), garageCar(everything))));
  const tabs = names.map((page, i) => el("button", {
    type: "button", class: "garage-tab", role: "tab", "aria-selected": String(page === shown), tabIndex: page === shown ? 0 : -1, "data-garage": page,
    onclick: () => pick(i),
    onkeydown: (e) => {
      const next = { ArrowRight: i + 1, ArrowLeft: i - 1 + names.length, Home: 0, End: names.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      pick(next % names.length);
      tabs[next % names.length].focus();
    },
  }, [setupLabel(page), has(page, (r) => r.mark) && el("span", { class: "garage-dot", title: t("setup.hasTips"), role: "img", "aria-label": t("setup.hasTips") })].filter(Boolean)));
  function pick(chosen) {
    setupTab[card] = names[chosen];
    tabs.forEach((x, n) => { x.setAttribute("aria-selected", n === chosen); x.tabIndex = n === chosen ? 0 : -1; panels[n].hidden = n !== chosen; });
  }
  return el("div", { class: "setup-sheet" }, [el("div", { class: "garage-tabs", role: "tablist" }, tabs), el("div", { class: "garage-stack" }, panels)]);
}

/** Spiegelt einen Teil der Zeichnung auf die rechte Seite. */
const bothSides = (svg) => `${svg}<g transform="matrix(-1 0 0 1 200 0)">${svg}</g>`;
const slats = (x1, x2, y, n, step) => Array.from({ length: n }, (_, i) => `M${x1} ${y + i * step}H${x2}`).join("");

const CAR_UNDER = `<path class="car-carbon" d="M16 26 Q100 -8 184 26 L190 58 L10 58 Z M15 140 H185 V300 H15 Z M34 392 H166 L160 412 H40 Z"/>`;
const CAR_BODY = `
  <path class="car-body" d="M100 9 C134 9 160 15 173 29 C186 43 192 62 192 92 L192 126 C192 146 178 152 175 170 L173 246 C173 268 195 272 195 300 L195 360 C195 380 189 394 180 401 L20 401 C11 394 5 380 5 360 L5 300 C5 272 27 268 27 246 L25 170 C22 152 8 146 8 126 L8 92 C8 62 14 43 27 29 C40 15 66 9 100 9 Z"/>
  <path class="car-stripe" d="M84 10 L95 9 V402 H84 Z M105 9 L116 10 V402 H105 Z"/>
  <path class="car-shade" d="M58 22 Q50 80 54 150 L46 160 Q38 80 50 24 Z M142 22 Q150 80 146 150 L154 160 Q162 80 150 24 Z M27 246 L48 262 L54 388 H46 L40 272 Z M173 246 L152 262 L146 388 H154 L160 272 Z"/>
  <path class="car-carbon" d="M66 13 Q100 8 134 13 L128 25 Q100 20 72 25 Z"/>
  ${bothSides(`
    <path class="car-carbon" d="M60 66 L93 60 L93 96 L64 104 Z M29 252 L48 264 L46 292 L34 284 Z M11 164 L26 168 L26 178 L10 176 Z M13 52 L4 60 L4 65 L12 62 Z"/>
    <path class="car-slat" d="M62 76 L92 70 M63 86 L92 80 M64 96 L92 90"/>
    <path class="car-lamp" d="M27 40 Q36 26 56 22 L50 33 Q38 38 33 52 Z"/>
    <path class="car-glass" d="M48 166 L58 194 L58 246 L46 262 Q42 214 48 166 Z"/>`)}
  <path class="car-glass" d="M50 158 Q100 128 150 158 L139 190 Q100 178 61 190 Z"/>
  <path class="car-shine" d="M66 156 Q80 147 96 145 L84 181 Q74 182 68 185 Z"/>
  <path class="car-carbon" d="M86 198 Q100 190 114 198 L110 222 H90 Z M62 262 Q100 252 138 262 L132 372 H68 Z"/>
  <path class="car-slat" d="${slats(70, 130, 276, 8, 11)}"/>
  <text x="100" y="243" class="car-name">mRE</text>`;
const CAR_WING = `
  <path class="car-strut" d="M80 376 V404 M120 376 V404"/>
  <path class="car-carbon" d="M12 398 Q100 392 188 398 V416 Q100 411 12 416 Z M7 388 H13 V424 H7 Z M187 388 H193 V424 H187 Z"/>
  <path class="car-stripe" d="M14 412 Q100 407 186 412 V415 Q100 410 14 415 Z"/>`;

/** GT3 von oben, Nase oben, auf jedem Reiter gleich. Räder und Achsen leuchten, wo es Vorschläge gibt. */
function garageCar(rows) {
  const state = (test) => {
    const states = rows.filter((r) => r.mark && test(r.key.split(".").slice(1, -1).join("."))).map((r) => r.mark.state);
    const found = states.find((x) => x !== "done") ?? states[0];
    return found ? ` plan-${found}` : "";
  };
  const tyre = (name, x, y, w, h) => `<g class="garage-tyre${state((s) => s === name)}" data-wheel="${name}"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="6"/>
    <path d="${slats(x + 4, x + w - 4, y + 9, Math.floor((h - 10) / 8), 8)}"/></g>`;
  const axle = (end, y) => `<path class="garage-axle${state((s) => s.startsWith(end))}" data-axle="${end}" d="M46 ${y}H154"/>`;
  const car = el("div", { class: "garage-car" });
  car.innerHTML = `<svg viewBox="0 0 200 426" aria-hidden="true">${CAR_UNDER}${CAR_BODY}
    ${tyre("LeftFront", 12, 74, 27, 60)}${tyre("RightFront", 161, 74, 27, 60)}${tyre("LeftRear", 9, 304, 31, 64)}${tyre("RightRear", 160, 304, 31, 64)}
    ${axle("Front", 116)}${axle("Rear", 384)}${CAR_WING}</svg>`;
  return car;
}

function garagePage(sections, car) {
  const box = ([section, rows]) => el("section", { "data-section": section }, [
    el("h4", { text: section.split(".").map(setupLabel).join(" · ") }),
    el("dl", {}, rows.map(({ key, value, old, mark }) => {
      const name = key.split(".").pop(), result = SETUP_RESULTS.test(name);
      const instead = old != null ? t("setup.insteadOf").replace("{v}", old) : "";
      const before = !mark && !result && old != null;  // bei Folgewerten genügt die Farbe
      return el("div", { class: `garage-row${mark ? ` plan-${mark.state}` : old != null ? " changed" : ""}` }, [
        el("dt", { text: setupLabel(name).replace(/brems(?=zylinder)|satz(?=schein)/g, "$&\u00ad"), title: setupLabel(name) }),  // trennbar, wo es eng wird
        before && el("dd", { class: "garage-before", text: old, title: instead }),
        el("dd", { class: result ? "garage-result" : "garage-value", text: value, title: instead || false }),
        mark && el("dd", { class: "garage-note", text: mark.note })].filter(Boolean));
    })),
  ]);
  const all = [...sections];
  const one = (name) => all.filter(([s]) => s === name).map(box);
  const rest = all.filter(([s]) => !/^(Left|Right)(Front|Rear)$/.test(s));
  const front = rest.filter(([s]) => s.startsWith("Front")), rear = rest.filter(([s]) => s.startsWith("Rear"));
  const column = (area, top, bottom = []) => el("div", { class: `garage-${area}` }, [el("div", {}, top), el("div", {}, bottom)]);
  // Auf dem Reifen-Reiter ist rechts außen frei: dorthin der Aero-Rechner, damit beide Seiten etwas haben
  const aero = front.length || rear.length ? [] : rest.filter(([s]) => s.startsWith("Aero"));
  const controls = rest.filter((x) => ![...front, ...rear, ...aero].includes(x)).map(box);
  if (rest.length === all.length) {  // ohne Räder (Dämpfer): direkt ans Auto, erste Hälfte (Druckstufe) links, zweite (Zugstufe) rechts
    const half = (side) => ([section, rows]) => {
      const middle = Math.ceil(rows.length / 2);
      return box([section, side ? rows.slice(middle) : rows.slice(0, middle)]);
    };
    const both = (side) => [front, rear].map((x) => x.filter(([, rows]) => !side || rows.length > 1).map(half(side)));
    return [column("controls", controls), column("left", ...both(0)), car, column("right", ...both(1)), column("ends", aero.map(box))];
  }
  return [
    column("controls", controls),
    column("left", one("LeftFront"), one("LeftRear")), car, column("right", one("RightFront"), one("RightRear")),
    column("ends", [...front, ...aero].map(box), rear.map(box)),
  ];
}

document.getElementById("setup-combo").addEventListener("change", (e) => loadSetups(e.target.value).then(renderSetupNow));

// ---------- Setup-Dateien: alle .sto im Ordner von iRacing -----------------------------

const SF_ROWS = 200;  // so viele Zeilen auf einmal, mehr auf Klick
const SF_KEYS = ["provider", "car", "track", "season"];
// Innerhalb einer Zeile genügt ein Label (Quali oder Sprint), zwischen den Zeilen müssen alle passen (Quali und Wet)
const SF_LABELS = [["quali", "sprint", "race", "endurance"], ["wet", "hybrid"], ["safe", "esport"], ["hdf", "mdf", "ldf"], ["lfm"], ["alternative"]];
// So schreiben es die Anbieter, siehe LABELS in setupfiles.py
const SF_CODES = {
  "Coach Dave": { quali: "Q01, WQ01", sprint: "S01, WS01", endurance: "E01, WE01", wet: "WQ01, WS01, WE01", safe: "SAFE", hdf: "HDF", mdf: "MDF", ldf: "LDF", alternative: "Q02, S02, E02" },
  "GO Setups": { quali: "Q", race: "R", endurance: "Endu", wet: "WET", hybrid: "Hybrid", safe: "S, Safe", esport: "E, Esport", lfm: "LFM", alternative: "ALT, Alternative, BIS" },
  "HYMO": { quali: "eQ, sQ", race: "eR, sR", endurance: "end", wet: "Wet", safe: "sQ, sR, Safe", esport: "eQ, eR", hdf: "HDF", mdf: "MDF", ldf: "LDF" },
  "Grid-and-Go": { quali: "Q", race: "R", safe: "Safe" },
};
const setupTabs = [...document.querySelectorAll("[data-setup-tab]")];
const setupFiles = { data: null, error: "", sort: "changed", down: true, group: null, rows: SF_ROWS, labels: new Set() };

function showSetupTab(name, focus = false) {
  const tab = setupTabs.find((x) => x.dataset.setupTab === name) ?? selectedTab(setupTabs) ?? setupTabs[0];
  for (const x of setupTabs) {
    x.setAttribute("aria-selected", x === tab);
    x.tabIndex = x === tab ? 0 : -1;
    document.getElementById(x.getAttribute("aria-controls")).hidden = x !== tab;
  }
  if (location.hash.startsWith("#setup")) history.replaceState(null, "", tab.dataset.setupTab === "files" ? "#setup/files" : tab.dataset.setupTab === "assistant" ? "#setup/assistant" : "#setup");
  if (tab.dataset.setupTab === "files") loadSetupFiles();
  if (tab.dataset.setupTab === "assistant") loadAdvice();
  if (focus) tab.focus();
}
for (const [i, tab] of setupTabs.entries()) {
  tab.addEventListener("click", () => showSetupTab(tab.dataset.setupTab));
  tab.addEventListener("keydown", (e) => {
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1 + setupTabs.length, Home: 0, End: setupTabs.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    showSetupTab(setupTabs[next % setupTabs.length].dataset.setupTab, true);
  });
}

// ---------- Setup-Assistent -----------------------------------------------------------

const advice = { data: null, error: "", request: null };
const saField = (key) => document.getElementById(`sa-${key}`);

/** Ohne Angaben wählt der Server: neueste Session, zuletzt gefahrenes Setup, verglichen mit dem davor. */
async function loadAdvice(wanted = {}) {
  const request = advice.request = {};
  if (!advice.data) saField("state").textContent = t("sa.loading");
  try {
    const query = new URLSearchParams(Object.entries(wanted).filter(([, v]) => v != null));
    const data = await getJSON(`/api/setup-advice${query.size ? `?${query}` : ""}`);
    if (request !== advice.request) return;  // inzwischen anders gewählt
    Object.assign(advice, { data, error: "" });
  } catch (err) {
    if (request !== advice.request) return;
    Object.assign(advice, { data: null, error: err.status === 404 ? "old" : String(err.message || err) });  // ältere App läuft noch
  }
  renderAdvice();
}
saField("combo").addEventListener("change", (e) => loadAdvice({ session: e.target.value }));
saField("setup").addEventListener("change", (e) => loadAdvice({ session: advice.data.id, setup: e.target.value }));
saField("against").addEventListener("change", (e) => loadAdvice({ session: advice.data.id, setup: advice.data.setup, against: e.target.value }));

const saCorners = (numbers) => (numbers.length ? t(numbers.length > 1 ? "sa.corners" : "sa.corner").replace("{n}", numbers.join(", ")) : t("sa.track"));
const saWhere = (f) => sfText("sa.where", { kind: t(`sa.${f.kind}`), phase: t(`sa.at.${f.phase}`), speed: t(`sa.${f.speed}`) });

function renderAdvice() {
  const d = advice.data;
  const ok = d?.state === "ok";
  const pick = (key, options, value) => {
    saField(key).replaceChildren(...options.map(([v, text]) => el("option", { value: v, text, selected: v === value })));
    saField(key).closest("label").hidden = !options.length;
  };
  const named = (list) => list.map((s) => [s.id, `${setupTitle(s)}${s.wet ? ` · ${t("sa.wet")}` : ""} · ${sfText("sa.laps", { n: s.laps })}`]);
  const setups = d?.setups ?? [];
  const here = (d?.track ?? "") && [d.car, d.track, d.track_config].filter(Boolean).join(" · ");
  const combos = (setupUI.data?.combos ?? []).map((c) => [c.id, [c.car, c.track, c.track_config].filter(Boolean).join(" · ")]);
  const at = combos.find(([, text]) => text === here);
  pick("combo", here && !at ? [[d.id, here], ...combos] : combos, at ? at[0] : d?.id);
  pick("setup", named(setups), d?.setup);
  const others = setups.filter((s) => s.id !== d.setup && s.laps >= d.min_laps && !!s.wet === !!d.wet);  // nass gegen trocken sagt nichts
  pick("against", others.length ? [["none", t("sa.nothing")], ...named(others)] : [], d?.against ?? "none");

  const notes = ok ? [
    sfText("sa.basis", { n: d.laps }),
    !d.yaw && t("sa.oldLaps"),
    d.wet && t("sa.wetOnly"),
    d.fixed && t("sa.fixed"),
    d.rules && t(`sa.rules.${d.rules}`),
  ] : [d ? sfText(`sa.${d.state}`, { n: d.laps, min: d.min_laps }) : advice.error === "old" ? t("sf.old") : advice.error || t("sa.loading")];
  saField("state").textContent = notes.filter(Boolean).join(" ");
  saField("state").className = ok ? "muted" : "notice";
  saField("tips").replaceChildren(...(ok || d?.tips?.length ? [saTips(d)] : []));
  saField("content").replaceChildren(...(ok ? [
    saSheet(d),
    el("div", { class: "sa-more" }, [saFindings(d), d.compare && saCompare(d), saTable(d), d.slides.length && saSlides(d)].filter(Boolean)),
  ] : d?.values || d?.tips?.length ? [saSheet(d)] : []).filter((x) => x && (x.id || x.childElementCount)));
}

function saCard(title, children) {
  return el("div", { class: "card" }, [el("h2", { text: t(title) }), ...children.filter(Boolean)]);
}

/** Wo der Wert in der Garage steht. */
function saPlace(parts) {
  const { group, name } = setupName(parts[0].key);
  return el("p", { text: sfText("sa.place", { place: [setupLabel(setupPage(parts[0].key)), group, name].filter(Boolean).join(" · ") }) + (parts.length > 1 ? ` ${t("sa.bothSides")}` : "") });
}

/** Das in iRacing geladene Setup, wenn es zu dieser Auswertung gehört: selbes Auto, selbe Strecke und kein älteres Setup gewählt. */
function saLoaded(d) {
  const { now } = setupUI;
  const same = now && now.car === d.car && now.track === d.track && (now.track_config || "") === (d.track_config || "");
  return same && d.setup === d.setups[0]?.id ? now.setup : null;
}

/** Das Setup-Blatt mit den Vorschlägen: live aus iRacing, sonst so, wie es gefahren wurde. */
function saSheet(d) {
  const loaded = saLoaded(d);
  const values = loaded?.values ?? d.values;
  if (!values) return null;  // ältere App läuft noch
  const tips = d.tips ?? [];
  const card = saCard(`${loaded ? "sa.sheetNow" : "sa.sheetDriven"}${tips.length ? "" : "Only"}`, [
    tips.length && el("p", { text: t(!loaded ? "sa.planDriven" : tips.some((x) => tipState(x, values) === "done") ? "sa.planDone" : "sa.planOpen") }),
    setupValues("advice", values, loaded?.base ?? {}, planMarks(values, tips)),
  ]);
  card.id = "sa-sheet";
  return card;
}

/** Steht der Vorschlag schon so in iRacing? Nur für das Auto und die Strecke, die gerade geladen sind. */
function saLive(d, tip) {
  const now = saLoaded(d);
  if (!now) return null;
  const state = tipState(tip, now.values);
  return state === "open" ? null : el("p", {}, [el("span", { class: `plan-${state}`, text: t(`sa.live.${state}`) })]);
}

/** Warum die Reifen einen anderen Sturz oder Druck nahelegen. */
function saTyres({ tyres, way }) {
  const key = tyres.middle != null ? (way === "-" ? "sa.tyresMiddle" : "sa.tyresEdges") : way === "+" ? "sa.tyresIn" : "sa.tyresOut";
  return sfText(key, { axle: t(`sa.${tyres.axle}`), n: fmtNumber(Math.abs(tyres.middle ?? tyres.inside)) });
}

/** Meldet, dass iRacing einen Wert nicht weiter verstellen lässt; value null nimmt es zurück. */
async function saStop(d, tip, value, button) {
  button.disabled = true;
  try {
    await sendJSON("/api/setup-advice/stop", "POST", { car: d.car, step: tip.lever + tip.way, value });
    await loadAdvice({ session: d.id, setup: d.setups[0]?.id === d.setup ? null : d.setup, against: saField("against").closest("label").hidden ? null : saField("against").value });
    loadPlan();
  } catch (err) {
    button.disabled = false;
    button.after(el("span", { class: "notice", text: ` ${err.message || err}` }));
  }
}
function saStopButton(text, d, tip, value) {
  const button = el("button", { type: "button", class: "text-btn", text: t(text), title: t(`${text}Hint`) });
  button.addEventListener("click", () => saStop(d, tip, value, button));
  return button;
}
/** Was am Anschlag steht und deshalb nicht vorgeschlagen wird. */
const saStops = (d) => (d.stops ?? []).map((x) => el("p", { class: "sa-stop" }, [
  el("span", { class: "muted", text: `${sfText("sa.atStop", { step: t(`sa.do.${x.lever}${x.way}`) })}${x.value ? ` (${x.value})` : ""} ` }), saStopButton("sa.unstop", d, x, null)]));

function saTips(d) {
  if (!d.tips.length) return saCard("sa.tips", [el("p", { text: t(d.findings.length ? "sa.noLever" : "sa.fine") }), ...saStops(d)]);
  return saCard("sa.tips", [
    el("ol", { class: "sa-list" }, d.tips.map((tip) => el("li", { "data-lever": tip.lever + tip.way }, [
      el("b", { text: t(`sa.do.${tip.lever}${tip.way}`) }),
      tip.value && el("span", { class: "muted", text: ` ${tip.parts?.[0]?.to != null ? `${tip.parts[0].from} → ${tip.parts[0].to}` : sfText("sa.now", { v: tip.value })}` }),
      tip.parts?.length && saPlace(tip.parts),
      saLive(d, tip),
      el("p", { text: tip.abs != null ? sfText("sa.absWhy", { n: fmtNumber(tip.abs * 100) }) : tip.tyres ? saTyres(tip) : sfText("sa.because", { why: tip.findings.map((n) => `${saWhere(d.findings[n])} (${saCorners(d.findings[n].corners)})`).join("; ") }) + (tip.findings.every((n) => d.findings[n].sure === "low") ? ` ${t("sa.sure.low")}` : "") }),
      tip.findings.some((n) => d.findings[n].tried) && el("p", { text: t("sa.nextStep") }),
      el("p", { class: "muted", text: sfText("sa.side", { side: t(`sa.side.${tip.lever}${tip.way}`) }) }),
      d.stops && saStopButton("sa.stop", d, tip, tip.value && (saLoaded(d)?.values[tip.parts?.[0]?.key] ?? tip.value)),  // ein älterer Server kennt das nicht
    ].filter(Boolean)))),
    ...saStops(d),
    el("p", { class: "muted", text: t("sa.oneStep") }),
    d.state === "few" && el("p", { class: "muted", text: t("sa.before") }),
  ]);
}

function saFindings(d) {
  if (!d.findings.length && !d.abs_much) return null;
  return saCard("sa.findings", [el("ul", { class: "sa-list" }, [
    ...d.findings.map((f) => el("li", {}, [
      el("b", { text: saWhere(f) }), ` · ${saCorners(f.corners)}`,
      el("p", { class: "muted", text: [f.slides > 0 && sfText("sa.slid", { n: f.slides }), t(f.style ? "sa.style" : `sa.sure.${f.sure}`)].filter(Boolean).join(" ") }),
      f.tried && el("p", { text: sfText("sa.tried", { steps: f.tried.map((s) => t(`sa.do.${s}`)).join(", ") }) }),
    ])),
    d.abs_much && el("li", { text: sfText("sa.abs", { n: fmtNumber(d.abs * 100) }) }),
  ].filter(Boolean))]);
}

function saTable(d) {
  const cell = (p) => el("td", { class: `sa-${p.state}`, title: sfText("sa.ratio", { n: (p.ratio > 0 ? "+" : "") + fmtNumber(p.ratio * 100) }), text: t(`sa.${p.state}`) });
  return saCard("sa.perCorner", [
    simpleTable([t("sa.cornerHead"), "km/h", t("sa.entry"), t("sa.mid"), t("sa.exit")], d.corners.map((c) => el("tr", {}, [
      el("td", { text: c.number }), el("td", { text: c.kmh }), cell(c.phases.entry), cell(c.phases.mid), cell(c.phases.exit)]))),
    el("p", { class: "muted", text: t("sa.how") }),
  ]);
}

function saSlides(d) {
  return saCard("sa.slides", [
    simpleTable([t("sa.lapHead"), t("sa.cornerHead"), "km/h", t("sa.what"), t("sa.pedals")], d.slides.map((s) => el("tr", {}, [
      el("td", { text: s.lap }), el("td", { text: s.corner ?? "—" }), el("td", { text: s.kmh }), el("td", { text: s.spin ? t("sa.spin") : sfText("sa.slide", { n: s.angle }) }),
      el("td", { text: sfText("sa.pedalsAt", { gas: fmtNumber(s.throttle * 100), brake: fmtNumber(s.brake * 100) }) })]))),
    el("p", { class: "muted", text: t("sa.slidesHint") }),
  ]);
}

const saChange = (key) => { const { group, name } = setupName(key); return group ? `${name} (${group})` : name; };

function saCompare(d) {
  const { rows, median_diff: diff, temps, fuel, fair, laps, changed = [] } = d.compare;  // ein älterer Server schickt nur die ersten drei
  const side = (i) => [temps[i] != null && `${fmtNumber(temps[i])} °C`, fuel?.[i] != null && `${fmtNumber(fuel[i])} l`].filter(Boolean).join(", ") || "–";
  const other = d.setups.find((s) => s.id === d.against);
  return saCard("sa.compare", [
    el("p", { class: "muted", text: sfText("sa.comparedTo", { name: setupTitle(other) }) }),
    rows.length ? el("ul", { class: "sa-list" }, rows.map((r) => el("li", { "data-state": r.state }, [
      `${saWhere(r)} · ${saCorners(r.corners)}: `, el("b", { class: { better: "delta-faster", worse: "delta-slower" }[r.state] ?? "", text: t(`sa.${r.state}`) })])))
      : el("p", { text: t("sa.noRows") }),
    el("p", { text: sfText("sa.typical", { d: fmtDelta(diff) }) }),
    fair === false && el("p", { class: "notice", text: sfText("sa.unfair", { a: side(0), b: side(1) }) }),
    fair && el("p", { class: "muted", text: sfText("sa.alike", { a: laps[0], b: laps[1] }) }),
    changed.length > 1 && el("p", { class: "notice", text: sfText("sa.many", { n: changed.length, list: changed.slice(0, 4).map(saChange).join("; ") + (changed.length > 4 ? " …" : "") }) }),
    fair === undefined && temps.every((x) => x != null) && Math.abs(temps[0] - temps[1]) >= 5
      && el("p", { class: "muted", text: sfText("sa.temps", { a: fmtNumber(temps[0]), b: fmtNumber(temps[1]) }) }),
  ].filter(Boolean));
}

async function loadSetupFiles() {
  try {
    setupFiles.data = await getJSON("/api/setup-files");
    setupFiles.error = "";
  } catch (err) {
    setupFiles.data = null;
    setupFiles.error = err.status === 404 ? t("sf.old") : String(err.message || err);  // ältere App läuft noch
  }
  renderSetupFiles();
}

const sfField = (key) => document.getElementById(`sf-${key}`);
const sfChoice = (key) => (sfField(key).options.length ? sfField(key).value : "*");  // vor dem ersten Laden ist die Auswahl leer
const sfText = (key, values) => t(key).replace(/\{(\w+)\}/g, (_, name) => values[name]);
const sfEmpty = (key) => t(key === "provider" ? "sf.other" : "sf.unknown");

/** Passt die Datei zu allen Filtern? `but` lässt einen aus: So zeigt jede Auswahl, was mit den übrigen Filtern noch möglich ist. */
function sfFits(f, words, but) {
  if (setupFiles.group !== null) return f.same === setupFiles.group;
  if (sfField("double").checked && f.same == null) return false;
  if (SF_KEYS.some((key) => key !== but && sfChoice(key) !== "*" && sfChoice(key) !== f[key])) return false;
  if (SF_LABELS.some((row) => row.some((x) => setupFiles.labels.has(x)) && !row.some((x) => setupFiles.labels.has(x) && f.labels.includes(x)))) return false;
  const text = [f.name, ...f.labels.map((x) => t(`sf.l.${x}`)), f.folder, f.provider, f.car, f.track, f.season].join(" ").toLowerCase();
  return words.every((w) => text.includes(w));
}

function renderSetupFiles() {
  const { data, sort, down } = setupFiles, table = document.getElementById("sf-table"), files = data?.files ?? [];
  document.getElementById("sf-filters").hidden = document.getElementById("sf-labels").hidden = !files.length;
  if (!files.length) {
    setText("sf-count", !data ? setupFiles.error : sfText(data.found ? "sf.empty" : "sf.missing", { folder: data.folder }));
    table.replaceChildren();
    return;
  }
  const words = sfField("search").value.toLowerCase().split(/\s+/).filter(Boolean);
  for (const key of SF_KEYS) {
    const select = sfField(key), counts = new Map(), before = sfChoice(key);
    for (const f of files) if (sfFits(f, words, key)) counts.set(f[key], (counts.get(f[key]) ?? 0) + 1);
    if (before !== "*" && !counts.has(before)) counts.set(before, 0);  // die eigene Wahl bleibt stehen
    const names = [...counts.keys()].sort((a, b) => !a - !b || (key === "season" ? b.localeCompare(a) : a.localeCompare(b, getLang())));
    select.replaceChildren(el("option", { value: "*", text: t("sf.all") }),
      ...names.map((name) => el("option", { value: name, text: `${name || sfEmpty(key)} (${counts.get(name)})` })));
    select.value = before;
  }
  const used = new Set(files.flatMap((f) => f.labels)), focused = document.activeElement?.dataset?.sfLabel;
  document.getElementById("sf-labels").replaceChildren(...SF_LABELS.map((row) => row.filter((x) => used.has(x))).filter((row) => row.length).map((row) =>
    el("span", {}, row.map((x) => el("button", { type: "button", class: "sf-label", "data-sf-label": x, "aria-pressed": String(setupFiles.labels.has(x)), "aria-description": t(`sf.x.${x}`), text: t(`sf.l.${x}`), onclick: () => {
      if (!setupFiles.labels.delete(x)) setupFiles.labels.add(x);
      Object.assign(setupFiles, { group: null, rows: SF_ROWS });
      renderSetupFiles();
      table.scrollTop = 0;
    } })))));
  if (focused) document.querySelector(`[data-sf-label="${focused}"]`)?.focus();
  const copies = new Map();
  for (const f of files) if (f.same != null) copies.set(f.same, [...(copies.get(f.same) ?? []), f]);
  const compare = (a, b) => sort === "changed" ? a.changed - b.changed : a[sort].localeCompare(b[sort], getLang(), { numeric: true });
  const found = files.filter((f) => sfFits(f, words));
  const together = sfField("double").checked && setupFiles.group === null;  // gleiche stehen untereinander
  found.sort((a, b) => (together ? a.same - b.same : 0) || (sort !== "changed" && !a[sort] - !b[sort]) || (down ? -1 : 1) * compare(a, b) || a.name.localeCompare(b.name));
  const extra = files.filter((f) => f.same != null).length - copies.size;
  setText("sf-count", [sfText("sf.count", { n: found.length, total: files.length, folder: data.folder }), extra ? sfText("sf.copies", { n: extra }) : "", setupFiles.group !== null ? t("sf.sameShown") : ""].filter(Boolean).join(" · "));
  sfField("reset").disabled = setupFiles.group === null && !words.length && !sfField("double").checked && !setupFiles.labels.size && SF_KEYS.every((key) => sfChoice(key) === "*");
  if (!found.length) { table.replaceChildren(el("p", { class: "muted", text: t("sf.none") })); return; }
  const head = ["name", "kind", ...SF_KEYS, "changed"].map((key) => key === "kind" ? el("th", { class: "lapno", text: t("sf.kind") }) : el("th", { class: "lapno", "aria-sort": sort === key ? (down ? "descending" : "ascending") : null }, [
    el("button", { type: "button", "data-sf-sort": key, text: t(`sf.${key}`), onclick: () => {
      setupFiles.down = sort === key ? !down : key === "changed" || key === "season";  // Neues zuerst
      setupFiles.sort = key;
      renderSetupFiles();
      document.querySelector(`[data-sf-sort="${key}"]`).focus();
    } })]));
  const path = (f) => `${f.folder}/${f.name}`, more = found.length - setupFiles.rows;
  const rows = found.slice(0, setupFiles.rows).map((f, i, all) => el("tr", { class: together && i && all[i - 1].same !== f.same ? "sf-next" : "" }, [
    el("td", { class: "lapno sf-name" }, [
      el("div", {}, [el("span", { text: f.name, title: f.name }), f.same == null ? null : el("button", {
        type: "button", class: "sf-same", text: sfText("sf.same", { n: copies.get(f.same).length }), title: [t("sf.sameHint"), ...copies.get(f.same).map(path)].join("\n"),
        onclick: () => { setupFiles.group = f.same; setupFiles.rows = SF_ROWS; renderSetupFiles(); },
      })]),
      el("small", { text: f.folder, title: f.folder }),
    ]),
    el("td", { class: "lapno sf-kinds" }, f.labels.map((x) => el("span", { class: "sf-label", "data-sf-label": x, "data-provider": f.provider, text: t(`sf.l.${x}`) }))),
    el("td", { class: "lapno" }, [el("div", { text: f.provider || "—" }), f.group ? el("small", { text: `Garage61: ${f.group}` }) : null]),
    ...["car", "track", "season"].map((key) => el("td", { class: "lapno", text: f[key] || "—" })),
    el("td", { class: "lapno", text: new Date(f.changed).toLocaleDateString(getLang()) }),
  ]));
  table.replaceChildren(el("table", {}, [el("thead", {}, el("tr", {}, head)), el("tbody", {}, rows)]),
    more > 0 ? el("button", { type: "button", class: "btn btn-small", text: sfText("sf.more", { n: Math.min(more, SF_ROWS) }), onclick: () => { setupFiles.rows += SF_ROWS; renderSetupFiles(); } }) : "");
}

/** Was ein Label heißt; in der Liste mit dem Kürzel dieses Anbieters, über der Liste mit allen. */
function sfExplain(label) {
  const x = label.dataset.sfLabel, own = label.dataset.provider;
  const codes = Object.entries(SF_CODES).filter(([name, all]) => all[x] && (own === undefined || own === name));
  return [t(`sf.x.${x}`), ...codes.map(([provider, all]) => sfText("sf.codes", { provider, codes: all[x] }))];
}
const sfTip = document.getElementById("sf-tip");
function showSfTip(label) {
  sfTip.hidden = !label;
  if (!label) return;
  sfTip.replaceChildren(...sfExplain(label).map((text) => el("div", { text })));
  const at = label.getBoundingClientRect(), { offsetWidth: w, offsetHeight: h } = sfTip;
  sfTip.style.left = `${Math.max(8, Math.min(at.left, innerWidth - w - 8))}px`;
  sfTip.style.top = `${at.bottom + 6 + h > innerHeight ? at.top - h - 6 : at.bottom + 6}px`;  // unten kein Platz: darüber
}
const sfLabelAt = (e) => e.target.closest?.("#setup-panel-files [data-sf-label]") ?? null;
document.addEventListener("pointerover", (e) => { if (!sfTip.hidden || sfLabelAt(e)) showSfTip(sfLabelAt(e)); });
document.getElementById("sf-labels").addEventListener("focusin", (e) => { if (e.target.matches(":focus-visible")) showSfTip(sfLabelAt(e)); });
document.getElementById("sf-labels").addEventListener("focusout", () => showSfTip(null));
document.getElementById("sf-table").addEventListener("scroll", () => showSfTip(null));
window.addEventListener("hashchange", () => showSfTip(null));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") showSfTip(null); });

document.getElementById("sf-filters").addEventListener("input", () => {
  setupFiles.group = null;
  setupFiles.rows = SF_ROWS;
  renderSetupFiles();
  document.getElementById("sf-table").scrollTop = 0;
});
sfField("reset").addEventListener("click", () => {
  Object.assign(setupFiles, { group: null, rows: SF_ROWS, labels: new Set() });
  sfField("search").value = "";
  sfField("double").checked = false;
  for (const key of SF_KEYS) sfField(key).value = "*";
  renderSetupFiles();
  sfField("search").focus();
});

// ---------- Streckenkarte -----------------------------------------------------------
// Linien in Metern, die ganze Strecke mit Norden oben, eine einzelne Kurve so gedreht, dass du von unten hineinfährst.
// Vergrößert wird über die viewBox; Strichbreiten bleiben gleich.

const MAP_POLL_MS = 10_000;
const map = { data: null, view: null, angle: 0, svg: null, corner: null, timer: null, session: null };
const mapField = (name) => document.getElementById(`map-${name}`);
const mapShown = () => !document.getElementById("view-map").hidden;

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

async function loadMap() {
  clearTimeout(map.timer);
  try {
    const known = map.data?.key ? `?known=${encodeURIComponent(map.data.key)}` : "";
    const data = await getJSON(`/api/map${known}`);
    if (!data.same) {
      map.data = data;
      if (map.session !== data.session) Object.assign(map, { session: data.session, view: null, corner: null, angle: 0 });
      if (mapShown()) renderMap();
    }
  } catch (err) {
    if (!map.data) { mapField("empty").hidden = false; mapField("empty").textContent = String(err.message || err); }
  }
  clearTimeout(map.timer);
  if (mapShown() && !document.hidden) map.timer = setTimeout(loadMap, map.data?.surface_loading ? 1500 : MAP_POLL_MS);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && mapShown()) loadMap(); });

function mapRefName(ref) {
  if (ref.source === "own") return t("map.refOwn").replace("{n}", ref.number);
  return ref.source === "alltime" ? t("map.refAlltime") : ref.driver || "Garage61";
}

/** Wert mit Richtung in Worten; unter der Grenze gilt er als gleich. */
function mapSide(value, limit, digits, plus, minus) {
  if (value == null) return "—";
  return Math.abs(value) < limit ? t("map.same") : t(value > 0 ? plus : minus).replace("{m}", fmtNumber(Math.abs(value), digits));
}

function renderMap() {
  const d = map.data;
  navi.path = null;
  showNavi();
  const ok = d?.state === "ok";
  mapField("content").hidden = !ok;
  mapField("empty").hidden = ok;
  if (!ok) { mapField("empty").textContent = t(d ? "map.empty" : "map.loading"); return; }
  const ref = d.reference;
  mapField("track").textContent = [d.track, d.car].filter(Boolean).join(" · ");
  const lapName = `${t("map.lap").replace("{n}", d.lap.number)} · ${fmtTime(d.lap.lap_time)}`;
  mapField("legend").replaceChildren(...[
    ref && ["--series-1", `${t("map.ref").replace("{who}", mapRefName(ref))} · ${fmtTime(ref.lap_time)}`],
    ["--series-2", ref ? `${lapName} (${fmtDelta(d.lap.lap_time - ref.lap_time)})` : lapName],
  ].filter(Boolean).map(([color, text]) => el("span", { class: "legend-item" }, [el("span", { class: "legend-swatch", style: `background:var(${color})` }), text])),
  el("span", { class: "legend-item" }, [el("span", { class: "legend-swatch map-wide" }), t("map.brakes")]),
  ...(d.surface?.kerbs?.length ? [el("span", { class: "legend-item" }, [el("span", { class: "legend-swatch map-kerb-swatch" }), t("map.kerb")])] : []));
  mapField("notes").replaceChildren(...[
    d.reference_error,
    d.lap.line ? null : t("map.noLine"),
    d.surface_loading && !d.surface ? t("map.roadLoading") : null,
    ref ? (ref.line ? null : t("map.noRefLine")) : t("map.noRef"),
  ].filter(Boolean).map((text) => el("p", { class: "notice", text })));
  mapField("corners").replaceChildren(...(d.corners.length ? [el("table", {}, [
    el("thead", {}, el("tr", {}, ["corner", "time", "brake", "enter", "apex", "exit"].map((k) => el("th", { text: t(`map.${k}`) })))),
    el("tbody", {}, d.corners.map((c, i) => el("tr", { class: map.corner === i ? "is-now" : "", onclick: () => showMapCorner(i) }, [
      el("td", {}, el("button", { type: "button", class: "text-btn", "aria-pressed": String(map.corner === i), text: `${c.number}${c.name ? ` ${c.name}` : ""}` })),
      el("td", { class: `num ${c.time > 0.05 ? "is-slower" : c.time < -0.05 ? "is-faster" : ""}`, text: fmtDelta(Math.abs(c.time) < 0.005 ? 0 : c.time, 2) }),
      el("td", { text: mapSide(c.brake_m, 3, 0, "map.later", "map.earlier") }),
      ...[0, 1, 2].map((k) => el("td", { text: mapSide(c.outside?.[k], 0.3, 1, "map.outside", "map.inside") })),
    ]))),
  ])] : []));
  const corner = d.corners[map.corner];
  mapField("kerbs").textContent = !corner || !d.surface?.kerbs?.length ? "" : t("map.kerbs").replace("{n}", corner.number)
    + (corner.kerbs?.map((k) => `${t(`map.kerb_${k.place}`)} ${t(k.hit == null ? "map.kerbShare" : k.hit ? "map.kerbHit" : "map.kerbMissed").replace("{p}", Math.round(k.share * 100))}`).join(" · ") || t("map.kerbNone"));
  drawMap();
}

/** Linie in Bildschirmrichtung (y nach unten), gedreht um map.angle. */
function mapTurned(line) {
  const [c, s] = [Math.cos(map.angle), Math.sin(map.angle)];
  return line && { ...line, x: line.x.map((x, i) => x * c + line.y[i] * s), y: line.x.map((x, i) => x * s - line.y[i] * c) };
}
const mapLines = () => [[map.data.reference?.line, "ref"], [map.data.lap.line, "own"]].filter(([line]) => line).map(([line, kind]) => [mapTurned(line), kind]);

/** Punkt der Linie an diesem Rundenanteil und die Fahrtrichtung dort (Bogenmaß). */
function mapSpot(line, pct) {
  const n = line.pct.findIndex((p) => p >= pct), i = n < 0 ? line.x.length - 1 : n;
  const a = Math.max(0, i - 3), b = Math.min(line.x.length - 1, i + 3);
  return { x: line.x[i], y: line.y[i], heading: Math.atan2(line.y[b] - line.y[a], line.x[b] - line.x[a]) };
}

/** Randstein rot-weiß vom Rand der Fahrbahn nach außen; placeMap() gibt ihm die Breite. */
function drawKerb(svg, surface, kerb) {
  const sides = ["left", "right"].map((side) => mapTurned(surface[side]));
  const [edge, other] = kerb.side === "left" ? sides : sides.toReversed();
  const n = edge.x.length, points = [];
  for (let k = 0; k <= (kerb.last - kerb.first + n) % n; k++) {
    const i = (kerb.first + k) % n, [dx, dy] = [edge.x[i] - other.x[i], edge.y[i] - other.y[i]];
    const out = kerb.width / 2 / (Math.hypot(dx, dy) || 1);
    points.push(`${edge.x[i] + dx * out} ${edge.y[i] + dy * out}`);
  }
  for (const layer of ["rim", "white", "red"]) svg.append(svgEl("path", { d: `M${points.join("L")}`, class: `map-kerb is-${layer}`, "data-width": kerb.width }));
}

function drawMap() {
  const d = map.data;
  const lines = mapLines();
  map.svg = null;
  mapField("plot").replaceChildren();
  if (!lines.length) return;
  const svg = map.svg = svgEl("svg", { role: "img", "aria-label": t("map.title") });
  const road = d.surface && ["left", "right"].map((side) => {
    const edge = mapTurned(d.surface[side]);
    return [...edge.x.map((x, i) => `${x} ${edge.y[i]}`), `${edge.x[0]} ${edge.y[0]}`];
  });
  for (const { x: xs, y: ys } of (d.pit ?? []).map(mapTurned)) svg.append(svgEl("path", { d: `M${xs.map((x, i) => `${x} ${ys[i]}`).join("L")}`, class: "map-pit" }));
  if (road) {
    svg.append(svgEl("path", { d: `M${road[0].join("L")}L${road[1].toReversed().join("L")}Z`, class: "map-road" }),
      ...road.map((edge) => svgEl("path", { d: `M${edge.join("L")}`, class: "map-edge" })));
  }
  for (const kerb of d.surface?.kerbs ?? []) drawKerb(svg, d.surface, kerb);
  for (const [line, kind] of lines) {
    let path = "", brake = "";
    line.x.forEach((x, i) => {
      const at = `${x} ${line.y[i]}`;
      path += `${i ? "L" : "M"}${at}`;
      if (line.brake[i]) brake += `${i && line.brake[i - 1] ? "L" : "M"}${at}`;
    });
    svg.append(svgEl("path", { d: brake || "M0 0", class: `map-brake is-${kind}` }), svgEl("path", { d: path, class: `map-line is-${kind}` }));
  }
  const [line] = lines[0];
  const start = mapSpot(line, 0), [nx, ny] = [-Math.sin(start.heading) * 9, Math.cos(start.heading) * 9];
  svg.append(svgEl("path", { d: road ? `M${road[0][0]}L${road[1][0]}` : `M${start.x - nx} ${start.y - ny}L${start.x + nx} ${start.y + ny}`, class: "map-start" }));
  // Pfeil in Fahrtrichtung neben der Strecke: am Start, bei einer vergrößerten Kurve an ihrem Anfang
  const arrow = map.corner == null ? mapSpot(line, 0.01) : mapSpot(line, Math.max(0, d.corners[map.corner].from - 0.004));
  svg.append(svgEl("path", { d: "M-9 -22H9M3 -28L9 -22L3 -16", class: "map-arrow", "data-x": arrow.x, "data-y": arrow.y, "data-turn": arrow.heading * 180 / Math.PI }));
  // Kurvennummern außen neben der Linie: vom Mittelpunkt der Kurve weg
  d.corners.forEach((c, i) => {
    const { x, y } = mapSpot(line, c.apex), { x: x0, y: y0 } = mapSpot(line, c.from), { x: x1, y: y1 } = mapSpot(line, c.to);
    const dx = x - (x0 + x1) / 2, dy = y - (y0 + y1) / 2, len = Math.hypot(dx, dy) || 1;
    const label = svgEl("text", { class: "map-number", "data-x": x, "data-y": y, "data-dx": dx / len, "data-dy": dy / len });
    label.textContent = c.number;
    label.addEventListener("click", () => showMapCorner(i));
    svg.append(label);
  });
  svg.append(svgEl("path", { class: "map-scale" }), svgEl("text", { class: "map-scale-text" }));
  mapField("plot").append(svg);
  if (!map.view) map.view = mapBounds(lines.map(([l]) => l), 0, 1);
  placeMap();
}

/** Ausschnitt um alles zwischen diesen Rundenanteilen, mit etwas Rand: Mitte und Größe in Metern. */
function mapBounds(lines, from, to) {
  let [x0, x1, y0, y1] = [Infinity, -Infinity, Infinity, -Infinity];
  for (const line of lines) line.pct.forEach((p, i) => {
    if (p < from || p > to) return;
    x0 = Math.min(x0, line.x[i]); x1 = Math.max(x1, line.x[i]);
    y0 = Math.min(y0, line.y[i]); y1 = Math.max(y1, line.y[i]);
  });
  return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, w: (x1 - x0) * 1.15 + 10, h: (y1 - y0) * 1.15 + 10 };
}

/** Meter je Bildpunkt: Der Ausschnitt passt immer ganz hinein. */
function mapScale() {
  const box = mapField("plot").getBoundingClientRect();
  return { box, m: Math.max(map.view.w / (box.width || 1), map.view.h / (box.height || 1)) };
}

function placeMap() {
  if (!map.svg || !map.view) return;
  const { box, m } = mapScale();
  if (!box.width || !box.height) return;
  const [w, h] = [box.width * m, box.height * m], [left, top] = [map.view.x - w / 2, map.view.y - h / 2];
  map.svg.setAttribute("viewBox", `${left} ${top} ${w} ${h}`);
  const room = (map.data.surface?.width ?? 0) * 0.8;  // neben der Fahrbahn
  map.svg.querySelectorAll(".map-number").forEach((n) => {
    n.setAttribute("x", Number(n.dataset.x) + Number(n.dataset.dx) * (20 * m + room));
    n.setAttribute("y", Number(n.dataset.y) + Number(n.dataset.dy) * (20 * m + room));
    n.setAttribute("font-size", 15 * m);
  });
  map.svg.querySelectorAll(".map-kerb").forEach((k) => {  // in echten Metern, aus der Ferne noch zu sehen
    const width = Math.max(Number(k.dataset.width), 4 * m);
    k.style.strokeWidth = k.classList.contains("is-rim") ? width + 2 * m : width;
    if (k.classList.contains("is-red")) k.style.strokeDasharray = Math.max(2, 4 * m);
  });
  const arrow = map.svg.querySelector(".map-arrow"), away = map.data.surface ? map.data.surface.width / 2 : 0;
  const turn = Number(arrow.dataset.turn), side = turn * Math.PI / 180;
  arrow.setAttribute("transform", `translate(${Number(arrow.dataset.x) + Math.sin(side) * away} ${Number(arrow.dataset.y) - Math.cos(side) * away}) rotate(${turn}) scale(${m})`);
  const metres = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].findLast((v) => v / m <= 140) ?? 1;
  const [x, y] = [left + 12 * m, top + h - 12 * m];
  map.svg.querySelector(".map-scale").setAttribute("d", `M${x} ${y - 6 * m}V${y}H${x + metres}V${y - 6 * m}`);
  const text = map.svg.querySelector(".map-scale-text");
  text.textContent = `${metres} m`;
  for (const [k, v] of Object.entries({ x: x + 5 * m, y: y - 6 * m, "font-size": 13 * m })) text.setAttribute(k, v);
}

function showMapCorner(i) {
  const c = map.data.corners[i];
  navi.on = false;
  map.corner = i;
  map.angle = 0;
  const [line] = mapLines()[0] ?? [];
  if (line) {
    map.angle = -Math.PI / 2 - mapSpot(line, Math.max(0, c.from - 0.004)).heading;
    map.view = mapBounds(mapLines().map(([l]) => l), c.from - 0.008, c.to + 0.008);
  }
  renderMap();
}
function zoomMap(factor, at = null) {
  if (naviReady() && navi.on) { navi.zoom = Math.min(Math.max(navi.zoom * factor, 0.4), 4); return; }
  if (!map.svg) return;
  const { box, m } = mapScale();
  const next = Math.min(Math.max(m * factor, 0.01), 20) / m;
  if (at) {  // die Stelle unter dem Mauszeiger bleibt, wo sie ist
    map.view.x += (at.x - box.left - box.width / 2) * m * (1 - next);
    map.view.y += (at.y - box.top - box.height / 2) * m * (1 - next);
  }
  map.view.w *= next; map.view.h *= next;
  placeMap();
}
mapField("in").addEventListener("click", () => zoomMap(1 / 1.6));
mapField("out").addEventListener("click", () => zoomMap(1.6));
mapField("all").addEventListener("click", () => { navi.on = false; map.view = map.corner = null; map.angle = 0; if (map.data) renderMap(); });
for (const id of ["plot", "navi"]) mapField(id).addEventListener("wheel", (e) => { e.preventDefault(); zoomMap(1.0015 ** e.deltaY, { x: e.clientX, y: e.clientY }); }, { passive: false });
mapField("plot").addEventListener("pointerdown", (e) => {
  if (!map.svg || e.target.matches(".map-number")) return;
  let last = e;
  const plot = mapField("plot"), { m } = mapScale();
  plot.setPointerCapture(e.pointerId);
  const move = (now) => { map.view.x -= (now.clientX - last.clientX) * m; map.view.y -= (now.clientY - last.clientY) * m; last = now; placeMap(); };
  plot.addEventListener("pointermove", move);
  for (const end of ["pointerup", "pointercancel"]) plot.addEventListener(end, () => plot.removeEventListener("pointermove", move), { once: true });
});
new ResizeObserver(placeMap).observe(mapField("plot"));

// Mitfahren wie im Navi: dein Auto unten, die Strecke voraus, oben die nächste Kurve. Wie weit links oder rechts der
// Referenz du bist, rechnet watchers/position.py aus; ist es unbekannt, fährt das Auto auf ihrer Linie. Gezeichnet wird auf eine Leinwand, das ist beim Fahren viel billiger als SVG.
const NAVI_MS = 1000 / 30;
const NAVI_STOP_MS = 120_000;  // so lange nach dem letzten Meter bleibt die Karte beim Auto, etwa in der Box
const navi = { on: true, zoom: 1, stream: null, live: {}, at: 0, moved: -Infinity, pct: null, ahead: 250, path: null, next: null, drawn: 0, frame: 0, place: null, beside: 0, nose: 0 };

/** Die Linie, auf der das Auto fährt, mit ihrer Länge in Metern. */
function naviPath() {
  const line = map.data?.reference?.line ?? map.data?.lap?.line;
  if (!line || line.x.length < 10) return null;
  let length = 0;
  for (let i = 1; i < line.x.length; i++) length += Math.hypot(line.x[i] - line.x[i - 1], line.y[i] - line.y[i - 1]);
  return { ...line, length };
}
function naviReady() {
  const { connected, pct } = navi.live;
  if (!map.data?.live || !connected || pct == null || pct < 0 || performance.now() - navi.moved > NAVI_STOP_MS) return false;
  navi.path ??= naviPath();
  return !!navi.path;
}
/** Punkt der Linie an diesem Rundenanteil, auch über Start und Ziel hinweg. */
function naviPoint(pct) {
  const { pct: at, x, y } = navi.path, p = ((pct % 1) + 1) % 1, n = at.length;
  let low = 0, high = n;
  while (low < high) { const mid = (low + high) >> 1; if (at[mid] <= p) low = mid + 1; else high = mid; }
  const i = (low - 1 + n) % n, j = low % n, span = (at[j] - at[i] + 1) % 1, part = span ? ((p - at[i] + 1) % 1) / span : 0;
  return { x: x[i] + (x[j] - x[i]) * part, y: y[i] + (y[j] - y[i]) * part };
}

function showNavi() {
  const ready = naviReady(), shown = ready && navi.on, button = mapField("follow");
  button.disabled = !ready;
  button.setAttribute("aria-pressed", String(shown));
  button.title = t(ready ? "map.followHint" : "map.followOff");
  if (mapField("navi").hidden === shown) {
    mapField("navi").hidden = !shown;
    navi.pct = navi.next = null;
  }
  if (!shown) {
    mapField("next").hidden = true;
    cancelAnimationFrame(navi.frame);
    navi.frame = 0;
  } else navi.frame ||= requestAnimationFrame(drawNavi);
}

function onNaviData(data) {
  Object.assign(navi.live, data);
  navi.at = performance.now();
  if (navi.live.speed_kmh > 5) navi.moved = navi.at;
  const { connected, track, track_config: config } = navi.live, place = connected ? `${track}/${config}` : "";
  if (place !== navi.place) { Object.assign(navi, { place, moved: navi.at }); loadMap(); }  // andere Strecke: dafür gibt es eine andere Karte
  if (naviReady() === mapField("follow").disabled) showNavi();
}
function openNavi() {
  if (navi.stream || document.hidden) return;
  const stream = navi.stream = new EventSource("/api/live/stream");
  stream.addEventListener("state", (e) => onNaviData(JSON.parse(e.data)));
  stream.addEventListener("fast", (e) => { if (navi.live.connected) onNaviData(JSON.parse(e.data)); });
  stream.addEventListener("error", () => {
    navi.live.connected = false;
    showNavi();
    if (stream.readyState === EventSource.CLOSED && navi.stream === stream) { closeNavi(); setTimeout(() => { if (mapShown()) openNavi(); }, 2000); }
  });
}
function closeNavi() {
  navi.stream?.close();
  Object.assign(navi, { stream: null, live: {}, place: null });
  showNavi();
}
document.addEventListener("visibilitychange", () => { if (document.hidden) closeNavi(); else if (mapShown()) openNavi(); });

/** Nächste Kurve: die erste, deren Scheitel noch vor dir liegt; enter und apex in Metern. */
function naviCorner(pct) {
  const far = (to) => (((to - pct) % 1 + 1) % 1) * navi.path.length;
  let best = null;
  map.data.corners.forEach((c, i) => { if (!best || far(c.apex) < best.apex) best = { i, c, apex: far(c.apex) }; });
  if (!best) return null;
  const { from, apex, to } = best.c, [a, b, e] = [Math.min(from, apex - 0.005), apex, Math.max(to, apex + 0.005)].map(naviPoint);
  return { ...best, enter: Math.max(0, best.apex - Math.max(0, apex - from) * navi.path.length),  // from liegt manchmal knapp hinter dem Scheitel
    left: (b.x - a.x) * (e.y - b.y) - (b.y - a.y) * (e.x - b.x) > 0 };
}
function showNext(next) {
  mapField("next").hidden = !next;
  if (!next) return;
  setText("map-next-turn", next.left ? "↰" : "↱");
  setText("map-next-name", next.c.name ? `${next.c.number} ${next.c.name}` : t("map.turn").replace("{n}", next.c.number));
  setText("map-next-far", next.enter < 10 ? t("map.now") : `${Math.round(next.enter / 10) * 10} m`);
  if (navi.next === next.i) return;
  navi.next = next.i;
  [...mapField("corners").querySelectorAll("tbody tr")].forEach((row, i) => {
    row.classList.toggle("is-now", i === next.i);
    if (i === next.i) row.scrollIntoView({ block: "nearest" });
  });
}

function drawNavi(now) {
  navi.frame = 0;
  if (!mapShown() || !naviReady() || !navi.on) { showNavi(); return; }
  navi.frame = requestAnimationFrame(drawNavi);
  if (now - navi.drawn < NAVI_MS - 2) return;
  const dt = Math.min(now - navi.drawn, 200);
  navi.drawn = now;
  // Zwischen zwei Meldungen mit dem letzten Tempo weiterfahren, Abweichungen sanft ausgleichen
  const { length } = navi.path, speed = (navi.live.speed_kmh || 0) / 3.6;
  const goal = navi.live.pct + speed / length * Math.min(Math.max(now - navi.at, 0), 400) / 1000;
  const off = navi.pct == null ? 1 : ((goal - navi.pct) % 1 + 1.5) % 1 - 0.5;
  navi.pct = Math.abs(off) * length > 150 ? goal : navi.pct + off * (1 - Math.exp(-dt / 90));
  const fresh = off === 1 ? 1 : 1 - Math.exp(-dt / 150), { beside, nose } = navi.live;
  navi.beside += ((beside ?? 0) - navi.beside) * fresh;
  navi.nose += Math.atan2(Math.sin((nose ?? 0) - navi.nose), Math.cos((nose ?? 0) - navi.nose)) * fresh;
  const next = naviCorner(navi.pct);
  showNext(next);
  const wanted = Math.min(Math.max(speed * 6, 160, (next?.apex ?? 0) + 50), 600) * navi.zoom;
  navi.ahead += (wanted - navi.ahead) * (1 - Math.exp(-dt / 700));
  paintNavi(next);
}

function paintNavi(next) {
  const canvas = mapField("navi"), g = canvas.getContext("2d"), dpr = devicePixelRatio || 1;
  const [w, h] = [canvas.clientWidth, canvas.clientHeight];
  if (!w || !h) return;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  g.lineJoin = g.lineCap = "round";
  const style = getComputedStyle(canvas), color = (name) => style.getPropertyValue(name).trim();
  const on = naviPoint(navi.pct), near = 15 / navi.path.length, [back, front] = [naviPoint(navi.pct - near), naviPoint(navi.pct + near)];
  const turn = Math.atan2(front.y - back.y, front.x - back.x), [c, s] = [Math.cos(turn), Math.sin(turn)];
  const me = { x: on.x - s * navi.beside, y: on.y + c * navi.beside };
  const foot = h * 0.82, scale = (foot - 100) / navi.ahead, reach = Math.hypot(w, h) / scale;
  const spot = (x, y) => [w / 2 + ((x - me.x) * s - (y - me.y) * c) * scale, foot - ((x - me.x) * c + (y - me.y) * s) * scale];
  const seen = (x, y) => Math.hypot(x - me.x, y - me.y) < reach;
  /** Zusammenhängende Stücke einer Linie im Bild; closed: Ende und Anfang gehören zusammen. */
  const pieces = (line, closed, use = () => true) => {
    const found = [], n = line.x.length;
    let piece = null;
    for (let k = 0; k < n + (closed ? 1 : 0); k++) {
      const i = k % n;
      if (!seen(line.x[i], line.y[i]) || !use(i)) { piece = null; continue; }
      if (!piece) found.push(piece = []);
      piece.push(i);
    }
    return found;
  };
  const trace = (line, indexes) => indexes.forEach((i, k) => g[k ? "lineTo" : "moveTo"](...spot(line.x[i], line.y[i])));
  const stroke = (line, closed, width, paint, use) => {
    g.beginPath();
    for (const piece of pieces(line, closed, use)) trace(line, piece);
    g.lineWidth = width; g.strokeStyle = paint; g.stroke();
  };
  for (const lane of map.data.pit ?? []) stroke(lane, false, Math.max(9 * scale, 8), color("--road"));
  const road = map.data.surface;
  if (road) {
    g.fillStyle = color("--road");
    for (const piece of pieces(road.left, true)) {
      g.beginPath();
      trace(road.left, piece);
      for (const i of piece.toReversed()) g.lineTo(...spot(road.right.x[i], road.right.y[i]));
      g.fill();
    }
    for (const side of [road.left, road.right]) stroke(side, true, 2, color("--road-edge"));
    for (const kerb of road.kerbs ?? []) {
      const n = road.left.x.length, inside = (i) => (i - kerb.first + n) % n <= (kerb.last - kerb.first + n) % n, width = Math.max(kerb.width * scale, 5);
      g.lineCap = "butt";
      stroke(road[kerb.side], true, width, "#fff", inside);
      g.setLineDash([width * 1.4, width * 1.4]);
      stroke(road[kerb.side], true, width, "#d01f2e", inside);
      g.setLineDash([]);
      g.lineCap = "round";
    }
  } else stroke(navi.path, true, Math.max(12 * scale, 14), color("--road"));
  for (const [line, name] of [[map.data.reference?.line, "--series-1"], [map.data.lap.line, "--series-2"]]) {
    if (!line) continue;
    g.globalAlpha = 0.4;
    stroke(line, false, 12, color(name), (i) => line.brake[i]);
    g.globalAlpha = 1;
    stroke(line, false, 3, color(name));
  }
  g.textAlign = "center"; g.textBaseline = "middle";
  map.data.corners.forEach((corner, i) => {
    const [apex, a, b] = [corner.apex, corner.from, corner.to].map(naviPoint);
    if (!seen(apex.x, apex.y)) return;
    const dx = apex.x - (a.x + b.x) / 2, dy = apex.y - (a.y + b.y) / 2, len = Math.hypot(dx, dy) || 1, out = (road?.width ?? 12) * 0.8 + 24 / scale;
    const [x, y] = spot(apex.x + dx / len * out, apex.y + dy / len * out), now = next?.i === i;
    g.beginPath(); g.arc(x, y, now ? 19 : 14, 0, 2 * Math.PI);
    g.fillStyle = color(now ? "--me" : "--surface-1"); g.fill();
    g.lineWidth = 1.5; g.strokeStyle = color("--road-edge"); g.stroke();
    g.font = `700 ${now ? 20 : 15}px ${style.fontFamily}`;
    g.fillStyle = now ? "#14181d" : color("--text-primary");
    g.fillText(corner.number, x, y + 1);
  });
  g.translate(w / 2, foot);
  g.rotate(-navi.nose);
  g.beginPath();
  for (const [k, point] of [[0, -18], [13, 14], [0, 7], [-13, 14]].entries()) g[k ? "lineTo" : "moveTo"](...point);
  g.closePath();
  g.fillStyle = color("--me"); g.fill();
  g.lineWidth = 2.5; g.strokeStyle = "#14181d"; g.stroke();
}
mapField("follow").addEventListener("click", () => {
  navi.on = !navi.on;
  if (navi.on) Object.assign(map, { corner: null, view: null, angle: 0 });
  renderMap();
});

// ---------- Navigation, Sprache, Theme ---------------------------------------------

function route() {
  const [view, id] = location.hash.replace(/^#/, "").split("/");
  const current = ["map", "analysis", "setup", "settings"].includes(view) ? view : "live";
  document.querySelectorAll(".topbar [data-view]").forEach((tab) =>
    tab.setAttribute(tab.matches(".tab") ? "aria-selected" : "aria-pressed", tab.dataset.view === current));
  document.getElementById("view-live").hidden = current !== "live";
  document.getElementById("view-map").hidden = current !== "map";
  if (current !== "map") closeNavi();
  document.getElementById("view-analysis").hidden = current !== "analysis";
  document.getElementById("view-setup").hidden = current !== "setup";
  document.getElementById("view-settings").hidden = current !== "settings";
  if (current === "live") {
    startLive();
  } else if (current === "map") {
    stopLive();
    renderMap();
    loadMap();
    openNavi();
  } else if (current === "settings") {
    stopLive();
    loadSettings(id);
  } else if (current === "setup") {
    stopLive();
    showSetupTab(id);
    loadSetups(setupUI.data?.selected).then(() => { renderSetupNow(); loadSetupNow(); });
  } else {
    stopLive();
    const wanted = id ? decodeURIComponent(id) : analysis.sessionId;
    loadSessions(wanted).catch(showError);
  }
}

function showError(err) {
  console.error(err);
  const box = document.getElementById("no-sessions");
  box.hidden = false;
  box.textContent = String(err.message || err);
}

document.querySelectorAll(".topbar [data-view]").forEach((tab) =>
  tab.addEventListener("click", () => {
    if (tab.dataset.view === "settings" && location.hash.startsWith("#settings")) return; // schon offen
    location.hash = tab.dataset.view === "analysis" && analysis.sessionId ? `#analysis/${analysis.sessionId}` : `#${tab.dataset.view}`;
  }));
// Zurück aus den Einstellungen: auf die Seite, von der aus sie geöffnet wurden; direkt geöffnet führt es zur Live-Ansicht
let settingsFrom = "#live";
window.addEventListener("hashchange", (e) => {
  const old = new URL(e.oldURL).hash;
  if (location.hash.startsWith("#settings") && !old.startsWith("#settings")) settingsFrom = old || "#live";
  route();
});
document.getElementById("settings-back").addEventListener("click", () => {
  document.activeElement?.blur();  // mit Esc aus einem Textfeld: auch das speichern
  location.hash = settingsFrom;
});
document.getElementById("session-select").addEventListener("change", (e) => {
  location.hash = `#analysis/${e.target.value}`;
});
document.getElementById("imp-pick").addEventListener("click", () => document.getElementById("imp-file").click());
document.getElementById("imp-file").addEventListener("change", async (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  if (files.length) await importFiles(files);
});
document.getElementById("g61-load").addEventListener("click", () => loadG61Laps());
document.getElementById("sector-select").addEventListener("change", (e) => {
  analysis.sectors = e.target.value;
  if (analysis.sessionId) loadSession(analysis.sessionId).catch(showError);
});

onLangChange(() => {
  renderAnalysis();
  renderG61Laps();
  renderCompare(document.getElementById("compare-charts"));
  if (settingsUI.loaded) fillSettings();
  markIntegrations();
  checkUpdate();
  loadStorage();
  renderMode();
  renderSetups(); renderSetupNow();
  if (setupFiles.data) renderSetupFiles();
  if (map.data) renderMap();
  if (advice.data || advice.error) renderAdvice();
  live.lapsKey = null;
  renderLive();
});

/** Anzeige in der Einstellungsdatei merken. Läuft die Anwendung nicht, gilt die Wahl nur bis zum Neuladen. */
function saveDisplay(changes) {
  Object.assign(display, changes);
  return sendJSON("/api/settings", "PUT", { display: changes }).then(() => true, () => false);
}

/** Frühere Fassungen haben im Browser gespeichert: einmal übernehmen, was noch nicht eingestellt ist, dann löschen. */
async function adoptBrowserSettings() {
  const keys = { lang: "mre.lang", theme: "mre.theme", flipped: "mre.flip", demo_track: "demoTrack" };
  const old = Object.entries(keys).map(([name, key]) => [name, localStorage.getItem(key)]).filter(([, v]) => v !== null);
  if (!old.length || !("lang" in display)) return;
  const changes = Object.fromEntries(old.map(([name, v]) => [name, name === "flipped" ? v === "1" : v])
    .filter(([name]) => (name === "demo_track" ? display[name] === null : !display[name])));
  if (Object.keys(changes).length && !await saveDisplay(changes)) return;
  Object.values(keys).forEach((key) => localStorage.removeItem(key));
  if (changes.lang) setLang(changes.lang);
  if (changes.theme) applyTheme(changes.theme);
  if (changes.flipped) applyFlip(true);
}

function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  analysis.group.redraw();
  if (analysis.compareData) renderCompare(document.getElementById("compare-charts"));
}

// Live-Ansicht und Einstellungen umdrehen, z. B. für einen Bildschirm über dem Lenkrad
const flipBtn = document.getElementById("flip-toggle");
function applyFlip(on) {
  document.body.classList.toggle("is-flipped", on);
  flipBtn.setAttribute("aria-pressed", on);
}
flipBtn.addEventListener("click", () => {
  const on = !document.body.classList.contains("is-flipped");
  applyFlip(on);
  saveDisplay({ flipped: on });
});
applyFlip(!!display.flipped);

// Start
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
applyStatic();
adoptBrowserSettings();
markIntegrations();
checkUpdate();
loadStorage();

(async () => {
  loadMode();
  getJSON("/api/garage61/status").then(() => {
    document.getElementById("g61-card").hidden = false;
  }).catch(() => {});
  if (!location.hash) {
    const s = await getJSON("/api/live").catch(() => ({ available: false }));
    history.replaceState(null, "", s.available || appDown ? "#live" : "#analysis");
  }
  route();
})();
