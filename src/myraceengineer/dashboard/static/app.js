// myRaceEngineer Dashboard – Live-Ansicht und Rundenanalyse (ohne externe Bibliotheken)
import { applyStatic, getLang, onLangChange, setLang, t } from "/i18n.js";

// ---------- Formatierung ---------------------------------------------------------

function fmtTime(s) {
  if (s == null || !isFinite(s)) return "—";
  const m = Math.floor(s / 60);
  const sec = s - m * 60;
  return `${m}:${sec.toFixed(3).padStart(6, "0")}`;
}
function fmtSector(s) {
  if (s == null) return "—";
  return s >= 60 ? fmtTime(s) : s.toFixed(3);
}
function fmtDelta(d) {
  if (d == null || !isFinite(d)) return "—";
  return (d > 0 ? "+" : d < 0 ? "−" : "±") + Math.abs(d).toFixed(3);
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
async function getJSON(url) {
  const res = await fetch(url);
  const body = await res.json();
  if (!res.ok) throw new Error(body.error || res.statusText);
  return body;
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
    showTooltip(source.tooltipHtml(x), evt);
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
    const font = `11px system-ui, -apple-system, "Segoe UI", sans-serif`;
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

  tooltipHtml(x) {
    const i = nearestIndex(this.x, x);
    const rows = this.series.map((s) => {
      const v = s.values[i];
      const val = this.opts.format ? this.opts.format(v) : fmtNumber(v, this.opts.digits);
      return `<div class="tt-row"><span class="tt-name"><span class="legend-swatch" style="background:${cssVar(s.color)}"></span>${s.name}</span><span>${val}</span></div>`;
    }).join("");
    return `<div class="tt-head">${this.opts.title} · ${(this.x[i] * 100).toFixed(1)} %</div>${rows}`;
  }
}

const tooltip = document.getElementById("tooltip");
function showTooltip(html, evt) {
  tooltip.innerHTML = html;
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

function statusText(lap) {
  if (lap.valid) return t("status.valid");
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
            disabled: !lap.valid, checked: lap.number === sel,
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
};

async function loadSessions(preferId) {
  analysis.sessions = await getJSON("/api/sessions");
  const select = document.getElementById("session-select");
  select.replaceChildren(...analysis.sessions.map((s) =>
    el("option", { value: s.id, text: `${s.started?.replace("T", " ") ?? s.id} · ${s.track} · ${s.car}` })));
  const empty = analysis.sessions.length === 0;
  document.getElementById("no-sessions").hidden = !empty;
  document.getElementById("analysis-content").hidden = empty;
  if (empty) return;
  const id = analysis.sessions.some((s) => s.id === preferId) ? preferId : analysis.sessions[0].id;
  select.value = id;
  await loadSession(id);
}

async function loadSession(id) {
  analysis.sessionId = id;
  const sectors = document.getElementById("sector-select").value;
  const detail = await getJSON(`/api/sessions/${encodeURIComponent(id)}?sectors=${sectors}`);
  analysis.detail = detail;
  const valid = detail.laps.filter((l) => l.valid);
  const keep = (n) => valid.some((l) => l.number === n);
  if (!keep(analysis.a) || !keep(analysis.b) || analysis.a === analysis.b) {
    const best = valid.reduce((b, l) => (!b || l.lap_time < b.lap_time ? l : b), null);
    const other = [...valid].reverse().find((l) => l !== best);
    analysis.a = best?.number ?? null;
    analysis.b = other?.number ?? null;
  }
  if (location.hash !== `#analysis/${id}`) history.replaceState(null, "", `#analysis/${id}`);
  renderAnalysis();
  await loadCompare();
}

function renderAnalysis() {
  const d = analysis.detail;
  if (!d) return;
  document.getElementById("an-best").textContent = fmtTime(d.best_lap);
  document.getElementById("an-theoretical").textContent = fmtTime(d.theoretical_best);
  document.getElementById("an-count").textContent = String(d.laps.length);
  document.getElementById("an-track").textContent = `${d.track} · ${d.car}`;
  renderLapTable(document.getElementById("an-laps"), d, {
    pickable: true, selA: analysis.a, selB: analysis.b,
    onPick: (key, n) => { analysis[key] = n; loadCompare(); },
  });
}

async function loadCompare() {
  const { sessionId: id, a, b } = analysis;
  const chartsEl = document.getElementById("compare-charts");
  const ok = a != null && b != null && a !== b;
  document.getElementById("compare-empty").hidden = ok;
  if (!ok) {
    analysis.group.clear();
    analysis.compareData = null;
    document.getElementById("compare-legend").replaceChildren();
    return;
  }
  const base = `/api/sessions/${encodeURIComponent(id)}/laps`;
  const [la, lb, cmp] = await Promise.all([
    getJSON(`${base}/${a}?points=600`),
    getJSON(`${base}/${b}?points=600`),
    getJSON(`/api/compare?session=${encodeURIComponent(id)}&a=${a}&b=${b}&points=600`),
  ]);
  analysis.compareData = { la, lb, cmp };
  renderCompare(chartsEl);
}

function renderCompare(chartsEl) {
  const data = analysis.compareData;
  if (!data) return;
  const { la, lb, cmp } = data;
  const { a, b } = analysis;
  const n = analysis.detail.sector_count;
  const markers = Array.from({ length: n - 1 }, (_, i) => (i + 1) / n);
  const nameA = `A · ${t("table.lap")} ${a}`;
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

const live = { timer: null, group: new ChartGroup(), chart: null, lapsKey: null, last: null };

function ensureLiveChart() {
  if (live.chart) return;
  live.chart = new LineChart(document.getElementById("live-delta-chart"), {
    title: t("chart.liveDelta"), height: 160, zeroLine: true, format: fmtDelta,
  });
  live.group.add(live.chart);
}

async function pollLive() {
  let s;
  try {
    s = await getJSON("/api/live");
  } catch {
    s = { available: false };
  }
  live.last = s;
  renderLive();
}

function renderLive() {
  const s = live.last;
  if (!s) return;
  document.getElementById("live-unavailable").hidden = s.available;
  document.getElementById("live-waiting").hidden = !s.available || s.connected;
  document.getElementById("live-content").hidden = !(s.available && s.connected);
  if (!s.available || !s.connected) return;

  document.getElementById("live-session").textContent = `${s.track ?? ""} · ${s.car ?? ""}`;
  const link = document.getElementById("live-open-analysis");
  link.hidden = !s.session_id;
  if (s.session_id) link.href = `#analysis/${s.session_id}`;

  const deltaEl = document.getElementById("live-delta");
  deltaEl.textContent = fmtDelta(s.delta);
  deltaEl.className = "tile-value num " + (s.delta == null ? "" : s.delta <= 0 ? "delta-faster" : "delta-slower");
  document.getElementById("live-lap").textContent = s.lap ?? "";
  document.getElementById("live-elapsed").textContent = fmtTime(s.elapsed);
  document.getElementById("live-last").textContent = fmtTime(s.last_lap);
  document.getElementById("live-best").textContent = fmtTime(s.best_lap);
  document.getElementById("live-speed").textContent = fmtNumber(s.speed_kmh, 0);
  document.getElementById("live-gear").textContent = s.gear === 0 ? "N" : s.gear === -1 ? "R" : (s.gear ?? "—");
  const thr = Math.round((s.throttle ?? 0) * 100);
  const brk = Math.round((s.brake ?? 0) * 100);
  document.getElementById("live-throttle").style.width = `${thr}%`;
  document.getElementById("live-brake").style.width = `${brk}%`;
  document.getElementById("live-throttle-v").textContent = `${thr}%`;
  document.getElementById("live-brake-v").textContent = `${brk}%`;

  ensureLiveChart();
  const trace = s.delta_trace || [];
  live.chart.setData(trace.map((p) => p[0]), [{ name: "Δ", values: trace.map((p) => p[1]), color: "--series-2" }]);

  const callouts = s.callouts || [];
  const calloutKey = `${getLang()}|${callouts.length}|${callouts[0]?.time ?? ""}`;
  if (calloutKey !== live.calloutKey) {
    live.calloutKey = calloutKey;
    document.getElementById("live-no-callouts").hidden = callouts.length > 0;
    document.getElementById("live-callouts").replaceChildren(...callouts.map((c) =>
      el("li", {}, [
        el("span", { class: "callout-time num", text: new Date(c.time * 1000).toLocaleTimeString(getLang()) }),
        el("span", { class: "callout-kind", text: t(`callout.${c.kind}`) }),
        el("span", { class: "callout-text", text: c.text }),
      ])));
  }

  const key = `${getLang()}|${s.laps.length}|${s.sector_count}`;
  if (key !== live.lapsKey) {
    live.lapsKey = key;
    renderLapTable(document.getElementById("live-laps"), s);
  }
}

function startLive() {
  if (live.timer) return;
  pollLive();
  live.timer = setInterval(pollLive, 250);
}
function stopLive() {
  clearInterval(live.timer);
  live.timer = null;
}

// ---------- Navigation, Sprache, Theme ---------------------------------------------

function route() {
  const [view, id] = location.hash.replace(/^#/, "").split("/");
  const current = view === "analysis" ? "analysis" : "live";
  document.querySelectorAll(".tab").forEach((tab) => tab.setAttribute("aria-selected", tab.dataset.view === current));
  document.getElementById("view-live").hidden = current !== "live";
  document.getElementById("view-analysis").hidden = current !== "analysis";
  if (current === "live") {
    startLive();
  } else {
    stopLive();
    const wanted = id ? decodeURIComponent(id) : analysis.sessionId;
    if (!analysis.sessions.length || wanted !== analysis.sessionId) loadSessions(wanted).catch(showError);
  }
}

function showError(err) {
  console.error(err);
  const box = document.getElementById("no-sessions");
  box.hidden = false;
  box.textContent = String(err.message || err);
}

document.querySelectorAll(".tab").forEach((tab) =>
  tab.addEventListener("click", () => { location.hash = tab.dataset.view === "analysis" && analysis.sessionId ? `#analysis/${analysis.sessionId}` : `#${tab.dataset.view}`; }));
window.addEventListener("hashchange", route);
document.getElementById("session-select").addEventListener("change", (e) => {
  location.hash = `#analysis/${e.target.value}`;
});
document.getElementById("sector-select").addEventListener("change", () => {
  if (analysis.sessionId) loadSession(analysis.sessionId).catch(showError);
});

const langBtn = document.getElementById("lang-toggle");
langBtn.addEventListener("click", () => setLang(getLang() === "de" ? "en" : "de"));
onLangChange(() => {
  langBtn.textContent = getLang().toUpperCase();
  renderAnalysis();
  renderCompare(document.getElementById("compare-charts"));
  if (live.chart) { live.group.clear(); live.chart = null; }
  live.lapsKey = null;
  live.calloutKey = null;
  renderLive();
});

const THEME_KEY = "mre.theme";
function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  analysis.group.redraw();
  live.group.redraw();
  if (analysis.compareData) renderCompare(document.getElementById("compare-charts"));
}
document.getElementById("theme-toggle").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  const next = dark ? "light" : "dark";
  localStorage.setItem(THEME_KEY, next);
  applyTheme(next);
});

// Start
applyStatic();
langBtn.textContent = getLang().toUpperCase();
document.documentElement.dataset.theme = localStorage.getItem(THEME_KEY) || "";
if (!document.documentElement.dataset.theme) delete document.documentElement.dataset.theme;

(async () => {
  if (!location.hash) {
    const s = await getJSON("/api/live").catch(() => ({ available: false }));
    history.replaceState(null, "", s.available ? "#live" : "#analysis");
  }
  route();
})();
