"""Render a standalone interactive HTML report from data/historical-audit/bunching.json.

Run with:
    python3 scripts/render_bunching.py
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
<title>Bus Bunching &amp; Headway Reliability — October 2025</title>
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
  --blue: light-dark(#0284c7, #38bdf8);
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); font: 14px/1.5 system-ui, -apple-system, sans-serif; }
main { max-width: 1120px; margin: 0 auto; padding: 24px 20px 48px; }
h1 { font-size: clamp(24px, 3.8vw, 34px); margin: 0 0 6px; letter-spacing: -0.025em; }
h2 { font-size: 18px; margin: 0 0 6px; letter-spacing: -0.015em; }
.sub { color: var(--muted); margin: 0 0 18px; font-size: 13px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 18px; }
.kpi { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
.kpi strong { display: block; font-size: 22px; font-variant-numeric: tabular-nums; }
.kpi span { font-size: 12px; color: var(--muted); }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 18px; margin-bottom: 16px; }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; }
.controls { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; justify-content: space-between; margin-bottom: 12px; }
input.search, select {
  background: var(--bg); color: var(--ink); border: 1px solid var(--line);
  border-radius: 7px; padding: 5px 10px; font: inherit; font-size: 12.5px;
}
table { width: 100%; border-collapse: collapse; font-size: 12.5px; font-variant-numeric: tabular-nums; }
th, td { padding: 7px 8px; border-bottom: 1px solid var(--line); text-align: left; }
th { color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; }
th:hover { color: var(--ink); }
th.num, td.num { text-align: right; }
.pill { display: inline-block; padding: 1px 7px; border-radius: 5px; font-weight: 600; font-size: 11.5px; }
.convoy-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 10px; }
.convoy { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; background: var(--bg); }
.convoy strong { font-size: 13.5px; }
.convoy .meta { font-size: 12px; color: var(--muted); margin-top: 2px; }
svg text { font-family: system-ui, sans-serif; fill: var(--muted); }
</style>
</head>
<body>
<main>
  <h1>Bus Bunching &amp; Headway Reliability</h1>
  <p class="sub" id="subtitle"></p>
  <div class="kpis" id="kpis"></div>

  <div class="grid2">
    <div class="card">
      <h2>Bunching by Hour of Day (Weekdays)</h2>
      <p class="sub">Share of consecutive same-route buses arriving &le;2 minutes apart at mid-route.</p>
      <div id="hourly-svg"></div>
    </div>
    <div class="card">
      <h2>Operator Comparison &amp; Route Progression</h2>
      <p class="sub">Dublin Bus vs. Go-Ahead Dublin vs. Cork 220, plus how bunching builds along a route.</p>
      <div id="op-table"></div>
      <div id="prog-box" style="margin-top:14px"></div>
    </div>
  </div>

  <div class="card">
    <div class="controls">
      <div>
        <h2>Full Route Bunching Leaderboard</h2>
        <p class="sub" style="margin:0">Click any column header to sort. EWT = extra minutes the average rider waits purely due to uneven spacing.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <select id="op-filter">
          <option value="">All operators</option>
          <option value="1">Dublin Bus</option>
          <option value="3">Go-Ahead Dublin</option>
          <option value="2">Bus Éireann (Cork 220)</option>
        </select>
        <input class="search" id="search" type="search" placeholder="Filter route (e.g. 39A, E1, 220)...">
      </div>
    </div>
    <table>
      <thead>
        <tr>
          <th data-sort="short_name">Route</th>
          <th>Operator</th>
          <th>Corridor</th>
          <th class="num" data-sort="median">Med Hw</th>
          <th class="num" data-sort="rel">Bunch (&le;25% hw)</th>
          <th class="num" data-sort="b2m">&le;2 min</th>
          <th class="num" data-sort="gap">Gap &ge;2&times;</th>
          <th class="num" data-sort="ewt">Excess Wait</th>
          <th class="num" data-sort="cv">3+ Convoys</th>
        </tr>
      </thead>
      <tbody id="tbody"></tbody>
    </table>
  </div>

  <div class="card">
    <h2>Wildest Observed &ldquo;Bus Train&rdquo; Convoys</h2>
    <p class="sub">Distinct vehicles on the same route and direction crossing mid-route within &le;3 minutes of each other.</p>
    <div class="convoy-list" id="convoys"></div>
  </div>
</main>
<script>
const D = /* BUNCHING_DATA */ null;
const fmt = new Intl.NumberFormat("en-IE");
const opName = id => id === "1" ? "Dublin Bus" : (id === "3" ? "Go-Ahead" : "Bus Éireann");

document.getElementById("subtitle").textContent =
  `${D.meta.weekdays_analysed} clean weekdays in Oct 2025 (07:00–20:00 Dublin) · ${fmt.format(D.meta.total_mid_headways)} directional mid-route headways across ${D.meta.routes_analysed} frequent routes.`;

const worst = D.routes[0];
const worstEwt = [...D.routes].sort((a,b) => b.mid.ewt_min - a.mid.ewt_min)[0];
[
  [fmt.format(D.meta.total_convoys_3plus), `3+ bus convoys observed (${D.meta.total_convoys_4plus} with 4+ buses)`],
  [`Route ${worst.short_name} (${worst.mid.bunch_rel_pct}%)`, `Highest relative bunching rate (${worst.mid.bunch_2m_pct}% <= 2 min)`],
  [`Route ${worstEwt.short_name} (+${worstEwt.mid.ewt_min} min)`, `Highest Excess Waiting Time (actual wait ${worstEwt.mid.actual_wait_min} min)`],
  [`${D.meta.routes_analysed} routes`, `Directional screenlines at 25%, 50%, 75% along route`]
].forEach(([v, l]) => {
  const div = document.createElement("div");
  div.className = "kpi";
  div.innerHTML = `<strong>${v}</strong><span>${l}</span>`;
  document.getElementById("kpis").appendChild(div);
});

// Hourly chart
(function() {
  const W = 500, H = 205, pL = 34, pR = 10, pT = 16, pB = 26;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.hourly.map(h => h.bunch_2m_pct)) / 5) * 5;
  const step = pw / D.hourly.length;
  let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%">`;
  for (let v = 0; v <= maxY; v += 5) {
    const y = pT + ph - (v / maxY) * ph;
    svg += `<line x1="${pL}" x2="${W-pR}" y1="${y}" y2="${y}" stroke="var(--line)" stroke-dasharray="${v?'2,3':''}"/>`;
    svg += `<text x="${pL-5}" y="${y+3.5}" text-anchor="end" font-size="10">${v}%</text>`;
  }
  D.hourly.forEach((h, i) => {
    const bh = (h.bunch_2m_pct / maxY) * ph;
    const x = pL + i * step + 3, w = step - 6, y = pT + ph - bh;
    const col = h.bunch_2m_pct >= 12 ? "var(--bad)" : (h.bunch_2m_pct >= 9 ? "var(--warn)" : "var(--blue)");
    svg += `<rect x="${x}" y="${y}" width="${w}" height="${bh}" rx="2" fill="${col}"><title>${h.hour}:00 — ${h.bunch_2m_pct}% <=2m (n=${fmt.format(h.n)})</title></rect>`;
    svg += `<text x="${x+w/2}" y="${y-4}" text-anchor="middle" font-size="9">${h.bunch_2m_pct}</text>`;
    svg += `<text x="${x+w/2}" y="${H-7}" text-anchor="middle" font-size="10">${String(h.hour).padStart(2,"0")}</text>`;
  });
  svg += `</svg>`;
  document.getElementById("hourly-svg").innerHTML = svg;
})();

// Operator table + progression
(function() {
  const rows = Object.values(D.operator_summary).map(o =>
    `<tr><td><strong>${o.name}</strong></td><td class="num">${o.routes}</td><td class="num">${o.median_hw_min}m</td><td class="num">${o.bunch_rel_pct}%</td><td class="num">${o.bunch_2m_pct}%</td><td class="num">+${o.avg_route_ewt_min}m</td></tr>`
  ).join("");
  document.getElementById("op-table").innerHTML =
    `<table><thead><tr><th>Operator</th><th class="num">Rts</th><th class="num">Med Hw</th><th class="num">Rel Bunch</th><th class="num">&le;2m</th><th class="num">Avg EWT</th></tr></thead><tbody>${rows}</tbody></table>`;

  const pRows = D.progression.checkpoints.map(c =>
    `<tr><td>${c.label}</td><td class="num">${c.avg_bunch_rel_pct}%</td><td class="num">${c.avg_bunch_2m_pct}%</td><td class="num">+${c.avg_ewt_min}m</td></tr>`
  ).join("");
  document.getElementById("prog-box").innerHTML =
    `<div style="font-size:12px;font-weight:600;margin-bottom:4px">Average bunching along route (${D.progression.routes_included} routes)</div>` +
    `<table><thead><tr><th>Checkpoint</th><th class="num">Rel Bunch</th><th class="num">&le;2m</th><th class="num">Avg EWT</th></tr></thead><tbody>${pRows}</tbody></table>`;
})();

// Sortable table
let sortKey = "rel", sortDir = -1;
const getVal = (r, k) => ({
  short_name: r.short_name, median: r.mid.median_min, rel: r.mid.bunch_rel_pct,
  b2m: r.mid.bunch_2m_pct, gap: r.mid.big_gap_pct, ewt: r.mid.ewt_min, cv: r.convoys_3plus
}[k]);

function pillCol(rel) {
  if (rel >= 22) return "#dc2626";
  if (rel >= 16) return "#ea580c";
  if (rel >= 11) return "#ca8a04";
  return "#16a34a";
}

function renderTable() {
  const op = document.getElementById("op-filter").value;
  const q = document.getElementById("search").value.trim().toLowerCase();
  const list = D.routes
    .filter(r => (!op || r.agency_id === op) && (!q || r.short_name.toLowerCase().includes(q) || r.long_name.toLowerCase().includes(q)))
    .sort((a, b) => {
      const va = getVal(a, sortKey), vb = getVal(b, sortKey);
      return typeof va === "string" ? sortDir * va.localeCompare(vb) : sortDir * (va - vb);
    });
  const tb = document.getElementById("tbody");
  tb.innerHTML = list.map(r => `<tr>
    <td><strong>${r.short_name}</strong></td>
    <td>${opName(r.agency_id)}</td>
    <td>${r.long_name}</td>
    <td class="num">${r.mid.median_min}m</td>
    <td class="num"><span class="pill" style="background:${pillCol(r.mid.bunch_rel_pct)};color:#fff">${r.mid.bunch_rel_pct}%</span></td>
    <td class="num">${r.mid.bunch_2m_pct}%</td>
    <td class="num">${r.mid.big_gap_pct}%</td>
    <td class="num">+${r.mid.ewt_min}m</td>
    <td class="num">${r.convoys_3plus}</td>
  </tr>`).join("");
}

document.querySelectorAll("th[data-sort]").forEach(th => th.addEventListener("click", () => {
  const k = th.dataset.sort;
  if (sortKey === k) sortDir *= -1; else { sortKey = k; sortDir = k === "short_name" ? 1 : -1; }
  renderTable();
}));
document.getElementById("op-filter").addEventListener("change", renderTable);
document.getElementById("search").addEventListener("input", renderTable);
renderTable();

// Convoys
document.getElementById("convoys").innerHTML = D.top_convoys.slice(0, 12).map(c => `<div class="convoy">
  <strong>${c.size}&times; Route ${c.short_name}</strong> &middot; ${c.local_time}
  <div class="meta">${c.size} buses crossed within ${c.span_sec}s${c.gap_before_min != null ? ` after a <b>${c.gap_before_min} min</b> gap` : ""}</div>
  <div class="meta">${c.long_name}</div>
</div>`).join("");
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/historical-audit/bunching.json"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/bunching-report.html"))
    args = parser.parse_args()

    data = json.loads(args.input.read_text())
    embedded = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    args.output.write_text(HTML_TEMPLATE.replace("/* BUNCHING_DATA */ null", embedded))
    print(f"Wrote {args.output} ({args.output.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
