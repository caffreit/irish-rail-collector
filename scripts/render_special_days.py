"""Render both a standalone interactive HTML report and compact T3 inline visual for #4.

Run with:
    python3 scripts/render_special_days.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_inline_html(d: dict) -> str:
    m = d["marathon"]
    b = d["blackout"]

    # Build compact data for inline render
    # Marathon timeline (15-min bins from 06:00 to 21:00)
    m_times = []
    for t12, t19, t26 in zip(m["sun12_timeline"], m["sun19_timeline"], m["sun26_timeline"]):
        if t26["bin"] > 84:  # up to 21:00
            continue
        base = round(0.5 * (t12["core_rows_per_snap"] + t19["core_rows_per_snap"]), 1)
        m_times.append([t26["time"], t26["core_rows_per_snap"], base])

    # Blackout timeline (5-min bins from 08:00 to 19:00 = bins 96..228)
    b_times = []
    for t07, t14, t21 in zip(b["tue07_timeline"], b["tue14_timeline"], b["tue21_timeline"]):
        if t14["bin"] < 96 or t14["bin"] > 228:
            continue
        base_db = round(0.5 * (t07["db_rows_per_snap"] + t21["db_rows_per_snap"]), 1)
        b_times.append([
            t14["time"],
            t14["db_rows_per_snap"],
            base_db,
            t14["be_rows_per_snap"],
            t14["ga_rows_per_snap"],
            t14["db_stale_pct"],
        ])

    # Grid cells: [gy, gx, pct_chg, base, mar]
    cells = [
        [c["gy"], c["gx"], c["pct_chg"], c["base"], c["mar"]]
        for c in m["grid_diff"]
    ]

    compact = {
        "grid_meta": m["grid_meta"],
        "cells": cells,
        "m_times": m_times,
        "b_times": b_times,
        "top_mar_routes": [[r["route"], r["core_chg_pct"], r["base_core"], r["mar_core"]] for r in m["route_impacts"][:8]],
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
  .card {{
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 14px 16px;
  }}
  .head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }}
  .title {{ font-size: 13px; font-weight: 600; color: var(--foreground); }}
  .sub {{ font-size: 11px; color: var(--muted-foreground); }}
  .two-col {{ display: grid; grid-template-columns: 1.15fr 0.85fr; gap: 12px; align-items: stretch; }}
  @media (max-width: 580px) {{ .two-col {{ grid-template-columns: 1fr; }} }}
  .map-box {{
    position: relative; border-radius: calc(var(--radius) - 2px);
    overflow: hidden; border: 1px solid var(--border); background: var(--background);
  }}
  canvas {{ display: block; width: 100%; height: 270px; cursor: crosshair; }}
  #tip {{
    position: absolute; pointer-events: none; display: none;
    background: var(--popover); color: var(--popover-foreground);
    border: 1px solid var(--border); border-radius: 6px;
    padding: 5px 8px; font-size: 11px; font-variant-numeric: tabular-nums;
    z-index: 5; box-shadow: 0 4px 12px rgba(0,0,0,0.3);
  }}
  .scale-row {{
    display: flex; justify-content: space-between; align-items: center;
    gap: 8px; margin-top: 7px; font-size: 10.5px; color: var(--muted-foreground); flex-wrap: wrap;
  }}
  .scale {{ display: inline-flex; align-items: center; gap: 6px; }}
  .grad {{ width: 110px; height: 8px; border-radius: 4px; display: inline-block; }}
  .leg {{ display: flex; gap: 12px; flex-wrap: wrap; font-size: 10.5px; color: var(--muted-foreground); margin-top: 5px; }}
  .sw-line {{ width: 11px; height: 2.5px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  svg text.ax {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--muted-foreground); }}
  svg text.ann {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--warning); font-weight: 600; }}
  .rt-list {{ display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }}
  .rt-row {{ display: grid; grid-template-columns: 38px 1fr 48px; gap: 7px; align-items: center; font-size: 11px; font-variant-numeric: tabular-nums; }}
  .badge {{
    display: inline-flex; justify-content: center; font-weight: 700; font-size: 10.5px;
    padding: 1px 5px; border-radius: 4px; background: var(--secondary); border: 1px solid var(--border);
  }}
  .track {{ height: 7px; background: var(--secondary); border-radius: 3px; overflow: hidden; }}
  .fill {{ height: 100%; background: var(--destructive); border-radius: 3px; }}
</style>
</head>
<body>
<div class="stack">
  <div class="card">
    <div class="head">
      <div>
        <div class="title">1 · Dublin Marathon Sunday (26 Oct 2025): Road Closures &amp; Bus Diversions</div>
        <div class="sub">08:30–14:30 bus density vs. baseline Sundays (12 &amp; 19 Oct) · Red = vanished along race course · Cyan = diversion surge</div>
      </div>
    </div>
    <div class="two-col">
      <div>
        <div class="map-box">
          <canvas id="mmap" width="440" height="270"></canvas>
          <div id="tip"></div>
        </div>
        <div class="scale-row">
          <div class="scale"><span>-100% (closed)</span><span class="grad" style="background:linear-gradient(90deg,#dc2626,#f97316,#475569,#14b8a6,#06b6d4)"></span><span>+100%+ (diversion)</span></div>
        </div>
      </div>
      <div style="display:flex;flex-direction:column;justify-content:space-between;gap:10px">
        <div>
          <div class="title" style="font-size:12px">City-core buses (&lt;2.5 km) by 15 min</div>
          <div class="sub" style="margin-bottom:4px">26 Oct vs. avg of 12 &amp; 19 Oct</div>
          <div id="mar-tl" style="height:126px"></div>
          <div class="leg">
            <span><span class="sw-line" style="background:var(--destructive)"></span>Marathon Sun (26 Oct)</span>
            <span><span class="sw-line" style="background:var(--muted-foreground)"></span>Baseline Sun</span>
          </div>
        </div>
        <div>
          <div class="title" style="font-size:12px">Hardest-hit routes in city core</div>
          <div class="rt-list" id="mar-rts"></div>
        </div>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">2 · Tuesday 14 Oct 2025: The 6-Hour Dublin Bus Feed Blackout (5-min resolution)</div>
        <div class="sub">Active buses per snapshot (08:00–19:00 Dublin) · Dublin Bus collapses in waves while Bus Éireann &amp; Go-Ahead run uninterrupted</div>
      </div>
    </div>
    <div id="bo-tl" style="height:178px"></div>
    <div class="leg">
      <span><span class="sw-line" style="background:var(--destructive)"></span>Dublin Bus (Tue 14 Oct)</span>
      <span><span class="sw-line" style="background:var(--muted-foreground)"></span>Dublin Bus baseline (7 &amp; 21 Oct)</span>
      <span><span class="sw-line" style="background:var(--chart-2)"></span>Bus Éireann (14 Oct)</span>
      <span><span class="sw-line" style="background:var(--chart-3)"></span>Go-Ahead Dublin (14 Oct)</span>
    </div>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const G = D.grid_meta;
const nRows = Math.round((G.lat_max - G.lat_min) / G.dlat);
const nCols = Math.round((G.lon_max - G.lon_min) / G.dlon);
const canvas = document.getElementById("mmap");
const ctx = canvas.getContext("2d");
const cw = canvas.width / nCols, ch = canvas.height / nRows;
const cellMap = new Map();
D.cells.forEach(c => cellMap.set(c[0] + "," + c[1], c));

function diffColor(pct) {{
  if (pct <= -75) return "#dc2626";
  if (pct <= -40) return "#f97316";
  if (pct <= -15) return "#ca8a04";
  if (pct < 25) return "rgba(148,163,184,0.35)";
  if (pct < 75) return "#14b8a6";
  return "#06b6d4";
}}

const lonX = lo => ((lo - G.lon_min) / (G.lon_max - G.lon_min)) * canvas.width;
const latY = la => (1 - (la - G.lat_min) / (G.lat_max - G.lat_min)) * canvas.height;
const LIFFEY = [[53.3525,-6.365],[53.3465,-6.332],[53.3468,-6.295],[53.3465,-6.275],[53.3472,-6.259],[53.3478,-6.245],[53.3460,-6.220],[53.3435,-6.195]];
const LABELS = [
  ["Phoenix Park", 53.356, -6.329],
  ["O'Connell St", 53.350, -6.260],
  ["Stephen's Grn", 53.338, -6.259],
  ["Terenure", 53.310, -6.285],
  ["UCD / N11", 53.307, -6.221],
  ["Ballsbridge", 53.329, -6.228],
  ["Crumlin", 53.321, -6.318]
];

(function drawMap() {{
  const style = getComputedStyle(document.documentElement);
  ctx.fillStyle = style.getPropertyValue("--background").trim() || "#0f1412";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  ctx.save();
  ctx.strokeStyle = "rgba(56,189,248,0.28)";
  ctx.lineWidth = 2;
  ctx.beginPath();
  LIFFEY.forEach(([la, lo], i) => i ? ctx.lineTo(lonX(lo), latY(la)) : ctx.moveTo(lonX(lo), latY(la)));
  ctx.stroke();
  ctx.restore();

  for (const c of D.cells) {{
    ctx.fillStyle = diffColor(c[2]);
    ctx.globalAlpha = Math.abs(c[2]) >= 40 ? 0.92 : 0.65;
    ctx.fillRect(c[1] * cw + 0.3, (nRows - 1 - c[0]) * ch + 0.3, Math.max(2.5, cw - 0.6), Math.max(2.5, ch - 0.6));
  }}
  ctx.globalAlpha = 1;
  ctx.font = "600 9px system-ui, sans-serif";
  ctx.textAlign = "center";
  LABELS.forEach(([name, la, lo]) => {{
    const x = lonX(lo), y = latY(la);
    const tw = ctx.measureText(name).width + 6;
    ctx.fillStyle = "rgba(15,23,42,0.8)";
    ctx.fillRect(x - tw / 2, y - 10, tw, 12);
    ctx.fillStyle = "#f8fafc";
    ctx.fillText(name, x, y - 1.5);
  }});
}})();

const tip = document.getElementById("tip");
canvas.addEventListener("mousemove", e => {{
  const rect = canvas.getBoundingClientRect();
  const gx = Math.floor(((e.clientX - rect.left) * canvas.width / rect.width) / cw);
  const gy = nRows - 1 - Math.floor(((e.clientY - rect.top) * canvas.height / rect.height) / ch);
  const c = cellMap.get(gy + "," + gx);
  if (!c) {{ tip.style.display = "none"; return; }}
  tip.innerHTML = `<b>${{c[2] > 0 ? "+" : ""}}${{c[2]}}%</b> vs baseline Sun<br>Base: ${{c[3]}}/snap · 26 Oct: ${{c[4]}}/snap`;
  tip.style.display = "block";
  tip.style.left = Math.min(rect.width - 140, e.clientX - rect.left + 8) + "px";
  tip.style.top = Math.max(6, e.clientY - rect.top - 8) + "px";
}});
canvas.addEventListener("mouseleave", () => tip.style.display = "none");

// Marathon timeline SVG
(function() {{
  const W = 280, H = 126, pL = 26, pR = 6, pT = 10, pB = 18;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.m_times.map(x => Math.max(x[1], x[2]))) / 20) * 20;
  const x = i => pL + (i / (D.m_times.length - 1)) * pw;
  const y = v => pT + ph - (v / maxY) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="126">`;
  [0, Math.round(maxY/2), maxY].forEach(v => {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y(v)+3}}" text-anchor="end" font-size="8.5" class="ax">${{v}}</text>`;
  }});
  // Highlight 08:30-15:00 race window
  const iStart = D.m_times.findIndex(r => r[0] === "08:30");
  const iEnd = D.m_times.findIndex(r => r[0] === "15:00");
  if (iStart >= 0 && iEnd > iStart) {{
    s += `<rect x="${{x(iStart)}}" y="${{pT}}" width="${{x(iEnd)-x(iStart)}}" height="${{ph}}" fill="var(--destructive)" opacity="0.10"/>`;
  }}
  const pBase = D.m_times.map((r, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(r[2]).toFixed(1)}}`).join(" ");
  const pMar = D.m_times.map((r, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(r[1]).toFixed(1)}}`).join(" ");
  s += `<path d="${{pBase}}" fill="none" stroke="var(--muted-foreground)" stroke-width="1.6" stroke-dasharray="3,2"/>`;
  s += `<path d="${{pMar}}" fill="none" stroke="var(--destructive)" stroke-width="2.1"/>`;
  ["06:00", "09:00", "12:00", "15:00", "18:00", "21:00"].forEach(lbl => {{
    const idx = D.m_times.findIndex(r => r[0] === lbl);
    if (idx >= 0) s += `<text x="${{x(idx)}}" y="${{H-4}}" text-anchor="middle" font-size="8.5" class="ax">${{lbl.slice(0,2)}}</text>`;
  }});
  s += `</svg>`;
  document.getElementById("mar-tl").innerHTML = s;
}})();

// Hardest hit routes
(function() {{
  const root = document.getElementById("mar-rts");
  D.top_mar_routes.slice(0, 5).forEach(([rt, chg]) => {{
    const el = document.createElement("div");
    el.className = "rt-row";
    el.innerHTML = `<span class="badge">${{rt}}</span><div class="track"><div class="fill" style="width:${{Math.min(100, Math.abs(chg))}}%"></div></div><span style="text-align:right;color:var(--destructive);font-weight:600">${{chg}}%</span>`;
    root.appendChild(el);
  }});
}})();

// Blackout 5-min SVG timeline
(function() {{
  const W = 680, H = 182, pL = 34, pR = 18, pT = 24, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.b_times.map(r => Math.max(r[1], r[2], r[3]))) / 100) * 100;
  const x = i => pL + (i / (D.b_times.length - 1)) * pw;
  const y = v => pT + ph - (v / maxY) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="182">`;
  for (let v = 0; v <= maxY; v += 200) {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-5}}" y="${{y(v)+3}}" text-anchor="end" font-size="9.5" class="ax">${{v}}</text>`;
  }}
  // Shade where DB < 65% of baseline
  D.b_times.forEach((r, i) => {{
    if (r[2] > 100 && r[1] < 0.72 * r[2]) {{
      const bw = pw / D.b_times.length + 0.5;
      s += `<rect x="${{x(i)}}" y="${{pT}}" width="${{bw}}" height="${{ph}}" fill="var(--warning)" opacity="0.14"/>`;
    }}
  }});
  const mkPath = colIdx => D.b_times.map((r, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(r[colIdx]).toFixed(1)}}`).join(" ");
  s += `<path d="${{mkPath(2)}}" fill="none" stroke="var(--muted-foreground)" stroke-width="1.6" stroke-dasharray="4,3"/>`;
  s += `<path d="${{mkPath(3)}}" fill="none" stroke="var(--chart-2)" stroke-width="1.7" opacity="0.85"/>`;
  s += `<path d="${{mkPath(4)}}" fill="none" stroke="var(--chart-3)" stroke-width="1.7" opacity="0.85"/>`;
  s += `<path d="${{mkPath(1)}}" fill="none" stroke="var(--destructive)" stroke-width="2.3"/>`;

  ["08:00","09:00","10:00","11:00","12:00","13:00","14:00","15:00","16:00","17:00","18:00","19:00"].forEach(lbl => {{
    const idx = D.b_times.findIndex(r => r[0] === lbl);
    if (idx >= 0) s += `<text x="${{x(idx)}}" y="${{H-5}}" text-anchor="middle" font-size="9.5" class="ax">${{lbl}}</text>`;
  }});
  // Key forensic callouts
  const iSurv = D.b_times.findIndex(r => r[0] === "12:15");
  const iRest = D.b_times.findIndex(r => r[0] === "14:25");
  if (iSurv >= 0) {{
    s += `<line x1="${{x(iSurv)}}" x2="${{x(iSurv)}}" y1="16" y2="${{y(1)-5}}" stroke="var(--warning)" stroke-width="1.1" stroke-dasharray="2,2"/>`;
    s += `<text x="${{x(iSurv)}}" y="12" text-anchor="middle" font-size="9.5" class="ann">11:05–13:34: only 1 DB bus live (L25 #2122)</text>`;
  }}
  if (iRest >= 0) {{
    s += `<line x1="${{x(iRest)}}" x2="${{x(iRest)}}" y1="16" y2="${{y(D.b_times[iRest][1])-5}}" stroke="var(--warning)" stroke-width="1.1" stroke-dasharray="2,2"/>`;
    s += `<text x="${{x(iRest) + 65}}" y="12" text-anchor="middle" font-size="9.5" class="ann">14:15 restart fails at 14:30</text>`;
  }}
  s += `</svg>`;
  document.getElementById("bo-tl").innerHTML = s;
}})();
</script>
</body>
</html>
"""


