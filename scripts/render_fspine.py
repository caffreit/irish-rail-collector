"""Render standalone and inline HTML visuals for BusConnects Phase 7 (F-Spine) launch impact.

Run with:
    python3 scripts/render_fspine.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_inline_html(d: dict) -> str:
    b, a = d["before"], d["after"]
    vhrs_chg = round((a["target_daily_vhrs"] - b["target_daily_vhrs"]) / max(1, b["target_daily_vhrs"]) * 100.0, 1)
    ctrl_vhrs_chg = round((a["control_daily_vhrs"] - b["control_daily_vhrs"]) / max(1, b["control_daily_vhrs"]) * 100.0, 1)
    night_chg = round((a["target_night_vhrs"] - b["target_night_vhrs"]) / max(0.1, b["target_night_vhrs"]) * 100.0, 0)
    pvr_chg = round((a["target_pvr"] - b["target_pvr"]) / max(1, b["target_pvr"]) * 100.0, 1)

    compact = {
        "kpi": {
            "vhrs_b": b["target_daily_vhrs"],
            "vhrs_a": a["target_daily_vhrs"],
            "vhrs_chg": vhrs_chg,
            "ctrl_chg": ctrl_vhrs_chg,
            "night_b": b["target_night_vhrs"],
            "night_a": a["target_night_vhrs"],
            "night_chg": night_chg,
            "pvr_b": b["target_pvr"],
            "pvr_a": a["target_pvr"],
            "pvr_chg": pvr_chg,
            "ot_b": b["target_metrics"]["punctuality"]["ontime_pct"],
            "ot_a": a["target_metrics"]["punctuality"]["ontime_pct"],
            "ctrl_ot_b": b["control_metrics"]["punctuality"]["ontime_pct"],
            "ctrl_ot_a": a["control_metrics"]["punctuality"]["ontime_pct"],
        },
        "grid_meta": d["meta"]["grid"],
        "cells": [[c["gy"], c["gx"], c["pct_chg"], c["before"], c["after"]] for c in d["grid_diff"]],
        "curve_b": b["target_curve"],
        "curve_a": a["target_curve"],
        "week1": [
            [
                w["dow"],
                w["date"][-2:],
                w["target_punc"]["ontime_pct"],
                w["control_punc"]["ontime_pct"],
                w["zero_pct"],
                w["vhrs"],
            ]
            for w in d["week1_daily"]
        ],
        "routes": [
            [
                r["route"],
                r["daily_trips"],
                r["punctuality"]["ontime_pct"],
                r["punctuality"]["sev_late_10_pct"],
                r["zero_pct"],
                r["ghost_trip_pct"],
            ]
            for r in d["new_routes"]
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
  .head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }}
  .title {{ font-size: 13px; font-weight: 600; }}
  .sub {{ font-size: 11px; color: var(--muted-foreground); }}
  .map-split {{ display: grid; grid-template-columns: 1.12fr 0.88fr; gap: 12px; align-items: stretch; }}
  .two-col {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 580px) {{
    .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .map-split, .two-col {{ grid-template-columns: 1fr; }}
  }}
  .map-box {{
    position: relative; border-radius: calc(var(--radius) - 2px);
    overflow: hidden; border: 1px solid var(--border); background: var(--background);
  }}
  canvas {{ display: block; width: 100%; height: 275px; cursor: crosshair; }}
  #tip {{
    position: absolute; pointer-events: none; display: none;
    background: var(--popover); color: var(--popover-foreground);
    border: 1px solid var(--border); border-radius: 6px;
    padding: 5px 8px; font-size: 11px; font-variant-numeric: tabular-nums;
    z-index: 5; box-shadow: 0 4px 12px rgba(0,0,0,0.3);
  }}
  .scale {{ display: inline-flex; align-items: center; gap: 6px; font-size: 10.5px; color: var(--muted-foreground); margin-top: 6px; }}
  .grad {{ width: 110px; height: 8px; border-radius: 4px; display: inline-block; }}
  .leg {{ display: flex; gap: 10px; flex-wrap: wrap; font-size: 10px; color: var(--muted-foreground); margin-top: 5px; }}
  .sw {{ width: 8px; height: 8px; border-radius: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  .sw-line {{ width: 11px; height: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: 5px 4px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ color: var(--muted-foreground); font-weight: 600; font-size: 10.5px; }}
  th.num, td.num {{ text-align: right; }}
  .badge {{
    display: inline-block; font-weight: 700; font-size: 10.5px; padding: 1px 6px;
    border-radius: 4px; background: var(--secondary); border: 1px solid var(--border);
  }}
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
        <div class="title">BusConnects Phase 7 (F-Spine) Launch: Spatial Frequency Winners &amp; Losers</div>
        <div class="sub">Clean-GPS After (23–24 Oct) vs. Before (7–13 Oct) · All Dublin Bus daytime observations (~240 m grid)</div>
      </div>
    </div>
    <div class="map-split">
      <div>
        <div class="map-box">
          <canvas id="fmap" width="430" height="275"></canvas>
          <div id="tip"></div>
        </div>
        <div class="scale">
          <span>-60%+ (less)</span>
          <span class="grad" style="background:linear-gradient(90deg,#dc2626,#f97316,#475569,#14b8a6,#06b6d4)"></span>
          <span>+60%+ (new/more)</span>
        </div>
      </div>
      <div style="display:flex;flex-direction:column;justify-content:space-between;gap:10px">
        <div>
          <div class="title" style="font-size:12px">24-Hour Fleet Pulse: 8 New vs. 10 Retired</div>
          <div class="sub" style="margin-bottom:4px">Simultaneous active buses across Phase 7 routes</div>
          <div id="pulse24" style="height:132px"></div>
          <div class="leg">
            <span><span class="sw-line" style="background:var(--chart-2)"></span>After (F1–F3, 23, 24, 80, 82, L89)</span>
            <span><span class="sw-line" style="background:var(--muted-foreground)"></span>Before (10 legacy routes)</span>
          </div>
        </div>
        <div>
          <div class="title" style="font-size:12px">Week-1 Teething: Origin On-Time %</div>
          <div class="sub" style="margin-bottom:4px">Mon–Tue hit by 14–22 Oct (0,0) bug; Thu–Fri clean</div>
          <div id="teething" style="height:98px"></div>
        </div>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="head" style="margin-bottom:6px">
      <div>
        <div class="title">Clean-GPS Scorecard: All 8 Newly Launched Phase 7 Routes (Thu 23 – Fri 24 Oct 2025)</div>
        <div class="sub">Post-patch baseline after the 14–22 Oct Null-Island bug was fixed · trips/day, origin on-time (&minus;1..+5:59), &gt;10m late, (0,0), &amp; ghosts</div>
      </div>
    </div>
    <table id="rt-tbl"></table>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const K = D.kpi;

[
  [`${{K.vhrs_chg >= 0 ? "+" : ""}}${{K.vhrs_chg}}%`, `Daily veh-hrs (${{Math.round(K.vhrs_b)}}→${{Math.round(K.vhrs_a)}}h; ctrl ${{K.ctrl_chg >= 0 ? "+" : ""}}${{K.ctrl_chg}}%)`],
  [`${{K.night_b}}→${{K.night_a}}h`, `Overnight 00:00–05:00 veh-hrs`],
  [`${{K.pvr_chg >= 0 ? "+" : ""}}${{K.pvr_chg}}%`, `Weekday PVR (${{Math.round(K.pvr_b)}}→${{Math.round(K.pvr_a)}} buses)`],
  [`${{K.ot_b}}%→${{K.ot_a}}%`, `Origin on-time (ctrl ${{K.ctrl_ot_b}}%→${{K.ctrl_ot_a}}%)`]
].forEach(([v, l]) => {{
  const el = document.createElement("div");
  el.className = "kpi";
  el.innerHTML = `<div class="kpi-val">${{v}}</div><div class="kpi-lbl">${{l}}</div>`;
  document.getElementById("kpis").appendChild(el);
}});

// Spatial map
const G = D.grid_meta;
const nRows = Math.round((G.lat_max - G.lat_min) / G.dlat);
const nCols = Math.round((G.lon_max - G.lon_min) / G.dlon);
const canvas = document.getElementById("fmap");
const ctx = canvas.getContext("2d");
const cw = canvas.width / nCols, ch = canvas.height / nRows;
const cellMap = new Map();
D.cells.forEach(c => cellMap.set(c[0] + "," + c[1], c));

function diffCol(p) {{
  if (p <= -55) return "#dc2626";
  if (p <= -22) return "#f97316";
  if (p < 22) return "rgba(148,163,184,0.28)";
  if (p < 55) return "#14b8a6";
  return "#06b6d4";
}}
const lonX = lo => ((lo - G.lon_min) / (G.lon_max - G.lon_min)) * canvas.width;
const latY = la => (1 - (la - G.lat_min) / (G.lat_max - G.lat_min)) * canvas.height;
const LABELS = [
  ["IKEA / Ballymun", 53.407, -6.272],
  ["Charlestown", 53.403, -6.305],
  ["Finglas", 53.389, -6.298],
  ["Phibsborough", 53.361, -6.272],
  ["City Centre", 53.346, -6.259],
  ["Liffey Valley", 53.353, -6.388],
  ["Kimmage", 53.318, -6.295],
  ["Tallaght", 53.287, -6.369],
  ["Kiltipper", 53.274, -6.355]
];

(function() {{
  const style = getComputedStyle(document.documentElement);
  ctx.fillStyle = style.getPropertyValue("--background").trim() || "#0f1412";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  for (const c of D.cells) {{
    ctx.fillStyle = diffCol(c[2]);
    ctx.globalAlpha = Math.abs(c[2]) >= 22 ? 0.92 : 0.55;
    ctx.fillRect(c[1] * cw + 0.3, (nRows - 1 - c[0]) * ch + 0.3, Math.max(2.5, cw - 0.6), Math.max(2.5, ch - 0.6));
  }}
  ctx.globalAlpha = 1;
  ctx.font = "600 8.5px system-ui, sans-serif";
  ctx.textAlign = "center";
  LABELS.forEach(([name, la, lo]) => {{
    const x = lonX(lo), y = latY(la);
    const tw = ctx.measureText(name).width + 6;
    ctx.fillStyle = "rgba(15,23,42,0.82)";
    ctx.fillRect(x - tw / 2, y - 9.5, tw, 11.5);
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
  tip.innerHTML = `<b>${{c[2] > 0 ? "+" : ""}}${{c[2]}}%</b> bus frequency<br>Before: ${{c[3]}}/snap · After: ${{c[4]}}/snap`;
  tip.style.display = "block";
  tip.style.left = Math.min(rect.width - 140, e.clientX - rect.left + 8) + "px";
  tip.style.top = Math.max(6, e.clientY - rect.top - 8) + "px";
}});
canvas.addEventListener("mouseleave", () => tip.style.display = "none");

// 24h pulse Before vs After
(function() {{
  const W = 280, H = 132, pL = 26, pR = 6, pT = 10, pB = 18;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.curve_a, ...D.curve_b) / 25) * 25;
  const x = i => pL + (i / 95) * pw;
  const y = v => pT + ph - (v / maxY) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="132">`;
  [0, Math.round(maxY/2), maxY].forEach(v => {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y(v)+3}}" text-anchor="end" font-size="8.5" class="ax">${{v}}</text>`;
  }});
  const pB_d = D.curve_b.map((v, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(v).toFixed(1)}}`).join(" ");
  const pA_d = D.curve_a.map((v, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(v).toFixed(1)}}`).join(" ");
  s += `<path d="${{pB_d}}" fill="none" stroke="var(--muted-foreground)" stroke-width="1.6" stroke-dasharray="3,2"/>`;
  s += `<path d="${{pA_d}}" fill="none" stroke="var(--chart-2)" stroke-width="2.1"/>`;
  [0, 24, 48, 72, 95].forEach(i => {{
    s += `<text x="${{x(i)}}" y="${{H-4}}" text-anchor="middle" font-size="8.5" class="ax">${{String(Math.floor(i/4)).padStart(2,"0")}}</text>`;
  }});
  s += `</svg>`;
  document.getElementById("pulse24").innerHTML = s;
}})();

// Week-1 teething bars
(function() {{
  const W = 280, H = 98, pL = 26, pR = 6, pT = 12, pB = 18;
  const pw = W - pL - pR, ph = H - pT - pB;
  const y = v => pT + ph - (v / 100) * ph;
  const step = pw / D.week1.length;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="98">`;
  [0, 50, 100].forEach(v => {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y(v)+3}}" text-anchor="end" font-size="8" class="ax">${{v}}%</text>`;
  }});
  D.week1.forEach(([dow, dd, ot, ctrl], i) => {{
    const x = pL + i * step + 8, w = step - 16;
    s += `<rect x="${{x}}" y="${{y(ot)}}" width="${{w}}" height="${{pT+ph-y(ot)}}" rx="2" fill="var(--chart-1)" opacity="0.85"/>`;
    s += `<text x="${{x+w/2}}" y="${{y(ot)-3}}" text-anchor="middle" font-size="8" class="vl">${{ot}}%</text>`;
    s += `<text x="${{x+w/2}}" y="${{H-4}}" text-anchor="middle" font-size="8.5" class="ax">${{dow}} ${{dd}}</text>`;
  }});
  const cPath = D.week1.map((w, i) => `${{i?'L':'M'}}${{(pL + i * step + step/2).toFixed(1)}},${{y(w[3]).toFixed(1)}}`).join(" ");
  s += `<path d="${{cPath}}" fill="none" stroke="var(--warning)" stroke-width="1.8" stroke-dasharray="3,2"/>`;
  s += `</svg>`;
  document.getElementById("teething").innerHTML = s;
}})();

// Route table
document.getElementById("rt-tbl").innerHTML =
  `<thead><tr><th>Route</th><th class="num">Trips/Day</th><th class="num">On-Time %</th><th class="num">&gt;10m Late</th><th class="num">(0,0) Null Island</th><th class="num">Ghost Trips</th></tr></thead><tbody>` +
  D.routes.map(([rt, tr, ot, l10, zc, gh]) => `<tr>
    <td><span class="badge">${{rt}}</span></td>
    <td class="num">${{Math.round(tr)}}</td>
    <td class="num"><b>${{ot}}%</b></td>
    <td class="num">${{l10}}%</td>
    <td class="num">${{zc}}%</td>
    <td class="num">${{gh}}%</td>
  </tr>`).join("") + `</tbody>`;
</script>
</body>
</html>
"""


def main() -> None:
    d = json.loads(Path("data/historical-audit/fspine-impact.json").read_text())
    inline = build_inline_html(d)
    p_in = Path("data/historical-audit/fspine-impact-inline.html")
    p_in.write_text(inline)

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
    --chart-1: #3b82f6;
    --chart-2: #14b8a6;
    --radius: 10px;
  }
  body { background: var(--background); max-width: 960px; margin: 0 auto; padding: 24px 18px 40px; }""",
        1,
    )
    p_st = Path("data/historical-audit/fspine-impact-report.html")
    p_st.write_text(standalone)
    print(f"Wrote {p_in} ({p_in.stat().st_size:,} B) and {p_st} ({p_st.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
