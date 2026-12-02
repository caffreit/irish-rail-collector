"""Render standalone and inline HTML reports from data/historical-audit/ghost-buses.json.

Run with:
    python3 scripts/render_ghost_buses.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_inline_html(d: dict) -> str:
    compact = {
        "meta": d["meta"],
        "ops": d["operator_scorecard"],
        "hourly": [[h["hour"], h["stale_2m_pct"], h["stale_5m_pct"], h["zero_coord_pct"]] for h in d["hourly"]],
        "haunted": [
            [
                r["short_name"],
                r["agency_id"],
                r["stale_2m_pct"],
                r["zero_coord_pct"],
                r["stationary_ghost_pct"],
                r["haunted_score"],
            ]
            for r in d["haunted_routes"][:8]
        ],
        "null_vehs": d["top_null_island_vehs"][:4],
        "zombies": d["extreme_zombies"][:3],
        "teleports": d["extreme_teleports"][:3],
        "tt": d["top_time_travel_vehs"][:3],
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
  .two-col {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 560px) {{
    .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .two-col {{ grid-template-columns: 1fr; }}
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: 6px 5px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ color: var(--muted-foreground); font-weight: 600; font-size: 10.5px; }}
  th.num, td.num {{ text-align: right; }}
  .pill {{
    display: inline-block; padding: 1px 6px; border-radius: 4px;
    font-weight: 650; font-size: 10.5px; font-variant-numeric: tabular-nums;
  }}
  .h-rows {{ display: flex; flex-direction: column; gap: 6px; }}
  .h-row {{ display: grid; grid-template-columns: 40px 1fr 112px; gap: 7px; align-items: center; }}
  .badge {{
    display: inline-flex; justify-content: center; font-weight: 700; font-size: 10.5px;
    padding: 2px 5px; border-radius: 4px; background: var(--secondary); border: 1px solid var(--border);
  }}
  .track {{ height: 8px; background: var(--secondary); border-radius: 3px; overflow: hidden; display: flex; }}
  .h-stat {{ text-align: right; font-size: 10.5px; color: var(--muted-foreground); font-variant-numeric: tabular-nums; }}
  .h-stat b {{ color: var(--foreground); }}
  .shame-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }}
  @media (max-width: 560px) {{ .shame-grid {{ grid-template-columns: 1fr; }} }}
  .shame {{
    background: var(--secondary); border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px); padding: 9px 10px;
  }}
  .shame-tag {{ font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 3px; }}
  .shame-main {{ font-size: 12px; font-weight: 700; color: var(--foreground); }}
  .shame-sub {{ font-size: 10.5px; color: var(--muted-foreground); margin-top: 2px; font-variant-numeric: tabular-nums; }}
  .leg {{ display: flex; gap: 10px; flex-wrap: wrap; font-size: 10px; color: var(--muted-foreground); margin-top: 6px; }}
  .sw {{ width: 8px; height: 8px; border-radius: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  svg text.ax {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--muted-foreground); }}
</style>
</head>
<body>
<div class="stack">
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Operator RTPI Telemetry Health Scorecard (Oct 2025 · 30.5M sampled rows)</div>
        <div class="sub">Fresh (&le;60s) vs. stale (&gt;2m / &gt;5m), Null Island (0,0) drops, stationary ghost trips (&ge;5m, &lt;150m), &amp; teleports</div>
      </div>
    </div>
    <table id="op-tbl"></table>
  </div>

  <div class="two-col">
    <div class="card">
      <div class="title" style="margin-bottom:2px">Most &ldquo;Haunted&rdquo; Routes</div>
      <div class="sub" style="margin-bottom:8px">Highest combined stale-feed, Null Island &amp; ghost-trip rates</div>
      <div class="h-rows" id="haunted"></div>
      <div class="leg">
        <span><span class="sw" style="background:var(--warning)"></span>Stale &gt;2m</span>
        <span><span class="sw" style="background:var(--destructive)"></span>Stationary ghost trips</span>
        <span><span class="sw" style="background:var(--chart-4)"></span>(0,0) Null Island</span>
      </div>
    </div>

    <div class="card">
      <div class="title" style="margin-bottom:2px">Stale GPS rate by Dublin clock hour</div>
      <div class="sub" style="margin-bottom:8px">% of live feed positions older than 2 min (orange) &amp; 5 min (red)</div>
      <div id="hourly" style="height:158px"></div>
      <div class="leg">
        <span><span class="sw" style="background:var(--warning)"></span>Stale &gt;2 min</span>
        <span><span class="sw" style="background:var(--destructive)"></span>Severe stale &gt;5 min</span>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="head" style="margin-bottom:8px">
      <div>
        <div class="title">Hall of Shame: Wildest Individual Ghost-Bus Specimens</div>
        <div class="sub">Actual vehicles caught in the Oct 2025 NTA live feed</div>
      </div>
    </div>
    <div class="shame-grid" id="shame"></div>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const fmt = new Intl.NumberFormat("en-IE");
const opTag = id => id === "1" ? "DB" : (id === "3" ? "GA" : (id === "2" ? "BÉ" : id));

[
  [`${{D.meta.stale_2m_pct}}%`, `Positions stale &gt;2 min`],
  [fmt.format(D.meta.zero_coord_rows), `Null Island (0,0) pings (${{D.meta.zero_coord_pct}}%)`],
  [`${{D.meta.stationary_ghost_pct}}%`, `Stationary ghost trips (${{fmt.format(D.meta.stationary_ghost_trips)}})`],
  [fmt.format(D.meta.teleport_trips), `Trips with &gt;3 km teleports`]
].forEach(([v, l]) => {{
  const el = document.createElement("div");
  el.className = "kpi";
  el.innerHTML = `<div class="kpi-val">${{v}}</div><div class="kpi-lbl">${{l}}</div>`;
  document.getElementById("kpis").appendChild(el);
}});

// Operator table
function freshColor(p) {{
  return p >= 90 ? "var(--chart-2)" : (p >= 80 ? "var(--warning)" : "var(--destructive)");
}}
document.getElementById("op-tbl").innerHTML =
  `<thead><tr><th>Operator</th><th class="num">Fresh &le;60s</th><th class="num">Stale &gt;2m</th><th class="num">&gt;5m</th><th class="num">(0,0)</th><th class="num">Ghost Trips</th><th class="num">Teleports</th></tr></thead><tbody>` +
  D.ops.map(o => `<tr>
    <td><b>${{o.operator}}</b></td>
    <td class="num"><span class="pill" style="background:${{freshColor(o.fresh_60s_pct)}};color:#08120e">${{o.fresh_60s_pct.toFixed(1)}}%</span></td>
    <td class="num">${{o.stale_2m_pct.toFixed(1)}}%</td>
    <td class="num">${{o.stale_5m_pct.toFixed(1)}}%</td>
    <td class="num">${{o.zero_coord_pct.toFixed(2)}}%</td>
    <td class="num">${{o.stationary_ghost_pct.toFixed(1)}}%</td>
    <td class="num">${{fmt.format(o.teleport_trips)}}</td>
  </tr>`).join("") + `</tbody>`;

// Haunted routes
const maxScore = Math.max(...D.haunted.map(r => r[2] + r[4] + r[3]), 30);
const hRoot = document.getElementById("haunted");
D.haunted.forEach(([rt, op, st2, zc, gh]) => {{
  const el = document.createElement("div");
  el.className = "h-row";
  el.innerHTML = `<span class="badge">${{rt}}</span>
    <div>
      <div class="track">
        <div style="width:${{(st2/maxScore*100).toFixed(1)}}%;background:var(--warning)" title="Stale >2m: ${{st2}}%"></div>
        <div style="width:${{(gh/maxScore*100).toFixed(1)}}%;background:var(--destructive)" title="Ghost trips: ${{gh}}%"></div>
        <div style="width:${{(zc/maxScore*100).toFixed(1)}}%;background:var(--chart-4)" title="Null Island (0,0): ${{zc}}%"></div>
      </div>
    </div>
    <div class="h-stat"><b>${{zc.toFixed(1)}}%</b> (0,0)<br>${{st2}}% st · ${{gh}}% gh</div>`;
  hRoot.appendChild(el);
}});

// Hourly stale chart
(function() {{
  const W = 310, H = 158, pL = 26, pR = 6, pT = 10, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.hourly.map(h => h[1])) / 10) * 10;
  const step = pw / D.hourly.length;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="158">`;
  for (let v = 0; v <= maxY; v += 10) {{
    const y = pT + ph - (v / maxY) * ph;
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y}}" y2="${{y}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y+3}}" text-anchor="end" font-size="8.5" class="ax">${{v}}%</text>`;
  }}
  D.hourly.forEach(([hr, st2, st5], i) => {{
    const x = pL + i * step + 1, w = Math.max(3, step - 2);
    const h2 = (st2 / maxY) * ph, h5 = (st5 / maxY) * ph;
    s += `<rect x="${{x}}" y="${{pT+ph-h2}}" width="${{w}}" height="${{h2}}" rx="1" fill="var(--warning)" opacity="0.85"/>`;
    s += `<rect x="${{x}}" y="${{pT+ph-h5}}" width="${{w}}" height="${{h5}}" rx="1" fill="var(--destructive)" opacity="0.95"/>`;
    if (hr % 4 === 0 || hr === 23) {{
      s += `<text x="${{x+w/2}}" y="${{H-5}}" text-anchor="middle" font-size="8.5" class="ax">${{String(hr).padStart(2,"0")}}</text>`;
    }}
  }});
  s += `</svg>`;
  document.getElementById("hourly").innerHTML = s;
}})();

// Hall of shame cards
const cards = [];
if (D.null_vehs[0]) {{
  const v = D.null_vehs[0];
  cards.push(["var(--chart-4)", "Null Island Frequent Flyer", `${{v.operator}} #${{v.vehicle}}`, `${{fmt.format(v.zero_pings)}} sampled pings at (0,0) across ${{v.days}} days`]);
}}
if (D.zombies[0]) {{
  const z = D.zombies[0];
  cards.push(["var(--destructive)", "Longest Stationary Zombie", `${{z.op}} Rte ${{z.route}} #${{z.vid}}`, `Broadcast live for ${{z.dur_min}} min on ${{z.date}} while moving ${{z.span_m}} m`]);
}}
if (D.teleports[0]) {{
  const t = D.teleports[0];
  cards.push(["var(--warning)", "Hypersonic Teleport", `${{t.op}} Rte ${{t.route}} #${{t.vid}}`, `Jumped ${{t.jump_km}} km in ${{t.dt_s}}s (${{fmt.format(t.speed_kmh)}} km/h) on ${{t.date}}`]);
}}
document.getElementById("shame").innerHTML = cards.map(([col, tag, main, sub]) =>
  `<div class="shame"><div class="shame-tag" style="color:${{col}}">${{tag}}</div><div class="shame-main">${{main}}</div><div class="shame-sub">${{sub}}</div></div>`
).join("");
</script>
</body>
</html>
"""


def main() -> None:
    d = json.loads(Path("data/historical-audit/ghost-buses.json").read_text())
    inline = build_inline_html(d)
    p_in = Path("data/historical-audit/ghost-buses-inline.html")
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
    --chart-2: #14b8a6;
    --chart-4: #a855f7;
    --radius: 10px;
  }
  body { background: var(--background); max-width: 960px; margin: 0 auto; padding: 24px 18px 40px; }""",
        1,
    )
    p_st = Path("data/historical-audit/ghost-buses-report.html")
    p_st.write_text(standalone)
    print(f"Wrote {p_in} ({p_in.stat().st_size:,} B) and {p_st} ({p_st.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
