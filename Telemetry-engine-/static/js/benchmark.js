/* In-browser benchmark: raw vs LTTB payload size, response time, render time and chart FPS */
"use strict";

const METRICS = ["cpu", "memory", "latency", "errors"];
const COLORS = { cpu: "#4f8cff", memory: "#a371f7", latency: "#2ec4b6", errors: "#f5a524" };
const RANGES = [["Last 5 minutes", 300], ["Last 1 hour", 3600], ["Last 24 hours", 86400]];
const MODES = [["Raw", { downsample: "false" }], ["LTTB (500 / chart)", { downsample: "true", max_points: "500" }]];
const REPEATS = 3;
const PAN_SECONDS = 3;

const $ = (id) => document.getElementById(id);
const nf = new Intl.NumberFormat();
const median = (xs) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fmtBytes = (b) => (b < 1024 * 1024 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1024 / 1024).toFixed(2)} MB`);
let results = [];
let charts = [];

function buildStage() {
  const stage = $("stage");
  stage.innerHTML = METRICS.map((m) => `<div class="card"><div class="chart" id="bench-${m}"></div></div>`).join("");
  charts = METRICS.map((m) => echarts.init($(`bench-${m}`), null, { renderer: "canvas" }));
}

function option(metric, points) {
  const muted = getComputedStyle(document.documentElement).getPropertyValue("--muted").trim();
  return {
    animation: false,
    textStyle: { fontFamily: "\"Inter\", \"Segoe UI\", system-ui, sans-serif" },
    grid: { left: 12, right: 16, top: 14, bottom: 8, containLabel: true },
    xAxis: { type: "time", axisLabel: { color: muted, hideOverlap: true } },
    yAxis: { type: "value", scale: true, axisLabel: { color: muted } },
    dataZoom: [{ type: "inside", filterMode: "none" }],
    series: [{ type: "line", showSymbol: false, symbol: "none", lineStyle: { width: 1.4, color: COLORS[metric] }, data: points }],
  };
}

async function fetchAll(start, end, extra) {
  const t0 = performance.now();
  const bodies = await Promise.all(METRICS.map(async (m) => {
    const q = new URLSearchParams({ metric: m, start: start.toFixed(3), end: end.toFixed(3), ...extra });
    const res = await fetch(`/history?${q}`, { cache: "no-store" });
    return res.text();
  }));
  const ms = performance.now() - t0;
  const data = bodies.map((b) => JSON.parse(b));
  return { ms, bytes: bodies.reduce((s, b) => s + b.length, 0), data };
}

function render(data) {
  const t0 = performance.now();
  data.forEach((d, i) => charts[i].setOption(option(METRICS[i], d.points.map((p) => [p[0] * 1000, p[1]])), { notMerge: true }));
  return performance.now() - t0;
}

function measureFps() {
  return new Promise((resolve) => {
    let frames = 0;
    const t0 = performance.now();
    function step(now) {
      const elapsed = (now - t0) / 1000;
      if (elapsed >= PAN_SECONDS) {
        charts.forEach((c) => c.dispatchAction({ type: "dataZoom", start: 0, end: 100 }));
        resolve(frames / elapsed);
        return;
      }
      const p = (elapsed / PAN_SECONDS) * 50;           // pan a 50 % window from left to right
      charts.forEach((c) => c.dispatchAction({ type: "dataZoom", start: p, end: p + 50 }));
      frames++;
      requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  });
}

function drawTable() {
  const body = $("rows");
  body.innerHTML = "";
  for (const r of results) {
    const pair = results.find((o) => o.range === r.range && o.mode !== r.mode);
    const better = (key, lowIsGood = true) =>
      pair && (lowIsGood ? r[key] < pair[key] * 0.8 : r[key] > pair[key] * 1.2) ? "better" : "";
    body.insertAdjacentHTML("beforeend", `
      <tr>
        <td>${r.range}</td><td>${r.mode}</td>
        <td class="num">${nf.format(r.points)}</td>
        <td class="num ${better("bytes")}">${fmtBytes(r.bytes)}</td>
        <td class="num ${better("responseMs")}">${r.responseMs.toFixed(0)} ms</td>
        <td class="num ${better("renderMs")}">${r.renderMs.toFixed(0)} ms</td>
        <td class="num ${better("fps", false)}">${r.fps.toFixed(0)}</td>
      </tr>`);
  }
}

function markdown() {
  const head = "| Time range | Data | Points sent | Payload size | Response time (ms) | Render time (ms) | Chart FPS |\n|---|---|---|---|---|---|---|";
  const lines = results.map((r) =>
    `| ${r.range} | ${r.mode} | ${nf.format(r.points)} | ${fmtBytes(r.bytes)} | ${r.responseMs.toFixed(0)} | ${r.renderMs.toFixed(0)} | ${r.fps.toFixed(0)} |`);
  return `${head}\n${lines.join("\n")}\n\n${$("env").textContent}`;
}

async function run() {
  $("run").disabled = true;
  $("copy").disabled = $("download").disabled = true;
  results = [];
  drawTable();
  buildStage();
  try {
    const stats = await fetch("/stats").then((r) => r.json());
    const lastTs = Math.max(...Object.values(stats.metrics).map((m) => m.last_ts));
    if (!Number.isFinite(lastTs)) throw new Error("No data stored yet. Run the simulator first.");
    const end = lastTs + 1;
    for (const [label, seconds] of RANGES) {
      for (const [mode, params] of MODES) {
        $("progress").textContent = `Measuring ${label.toLowerCase()} · ${mode}…`;
        const runs = [];
        for (let i = 0; i < REPEATS; i++) runs.push(await fetchAll(end - seconds, end, params));
        const last = runs[runs.length - 1];
        const renderMs = render(last.data);
        await sleep(300);
        const fps = await measureFps();
        results.push({
          range: label, mode,
          points: last.data.reduce((s, d) => s + d.returned_count, 0),
          stored: last.data.reduce((s, d) => s + d.raw_count, 0),
          bytes: last.bytes,
          responseMs: median(runs.map((r) => r.ms)),
          renderMs, fps,
        });
        drawTable();
      }
    }
    $("env").textContent = `Measured ${new Date().toLocaleString()} · ${navigator.userAgent.match(/(Edg|Chrome|Firefox|Safari)\/[\d.]+/)?.[0] || "browser"} · `
      + `${navigator.hardwareConcurrency || "?"} CPU threads · response time = median of ${REPEATS} requests (4 metrics in parallel) · FPS while panning ${PAN_SECONDS} s.`;
    $("progress").textContent = "Done.";
    $("copy").disabled = $("download").disabled = false;
    window.benchmarkResults = results;
  } catch (err) {
    $("progress").textContent = `Failed: ${err.message}`;
  } finally {
    $("run").disabled = false;
  }
}

$("run").addEventListener("click", run);
$("copy").addEventListener("click", async () => {
  await navigator.clipboard.writeText(markdown());
  $("progress").textContent = "Copied to clipboard.";
});
$("download").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify({ measured: new Date().toISOString(), env: $("env").textContent, results }, null, 2)],
    { type: "application/json" });
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "benchmark-results.json" });
  a.click();
  URL.revokeObjectURL(a.href);
});
