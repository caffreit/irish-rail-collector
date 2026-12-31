"""Render standalone and inline HTML visuals from data/historical-audit/fleet-pulse.json.

Run with:
    python3 scripts/render_fleet_pulse.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_inline_html(d: dict) -> str:
    wk = d["pulse_curves"]["weekday"]
    sat = d["pulse_curves"]["saturday"]
    sun = d["pulse_curves"]["sunday"]
    # 96 15-min points: [time, db, be, ga, gac, wf, wk_tot, sat_tot, sun_tot]
    pulse = [
        [
            wk[i]["time"],
            wk[i]["Dublin Bus"],
            wk[i]["Bus Éireann"],
            wk[i]["Go-Ahead Dublin"],
            wk[i]["Go-Ahead Commuter"],
            wk[i]["Waterford City"],
            wk[i]["total"],
            sat[i]["total"],
            sun[i]["total"],
        ]
        for i in range(96)
    ]

    compact = {
        "meta": d["meta"],
        "pulse": pulse,
        "ops": [
            [
                o["operator"],
                o["monthly_fleet"],
                o["pvr_weekday"],
                o["spare_ratio_pct"],
                o["med_daily_hrs"],
                o["med_daily_km"],
                o["interline_pct"],
                o["ta_med_min"],
            ]
            for o in d["operators"]
        ],
        "overnight": [
            [r["short_name"], r["agency_id"], r["wk_night_vhrs"], r["wknd_night_vhrs"]]
            for r in d["overnight_routes"][:8]
        ],
        "turnaround": [
            [h["hour"], h["p50_min"], h["tight_under_8m_pct"]]
            for h in d["hourly_turnaround"]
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
  .leg {{ display: flex; gap: 10px; flex-wrap: wrap; font-size: 10px; color: var(--muted-foreground); margin-top: 6px; }}
  .sw {{ width: 8px; height: 8px; border-radius: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  .sw-line {{ width: 11px; height: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  .two-col {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 560px) {{
    .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .two-col {{ grid-template-columns: 1fr; }}
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: 6px 5px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ color: var(--muted-foreground); font-weight: 600; font-size: 10.5px; }}
  th.num, td.num {{ text-align: right; }}
  .on-list {{ display: flex; flex-direction: column; gap: 6px; }}
  .on-row {{ display: grid; grid-template-columns: 40px 1fr 86px; gap: 7px; align-items: center; }}
  .badge {{
    display: inline-flex; justify-content: center; font-weight: 700; font-size: 10.5px;
    padding: 2px 5px; border-radius: 4px; background: var(--secondary); border: 1px solid var(--border);
  }}
  .track {{ height: 8px; background: var(--secondary); border-radius: 3px; overflow: hidden; position: relative; }}
  .on-stat {{ text-align: right; font-size: 10.5px; color: var(--muted-foreground); font-variant-numeric: tabular-nums; }}
  .on-stat b {{ color: var(--foreground); }}
  svg text.ax {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--muted-foreground); }}
  svg text.ann {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--foreground); font-weight: 600; }}
</style>
</head>
<body>
<div class="stack">
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">24-Hour National Bus Fleet Pulse (15-min resolution, Oct 2025)</div>
        <div class="sub">Simultaneous active buses in service: Weekday stacked by operator vs. Saturday &amp; Sunday totals</div>
      </div>
    </div>
    <div id="pulse-svg" style="height:184px"></div>
    <div class="leg">
      <span><span class="sw" style="background:var(--chart-1)"></span>Dublin Bus</span>
      <span><span class="sw" style="background:var(--chart-2)"></span>Bus Éireann</span>
      <span><span class="sw" style="background:var(--chart-3)"></span>Go-Ahead Dublin</span>
      <span><span class="sw" style="background:var(--chart-4)"></span>Commuter + Waterford</span>
      <span><span class="sw-line" style="background:var(--warning)"></span>Saturday total</span>
      <span><span class="sw-line" style="background:var(--muted-foreground)"></span>Sunday total</span>
    </div>
  </div>

  <div class="two-col">
    <div class="card">
      <div class="title" style="margin-bottom:2px">Overnight 24-Hour Backbone (01:00–04:30)</div>
      <div class="sub" style="margin-bottom:8px">Avg vehicle-hours/night: Weekday (blue) vs. Fri/Sat night (purple)</div>
      <div class="on-list" id="overnight"></div>
    </div>

    <div class="card">
      <div class="title" style="margin-bottom:2px">Terminus Turnaround Squeeze (Weekdays)</div>
      <div class="sub" style="margin-bottom:6px">Median layover min (line) &amp; % tight turnarounds &lt;8 min (bars)</div>
      <div id="ta-svg" style="height:158px"></div>
      <div class="leg" style="margin-top:4px">
        <span><span class="sw" style="background:var(--destructive);opacity:0.75"></span>Tight &lt;8 min (%)</span>
        <span><span class="sw-line" style="background:var(--chart-1)"></span>Median layover (min)</span>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="head" style="margin-bottom:6px">
      <div>
        <div class="title">Operator Fleet Utilisation &amp; Shift Scorecard</div>
        <div class="sub">Monthly active vehicles, weekday PVR, spare ratio, median daily hours &amp; km/bus, multi-route interlining, &amp; layover</div>
      </div>
    </div>
    <table id="op-tbl"></table>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const fmt = new Intl.NumberFormat("en-IE");
const opTag = id => id === "1" ? "DB" : (id === "3" ? "GA" : (id === "2" ? "BÉ" : id));

[
  [fmt.format(Math.round(D.meta.national_pvr)), `Weekday PVR at ${{D.meta.national_pvr_time}}`],
  [fmt.format(D.meta.national_monthly_fleet), `Distinct vehicles in Oct`],
  [`${{fmt.format(Math.round(D.meta.national_pvr - D.meta.national_midday))}}`, `Peak-only buses off at midday`],
  [`${{Math.round(D.meta.national_overnight_wk)}} / ${{Math.round(D.meta.national_overnight_sat)}}`, `Active 02:00–04:00 (Wk / Sat)`]
].forEach(([v, l]) => {{
  const el = document.createElement("div");
  el.className = "kpi";
  el.innerHTML = `<div class="kpi-val">${{v}}</div><div class="kpi-lbl">${{l}}</div>`;
  document.getElementById("kpis").appendChild(el);
}});

// 24h stacked area pulse
(function() {{
  const W = 680, H = 184, pL = 36, pR = 12, pT = 18, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.pulse.map(p => p[6])) / 200) * 200;
  const x = i => pL + (i / 95) * pw;
  const y = v => pT + ph - (v / maxY) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="184">`;
  for (let v = 0; v <= maxY; v += 400) {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y(v)}}" y2="${{y(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-5}}" y="${{y(v)+3}}" text-anchor="end" font-size="9" class="ax">${{v}}</text>`;
  }}
  // Stacked layers: DB, BE, GA, (GAC+WF)
  const layers = [
    [p => 0, p => p[1], "var(--chart-1)", 0.72],
    [p => p[1], p => p[1] + p[2], "var(--chart-2)", 0.68],
    [p => p[1] + p[2], p => p[1] + p[2] + p[3], "var(--chart-3)", 0.75],
    [p => p[1] + p[2] + p[3], p => p[6], "var(--chart-4)", 0.80]
  ];
  layers.forEach(([lo, hi, col, op]) => {{
    const top = D.pulse.map((p, i) => `${{x(i).toFixed(1)}},${{y(hi(p)).toFixed(1)}}`).join(" ");
    const bot = [...D.pulse].reverse().map((p, ri) => `${{x(95 - ri).toFixed(1)}},${{y(lo(p)).toFixed(1)}}`).join(" ");
    s += `<polygon points="${{top}} ${{bot}}" fill="${{col}}" opacity="${{op}}"/>`;
  }});
  const satPath = D.pulse.map((p, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(p[7]).toFixed(1)}}`).join(" ");
  const sunPath = D.pulse.map((p, i) => `${{i?'L':'M'}}${{x(i).toFixed(1)}},${{y(p[8]).toFixed(1)}}`).join(" ");
  s += `<path d="${{satPath}}" fill="none" stroke="var(--warning)" stroke-width="1.7" stroke-dasharray="4,3"/>`;
  s += `<path d="${{sunPath}}" fill="none" stroke="var(--muted-foreground)" stroke-width="1.5" stroke-dasharray="2,2"/>`;

  // Annotate PVR
  const pvrIdx = D.pulse.reduce((bi, p, i, arr) => p[6] > arr[bi][6] ? i : bi, 0);
  s += `<circle cx="${{x(pvrIdx)}}" cy="${{y(D.pulse[pvrIdx][6])}}" r="3" fill="var(--foreground)"/>`;
  s += `<text x="${{x(pvrIdx) + 6}}" y="${{y(D.pulse[pvrIdx][6]) - 4}}" font-size="9" class="ann">Peak ${{Math.round(D.pulse[pvrIdx][6])}} at ${{D.pulse[pvrIdx][0]}}</text>`;

  [0, 12, 24, 36, 48, 60, 72, 84, 95].forEach(i => {{
    s += `<text x="${{x(i)}}" y="${{H-5}}" text-anchor="middle" font-size="9" class="ax">${{D.pulse[i][0].slice(0,2)}}:00</text>`;
  }});
  s += `</svg>`;
  document.getElementById("pulse-svg").innerHTML = s;
}})();

// Overnight routes
const maxOn = Math.max(...D.overnight.map(r => Math.max(r[2], r[3])), 10);
const onRoot = document.getElementById("overnight");
D.overnight.forEach(([rt, op, wkH, wkndH]) => {{
  const el = document.createElement("div");
  el.className = "on-row";
  el.innerHTML = `<span class="badge">${{rt}}</span>
    <div class="track">
      <div style="position:absolute;left:0;top:0;bottom:0;width:${{(wkndH/maxOn*100).toFixed(1)}}%;background:var(--chart-4);opacity:0.85"></div>
      <div style="position:absolute;left:0;top:0;bottom:0;width:${{(wkH/maxOn*100).toFixed(1)}}%;background:var(--chart-1)"></div>
    </div>
    <div class="on-stat">${{opTag(op)}} · <b>${{wkH}}h</b> / ${{wkndH}}h</div>`;
  onRoot.appendChild(el);
}});

// Turnaround hourly chart (dual visual: bars = % tight <8m, line = median min)
(function() {{
  const W = 310, H = 158, pL = 26, pR = 26, pT = 12, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxPct = 40, maxMin = 24;
  const step = pw / D.turnaround.length;
  const yPct = v => pT + ph - (Math.min(maxPct, v) / maxPct) * ph;
  const yMin = v => pT + ph - (Math.min(maxMin, v) / maxMin) * ph;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="158">`;
  [0, 20, 40].forEach(v => {{
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{yPct(v)}}" y2="${{yPct(v)}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{yPct(v)+3}}" text-anchor="end" font-size="8.5" class="ax">${{v}}%</text>`;
  }});
  [0, 12, 24].forEach(m => {{
    s += `<text x="${{W-pR+4}}" y="${{yMin(m)+3}}" text-anchor="start" font-size="8.5" class="ax">${{m}}m</text>`;
  }});
  D.turnaround.forEach(([hr, med, tight], i) => {{
    const x = pL + i * step + 2, w = Math.max(4, step - 4);
    s += `<rect x="${{x}}" y="${{yPct(tight)}}" width="${{w}}" height="${{pT+ph-yPct(tight)}}" rx="1.5" fill="var(--destructive)" opacity="0.65"/>`;
    if (hr % 3 === 0 || hr === 22) {{
      s += `<text x="${{x+w/2}}" y="${{H-5}}" text-anchor="middle" font-size="8.5" class="ax">${{String(hr).padStart(2,"0")}}</text>`;
    }}
  }});
  const lPath = D.turnaround.map((h, i) => `${{i?'L':'M'}}${{(pL + i * step + step/2).toFixed(1)}},${{yMin(h[1]).toFixed(1)}}`).join(" ");
  s += `<path d="${{lPath}}" fill="none" stroke="var(--chart-1)" stroke-width="2.1"/>`;
  s += `</svg>`;
  document.getElementById("ta-svg").innerHTML = s;
}})();

// Operator table
document.getElementById("op-tbl").innerHTML =
  `<thead><tr><th>Operator</th><th class="num">Fleet</th><th class="num">PVR</th><th class="num">Spare</th><th class="num">Med/Day</th><th class="num">Interline</th><th class="num">Turnaround</th></tr></thead><tbody>` +
  D.ops.map(([name, fl, pvr, sp, hrs, km, il, ta]) => `<tr>
    <td><b>${{name}}</b></td>
    <td class="num">${{fmt.format(fl)}}</td>
    <td class="num">${{Math.round(pvr)}}</td>
    <td class="num">${{sp.toFixed(1)}}%</td>
    <td class="num">${{hrs}}h · ${{Math.round(km)}} km</td>
    <td class="num">${{il.toFixed(0)}}%</td>
    <td class="num">${{ta != null ? Math.round(ta) + "m" : "—"}}</td>
  </tr>`).join("") + `</tbody>`;
</script>
</body>
</html>
"""


def main() -> None:
    d = json.loads(Path("data/historical-audit/fleet-pulse.json").read_text())
    inline = build_inline_html(d)
    p_in = Path("data/historical-audit/fleet-pulse-inline.html")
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
    --secondary: light-dark(#eef3f0, #1f2b27);
    --border: light-dark(#d8e2dc, #283630);
    --destructive: #ef4444;
    --warning: #f59e0b;
    --chart-1: #3b82f6;
    --chart-2: #14b8a6;
    --chart-3: #f59e0b;
    --chart-4: #a855f7;
    --radius: 10px;
  }
  body { background: var(--background); max-width: 960px; margin: 0 auto; padding: 24px 18px 40px; }""",
        1,
    )
    p_st = Path("data/historical-audit/fleet-pulse-report.html")
    p_st.write_text(standalone)
    print(f"Wrote {p_in} ({p_in.stat().st_size:,} B) and {p_st} ({p_st.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
