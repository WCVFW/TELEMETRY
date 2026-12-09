/* Telemetry Analytics Engine - live dashboard (Apache ECharts + WebSocket) */
"use strict";

const COLORS = { cpu: "#4f8cff", memory: "#a371f7", latency: "#2ec4b6", errors: "#f5a524" };
const ANOMALY_COLOR = "#ff4d5e";
const FONT = '"Inter", "Segoe UI", system-ui, sans-serif';
const LIVE_WINDOW_S = 300;          // the Live view shows the last 5 minutes
const MAX_ANOMALY_ROWS = 100;

const state = {
  config: null,
  metrics: [],                      // [{key, label, unit}]
  mode: "live",                     // "live" | "range" | "custom"
  rangeS: 300,
  customRange: null,                // {start, end} in seconds
  downsample: true,
  maxPoints: 500,
  series: {},                       // metric -> {points: [[ms, v]], anomalies: [[ms, v, z]], raw, returned}
  charts: {},
  dirty: new Set(),
  loadToken: 0,
  totals: { readings: 0, anomalies: 0 },
};

const $ = (id) => document.getElementById(id);
const nf = new Intl.NumberFormat();
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function fmtValue(metric, v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (metric === "errors") return v.toFixed(0);
  if (metric === "latency") return v.toFixed(0);
  return v.toFixed(1);
}
function fmtTime(ms) {
  const d = new Date(ms);
  return Date.now() - ms < 20 * 3600 * 1000 ? d.toLocaleTimeString() : d.toLocaleString();
}
function fmtShort(ms) {
  return new Date(ms).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function fmtBytes(b) {
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / 1024 / 1024).toFixed(2)} MB`;
}
function metricInfo(key) { return state.metrics.find((m) => m.key === key) || { key, label: key, unit: "" }; }

/* ------------------------------------------------------------------ layout */
function buildLayout() {
  const kpis = $("kpis");
  const charts = $("charts");
  kpis.innerHTML = "";
  charts.innerHTML = "";
  for (const m of state.metrics) {
    const c = COLORS[m.key] || "#888";
    kpis.insertAdjacentHTML("beforeend", `
      <div class="card kpi" style="--c:${c}">
        <div class="kpi-head">
          <span class="kpi-label"><span class="swatch"></span>${m.label}</span>
          <span class="badge idle" id="badge-${m.key}">Waiting</span>
        </div>
        <div class="kpi-value"><span id="val-${m.key}">–</span><small>${m.unit}</small></div>
        <div class="kpi-foot"><span>z-score <b class="num" id="z-${m.key}">–</b></span><span><b class="num" id="cnt-${m.key}">0</b> anomalies in view</span></div>
      </div>`);
    charts.insertAdjacentHTML("beforeend", `
      <div class="card" style="--c:${c}">
        <div class="card-head">
          <h3><span class="swatch"></span>${m.label} <span class="unit">${m.unit}</span></h3>
          <span class="sub num" id="sub-${m.key}"></span>
        </div>
        <div class="chart" id="chart-${m.key}"></div>
      </div>`);
    state.series[m.key] = { points: [], anomalies: [], raw: 0, returned: 0 };
  }
  initCharts();
}

function tooltipHtml(metric, ps) {
  const info = metricInfo(metric);
  const lineP = ps.find((p) => p.seriesIndex === 0 && p.value[1] !== null);
  if (!lineP) return "";
  const t = lineP.value[0];
  const tol = Math.max(1000, (state.series[metric]?.stepMs || 1000) / 2);
  // Look the anomaly up in the data itself (the scatter series is not always part of an axis tooltip).
  let anomaly = null;
  for (const a of state.series[metric]?.anomalies || []) {
    if (Math.abs(a[0] - t) <= tol && (!anomaly || Math.abs(a[0] - t) < Math.abs(anomaly[0] - t))) anomaly = a;
  }
  const date = new Date(t);
  const title = date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) + ", " +
    date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const row = (color, label, value, cls = "") => `
    <div class="tt-row ${cls}"><span class="tt-sq" style="background:${color}"></span><span class="tt-label">${label}</span><b class="tt-val">${value}</b></div>`;
  const value = anomaly ? anomaly[1] : lineP.value[1];
  const status = anomaly
    ? row(ANOMALY_COLOR, "Anomaly", `z = ${Number(anomaly[2]).toFixed(1)}`, "bad")
    : row(css("--ok"), "Status", "Normal");
  return `<div class="tt"><div class="tt-title">${title}</div><div class="tt-body">
    ${row(COLORS[metric], info.label, `${fmtValue(metric, value)} ${info.unit}`)}${status}</div></div>`;
}

function chartOption(metric) {
  const info = metricInfo(metric);
  const color = COLORS[metric];
  const muted = css("--muted");
  const ink = css("--ink");
  const panel = css("--panel");
  const grid = css("--line-soft");
  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    grid: { left: 12, right: 16, top: 16, bottom: 8, containLabel: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: panel,
      borderColor: css("--line"),
      borderWidth: 1,
      padding: 0,
      textStyle: { color: ink, fontSize: 13, fontFamily: FONT },
      extraCssText: "border-radius:12px;box-shadow:0 8px 28px rgba(16,24,40,.18);",
      axisPointer: { type: "line", lineStyle: { color: ink, width: 1.5, type: [2, 3], opacity: 0.8 } },
      formatter: (ps) => tooltipHtml(metric, ps),
    },
    xAxis: {
      type: "time",
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: muted, hideOverlap: true, fontSize: 12, fontFamily: FONT, margin: 12,
        formatter: { year: "{yyyy}", month: "{MMM} {yyyy}", day: "{d} {MMM}", hour: "{HH}:{mm}", minute: "{HH}:{mm}", second: "{HH}:{mm}:{ss}" },
      },
      splitLine: { show: true, lineStyle: { color: grid, type: [3, 4] } },
    },
    yAxis: {
      type: "value",
      scale: metric !== "errors",
      min: metric === "errors" ? 0 : null,
      axisLabel: { color: muted, fontSize: 12, fontFamily: FONT },
      splitNumber: 4,
      splitLine: { lineStyle: { color: grid, type: [3, 4] } },
    },
    dataZoom: [{ type: "inside", filterMode: "none" }],
    series: [
      {
        name: info.label,
        type: "line",
        smooth: 0.35,
        smoothMonotone: "x",
        showSymbol: false,
        symbol: "circle",
        symbolSize: 9,
        lineStyle: { width: 2.5, color, cap: "round", join: "round" },
        itemStyle: { color: panel, borderColor: color, borderWidth: 2.5 },
        data: [],
      },
      {
        name: "Anomaly",
        type: "scatter",
        symbolSize: 8,
        z: 5,
        itemStyle: { color: ANOMALY_COLOR, borderColor: panel, borderWidth: 1.5 },
        emphasis: { scale: 1.6 },
        data: [],
      },
    ],
  };
}

function initCharts() {
  for (const m of state.metrics) {
    state.charts[m.key]?.dispose();
    const chart = echarts.init($(`chart-${m.key}`), null, { renderer: "canvas" });
    chart.setOption(chartOption(m.key));
    state.charts[m.key] = chart;
    state.dirty.add(m.key);
  }
  scheduleDraw();
}

/* ------------------------------------------------------------------ drawing */
// Insert a null point where data is missing, so the line shows a break instead of a
// straight line across the gap (for example while the simulator was stopped).
function withGaps(points, gapMs) {
  const out = [];
  for (let i = 0; i < points.length; i++) {
    if (i > 0 && points[i][0] - points[i - 1][0] > gapMs) out.push([(points[i][0] + points[i - 1][0]) / 2, null]);
    out.push(points[i]);
  }
  return out;
}

let drawPending = false;
function scheduleDraw() {
  if (drawPending) return;
  drawPending = true;
  requestAnimationFrame(draw);
}
function draw() {
  drawPending = false;
  const now = Date.now();
  for (const metric of state.dirty) {
    const s = state.series[metric];
    const chart = state.charts[metric];
    if (!s || !chart) continue;
    const xAxis = state.mode === "live" ? { min: now - LIVE_WINDOW_S * 1000, max: now } : { min: null, max: null };
    const gapMs = state.mode === "live" ? 5000 : Math.max(5000, 4 * (s.stepMs || 0));
    // Smooth curves for normal views; a straight line for very large raw data keeps drawing fast.
    const smooth = s.points.length <= 3000 ? 0.35 : false;
    chart.setOption({ xAxis, series: [{ data: withGaps(s.points, gapMs), smooth }, { data: s.anomalies }] });
    $(`cnt-${metric}`).textContent = nf.format(s.anomalies.length);
    $(`sub-${metric}`).textContent = state.mode === "live"
      ? `${nf.format(s.points.length)} points · live`
      : s.raw > s.returned
        ? `${nf.format(s.returned)} of ${nf.format(s.raw)} points`
        : `${nf.format(s.returned)} points`;
  }
  state.dirty.clear();
}

/* ------------------------------------------------------------------ history */
function currentRange() {
  const now = Date.now() / 1000;
  if (state.mode === "live") return { start: now - LIVE_WINDOW_S, end: now };
  if (state.mode === "custom" && state.customRange) return state.customRange;
  return { start: now - state.rangeS, end: now };
}

async function loadHistory() {
  const token = ++state.loadToken;
  const { start, end } = currentRange();
  const params = (metric) => new URLSearchParams({
    metric, start: start.toFixed(3), end: end.toFixed(3),
    downsample: String(state.downsample), max_points: String(state.maxPoints),
  });
  if (!$("view-info").querySelector(".stat")) $("view-info").innerHTML = `<div class="message">Loading…</div>`;
  const t0 = performance.now();
  try {
    const results = await Promise.all(state.metrics.map(async (m) => {
      const res = await fetch(`/history?${params(m.key)}`);
      const text = await res.text();
      if (!res.ok) throw new Error(text);
      return { metric: m.key, bytes: text.length, data: JSON.parse(text) };
    }));
    if (token !== state.loadToken) return;               // a newer request replaced this one
    const fetchMs = performance.now() - t0;

    let bytes = 0, raw = 0, returned = 0, serverMs = 0;
    for (const r of results) {
      const d = r.data;
      state.series[r.metric] = {
        points: d.points.map((p) => [p[0] * 1000, p[1]]),
        anomalies: d.anomalies.map((a) => [a[0] * 1000, a[1], a[2]]),
        raw: d.raw_count,
        returned: d.returned_count,
        stepMs: ((end - start) * 1000) / Math.max(1, d.returned_count),  // expected spacing between points
      };
      bytes += r.bytes; raw += d.raw_count; returned += d.returned_count; serverMs = Math.max(serverMs, d.query_ms);
      state.dirty.add(r.metric);
    }
    const r0 = performance.now();
    draw();
    const renderMs = performance.now() - r0;
    showViewInfo({ start, end, bytes, raw, returned, serverMs, fetchMs, renderMs });
  } catch (err) {
    if (token === state.loadToken) $("view-info").innerHTML = `<div class="message error">Could not load history: ${err.message}</div>`;
  }
}

function showViewInfo(i) {
  const RANGE_NAMES = { 300: "Last 5 minutes", 3600: "Last 1 hour", 86400: "Last 24 hours" };
  const full = `${fmtShort(i.start * 1000)} → ${fmtShort(i.end * 1000)}`;
  const range = state.mode === "live" ? "Live · last 5 minutes"
    : state.mode === "range" && RANGE_NAMES[state.rangeS] ? RANGE_NAMES[state.rangeS] : full;
  const reduced = i.raw > i.returned ? `${Math.round(i.raw / Math.max(1, i.returned))}× fewer` : "all points";
  const stat = (label, value, cls = "") => `<div class="stat"><div class="stat-label">${label}</div><div class="stat-value num ${cls}">${value}</div></div>`;
  $("view-info").innerHTML = [
    stat("Showing", `<span title="${full}">${range}</span>`),
    stat("Points sent", `${nf.format(i.returned)} <small>of ${nf.format(i.raw)}</small>`),
    stat("Reduction", reduced, i.raw > i.returned ? "good" : ""),
    stat("Payload", fmtBytes(i.bytes)),
    stat("Server query", `${i.serverMs.toFixed(1)} <small>ms</small>`),
    stat("Load · Render", `${i.fetchMs.toFixed(0)} <small>ms</small> · ${i.renderMs.toFixed(0)} <small>ms</small>`),
    stat("Mode", state.downsample ? `LTTB · ${nf.format(state.maxPoints)} pts/chart` : "Raw data (LTTB off)"),
  ].join("");
}

/* ------------------------------------------------------------------ live stream */
function onReading(r) {
  state.totals.readings += 1;
  updateKpi(r);
  if (r.anomaly) {
    state.totals.anomalies += 1;
    addAnomalyRow({ ts: r.ts, metric: r.metric, value: r.value, zscore: r.zscore }, true);
    toast(`Anomaly · ${metricInfo(r.metric).label} ${fmtValue(r.metric, r.value)} ${metricInfo(r.metric).unit} (z = ${r.zscore.toFixed(1)})`);
  }
  if (state.mode === "live") {
    const s = state.series[r.metric];
    if (!s) return;
    const ms = r.ts * 1000;
    s.points.push([ms, r.value]);
    if (r.anomaly) s.anomalies.push([ms, r.value, r.zscore]);
    const cutoff = Date.now() - LIVE_WINDOW_S * 1000;
    while (s.points.length && s.points[0][0] < cutoff) s.points.shift();
    while (s.anomalies.length && s.anomalies[0][0] < cutoff) s.anomalies.shift();
    state.dirty.add(r.metric);
    scheduleDraw();
  }
  renderTotals();
}

function updateKpi(r) {
  $(`val-${r.metric}`).textContent = fmtValue(r.metric, r.value);
  $(`z-${r.metric}`).textContent = Number(r.zscore).toFixed(2);
  const badge = $(`badge-${r.metric}`);
  badge.className = `badge ${r.anomaly ? "bad" : "ok"}`;
  badge.textContent = r.anomaly ? "Anomaly" : "Normal";
}

function renderTotals() {
  $("stat-total").textContent = nf.format(state.totals.readings);
  $("stat-anomalies").textContent = nf.format(state.totals.anomalies);
}

function addAnomalyRow(a, isNew) {
  const info = metricInfo(a.metric);
  const tr = document.createElement("tr");
  if (isNew) tr.className = "new";
  tr.innerHTML = `
    <td>${fmtTime(a.ts * 1000)}</td>
    <td><span class="metric-cell" style="--c:${COLORS[a.metric]}"><span class="mdot"></span>${info.label}</span></td>
    <td class="r">${fmtValue(a.metric, a.value)} ${info.unit}</td>
    <td class="r z">${Number(a.zscore).toFixed(2)}</td>`;
  const body = $("anomaly-rows");
  if (isNew) body.prepend(tr); else body.append(tr);
  while (body.children.length > MAX_ANOMALY_ROWS) body.lastElementChild.remove();
  $("anomaly-empty").style.display = body.children.length ? "none" : "";
}

let toastTimer = null;
function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3500);
}

let retries = 0;
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => {
    setConnection(true);
    if (retries > 0 && state.mode === "live") loadHistory();   // fill the gap after a reconnect
    retries = 0;
  };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "readings") msg.data.forEach(onReading);
  };
  ws.onclose = () => {
    setConnection(false);
    const wait = Math.min(10000, 1000 * 2 ** retries++);
    setTimeout(connect, wait);
  };
}
function setConnection(up) {
  $("conn").className = `pill ${up ? "live" : "down"}`;
  $("conn-text").textContent = up ? "Live" : "Reconnecting";
}

/* ------------------------------------------------------------------ controls */
function toLocalInput(sec) {
  const d = new Date(sec * 1000);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

function bindControls() {
  $("ranges").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    document.querySelectorAll("#ranges button").forEach((b) => b.classList.toggle("active", b === btn));
    const r = btn.dataset.range;
    $("custom-range").classList.toggle("show", r === "custom");
    if (r === "custom") {
      if (!$("custom-start").value) {
        const now = Date.now() / 1000;
        $("custom-start").value = toLocalInput(now - 3600);
        $("custom-end").value = toLocalInput(now);
      }
      return;                                            // wait for Apply
    }
    state.mode = r === "live" ? "live" : "range";
    state.rangeS = r === "live" ? LIVE_WINDOW_S : Number(r);
    initChartsZoom();
    loadHistory();
  });
  $("custom-apply").addEventListener("click", () => {
    const start = new Date($("custom-start").value).getTime() / 1000;
    const end = new Date($("custom-end").value).getTime() / 1000;
    if (!(start < end)) { toast("Start time must be before end time"); return; }
    state.mode = "custom";
    state.customRange = { start, end };
    initChartsZoom();
    loadHistory();
  });
  $("lttb-toggle").addEventListener("change", (e) => { state.downsample = e.target.checked; loadHistory(); });
  $("max-points").addEventListener("change", (e) => { state.maxPoints = Number(e.target.value); loadHistory(); });
  $("theme-btn").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    initCharts();                                       // re-create charts with the new colours
  });
  window.addEventListener("resize", () => Object.values(state.charts).forEach((c) => c.resize()));
}

function initChartsZoom() {
  Object.values(state.charts).forEach((c) => c.dispatchAction({ type: "dataZoom", start: 0, end: 100 }));
}

/* ------------------------------------------------------------------ start */
async function loadInitial() {
  const [stats, recent, ...latest] = await Promise.all([
    fetch("/stats").then((r) => r.json()),
    fetch("/anomalies/recent?limit=50").then((r) => r.json()),
    ...state.metrics.map((m) => fetch(`/latest?metric=${m.key}&limit=1`).then((r) => r.json())),
  ]);
  state.totals = { readings: stats.total_readings, anomalies: stats.total_anomalies };
  renderTotals();
  $("cfg-clients").textContent = stats.dashboards_connected + 1;
  latest.forEach((rows) => rows[0] && updateKpi(rows[0]));
  recent.forEach((a) => addAnomalyRow(a, false));
  $("anomaly-empty").style.display = recent.length ? "none" : "";
}

async function start() {
  const cfg = await fetch("/config").then((r) => r.json());
  state.config = cfg;
  state.metrics = cfg.metrics;
  state.maxPoints = cfg.default_max_points;
  const sel = $("max-points");
  if (![...sel.options].some((o) => Number(o.value) === state.maxPoints)) {
    sel.add(new Option(`${nf.format(state.maxPoints)} points / chart`, state.maxPoints));
  }
  sel.value = String(state.maxPoints);
  $("cfg-window").textContent = `${cfg.zscore.window} readings`;
  $("cfg-threshold").textContent = `|z| > ${cfg.zscore.threshold}`;
  $("cfg-min").textContent = `${cfg.zscore.min_samples} readings`;
  $("cfg-version").textContent = cfg.version;

  // Charts are drawn on a canvas, so wait for the Inter font before the first draw.
  try { await Promise.all([400, 500, 600].map((w) => document.fonts.load(`${w} 12px Inter`))); } catch { /* fallback font */ }
  buildLayout();
  bindControls();

  // Optional start view from the URL, e.g. /?range=86400 or /?range=3600&lttb=false
  const url = new URLSearchParams(location.search);
  const startRange = url.get("range");
  if (startRange && startRange !== "live" && Number(startRange) > 0) {
    state.mode = "range";
    state.rangeS = Number(startRange);
    document.querySelectorAll("#ranges button").forEach((b) => b.classList.toggle("active", b.dataset.range === startRange));
  }
  if (url.get("lttb") === "false") {
    state.downsample = false;
    $("lttb-toggle").checked = false;
  }

  await Promise.all([loadInitial(), loadHistory()]);
  connect();
  setInterval(() => {                                   // keep the live window sliding even when idle
    if (state.mode === "live") { state.metrics.forEach((m) => state.dirty.add(m.key)); scheduleDraw(); }
  }, 1000);
  setInterval(async () => {                             // keep header totals exact
    try {
      const s = await fetch("/stats").then((r) => r.json());
      state.totals = { readings: s.total_readings, anomalies: s.total_anomalies };
      $("cfg-clients").textContent = s.dashboards_connected;
      renderTotals();
    } catch { /* server restarting */ }
  }, 10000);
}

start().catch((err) => {
  console.error(err);
  $("view-info").innerHTML = `<div class="message error">Cannot reach the backend. Is the server running?</div>`;
});
