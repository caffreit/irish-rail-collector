"""Build a compact, theme-aware inline HTML visual from bunching.json for T3 html_render."""
from __future__ import annotations

import json
from pathlib import Path


def main() -> None:
    d = json.loads(Path("data/historical-audit/bunching.json").read_text())
    top12 = d["routes"][:12]
    hourly = d["hourly"]
    ops = list(d["operator_summary"].values())
    convoys = d["top_convoys"][:6]

    compact = {
        "meta": d["meta"],
        "top12": [
            [
                r["short_name"],
                r["agency_id"],
                r["mid"]["bunch_rel_pct"],
                r["mid"]["bunch_2m_pct"],
                r["mid"]["median_min"],
                r["mid"]["ewt_min"],
                r["convoys_3plus"],
                r["pm"]["bunch_rel_pct"],
                r["offpeak"]["bunch_rel_pct"],
            ]
            for r in top12
        ],
        "hourly": [[h["hour"], h["bunch_2m_pct"], h["median_hw_min"]] for h in hourly],
        "ops": [
            [o["name"], o["routes"], o["bunch_rel_pct"], o["bunch_2m_pct"], o["avg_route_ewt_min"], o["convoys_3plus"]]
            for o in ops
        ],
        "convoys": [
            [c["size"], c["short_name"], c["local_time"], c["span_sec"], c["gap_before_min"], c["long_name"]]
            for c in convoys
        ],
    }

    html = f"""<!doctype html>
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
  .lb {{ display: flex; flex-direction: column; gap: 7px; }}
  .lb-row {{
    display: grid;
    grid-template-columns: 44px 1fr 124px;
    gap: 8px;
    align-items: center;
  }}
  .badge {{
    display: inline-flex; justify-content: center; align-items: center;
    font-weight: 700; font-size: 11.5px; padding: 2px 6px;
    border-radius: 5px; background: var(--secondary); color: var(--foreground);
    border: 1px solid var(--border);
  }}
  .bar-wrap {{ display: flex; flex-direction: column; gap: 2px; }}
  .bar-track {{ position: relative; height: 9px; background: var(--secondary); border-radius: 3px; overflow: hidden; }}
  .bar-rel {{ position: absolute; left: 0; top: 0; bottom: 0; border-radius: 3px; }}
  .bar-2m {{ position: absolute; left: 0; top: 0; bottom: 0; border-radius: 3px; opacity: 0.95; }}
  .bar-sub {{ font-size: 10px; color: var(--muted-foreground); font-variant-numeric: tabular-nums; }}
  .lb-stat {{ text-align: right; font-size: 11px; font-variant-numeric: tabular-nums; color: var(--muted-foreground); }}
  .lb-stat b {{ color: var(--foreground); }}
  .leg {{ display: flex; gap: 12px; flex-wrap: wrap; font-size: 10.5px; color: var(--muted-foreground); }}
  .sw {{ width: 9px; height: 9px; border-radius: 2px; display: inline-block; margin-right: 4px; vertical-align: middle; }}
  svg text.ax {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--muted-foreground); }}
  svg text.vl {{ font-family: var(--font-sans, system-ui, sans-serif); fill: var(--foreground); font-weight: 600; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: 5px 4px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ color: var(--muted-foreground); font-weight: 600; font-size: 10.5px; }}
  th.num, td.num {{ text-align: right; }}
  .convoy-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }}
  @media (max-width: 560px) {{ .convoy-grid {{ grid-template-columns: 1fr; }} }}
  .cv {{
    background: var(--secondary); border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px); padding: 8px 10px;
  }}
  .cv-top {{ font-size: 12px; font-weight: 700; color: var(--foreground); }}
  .cv-top span {{ color: var(--destructive); }}
  .cv-meta {{ font-size: 10.5px; color: var(--muted-foreground); margin-top: 2px; font-variant-numeric: tabular-nums; }}
</style>
</head>
<body>
<div class="stack">
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Worst Bus Bunching Routes (Weekdays 07:00–20:00, Oct 2025)</div>
        <div class="sub">Directional crossings at clean mid-route checkpoints · ranked by relative bunching (&le;25% of route median headway)</div>
      </div>
      <div class="leg">
        <span><span class="sw" style="background:var(--warning)"></span>&le;25% of headway</span>
        <span><span class="sw" style="background:var(--destructive)"></span>&le;2 min bumper-to-bumper</span>
      </div>
    </div>
    <div class="lb" id="lb"></div>
  </div>

  <div class="two-col">
    <div class="card">
      <div class="title" style="margin-bottom:2px">When bunching hits hardest</div>
      <div class="sub" style="margin-bottom:6px">% of same-route buses &le;2 min apart by Dublin hour</div>
      <div id="hourly" style="height:135px"></div>
    </div>

    <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;gap:10px">
      <div>
        <div class="title" style="margin-bottom:2px">Operator comparison</div>
        <div class="sub" style="margin-bottom:8px">Frequent routes (med headway &le;30 min)</div>
        <table id="op-tbl"></table>
      </div>
      <div class="sub" style="padding:7px 9px;background:var(--secondary);border-radius:6px;border:1px solid var(--border)">
        <b style="color:var(--foreground)">Excess Waiting Time (EWT):</b> extra minutes the average rider wastes at the stop purely because buses arrive in clumps instead of evenly.
      </div>
    </div>
  </div>

  <div class="card">
    <div class="head" style="margin-bottom:8px">
      <div>
        <div class="title">Biggest verified &ldquo;bus train&rdquo; convoys</div>
        <div class="sub">Distinct vehicles on the same route &amp; direction crossing within &le;3 min</div>
      </div>
    </div>
    <div class="convoy-grid" id="convoys"></div>
  </div>
</div>

<script>
const D = {json.dumps(compact, separators=(",", ":"))};
const fmt = new Intl.NumberFormat("en-IE");
const opTag = id => id === "1" ? "DB" : (id === "3" ? "GA" : "BÉ");

const top1 = D.top12[0];
[
  [fmt.format(D.meta.total_convoys_3plus), `3+ bus convoys (${{D.meta.total_convoys_4plus}} with 4+)`],
  [`Route ${{top1[0]}}`, `Worst bunching (${{top1[2]}}% rel · ${{top1[3]}}% <=2m)`],
  [fmt.format(D.meta.total_mid_headways), `Directional headways (19 wkdays)`],
  [`${{D.meta.routes_analysed}} routes`, `Dublin Bus, Go-Ahead & Cork 220`]
].forEach(([v, l]) => {{
  const el = document.createElement("div");
  el.className = "kpi";
  el.innerHTML = `<div class="kpi-val">${{v}}</div><div class="kpi-lbl">${{l}}</div>`;
  document.getElementById("kpis").appendChild(el);
}});

const maxPct = Math.max(...D.top12.map(r => Math.max(r[2], r[3])), 20);
const lb = document.getElementById("lb");
D.top12.forEach(([short, op, rel, b2m, med, ewt, cv, pmRel, offRel]) => {{
  const row = document.createElement("div");
  row.className = "lb-row";
  row.innerHTML = `<span class="badge">${{short}}</span>
    <div class="bar-wrap">
      <div class="bar-track">
        <div class="bar-rel" style="width:${{(Math.max(rel, b2m)/maxPct*100).toFixed(1)}}%;background:var(--warning)"></div>
        <div class="bar-2m" style="width:${{(b2m/maxPct*100).toFixed(1)}}%;background:var(--destructive)"></div>
      </div>
      <div class="bar-sub">${{opTag(op)}} · med ${{med}}m · PM ${{pmRel}}% vs midday ${{offRel}}% · ${{cv}} convoys</div>
    </div>
    <div class="lb-stat"><b>${{rel}}%</b> rel · <b>${{b2m}}%</b> &le;2m<br>EWT +${{ewt}}m</div>`;
  lb.appendChild(row);
}});

// Hourly bars
(function() {{
  const W = 310, H = 135, pL = 26, pR = 6, pT = 14, pB = 20;
  const pw = W - pL - pR, ph = H - pT - pB;
  const maxY = Math.ceil(Math.max(...D.hourly.map(h => h[1])) / 2) * 2 + 1;
  const step = pw / D.hourly.length;
  let s = `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="135">`;
  [0, 4, 8].filter(v => v <= maxY).forEach(v => {{
    const y = pT + ph - (v / maxY) * ph;
    s += `<line x1="${{pL}}" x2="${{W-pR}}" y1="${{y}}" y2="${{y}}" stroke="var(--border)" stroke-dasharray="${{v?'2,3':''}}"/>`;
    s += `<text x="${{pL-4}}" y="${{y+3}}" text-anchor="end" font-size="9" class="ax">${{v}}%</text>`;
  }});
  D.hourly.forEach(([hr, pct], i) => {{
    const bh = (pct / maxY) * ph;
    const x = pL + i * step + 2, w = Math.max(4, step - 4), y = pT + ph - bh;
    const col = pct >= 6.0 ? "var(--destructive)" : (pct >= 4.5 ? "var(--warning)" : "var(--chart-1)");
    s += `<rect x="${{x}}" y="${{y}}" width="${{w}}" height="${{bh}}" rx="1.5" fill="${{col}}"/>`;
    if (hr === 9 || hr === 12 || hr === 18) {{
      s += `<text x="${{x+w/2}}" y="${{y-3}}" text-anchor="middle" font-size="8.5" class="vl">${{pct}}%</text>`;
    }}
    if (hr % 2 === 1 || hr === 18) {{
      s += `<text x="${{x+w/2}}" y="${{H-5}}" text-anchor="middle" font-size="8.5" class="ax">${{String(hr).padStart(2,"0")}}</text>`;
    }}
  }});
  s += `</svg>`;
  document.getElementById("hourly").innerHTML = s;
}})();

// Operator table
document.getElementById("op-tbl").innerHTML =
  `<thead><tr><th>Operator</th><th class="num">Rts</th><th class="num">Rel</th><th class="num">&le;2m</th><th class="num">EWT</th></tr></thead><tbody>` +
  D.ops.map(([name, rts, rel, b2m, ewt]) =>
    `<tr><td><b>${{name.replace("Bus Éireann (Cork 220)", "Cork 220 (BÉ)")}}</b></td><td class="num">${{rts}}</td><td class="num">${{rel}}%</td><td class="num">${{b2m}}%</td><td class="num">+${{ewt}}m</td></tr>`
  ).join("") + `</tbody>`;

// Convoys
document.getElementById("convoys").innerHTML = D.convoys.map(([sz, rt, tm, span, gap]) =>
  `<div class="cv"><div class="cv-top"><span>${{sz}}&times;</span> Route ${{rt}}</div>` +
  `<div class="cv-meta">${{tm}} · in ${{span}}s${{gap != null ? ` · after <b>${{gap}}m</b> gap` : ""}}</div></div>`
).join("");
</script>
</body>
</html>
"""
    out = Path("data/historical-audit/bunching-inline.html")
    out.write_text(html)
    print(f"Wrote {out} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
