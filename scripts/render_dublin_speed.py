"""Render an interactive self-contained HTML report from dublin-speed.json.

Run with:
    python3 scripts/render_dublin_speed.py
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dublin Bus Speed &amp; Congestion Map — October 2025</title>
<style>
:root {
  color-scheme: light dark;
  --bg: light-dark(#f8faf9, #0e1412);
  --card: light-dark(#ffffff, #151e1b);
  --ink: light-dark(#15241f, #e7f0ec);
  --muted: light-dark(#52665e, #93a79e);
  --line: light-dark(#d8e2dc, #283630);
  --accent: light-dark(#0b7a5c, #4fd1a5);
  --warn: light-dark(#c9581a, #f59e0b);
  --bad: light-dark(#b91c1c, #ef4444);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font: 14px/1.5 system-ui, -apple-system, sans-serif;
}
main { max-width: 1120px; margin: 0 auto; padding: 24px 20px 48px; }
h1 { font-size: clamp(24px, 3.8vw, 34px); margin: 0 0 6px; letter-spacing: -0.025em; }
h2 { font-size: 18px; margin: 0 0 6px; letter-spacing: -0.015em; }
.sub { color: var(--muted); margin: 0 0 18px; font-size: 13px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 18px; }
.kpi { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
.kpi strong { display: block; font-size: 22px; font-variant-numeric: tabular-nums; }
.kpi span { font-size: 12px; color: var(--muted); }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 18px; margin-bottom: 16px; }
.controls { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.tabs { display: inline-flex; gap: 6px; flex-wrap: wrap; }
button.tab {
  background: transparent; color: var(--ink); border: 1px solid var(--line);
  border-radius: 7px; padding: 6px 12px; font: inherit; font-size: 12.5px; font-weight: 550; cursor: pointer;
}
button.tab.active { background: var(--accent); color: #061b14; border-color: var(--accent); }
.map-wrap { position: relative; border: 1px solid var(--line); border-radius: 9px; overflow: hidden; background: light-dark(#eef3f0, #0b100e); }
canvas { display: block; width: 100%; height: auto; cursor: crosshair; }
#tooltip {
  position: absolute; pointer-events: none; display: none;
  background: light-dark(rgba(21,36,31,0.94), rgba(10,16,14,0.95));
  color: #eef5f2; padding: 8px 10px; border-radius: 7px; font-size: 12px;
  border: 1px solid rgba(255,255,255,0.14); max-width: 240px; z-index: 5;
  font-variant-numeric: tabular-nums;
}
.scale { display: flex; align-items: center; gap: 8px; font-size: 11.5px; color: var(--muted); }
.grad { width: 150px; height: 10px; border-radius: 5px; }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; }
table { width: 100%; border-collapse: collapse; font-size: 12.5px; font-variant-numeric: tabular-nums; }
th, td { padding: 7px 8px; border-bottom: 1px solid var(--line); text-align: left; }
th { color: var(--muted); font-weight: 600; }
th.num, td.num { text-align: right; }
.pill { display: inline-block; padding: 1px 6px; border-radius: 5px; font-weight: 600; font-size: 11.5px; }
input.search {
  background: var(--bg); color: var(--ink); border: 1px solid var(--line);
  border-radius: 7px; padding: 5px 10px; font: inherit; font-size: 12.5px; width: 220px;
}
svg text { font-family: system-ui, sans-serif; fill: var(--muted); }
</style>
</head>
<body>
<main>
  <h1>Dublin Bus Speed &amp; Congestion Map</h1>
  <p class="sub" id="subtitle"></p>
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <div class="controls">
      <div>
        <h2>Spatial Speed Grid (~220 m cells)</h2>
        <div class="sub" style="margin:0">Hover any cell for exact median speed, crawl rate (&lt;10 km/h), and segment count. Terminus layovers excluded.</div>
      </div>
      <div class="tabs" id="mode-tabs">
        <button class="tab active" data-mode="pm">PM Peak (16:30–18:30)</button>
        <button class="tab" data-mode="am">AM Peak (07:30–09:30)</button>
        <button class="tab" data-mode="sun">Sunday Midday</button>
        <button class="tab" data-mode="delta">PM vs. Sunday Drop</button>
      </div>
    </div>
    <div class="map-wrap">
      <canvas id="map" width="1040" height="620"></canvas>
      <div id="tooltip"></div>
    </div>
    <div class="controls" style="margin-top:10px;margin-bottom:0">
      <div class="scale" id="scale-wrap"></div>
      <div style="font-size:11.5px;color:var(--muted)">Only cells with &ge;25 peak (&ge;15 Sunday) segments shown.</div>
    </div>
  </div>

  <div class="grid2">
    <div class="card">
      <h2>Hourly Speed by Distance from O&rsquo;Connell Bridge</h2>
      <p class="sub">Weekday median speed: Inner City (&lt;3 km), Inner Suburbs (3–8 km), Outer Dublin (8–18 km) vs. Sunday Inner City.</p>
      <div id="hourly-svg"></div>
    </div>
    <div class="card">
      <h2>Weekday Rush-Hour Comparison (Inner City &lt;3 km)</h2>
      <p class="sub">08:00 AM peak vs. 17:00 PM peak median speed across days of the week.</p>
      <div id="dow-svg"></div>
    </div>
  </div>

  <div class="card">
    <h2>Slowest Dublin Corridors &amp; Bottlenecks</h2>
    <p class="sub">Ordered by weekday PM peak median speed (16:30–18:30). Crawl % = share of active bus segments moving under 10 km/h.</p>
    <table>
      <thead>
        <tr>
          <th>Corridor / Zone</th>
          <th class="num">PM Peak</th>
          <th class="num">PM Crawl &lt;10</th>
          <th class="num">AM Peak</th>
          <th class="num">Sunday</th>
          <th class="num">PM vs Sun Drop</th>
          <th class="num">PM Segments</th>
        </tr>
      </thead>
      <tbody id="lm-tbody"></tbody>
    </table>
  </div>

  <div class="card">
    <div class="controls">
      <div>
        <h2>Matched Dublin Bus &amp; Go-Ahead Route Speeds</h2>
        <p class="sub" style="margin:0">High-confidence geometrically matched routes (F1 &ge; 0.80) with &ge;200 peak segments.</p>
      </div>
      <input class="search" id="route-search" type="search" placeholder="Filter route (e.g. 39A, E1, 15)...">
    </div>
    <table>
      <thead>
        <tr>
          <th>Route</th>
          <th>Operator</th>
          <th>Corridor</th>
          <th class="num">PM Peak</th>
          <th class="num">AM Peak</th>
          <th class="num">Sunday</th>
          <th class="num">PM Penalty</th>
          <th class="num">PM Crawl &lt;10</th>
        </tr>
      </thead>
      <tbody id="route-tbody"></tbody>
    </table>
  </div>
</main>
<script>
const DATA = /* SPEED_DATA */ null;
const fmt = new Intl.NumberFormat("en-IE");

function speedColor(kmh) {
  // 5 km/h -> deep red, 12 -> orange, 18 -> yellow-green, 28+ -> teal-blue
  const stops = [
    [6,  [185, 28, 28]],
    [11, [234, 88, 12]],
    [16, [234, 179, 8]],
    [22, [34, 197, 94]],
    [32, [14, 165, 233]]
  ];
  if (kmh <= stops[0][0]) return `rgb(${stops[0][1].join(",")})`;
  for (let i = 1; i < stops.length; i++) {
    if (kmh <= stops[i][0]) {
      const t = (kmh - stops[i-1][0]) / (stops[i][0] - stops[i-1][0]);
      const c = stops[i-1][1].map((v, j) => Math.round(v + t * (stops[i][1][j] - v)));
      return `rgb(${c.join(",")})`;
    }
  }
  return `rgb(${stops.at(-1)[1].join(",")})`;
}

function deltaColor(dropPct) {
  // 0% -> teal, 20% -> amber, 45%+ -> crimson
  const stops = [
    [0,  [20, 184, 166]],
    [20, [234, 179, 8]],
    [35, [234, 88, 12]],
    [50, [185, 28, 28]]
  ];
  const v = Math.max(0, dropPct);
  if (v <= stops[0][0]) return `rgb(${stops[0][1].join(",")})`;
  for (let i = 1; i < stops.length; i++) {
    if (v <= stops[i][0]) {
      const t = (v - stops[i-1][0]) / (stops[i][0] - stops[i-1][0]);
      const c = stops[i-1][1].map((a, j) => Math.round(a + t * (stops[i][1][j] - a)));
      return `rgb(${c.join(",")})`;
    }
  }
  return `rgb(${stops.at(-1)[1].join(",")})`;
}

// KPIs
const wkInnerPm = DATA.hourly.weekday["17"].inner;
const wkInnerAm = DATA.hourly.weekday["8"].inner;
const sunInner = DATA.hourly.sunday["13"].inner;
document.getElementById("subtitle").textContent =
  `October 2025 NTA vehicle archive · ${fmt.format(DATA.meta.total_segments)} active speed segments across ${fmt.format(DATA.meta.total_trips)} Dublin trips (28 Sep – 27 Oct 2025).`;

[
  [`${wkInnerPm.p50} km/h`, `Inner-city PM peak (17:00) · ${wkInnerPm.pct_under_10}% under 10 km/h`],
  [`${wkInnerAm.p50} km/h`, `Inner-city AM peak (08:00) · ${wkInnerAm.pct_under_10}% under 10 km/h`],
  [`${sunInner.p50} km/h`, `Inner-city Sunday baseline (13:00)`],
  [`${DATA.routes.length}`, `High-confidence named Dublin routes analysed`]
].forEach(([val, lbl]) => {
  const div = document.createElement("div");
  div.className = "kpi";
  div.innerHTML = `<strong>${val}</strong><span>${lbl}</span>`;
  document.getElementById("kpis").appendChild(div);
});

// Canvas Map
const canvas = document.getElementById("map");
const ctx = canvas.getContext("2d");
const G = DATA.meta.grid;
const nRows = Math.round((G.lat_max - G.lat_min) / G.dlat);
const nCols = Math.round((G.lon_max - G.lon_min) / G.dlon);
const cellW = canvas.width / nCols;
const cellH = canvas.height / nRows;
let currentMode = "pm";

const cellMap = new Map();
DATA.grid_cells.forEach(c => cellMap.set(`${c.gy},${c.gx}`, c));

// Approximate River Liffey & coastline guide polylines for visual orientation
const LIFFEY = [
  [53.3565,-6.415],[53.3525,-6.365],[53.3465,-6.332],[53.3468,-6.295],
  [53.3465,-6.275],[53.3472,-6.259],[53.3478,-6.245],[53.3460,-6.220],[53.3435,-6.185]
];
const MAP_LABELS = [
  ["O'Connell Br", 53.3474, -6.2590],
  ["Heuston", 53.3464, -6.2920],
  ["Rathmines", 53.3245, -6.2650],
  ["Drumcondra", 53.3680, -6.2550],
  ["UCD / N11", 53.3065, -6.2210],
  ["Blanchardstown", 53.3915, -6.3890],
  ["Tallaght", 53.2875, -6.3690],
  ["Dún Laoghaire", 53.2935, -6.1350],
  ["Airport / M50", 53.4090, -6.2450],
  ["Howth Jct", 53.3905, -6.1560]
];

function lonToX(lon) { return ((lon - G.lon_min) / (G.lon_max - G.lon_min)) * canvas.width; }
function latToY(lat) { return (1 - (lat - G.lat_min) / (G.lat_max - G.lat_min)) * canvas.height; }

function drawMap() {
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  ctx.fillStyle = dark ? "#0b100e" : "#eef3f0";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // Faint 3km & 8km rings around O'Connell Bridge
  const cx = lonToX(-6.2591), cy = latToY(53.3472);
  ctx.save();
  ctx.strokeStyle = dark ? "rgba(255,255,255,0.10)" : "rgba(0,0,0,0.10)";
  ctx.setLineDash([4, 4]);
  [3, 8].forEach(rKm => {
    const rx = (rKm / (111.32 * Math.cos(53.35 * Math.PI / 180))) / (G.lon_max - G.lon_min) * canvas.width;
    const ry = (rKm / 111.32) / (G.lat_max - G.lat_min) * canvas.height;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.stroke();
  });
  ctx.restore();

  // River Liffey
  ctx.save();
  ctx.strokeStyle = dark ? "rgba(56,189,248,0.28)" : "rgba(2,132,199,0.25)";
  ctx.lineWidth = 3;
  ctx.beginPath();
  LIFFEY.forEach(([la, lo], i) => {
    const x = lonToX(lo), y = latToY(la);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.restore();

  // Grid cells
  for (const c of DATA.grid_cells) {
    let color = null;
    if (currentMode === "delta") {
      if (c.pm && c.sun && c.sun[0] > 0) {
        const drop = (c.sun[0] - c.pm[0]) / c.sun[0] * 100;
        color = deltaColor(drop);
      }
    } else {
      const vals = c[currentMode];
      if (vals) color = speedColor(vals[0]);
    }
    if (!color) continue;
    const x = c.gx * cellW;
    const y = (nRows - 1 - c.gy) * cellH;
    ctx.fillStyle = color;
    ctx.globalAlpha = 0.88;
    ctx.fillRect(x + 0.5, y + 0.5, Math.max(2, cellW - 1), Math.max(2, cellH - 1));
  }
  ctx.globalAlpha = 1;

  // Landmark labels
  ctx.font = "600 11px system-ui, sans-serif";
  ctx.textAlign = "center";
  MAP_LABELS.forEach(([name, la, lo]) => {
    const x = lonToX(lo), y = latToY(la);
    ctx.fillStyle = dark ? "rgba(10,16,14,0.82)" : "rgba(255,255,255,0.85)";
    const tw = ctx.measureText(name).width + 8;
    ctx.fillRect(x - tw / 2, y - 14, tw, 15);
    ctx.fillStyle = dark ? "#f1f5f3" : "#111c18";
    ctx.fillText(name, x, y - 3);
  });

  // Update legend
  const sw = document.getElementById("scale-wrap");
  if (currentMode === "delta") {
    sw.innerHTML = `<span>0% slower</span><span class="grad" style="background:linear-gradient(90deg,rgb(20,184,166),rgb(234,179,8),rgb(234,88,12),rgb(185,28,28))"></span><span>50%+ slower vs. Sunday</span>`;
  } else {
    sw.innerHTML = `<span>&le;6 km/h (crawl)</span><span class="grad" style="background:linear-gradient(90deg,rgb(185,28,28),rgb(234,88,12),rgb(234,179,8),rgb(34,197,94),rgb(14,165,233))"></span><span>32+ km/h (free flow)</span>`;
  }
}

document.querySelectorAll("#mode-tabs button").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#mode-tabs button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentMode = btn.dataset.mode;
    drawMap();
  });
});

const tooltip = document.getElementById("tooltip");
canvas.addEventListener("mousemove", e => {
  const rect = canvas.getBoundingClientRect();
  const px = (e.clientX - rect.left) * (canvas.width / rect.width);
  const py = (e.clientY - rect.top) * (canvas.height / rect.height);
  const gx = Math.floor(px / cellW);
  const gy = nRows - 1 - Math.floor(py / cellH);
  const c = cellMap.get(`${gy},${gx}`);
  if (!c) { tooltip.style.display = "none"; return; }
  const lines = [`<strong>${c.lat.toFixed(4)}, ${c.lon.toFixed(4)}</strong>`];
  if (c.pm) lines.push(`PM Peak: <b>${c.pm[0]} km/h</b> (${c.pm[2]}% &lt;10, n=${fmt.format(c.pm[1])})`);
  if (c.am) lines.push(`AM Peak: <b>${c.am[0]} km/h</b> (${c.am[2]}% &lt;10, n=${fmt.format(c.am[1])})`);
  if (c.sun) lines.push(`Sunday: <b>${c.sun[0]} km/h</b> (n=${fmt.format(c.sun[1])})`);
  tooltip.innerHTML = lines.join("<br>");
  tooltip.style.display = "block";
  tooltip.style.left = Math.min(rect.width - 230, e.clientX - rect.left + 12) + "px";
  tooltip.style.top = Math.max(8, e.clientY - rect.top - 10) + "px";
});
canvas.addEventListener("mouseleave", () => { tooltip.style.display = "none"; });
drawMap();

// Hourly SVG chart
(function() {
  const W = 500, H = 225, padL = 36, padR = 14, padT = 18, padB = 28;
  const pW = W - padL - padR, pH = H - padT - padB;
  const hrs = Array.from({length: 19}, (_, i) => i + 5); // 05..23
  const maxY = 30;
  const xOf = h => padL + ((h - 5) / 18) * pW;
  const yOf = v => padT + pH - (v / maxY) * pH;
  const series = [
    ["Weekday Inner (<3 km)", hrs.map(h => [h, DATA.hourly.weekday[String(h)].inner.p50]), "#ef4444", ""],
    ["Weekday Mid (3–8 km)", hrs.map(h => [h, DATA.hourly.weekday[String(h)].mid.p50]), "#f59e0b", ""],
    ["Weekday Outer (8–18 km)", hrs.map(h => [h, DATA.hourly.weekday[String(h)].outer.p50]), "#0ea5e9", ""],
    ["Sunday Inner (<3 km)", hrs.map(h => [h, DATA.hourly.sunday[String(h)].inner.p50]), "#10b981", "4,3"]
  ];
  let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%">`;
  [0, 10, 15, 20, 25, 30].forEach(v => {
    const y = yOf(v);
    svg += `<line x1="${padL}" x2="${W-padR}" y1="${y}" y2="${y}" stroke="var(--line)" stroke-dasharray="${v===0?'':'2,3'}"/>`;
    svg += `<text x="${padL-6}" y="${y+3.5}" text-anchor="end" font-size="10">${v}</text>`;
  });
  [6, 9, 12, 15, 18, 21].forEach(h => {
    svg += `<text x="${xOf(h)}" y="${H-8}" text-anchor="middle" font-size="10">${String(h).padStart(2,"0")}:00</text>`;
  });
  series.forEach(([name, pts, color, dash]) => {
    const d = pts.filter(p => p[1] != null).map((p, i) => `${i===0?'M':'L'}${xOf(p[0]).toFixed(1)},${yOf(p[1]).toFixed(1)}`).join(" ");
    svg += `<path d="${d}" fill="none" stroke="${color}" stroke-width="2.2" stroke-dasharray="${dash}"/>`;
  });
  svg += `</svg><div style="display:flex;gap:12px;flex-wrap:wrap;font-size:11.5px;color:var(--muted);margin-top:4px">` +
    series.map(([n,,c]) => `<span><span style="display:inline-block;width:10px;height:3px;background:${c};vertical-align:middle;margin-right:4px"></span>${n}</span>`).join("") + `</div>`;
  document.getElementById("hourly-svg").innerHTML = svg;
})();

// Day of week bar chart
(function() {
  const W = 500, H = 225, padL = 36, padR = 14, padT = 18, padB = 28;
  const pW = W - padL - padR, pH = H - padT - padB;
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const maxY = 22;
  const yOf = v => padT + pH - (v / maxY) * pH;
  const step = pW / days.length;
  let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%">`;
  [0, 5, 10, 15, 20].forEach(v => {
    const y = yOf(v);
    svg += `<line x1="${padL}" x2="${W-padR}" y1="${y}" y2="${y}" stroke="var(--line)" stroke-dasharray="${v===0?'':'2,3'}"/>`;
    svg += `<text x="${padL-6}" y="${y+3.5}" text-anchor="end" font-size="10">${v}</text>`;
  });
  days.forEach((d, i) => {
    const am = DATA.dow_peak[d].am_peak.inner.p50 || 0;
    const pm = DATA.dow_peak[d].pm_peak.inner.p50 || 0;
    const gx = padL + i * step + step * 0.16;
    const bw = step * 0.30;
    svg += `<rect x="${gx}" y="${yOf(am)}" width="${bw}" height="${padT+pH-yOf(am)}" rx="2" fill="#0ea5e9"><title>${d} 08:00 AM: ${am} km/h</title></rect>`;
    svg += `<text x="${gx+bw/2}" y="${yOf(am)-4}" text-anchor="middle" font-size="9">${am}</text>`;
    svg += `<rect x="${gx+bw+3}" y="${yOf(pm)}" width="${bw}" height="${padT+pH-yOf(pm)}" rx="2" fill="#ef4444"><title>${d} 17:00 PM: ${pm} km/h</title></rect>`;
    svg += `<text x="${gx+bw+3+bw/2}" y="${yOf(pm)-4}" text-anchor="middle" font-size="9">${pm}</text>`;
    svg += `<text x="${padL+i*step+step/2}" y="${H-8}" text-anchor="middle" font-size="10.5">${d}</text>`;
  });
  svg += `</svg><div style="display:flex;gap:14px;font-size:11.5px;color:var(--muted);margin-top:4px">` +
    `<span><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#0ea5e9;vertical-align:middle;margin-right:4px"></span>08:00 AM Peak</span>` +
    `<span><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:#ef4444;vertical-align:middle;margin-right:4px"></span>17:00 PM Peak</span></div>`;
  document.getElementById("dow-svg").innerHTML = svg;
})();

// Landmarks table
const lmBody = document.getElementById("lm-tbody");
DATA.landmarks.forEach(lm => {
  const tr = document.createElement("tr");
  tr.innerHTML = `<td>${lm.name}</td>
    <td class="num"><span class="pill" style="background:${speedColor(lm.pm.p50)};color:#fff">${lm.pm.p50} km/h</span></td>
    <td class="num">${lm.pm.pct_under_10}%</td>
    <td class="num">${lm.am.p50} km/h</td>
    <td class="num">${lm.sun.p50} km/h</td>
    <td class="num">${lm.pm_vs_sun_drop_pct != null ? "-" + lm.pm_vs_sun_drop_pct + "%" : "—"}</td>
    <td class="num">${fmt.format(lm.pm.n)}</td>`;
  lmBody.appendChild(tr);
});

// Routes table
const rtBody = document.getElementById("route-tbody");
function renderRoutes(query = "") {
  const q = query.trim().toLowerCase();
  rtBody.innerHTML = "";
  DATA.routes
    .filter(r => !q || r.short_name.toLowerCase().includes(q) || r.long_name.toLowerCase().includes(q) || r.agency_name.toLowerCase().includes(q))
    .forEach(r => {
      const tr = document.createElement("tr");
      const op = r.agency_id === "1" ? "Dublin Bus" : "Go-Ahead";
      tr.innerHTML = `<td><strong>${r.short_name}</strong></td>
        <td>${op}</td>
        <td>${r.long_name}</td>
        <td class="num"><span class="pill" style="background:${speedColor(r.pm.p50)};color:#fff">${r.pm.p50} km/h</span></td>
        <td class="num">${r.am.p50} km/h</td>
        <td class="num">${r.sun.p50 != null ? r.sun.p50 + " km/h" : "—"}</td>
        <td class="num">${r.pm_penalty_pct != null ? "-" + r.pm_penalty_pct + "%" : "—"}</td>
        <td class="num">${r.pm.pct_under_10}%</td>`;
      rtBody.appendChild(tr);
    });
}
document.getElementById("route-search").addEventListener("input", e => renderRoutes(e.target.value));
renderRoutes();
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/historical-audit/dublin-speed.json"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/dublin-speed-map.html"))
    args = parser.parse_args()

    data = json.loads(args.input.read_text())
    embedded = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    args.output.write_text(HTML_TEMPLATE.replace("/* SPEED_DATA */ null", embedded))
    print(f"Wrote {args.output} ({args.output.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