def main() -> None:
    d = json.loads(Path("data/historical-audit/special-days.json").read_text())
    inline = build_inline_html(d)
    out_inline = Path("data/historical-audit/special-days-inline.html")
    out_inline.write_text(inline)
    print(f"Wrote {out_inline} ({len(inline):,} bytes)")

    # Also write a standalone browser-friendly version with light/dark theme variables defined
    standalone = inline.replace(
        "<style>",
        """<style>
  :root {
    color-scheme: light dark;
    --background: light-dark(#f8faf9, #0e1412);
    --foreground: light-dark(#15241f, #e7f0ec);
    --muted-foreground: light-dark(#52665e, #93a79e);
    --card: light-dark(#ffffff, #151e1b);
    --popover: light-dark(#ffffff, #18231f);
    --popover-foreground: light-dark(#15241f, #e7f0ec);
    --secondary: light-dark(#eef3f0, #1f2b27);
    --border: light-dark(#d8e2dc, #283630);
    --destructive: #ef4444;
    --warning: #f59e0b;
    --chart-2: #14b8a6;
    --chart-3: #a855f7;
    --radius: 10px;
  }
  body { background: var(--background); max-width: 960px; margin: 0 auto; padding: 24px 18px 40px; }""",
        1,
    )
    out_full = Path("data/historical-audit/special-days-report.html")
    out_full.write_text(standalone)
    print(f"Wrote {out_full} ({len(standalone):,} bytes)")


if __name__ == "__main__":
    main()
