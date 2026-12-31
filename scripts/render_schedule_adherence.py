"""Render standalone and inline HTML reports from schedule-adherence.json.

Run with:
    python3 scripts/render_schedule_adherence.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_inline_html(d: dict) -> str:
    ops = d["operators"]
    tot_sched = d["meta"]["total_scheduled_trips_audited"]
    tot_dep = d["meta"]["total_origin_departures_timed"]
    # Weighted overall on-time & missing
    w_ontime = sum(o["punctuality"]["ontime_pct"] * o["punctuality"]["n"] for o in ops) / max(1, tot_dep)
    w_miss = sum(o["missing_total_pct"] * o["total_scheduled_trips"] for o in ops) / max(1, tot_sched)

    compact = {
        "kpi": {
            "sched": tot_sched,
            "dep": tot_dep,
            "ontime": round(w_ontime, 1),
            "miss": round(w_miss, 1),
        },
        "ops": [
            [
                o["operator"],
                o["punctuality"]["early_pct"],
                o["punctuality"]["ontime_pct"],
                o["punctuality"]["late_6_10_pct"],
                o["punctuality"]["sev_late_10_pct"],
                o["punctuality"]["median_min"],
                o["absent_pct"],
                o["ghost_noshow_pct"],
                o["missing_total_pct"],
            ]
            for o in ops
        ],
        "hourly": [
            [h["hour"], h["ontime_pct"], h["late_total_pct"], h["sev_late_10_pct"], h["missing_pct"], h["absent_pct"]]
            for h in d["hourly"]
        ],
        "worst_ontime": [
            [
                r["short_name"],
                r["agency_id"],
                r["punctuality"]["ontime_pct"],
                r["punctuality"]["sev_late_10_pct"],
                r["punctuality"]["median_min"],
                r["missing_total_pct"],
            ]
            for r in d["worst_ontime_routes"][:8]
        ],
        "worst_missing": [
            [
                r["short_name"],
                r["agency_id"],
                r["absent_pct"],
                r["ghost_noshow_pct"],
                r["missing_total_pct"],
                r["punctuality"]["ontime_pct"],
            ]
            for r in d["routes"][:8]
        ],
    }

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    color: var(--foreground);
    font-size: 12.5px;
    line-height: 1.4;
  }}
  .stack {{ display: flex; flex-direction: column; gap: 12px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }}
  .kpi {{
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 11px 13px;
  }}
  .kpi-val {{ font-size: 19px; font-weight: 700; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }}
  .kpi-lbl {{ font-size: 10.5px; color: var(--muted-foreground); margin-top: 2px; }}
  .card {{
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 14px 16px;
  }}
  .head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }}
  .title {{ font-size: 13px; font-weight: 600; }}
  .sub {{ font-size: 11px; color: var(--muted-foreground); }}
  .leg {{ display: flex; gap: 10px; flex-wrap: wrap; font-size: 10px; color: var(--muted-foreground); }}
  .sw {{ width: 8px; height: 8px; border-radius: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  .op-list {{ display: flex; flex-direction: column; gap: 9px; }}
  .op-row {{
    display: grid;
    grid-template-columns: 124px 1fr 122px;
    gap: 10px;
    align-items: center;
  }}
  .op-name {{ font-weight: 600; font-size: 12px; }}
  .op-sub {{ font-size: 10px; color: var(--muted-foreground); font-variant-numeric: tabular-nums; }}
  .bar {{ display: flex; height: 14px; border-radius: 4px; overflow: hidden; gap: 1px; background: var(--secondary); }}
  .op-miss {{ text-align: right; font-size: 11px; font-variant-numeric: tabular-nums; color: var(--muted-foreground); }}
  .op-miss b {{ color: var(--foreground); }}
  .two-col {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 560px) {{
    .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .two-col {{ grid-template-columns: 1fr; }}
    .op-row {{ grid-template-columns: 105px 1fr 96px; }}
  }}
  .r-list {{ display: flex; flex-direction: column; gap: 6px; }}
  .r-row {{ display: grid; grid-template-columns: 42px 1fr 112px; gap: 7px; align-items: center; }}
  .badge {{
    display: inline-flex; justify-content: center; font-weight: 700; font-size: 10.5px;
    padding: 2px 5px; border-radius: 4px; background: var(--secondary); border: 1px solid var(--border);
  }}
  .track {{ height: 8px; background: var(--secondary); border-radius: 3px; overflow: hidden; display: flex; }}
  .r-stat {{ text-align: right; font-size: 10.5px; color: var(--muted-foreground); font-variant-numeric: tabular-nums; }}
  .r-stat b {{ color: var(--foreground); }}
  svg text.ax {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--muted-foreground); }}
</style>
</head>
<body>
<div class="stack">
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Origin Departure Punctuality &amp; Missing Trips by Operator (Oct 2025)</div>
        <div class="sub">Measured vs. exact Oct 2025 GTFS start_time (NTA on-time window: &minus;1 to +5:59 min)</div>
      </div>
      <div class="leg">
        <span><span class="sw" style="background:var(--chart-1)"></span>Early (&lt;&minus;1m)</span>
        <span><span class="sw" style="background:var(--chart-2)"></span>On-time (&minus;1..+6m)</span>
        <span><span class="sw" style="background:var(--warning)"></span>Late (6–10m)</span>
        <span><span class="sw" style="background:var(--destructive)"></span>&gt;10m late</span>
      </div>
    </div>
    <div class="op-list" id="ops"></div>
  </div>

  <div class="card">
    <div class="head" style="margin-bottom:6px">
      <div>
        <div class="title">Punctuality &amp; Missing Trips by Scheduled Hour (Weekdays 06:00–23:00)</div>
        <div class="sub">Origin departures &ge;6 min late (amber), &gt;10 min late (red), and missing scheduled trips (dashed line)</div>
      </div>
    </div>
    <div id="hourly" style="height:148px"></div>
    <div class="leg" style="margin-top:4px">
      <span><span class="sw" style="background:var(--warning)"></span>Late &ge;6 min</span>
      <span><span class="sw" style="background:var(--destructive)"></span>Severely late &gt;10 min</span>
      <span><span class="sw" style="background:var(--chart-4)"></span>Missing / unobserved scheduled trips %</span>
    </div>
  </div>

  <div class="two-col">
    <div class="card">
      <div class="title" style="margin-bottom:2px">Lowest Origin On-Time %</div>
      <div class="sub" style="margin-bottom:8px">Frequent routes with worst departure punctuality</div>
      <div class="r-list" id="worst-ot"></div>
    </div>
    <div class="card">
      <div class="title" style="margin-bottom:2px">Highest Missing / No-Show %</div>
      <div class="sub" style="margin-bottom:8px">Absent from feed (purple) + Ghost/Null-Island (red)</div>
      <div class="r-list" id="worst-ms"></div>
    </div>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const fmt = new Intl.NumberFormat("en-IE");
const opTag = id => id === "1" ? "DB" : (id === "3" ? "GA" : (id === "2" ? "BÉ" : id));

[
  [`${{D.kpi.ontime}}%`, `Origin on-time (&minus;1..+5:59)`],
  [`${{D.kpi.miss}}%`, `Missing / unobserved trips`],
  [fmt.format(D.kpi.sched), `Recurring weekday trips audited`],
  [fmt.format(D.kpi.dep), `Terminus departures timed`]
].forEach(([v, l]) => {{
  const el = document.createElement("div");
  el.className = "kpi";
  el.innerHTML = `<div class="kpi-val">${{v}}</div><div class="kpi-lbl">${{l}}</div>`;
  document.getElementById("kpis").appendChild(el);
}});

// Operator stacked punctuality bars
const opRoot = document.getElementById("ops");
D.ops.forEach(([name, early, ot, l6, l10, med, absP, ghP, msP]) => {{
  const row = document.createElement("div");
  row.className = "op-row";
  row.innerHTML = `<div><div class="op-name">${{name}}</div><div class="op-sub">On-time ${{ot}}% · med ${{med > 0 ? "+" : ""}}${{med}}m</div></div>
    <div class="bar">
      <div style="width:${{early}}%;background:var(--chart-1)" title="Early: ${{early}}%"></div>
      <div style="width:${{ot}}%;background:var(--chart-2)" title="On-time: ${{ot}}%"></div>
      <div style="width:${{l6}}%;background:var(--warning)" title="6-10m late: ${{l6}}%"></div>
      <div style="width:${{l10}}%;background:var(--destructive)" title=">10m late: ${{l10}}%"></div>
    </div>
    <div class="op-miss"><b>${{msP.toFixed(1)}}%</b> missing<br>${{absP.toFixed(1)}}% abs · ${{ghP.toFixed(1)}}% gh</div>`;
  opRoot.appendChild(row);
}});

// Hourly chart
(function() {{
  const W = 680, H = 148, pL = 30, pR = 12, pT = 12, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.hourly.map(h => Math.max(h[2], h[4]))) / 10) * 10;
  const step = pw / D.hourly.length;
  const y = v => pT + ph - (v / maxY) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="148">`;
  for (let v = 0; v <= maxY; v += 10) {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y(v)+3}}" text-anchor="end" font-size="9" class="ax">${{v}}%</text>`;
  }}
  D.hourly.forEach(([hr, ot, l6, l10], i) => {{
    const x = pL + i * step + 4, w = Math.max(6, step - 8);
    s += `<rect x="${{x}}" y="${{y(l6)}}" width="${{w}}" height="${{pT+ph-y(l6)}}" rx="1.5" fill="var(--warning)" opacity="0.8"/>`;
    s += `<rect x="${{x}}" y="${{y(l10)}}" width="${{w}}" height="${{pT+ph-y(l10)}}" rx="1.5" fill="var(--destructive)" opacity="0.95"/>`;
    s += `<text x="${{x+w/2}}" y="${{H-5}}" text-anchor="middle" font-size="9" class="ax">${{String(hr).padStart(2,"0")}}</text>`;
  }});
  const mPath = D.hourly.map((h, i) => `${{i?'L':'M'}}${{(pL + i * step + step/2).toFixed(1)}},${{y(h[4]).toFixed(1)}}`).join(" ");
  s += `<path d="${{mPath}}" fill="none" stroke="var(--chart-4)" stroke-width="2.2" stroke-dasharray="5,3"/>`;
  D.hourly.forEach((h, i) => {{
    s += `<circle cx="${{(pL + i * step + step/2).toFixed(1)}}" cy="${{y(h[4]).toFixed(1)}}" r="2.6" fill="var(--chart-4)"/>`;
  }});
  s += `</svg>`;
  document.getElementById("hourly").innerHTML = s;
}})();

// Worst On-Time
const otRoot = document.getElementById("worst-ot");
D.worst_ontime.forEach(([rt, op, ot, l10, med]) => {{
  const el = document.createElement("div");
  el.className = "r-row";
  el.innerHTML = `<span class="badge">${{rt}}</span>
    <div class="track">
      <div style="width:${{ot}}%;background:var(--chart-2)"></div>
      <div style="width:${{Math.max(0, 100 - ot - l10)}}%;background:var(--warning)"></div>
      <div style="width:${{l10}}%;background:var(--destructive)"></div>
    </div>
    <div class="r-stat">${{opTag(op)}} · <b>${{ot}}%</b> on-time<br>&gt;10m: ${{l10}}%</div>`;
  otRoot.appendChild(el);
}});

// Worst Missing
const maxMs = Math.max(...D.worst_missing.map(r => r[4]), 25);
const msRoot = document.getElementById("worst-ms");
D.worst_missing.forEach(([rt, op, absP, ghP, msP]) => {{
  const el = document.createElement("div");
  el.className = "r-row";
  el.innerHTML = `<span class="badge">${{rt}}</span>
    <div class="track">
      <div style="width:${{(absP/maxMs*100).toFixed(1)}}%;background:var(--chart-4)"></div>
      <div style="width:${{(ghP/maxMs*100).toFixed(1)}}%;background:var(--destructive)"></div>
    </div>
    <div class="r-stat">${{opTag(op)}} · <b>${{msP.toFixed(1)}}%</b> miss<br>${{absP.toFixed(0)}}% abs · ${{ghP.toFixed(0)}}% gh</div>`;
  msRoot.appendChild(el);
}});
</script>
</body>
</html>
"""


