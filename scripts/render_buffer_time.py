"""Render standalone and inline HTML reports from data/historical-audit/buffer-time.json.

Run with:
    python3 scripts/render_buffer_time.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_inline_html(d: dict) -> str:
    top12 = d["routes"][:12]
    compact = {
        "meta": d["meta"],
        "hourly": [[h["hour"], h["p50_mult"], h["p75_mult"], h["p90_mult"], h["bti_pct"]] for h in d["hourly_envelope"]],
        "dow": [
            [x["dow"], x["pm_p50_mult"], x["pm_p90_mult"], x["am_p50_mult"], x["am_p90_mult"]]
            for x in d["dow_summary"]
        ],
        "top12": [
            [
                r["short_name"],
                r["agency_id"],
                r["corridor_km"],
                r["sun"]["p50"],
                r["pm"]["p50"],
                r["pm"]["p90"],
                r["pm"]["buffer_min"],
                r["pm"]["bti_pct"],
                r["am"]["p50"],
                r["am"]["p90"],
            ]
            for r in top12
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
  .leg {{ display: flex; gap: 12px; flex-wrap: wrap; font-size: 10.5px; color: var(--muted-foreground); }}
  .sw {{ width: 9px; height: 9px; border-radius: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  .two-col {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 560px) {{
    .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .two-col {{ grid-template-columns: 1fr; }}
  }}
  .rows {{ display: flex; flex-direction: column; gap: 7px; }}
  .row {{
    display: grid;
    grid-template-columns: 44px 1fr 142px;
    gap: 8px;
    align-items: center;
  }}
  .badge {{
    display: inline-flex; justify-content: center; font-weight: 700; font-size: 11px;
    padding: 2px 5px; border-radius: 5px; background: var(--secondary); border: 1px solid var(--border);
  }}
  .bar-stack {{ display: flex; height: 11px; background: var(--secondary); border-radius: 3px; overflow: hidden; }}
  .seg {{ height: 100%; }}
  .meta-sub {{ font-size: 10px; color: var(--muted-foreground); margin-top: 2px; font-variant-numeric: tabular-nums; }}
  .rstat {{ text-align: right; font-size: 11px; font-variant-numeric: tabular-nums; color: var(--muted-foreground); }}
  .rstat b {{ color: var(--foreground); }}
  svg text.ax {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--muted-foreground); }}
  svg text.vl {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--foreground); font-weight: 600; }}
</style>
</head>
<body>
<div class="stack">
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Anatomy of a PM Peak Bus Ride (10%&rarr;90% Corridor, Oct 2025)</div>
        <div class="sub">Ranked by extra commuter buffer needed for 90% on-time arrival (p90 &minus; p50)</div>
      </div>
      <div class="leg">
        <span><span class="sw" style="background:var(--chart-2)"></span>Sunday baseline</span>
        <span><span class="sw" style="background:var(--warning)"></span>PM rush slowdown</span>
        <span><span class="sw" style="background:var(--destructive)"></span>p90 buffer (+unpredictability)</span>
      </div>
    </div>
    <div class="rows" id="rows"></div>
  </div>

  <div class="two-col">
    <div class="card">
      <div class="title" style="margin-bottom:2px">Hourly journey-time envelope</div>
      <div class="sub" style="margin-bottom:6px">Weekday multiplier vs. Sunday p50 (= 1.00&times;)</div>
      <div id="hourly" style="height:148px"></div>
      <div class="leg" style="margin-top:4px">
        <span><span class="sw" style="background:var(--chart-1)"></span>Median (p50)</span>
        <span><span class="sw" style="background:var(--destructive);opacity:0.45"></span>p50–p90 uncertainty band</span>
      </div>
    </div>

    <div class="card">
      <div class="title" style="margin-bottom:2px">PM peak multiplier by day of week</div>
      <div class="sub" style="margin-bottom:6px">Median (p50) &amp; 90th-percentile (p90) vs. Sunday = 1.00&times;</div>
      <div id="dow" style="height:148px"></div>
      <div class="leg" style="margin-top:4px">
        <span><span class="sw" style="background:var(--warning)"></span>PM p50</span>
        <span><span class="sw" style="background:var(--destructive)"></span>PM p90 (9-in-10 budget)</span>
      </div>
    </div>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const fmt = new Intl.NumberFormat("en-IE");
const opTag = id => id === "1" ? "DB" : (id === "3" ? "GA" : "BÉ");

const worst = D.top12[0];
const worstDay = D.dow.reduce((a, b) => (b[2] || 0) > (a[2] || 0) ? b : a, D.dow[0]);
const peakHr = D.hourly.reduce((a, b) => b[3] > a[3] ? b : a, D.hourly[0]);

[
  [fmt.format(D.meta.total_end_to_end_journeys), `Matched 10%→90% journeys`],
  [`+${{worst[6]}} min`, `Biggest PM buffer (Route ${{worst[0]}})`],
  [`${{worstDay[0]}} (${{worstDay[2].toFixed(2)}}×)`, `Worst PM p90 day vs. Sunday`],
  [`${{String(peakHr[0]).padStart(2,"0")}}:00 (${{peakHr[3].toFixed(2)}}×)`, `Peak p90 departure hour`]
].forEach(([v, l]) => {{
  const el = document.createElement("div");
  el.className = "kpi";
  el.innerHTML = `<div class="kpi-val">${{v}}</div><div class="kpi-lbl">${{l}}</div>`;
  document.getElementById("kpis").appendChild(el);
}});

// Stacked bars
const maxMin = Math.max(...D.top12.map(r => r[5])) * 1.02;
const root = document.getElementById("rows");
D.top12.forEach(([rt, op, km, sun, p50, p90, buf, bti]) => {{
  const base = Math.min(sun, p50);
  const rush = Math.max(0, p50 - sun);
  const wBase = (base / maxMin * 100).toFixed(1);
  const wRush = (rush / maxMin * 100).toFixed(1);
  const wBuf = (buf / maxMin * 100).toFixed(1);
  const el = document.createElement("div");
  el.className = "row";
  el.innerHTML = `<span class="badge">${{rt}}</span>
    <div>
      <div class="bar-stack">
        <div class="seg" style="width:${{wBase}}%;background:var(--chart-2)" title="Sunday p50: ${{sun}}m"></div>
        <div class="seg" style="width:${{wRush}}%;background:var(--warning)" title="PM slowdown: +${{rush.toFixed(1)}}m"></div>
        <div class="seg" style="width:${{wBuf}}%;background:var(--destructive)" title="p90 buffer: +${{buf}}m"></div>
      </div>
      <div class="meta-sub">${{opTag(op)}} · ${{km}} km span · Sun ${{sun}}m &rarr; PM ${{p50}}m &rarr; p90 ${{p90}}m</div>
    </div>
    <div class="rstat"><b>+${{buf}}m</b> buffer (+${{bti}}%)<br>total <b>${{p90}}m</b></div>`;
  root.appendChild(el);
}});

// Hourly envelope
(function() {{
  const W = 310, H = 148, pL = 32, pR = 8, pT = 12, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const minY = 0.8, maxY = Math.ceil(Math.max(...D.hourly.map(h => h[3])) * 5) / 5 + 0.05;
  const x = i => pL + (i / (D.hourly.length - 1)) * pw;
  const y = v => pT + ph - ((v - minY) / (maxY - minY)) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="148">`;
  [1.0, 1.25, 1.5, 1.75, 2.0].filter(v => v >= minY && v <= maxY).forEach(v => {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v===1?'':'2,3'}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y(v)+3}}" text-anchor="end" font-size="8.5" class="ax">${{v.toFixed(2)}}&times;</text>`;
  }});
  // Band polygon between p50 and p90
  const topPts = D.hourly.map((h, i) => `${{x(i).toFixed(1)}},${{y(h[3]).toFixed(1)}}`).join(" ");
  const botPts = [...D.hourly].reverse().map((h, ri) => `${{x(D.hourly.length - 1 - ri).toFixed(1)}},${{y(h[1]).toFixed(1)}}`).join(" ");
  s += `<polygon points="${{topPts}} ${{botPts}}" fill="var(--destructive)" opacity="0.22"/>`;
  const p50Path = D.hourly.map((h, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(h[1]).toFixed(1)}}`).join(" ");
  const p90Path = D.hourly.map((h, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(h[3]).toFixed(1)}}`).join(" ");
  s += `<path d="${{p90Path}}" fill="none" stroke="var(--destructive)" stroke-width="1.6"/>`;
  s += `<path d="${{p50Path}}" fill="none" stroke="var(--chart-1)" stroke-width="2.1"/>`;
  D.hourly.forEach((h, i) => {{
    if (h[0] % 3 === 0 || h[0] === 22) {{
      s += `<text x="${{x(i)}}" y="${{H-5}}" text-anchor="middle" font-size="8.5" class="ax">${{String(h[0]).padStart(2,"0")}}</text>`;
    }}
  }});
  s += `</svg>`;
  document.getElementById("hourly").innerHTML = s;
}})();

// Day of week bars
(function() {{
  const W = 310, H = 148, pL = 32, pR = 6, pT = 16, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const minY = 0.8, maxY = Math.ceil(Math.max(...D.dow.map(x => x[2] || 1)) * 5) / 5 + 0.08;
  const y = v => pT + ph - ((v - minY) / (maxY - minY)) * ph;
  const step = pw / D.dow.length;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="148">`;
  [1.0, 1.25, 1.5, 1.75, 2.0].filter(v => v >= minY && v <= maxY).forEach(v => {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v===1?'':'2,3'}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y(v)+3}}" text-anchor="end" font-size="8.5" class="ax">${{v.toFixed(2)}}&times;</text>`;
  }});
  D.dow.forEach(([dow, p50, p90], i) => {{
    if (!p50 || !p90) return;
    const gx = pL + i * step + 4, bw = (step - 10) / 2;
    const baseY = pT + ph;
    s += `<rect x="${{gx}}" y="${{y(p50)}}" width="${{bw}}" height="${{Math.max(1, baseY-y(p50))}}" rx="1.5" fill="var(--warning)"/>`;
    s += `<rect x="${{gx+bw+2}}" y="${{y(p90)}}" width="${{bw}}" height="${{Math.max(1, baseY-y(p90))}}" rx="1.5" fill="var(--destructive)"/>`;
    s += `<text x="${{gx+bw+2+bw/2}}" y="${{y(p90)-3}}" text-anchor="middle" font-size="8" class="vl">${{p90.toFixed(2)}}</text>`;
    s += `<text x="${{pL+i*step+step/2}}" y="${{H-5}}" text-anchor="middle" font-size="9" class="ax">${{dow}}</text>`;
  }});
  s += `</svg>`;
  document.getElementById("dow").innerHTML = s;
}})();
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
<title>Commuter Buffer Time &amp; Journey Reliability — October 2025</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: light-dark(#f8faf9, #0e1412);
  --card: light-dark(#ffffff, #151e1b);
  --ink: light-dark(#15241f, #e7f0ec);
  --muted: light-dark(#52665e, #93a79e);
  --line: light-dark(#d8e2dc, #283630);
  --teal: #14b8a6;
  --warn: #f59e0b;
  --bad: #ef4444;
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
  <h1>Commuter Buffer Time &amp; Journey Reliability</h1>
  <p class="sub" id="sub"></p>
  <div class="card">
    <div class="controls">
      <div>
        <h2>All Matched Routes — 10%&rarr;90% Corridor Journey Times</h2>
        <p class="sub" style="margin:0">Click any column header to sort. Buffer = p90 &minus; p50 (extra time needed for 9-in-10 on-time arrival).</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <select id="op"><option value="">All operators</option><option value="1">Dublin Bus</option><option value="3">Go-Ahead</option><option value="2">Bus Éireann</option></select>
        <input id="q" type="search" placeholder="Filter route (e.g. 39A, E1, 220)...">
      </div>
    </div>
    <table>
      <thead>
        <tr>
          <th data-k="short_name">Route</th>
          <th>Operator</th>
          <th>Corridor</th>
          <th class="num" data-k="km">Span</th>
          <th class="num" data-k="sun">Sun p50</th>
          <th class="num" data-k="am">AM p50 / p90</th>
          <th class="num" data-k="pm50">PM p50</th>
          <th class="num" data-k="pm90">PM p90</th>
          <th class="num" data-k="buf">PM Buffer</th>
          <th class="num" data-k="bti">BTI %</th>
        </tr>
      </thead>
      <tbody id="tb"></tbody>
    </table>
  </div>
</main>
<script>
const D = {embedded};
const fmt = new Intl.NumberFormat("en-IE");
const opName = id => id === "1" ? "Dublin Bus" : (id === "3" ? "Go-Ahead" : "Bus Éireann");
document.getElementById("sub").textContent =
  `${{D.meta.weekdays_analysed}} clean weekdays in Oct 2025 · ${{fmt.format(D.meta.total_end_to_end_journeys)}} matched journeys (${{D.meta.gate_span}}) across ${{D.meta.routes_analysed}} routes.`;

let sk = "buf", sd = -1;
const gv = (r, k) => ({{
  short_name: r.short_name, km: r.corridor_km, sun: r.sun.p50, am: r.am.p90,
  pm50: r.pm.p50, pm90: r.pm.p90, buf: r.pm.buffer_min, bti: r.pm.bti_pct
}}[k]);

function col(bti) {{ return bti >= 30 ? "#dc2626" : (bti >= 22 ? "#ea580c" : (bti >= 15 ? "#ca8a04" : "#16a34a")); }}

function draw() {{
  const op = document.getElementById("op").value;
  const q = document.getElementById("q").value.trim().toLowerCase();
  const rows = D.routes
    .filter(r => (!op || r.agency_id === op) && (!q || r.short_name.toLowerCase().includes(q) || r.long_name.toLowerCase().includes(q)))
    .sort((a, b) => {{
      const va = gv(a, sk), vb = gv(b, sk);
      return typeof va === "string" ? sd * va.localeCompare(vb) : sd * (va - vb);
    }});
  document.getElementById("tb").innerHTML = rows.map(r => `<tr>
    <td><strong>${{r.short_name}}</strong></td>
    <td>${{opName(r.agency_id)}}</td>
    <td>${{r.long_name}}</td>
    <td class="num">${{r.corridor_km}} km</td>
    <td class="num">${{r.sun.p50}}m</td>
    <td class="num">${{r.am.p50}} / ${{r.am.p90}}m</td>
    <td class="num">${{r.pm.p50}}m</td>
    <td class="num"><b>${{r.pm.p90}}m</b></td>
    <td class="num">+${{r.pm.buffer_min}}m</td>
    <td class="num"><span class="pill" style="background:${{col(r.pm.bti_pct)}}">+${{r.pm.bti_pct}}%</span></td>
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
    d = json.loads(Path("data/historical-audit/buffer-time.json").read_text())
    p_in = Path("data/historical-audit/buffer-time-inline.html")
    p_in.write_text(build_inline_html(d))
    p_st = Path("data/historical-audit/buffer-time-report.html")
    p_st.write_text(build_standalone_html(d))
    print(f"Wrote {p_in} ({p_in.stat().st_size:,} B) and {p_st} ({p_st.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