def build_standalone_html(d: dict) -> str:
    embedded = json.dumps(d, separators=(",", ":")).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Schedule Adherence &amp; Missing-Trip Audit — October 2025</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: light-dark(#f8faf9, #0e1412);
  --card: light-dark(#ffffff, #151e1b);
  --ink: light-dark(#15241f, #e7f0ec);
  --muted: light-dark(#52665e, #93a79e);
  --line: light-dark(#d8e2dc, #283630);
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--ink); font: 14px/1.5 system-ui, sans-serif; }}
main {{ max-width: 1120px; margin: 0 auto; padding: 24px 20px 48px; }}
h1 {{ font-size: clamp(24px, 3.8vw, 34px); margin: 0 0 6px; letter-spacing: -0.025em; }}
h2 {{ font-size: 18px; margin: 0 0 6px; }}
.sub {{ color: var(--muted); margin: 0 0 16px; font-size: 13px; }}
.card {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 18px; margin-bottom: 16px; }}
.controls {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; justify-content: space-between; margin-bottom: 12px; }}
input, select {{ background: var(--bg); color: var(--ink); border: 1px solid var(--line); border-radius: 7px; padding: 5px 10px; font: inherit; font-size: 12.5px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; font-variant-numeric: tabular-nums; }}
th, td {{ padding: 7px 8px; border-bottom: 1px solid var(--line); text-align: left; }}
th {{ color: var(--muted); font-weight: 600; cursor: pointer; }}
th.num, td.num {{ text-align: right; }}
.pill {{ display: inline-block; padding: 1px 6px; border-radius: 5px; font-weight: 600; font-size: 11.5px; color: #fff; }}
</style>
</head>
<body>
<main>
  <h1>Schedule Adherence &amp; Missing-Trip Audit</h1>
  <p class="sub" id="sub"></p>
  <div class="card">
    <div class="controls">
      <div>
        <h2>All Audited Routes (Recurring Oct 2025 Weekday Schedule)</h2>
        <p class="sub" style="margin:0">Click column headers to sort. On-Time uses NTA&rsquo;s official &minus;1 to +5:59 min departure window.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <select id="op"><option value="">All operators</option><option value="Dublin Bus">Dublin Bus</option><option value="Bus Éireann">Bus Éireann</option><option value="Go-Ahead Dublin">Go-Ahead Dublin</option><option value="Go-Ahead Commuter">Go-Ahead Commuter</option><option value="Waterford City">Waterford City</option></select>
        <input id="q" type="search" placeholder="Filter route (e.g. 39A, E1, 220)...">
      </div>
    </div>
    <table>
      <thead>
        <tr>
          <th data-k="short_name">Route</th>
          <th>Operator</th>
          <th>Corridor</th>
          <th class="num" data-k="sched">Sched</th>
          <th class="num" data-k="miss">Missing %</th>
          <th class="num" data-k="abs">Absent %</th>
          <th class="num" data-k="gh">Ghost %</th>
          <th class="num" data-k="ot">On-Time %</th>
          <th class="num" data-k="early">Early %</th>
          <th class="num" data-k="l10">&gt;10m Late</th>
          <th class="num" data-k="med">Med Delay</th>
        </tr>
      </thead>
      <tbody id="tb"></tbody>
    </table>
  </div>
</main>
<script>
const D = {embedded};
const fmt = new Intl.NumberFormat("en-IE");
document.getElementById("sub").textContent =
  `${{fmt.format(D.meta.total_scheduled_trips_audited)}} recurring weekday trips audited across ${{D.meta.routes_audited}} routes · ${{fmt.format(D.meta.total_origin_departures_timed)}} origin departures timed.`;

let sk = "miss", sd = -1;
const gv = (r, k) => ({{
  short_name: r.short_name, sched: r.scheduled_trips, miss: r.missing_total_pct,
  abs: r.absent_pct, gh: r.ghost_noshow_pct, ot: r.punctuality.ontime_pct,
  early: r.punctuality.early_pct, l10: r.punctuality.sev_late_10_pct, med: r.punctuality.median_min
}}[k]);
const otCol = v => v >= 80 ? "#16a34a" : (v >= 70 ? "#ca8a04" : (v >= 60 ? "#ea580c" : "#dc2626"));

function draw() {{
  const op = document.getElementById("op").value;
  const q = document.getElementById("q").value.trim().toLowerCase();
  const rows = D.routes
    .filter(r => (!op || r.operator === op) && (!q || r.short_name.toLowerCase().includes(q) || r.long_name.toLowerCase().includes(q)))
    .sort((a, b) => {{
      const va = gv(a, sk), vb = gv(b, sk);
      return typeof va === "string" ? sd * va.localeCompare(vb) : sd * (va - vb);
    }});
  document.getElementById("tb").innerHTML = rows.map(r => `<tr>
    <td><strong>${{r.short_name}}</strong></td>
    <td>${{r.operator}}</td>
    <td>${{r.long_name}}</td>
    <td class="num">${{fmt.format(r.scheduled_trips)}}</td>
    <td class="num"><b>${{r.missing_total_pct.toFixed(1)}}%</b></td>
    <td class="num">${{r.absent_pct.toFixed(1)}}%</td>
    <td class="num">${{r.ghost_noshow_pct.toFixed(1)}}%</td>
    <td class="num"><span class="pill" style="background:${{otCol(r.punctuality.ontime_pct)}}">${{r.punctuality.ontime_pct.toFixed(1)}}%</span></td>
    <td class="num">${{r.punctuality.early_pct.toFixed(1)}}%</td>
    <td class="num">${{r.punctuality.sev_late_10_pct.toFixed(1)}}%</td>
    <td class="num">${{r.punctuality.median_min > 0 ? "+" : ""}}${{r.punctuality.median_min}}m</td>
  </tr>`).join("");
}}
document.querySelectorAll("th[data-k]").forEach(th => th.addEventListener("click", () => {{
  const k = th.dataset.k;
  if (sk === k) sd *= -1; else {{ sk = k; sd = k === "short_name" ? 1 : -1; }}
  draw();
}}));
document.getElementById("op").addEventListener("change", draw);
document.getElementById("q").addEventListener("input", draw);
draw();
</script>
</body>
</html>
"""


def main() -> None:
    d = json.loads(Path("data/historical-audit/schedule-adherence.json").read_text())
    p_in = Path("data/historical-audit/schedule-adherence-inline.html")
    p_in.write_text(build_inline_html(d))
    p_st = Path("data/historical-audit/schedule-adherence-report.html")
    p_st.write_text(build_standalone_html(d))
    print(f"Wrote {p_in} ({p_in.stat().st_size:,} B) and {p_st} ({p_st.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
