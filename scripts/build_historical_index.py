"""Build a unified self-contained index hub (data/historical-audit/index.html)
linking all October 2025 NTA archive reports and providing a cross-report Route Finder.

Run with:
    python3 scripts/build_historical_index.py
"""
from __future__ import annotations

import json
from pathlib import Path


def build_route_index(base: Path) -> list[dict]:
    """Merge per-route stats across all generated JSON files for instant lookup."""
    routes: dict[tuple[str, str], dict] = {}

    def get_rec(agency_id: str, short_name: str, long_name: str = "") -> dict:
        key = (agency_id, short_name)
        r = routes.get(key)
        if r is None:
            op_map = {
                "1": "Dublin Bus",
                "2": "Bus Éireann",
                "3": "Go-Ahead Dublin",
                "03C": "Go-Ahead Commuter",
                "WFRD": "Waterford City",
            }
            r = {
                "op_id": agency_id,
                "op": op_map.get(agency_id, agency_id),
                "short": short_name,
                "long": long_name,
                "rows": 0,
            }
            routes[key] = r
        elif long_name and not r["long"]:
            r["long"] = long_name
        return r

    # 1. Route matches (volume & long names)
    rm = json.loads((base / "route-matches.json").read_text())
    for item in rm["stitched_routes"]:
        rec = get_rec(item["agency_id"], item["short_name"], item["long_name"])
        rec["rows"] += item["total_rows"]

    # 2. Dublin speed
    sp = json.loads((base / "dublin-speed.json").read_text())
    for item in sp["routes"]:
        rec = get_rec(item["agency_id"], item["short_name"], item["long_name"])
        rec["pm_kmh"] = item["pm"]["p50"]
        rec["am_kmh"] = item["am"]["p50"]
        rec["sun_kmh"] = item["sun"]["p50"]

    # 3. Bunching
    bu = json.loads((base / "bunching.json").read_text())
    for item in bu["routes"]:
        rec = get_rec(item["agency_id"], item["short_name"], item["long_name"])
        rec["med_hw"] = item["mid"]["median_min"]
        rec["bunch_rel"] = item["mid"]["bunch_rel_pct"]
        rec["bunch_2m"] = item["mid"]["bunch_2m_pct"]
        rec["ewt"] = item["mid"]["ewt_min"]
        rec["convoys"] = item["convoys_3plus"]

    # 5. Buffer time
    bt = json.loads((base / "buffer-time.json").read_text())
    for item in bt["routes"]:
        rec = get_rec(item["agency_id"], item["short_name"], item["long_name"])
        rec["span_km"] = item["corridor_km"]
        rec["sun_min"] = item["sun"]["p50"]
        rec["pm_p50_min"] = item["pm"]["p50"]
        rec["pm_p90_min"] = item["pm"]["p90"]
        rec["pm_buf_min"] = item["pm"]["buffer_min"]
        rec["pm_bti"] = item["pm"]["bti_pct"]
        rec["am_buf_min"] = item["am"]["buffer_min"]

    # 6. Ghost buses
    gh = json.loads((base / "ghost-buses.json").read_text())
    for item in gh.get("haunted_routes", []) + gh.get("cleanest_routes", []):
        rec = get_rec(item["agency_id"], item["short_name"], item["long_name"])
        rec["stale2"] = item["stale_2m_pct"]
        rec["zero_pct"] = item["zero_coord_pct"]
        rec["ghost_pct"] = item["stationary_ghost_pct"]

    # 8. Schedule adherence
    sa = json.loads((base / "schedule-adherence.json").read_text())
    for item in sa["routes"]:
        rec = get_rec(item["agency_id"], item["short_name"], item["long_name"])
        rec["ontime"] = item["punctuality"]["ontime_pct"]
        rec["late10"] = item["punctuality"]["sev_late_10_pct"]
        rec["missing"] = item["missing_total_pct"]
        rec["absent"] = item["absent_pct"]

    # Keep routes that have at least one analytical metric or high volume
    out = [r for r in routes.values() if r["rows"] >= 20000 or len(r) > 5]
    out.sort(key=lambda x: -x["rows"])
    return out


def main() -> None:
    base = Path("data/historical-audit")
    profile = json.loads((base / "profile.json").read_text())
    rm = json.loads((base / "route-matches.json").read_text())["meta"]
    sp = json.loads((base / "dublin-speed.json").read_text())["meta"]
    bu = json.loads((base / "bunching.json").read_text())["meta"]
    bt = json.loads((base / "buffer-time.json").read_text())["meta"]
    gh = json.loads((base / "ghost-buses.json").read_text())["meta"]
    fp = json.loads((base / "fleet-pulse.json").read_text())["meta"]
    sa = json.loads((base / "schedule-adherence.json").read_text())["meta"]
    fs = json.loads((base / "fspine-impact.json").read_text())

    route_index = build_route_index(base)

    cards = [
        {
            "num": "0",
            "tag": "Archive Profile",
            "title": "Archive Overview & Coverage",
            "href": "report.html",
            "json": "profile.json",
            "metric": f"{profile['rows']/1e6:.2f}M rows · {profile['files']:,} snapshots",
            "desc": "28.7 days of NTA GTFS-R bus positions (28 Sep – 27 Oct 2025), 30 s median cadence, 3.13 GB local Parquet mirror across 5 Irish bus operators (zero trains or Luas).",
        },
        {
            "num": "1 & 2",
            "tag": "Speed & Congestion",
            "title": "Dublin Bus Speed & Congestion Map",
            "href": "dublin-speed-map.html",
            "json": "dublin-speed.json",
            "metric": f"{sp['total_segments']/1e6:.1f}M segments · {sp['grid']['cell_count']:,} grid cells",
            "desc": "Interactive 220 m grid with AM/PM/Sunday/Drop toggles. Inner city crawls to 6.5 km/h at 17:00 (O’Connell Bridge 3.5 km/h; Tue–Thu hybrid crunch; Rathmines uniquely worse in AM).",
        },
        {
            "num": "3",
            "tag": "Headways",
            "title": "Bus Bunching & “3 Buses at Once” Leaderboard",
            "href": "bunching-report.html",
            "json": "bunching.json",
            "metric": f"{bu['total_convoys_3plus']} convoys · {bu['total_mid_headways']:,} headways",
            "desc": "Directional mid-route bunching & TfL Excess Waiting Time across 52 frequent routes. E1 leads (18.3% rel, 65 convoys, including a 5-bus N11 train); bunching peaks 1h after traffic.",
        },
        {
            "num": "4",
            "tag": "Event Replays",
            "title": "Dublin Marathon (26 Oct) & 14 Oct Blackout",
            "href": "special-days-report.html",
            "json": "special-days.json",
            "metric": "−46.2% Marathon core · 6h DB blackout",
            "desc": "Race-course closure & diversion map + DST clock-change glitch (26 Oct), alongside the 5-min forensic replay of the 14 Oct Dublin Bus feed crash & lone survivor L25 #2122.",
        },
        {
            "num": "5",
            "tag": "Reliability",
            "title": "Commuter Buffer Time (p50 vs. p90)",
            "href": "buffer-time-report.html",
            "json": "buffer-time.json",
            "metric": f"{bt['total_end_to_end_journeys']:,} journeys · {bt['routes_analysed']} routes",
            "desc": "10%→90% end-to-end journey times. Tue AM (1.60×) and Thu PM (1.62×) are worst; BusConnects orbitals (S4, S8, L54) are far more volatile than QBC spines; 15B tops AM buffer (+41.9%).",
        },
        {
            "num": "6",
            "tag": "Telemetry Audit",
            "title": "Ghost Bus & RTPI Health Audit",
            "href": "ghost-buses-report.html",
            "json": "ghost-buses.json",
            "metric": f"{gh['zero_coord_rows']:,} (0,0) pings · {gh['stationary_ghost_trips']:,} ghosts",
            "desc": "Go-Ahead leads at 92–96% fresh; 4,309 pure Null Island trips exclusively on Dublin Bus; Navan NV2 #1137 froze 12.3h; Mach 17.5 Newry→Limerick teleport; +2h DST time-travellers.",
        },
        {
            "num": "7",
            "tag": "Operations",
            "title": "Fleet Utilisation, PVR & 24-Hour Pulse",
            "href": "fleet-pulse-report.html",
            "json": "fleet-pulse.json",
            "metric": f"{fp['national_monthly_fleet']:,} vehicles · {fp['national_pvr']:.0f} PVR",
            "desc": "15-min national fleet pulse, 343 peak-only buses pulling off at midday, 37% of 17:00 turnarounds squeezed under 8 min, 24h overnight backbone (39A, 15, N4, 41, E1, 109A, 220), & Ironman coaches.",
        },
        {
            "num": "8",
            "tag": "Punctuality",
            "title": "Schedule Adherence & Missing-Trip Audit",
            "href": "schedule-adherence-report.html",
            "json": "schedule-adherence.json",
            "metric": f"{sa['total_scheduled_trips_audited']:,} trips · {sa['routes_audited']} routes",
            "desc": "Origin punctuality vs. exact Oct 2025 GTFS start_time (NTA −1..+5:59 window) & empirical missing trips. Go-Ahead Dublin leads (73.5% on-time); Cork City dominates Ireland’s worst lateness.",
        },
        {
            "num": "Bonus",
            "tag": "Natural Experiment",
            "title": "BusConnects Phase 7 (F-Spine) Launch Impact",
            "href": "fspine-impact-report.html",
            "json": "fspine-impact.json",
            "metric": f"+529% overnight · {fs['before']['target_pvr']:.0f}→{fs['after']['target_pvr']:.0f} PVR",
            "desc": "Before vs. After 19 Oct launch (10 retired legacy routes → F1–F3, 23, 24, 80, 82, L89) with DiD control spines, spatial Winners & Losers map, and the 14–22 Oct 10× Null Island regression.",
        },
    ]

    embedded_routes = json.dumps(route_index, separators=(",", ":")).replace("<", "\\u003c")
    embedded_cards = json.dumps(cards, separators=(",", ":")).replace("<", "\\u003c")

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>October 2025 Irish Bus Network — Analysis Hub</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: light-dark(#f6f9f7, #0c1210);
  --card: light-dark(#ffffff, #141d1a);
  --subcard: light-dark(#eef4f0, #1b2723);
  --ink: light-dark(#13211c, #e8f1ed);
  --muted: light-dark(#52665e, #93a79e);
  --line: light-dark(#d7e2dc, #25342e);
  --accent: light-dark(#0b7a5c, #4fd1a5);
  --blue: light-dark(#0284c7, #38bdf8);
  --warn: light-dark(#c25e00, #f59e0b);
  --bad: light-dark(#b91c1c, #ef4444);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font: 14px/1.5 system-ui, -apple-system, sans-serif;
}}
main {{ max-width: 1120px; margin: 0 auto; padding: 30px 20px 56px; }}
header {{ margin-bottom: 22px; }}
.eyebrow {{
  font-size: 11px; font-weight: 700; text-transform: uppercase;
  letter-spacing: 0.09em; color: var(--accent); margin-bottom: 6px;
}}
h1 {{ font-size: clamp(26px, 4vw, 38px); margin: 0 0 8px; letter-spacing: -0.03em; line-height: 1.12; }}
.lead {{ color: var(--muted); max-width: 780px; margin: 0 0 18px; font-size: 14.5px; }}
.kpis {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 10px; margin-bottom: 22px;
}}
.kpi {{
  background: var(--card); border: 1px solid var(--line);
  border-radius: 10px; padding: 12px 15px;
}}
.kpi strong {{ display: block; font-size: 21px; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }}
.kpi span {{ font-size: 11.5px; color: var(--muted); }}

.finder {{
  background: var(--card); border: 1px solid var(--line);
  border-radius: 12px; padding: 18px; margin-bottom: 24px;
}}
.finder-head {{
  display: flex; justify-content: space-between; align-items: center;
  gap: 12px; flex-wrap: wrap; margin-bottom: 12px;
}}
.finder h2 {{ font-size: 16px; margin: 0 0 2px; }}
.finder .sub {{ font-size: 12px; color: var(--muted); }}
.finder-input {{
  background: var(--bg); color: var(--ink); border: 1px solid var(--line);
  border-radius: 8px; padding: 8px 12px; font: inherit; font-size: 13.5px;
  width: min(100%, 320px);
}}
.finder-input:focus {{ outline: 2px solid var(--accent); border-color: var(--accent); }}
.chips {{ display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }}
.chip {{
  background: var(--subcard); color: var(--ink); border: 1px solid var(--line);
  border-radius: 999px; padding: 3px 10px; font-size: 11.5px; font-weight: 600;
  cursor: pointer;
}}
.chip:hover {{ border-color: var(--accent); color: var(--accent); }}
.lookup-grid {{
  display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 10px;
}}
.r-card {{
  background: var(--subcard); border: 1px solid var(--line);
  border-radius: 9px; padding: 11px 13px;
}}
.r-top {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }}
.r-badge {{
  font-weight: 800; font-size: 14px; color: var(--accent);
}}
.r-op {{ font-size: 11px; color: var(--muted); }}
.r-long {{ font-size: 12px; color: var(--muted); margin: 2px 0 8px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.r-metrics {{
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px 10px; font-size: 11.5px; font-variant-numeric: tabular-nums;
}}
.r-metrics div span {{ color: var(--muted); display: block; font-size: 10px; }}
.r-metrics div b {{ color: var(--ink); }}

.sec-title {{ font-size: 18px; margin: 0 0 12px; letter-spacing: -0.015em; }}
.cards {{
  display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 14px;
}}
.report-card {{
  display: flex; flex-direction: column; justify-content: space-between; gap: 12px;
  background: var(--card); border: 1px solid var(--line);
  border-radius: 12px; padding: 18px;
  transition: border-color 0.15s, transform 0.15s;
}}
.report-card:hover {{ border-color: var(--accent); transform: translateY(-1px); }}
.rc-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }}
.rc-num {{
  font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px;
  background: var(--subcard); color: var(--accent); border: 1px solid var(--line);
}}
.rc-tag {{ font-size: 11px; color: var(--muted); font-weight: 600; }}
.report-card h3 {{ font-size: 16px; margin: 0 0 4px; letter-spacing: -0.01em; }}
.rc-metric {{ font-size: 12.5px; font-weight: 650; color: var(--blue); margin-bottom: 7px; font-variant-numeric: tabular-nums; }}
.report-card p {{ margin: 0; font-size: 12.5px; color: var(--muted); }}
.rc-links {{ display: flex; gap: 10px; align-items: center; padding-top: 8px; border-top: 1px solid var(--line); }}
a.btn {{
  display: inline-block; background: var(--accent); color: #041711;
  text-decoration: none; font-weight: 650; font-size: 12px;
  padding: 5px 12px; border-radius: 7px;
}}
a.btn:hover {{ opacity: 0.9; }}
a.json-link {{ color: var(--muted); font-size: 11.5px; text-decoration: none; }}
a.json-link:hover {{ color: var(--ink); text-decoration: underline; }}
footer {{
  margin-top: 32px; padding-top: 14px; border-top: 1px solid var(--line);
  font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;
}}
</style>
</head>
<body>
<main>
  <header>
    <div class="eyebrow">NTA GTFS-Realtime Archive · 28 Sep – 27 Oct 2025</div>
    <h1>Irish Bus Network — October 2025 Analysis Hub</h1>
    <p class="lead">Nine offline analyses built from 61.04 million archived vehicle-position observations across Dublin Bus, Bus Éireann, Go-Ahead Ireland, and Waterford City — including congestion maps, bus bunching, commuter buffer time, ghost-bus forensics, 24-hour fleet pulse, schedule adherence, and the live BusConnects Phase 7 (F-Spine) launch.</p>
    <div class="kpis">
      <div class="kpi"><strong>61.04M</strong><span>GPS observations (3.13 GB)</span></div>
      <div class="kpi"><strong>{rm['stitched_physical_routes']}</strong><span>Matched physical routes ({rm['confidence_row_shares']['high']*100:.1f}% high-conf)</span></div>
      <div class="kpi"><strong>{fp['national_monthly_fleet']:,}</strong><span>Distinct buses · {fp['national_pvr']:.0f} weekday PVR</span></div>
      <div class="kpi"><strong>{sa['total_scheduled_trips_audited']:,}</strong><span>Scheduled weekday trips audited</span></div>
      <div class="kpi"><strong>9</strong><span>Interactive offline reports</span></div>
    </div>
  </header>

  <section class="finder">
    <div class="finder-head">
      <div>
        <h2>Cross-Report Route Finder</h2>
        <div class="sub">Search any of {len(route_index)} matched Irish bus routes to see its Speed, Bunching, Buffer Time, Ghost Rate, and Punctuality side-by-side.</div>
      </div>
      <input class="finder-input" id="route-q" type="search" placeholder="Search route (e.g. 39A, E1, 220, S4, 15B, 208)...">
    </div>
    <div class="chips" id="chips"></div>
    <div class="lookup-grid" id="lookup-grid"></div>
  </section>

  <section>
    <h2 class="sec-title">All Standalone Reports</h2>
    <div class="cards" id="cards"></div>
  </section>

  <footer>
    <span>Source: local mirror of <code>irish-rail-data-prod/gtfs_rt/vehicle_positions/</code> (Oct 2025) matched against local NTA GTFS shapes.</span>
    <span>All reports are self-contained HTML — open directly in any browser with no server required.</span>
  </footer>
</main>
<script>
const ROUTES = {embedded_routes};
const CARDS = {embedded_cards};
const fmt = new Intl.NumberFormat("en-IE");

// Render report cards
document.getElementById("cards").innerHTML = CARDS.map(c => `<article class="report-card">
  <div>
    <div class="rc-top"><span class="rc-num">#${{c.num}}</span><span class="rc-tag">${{c.tag}}</span></div>
    <h3>${{c.title}}</h3>
    <div class="rc-metric">${{c.metric}}</div>
    <p>${{c.desc}}</p>
  </div>
  <div class="rc-links">
    <a class="btn" href="${{c.href}}">Open report &rarr;</a>
    <a class="json-link" href="${{c.json}}">${{c.json}}</a>
  </div>
</article>`).join("");

// Quick-pick route chips
const PICKS = ["E1", "39A", "15", "27", "S4", "220", "15B", "11", "208", "N4", "F1", "197"];
const chips = document.getElementById("chips");
const qEl = document.getElementById("route-q");
PICKS.forEach(p => {{
  const b = document.createElement("button");
  b.className = "chip";
  b.textContent = p;
  b.addEventListener("click", () => {{ qEl.value = p; renderLookup(p); }});
  chips.appendChild(b);
}});

function metricCell(label, val) {{
  return `<div><span>${{label}}</span><b>${{val}}</b></div>`;
}}

function renderLookup(query = "") {{
  const q = query.trim().toLowerCase();
  const list = q
    ? ROUTES.filter(r => r.short.toLowerCase() === q || r.short.toLowerCase().includes(q) || r.long.toLowerCase().includes(q) || r.op.toLowerCase().includes(q))
        .sort((a, b) => (b.short.toLowerCase() === q) - (a.short.toLowerCase() === q) || b.rows - a.rows)
        .slice(0, 6)
    : ROUTES.filter(r => ["E1", "39A", "S4", "220", "15B", "208"].includes(r.short) && !(r.short === "220" && r.op_id === "3")).slice(0, 6);

  const grid = document.getElementById("lookup-grid");
  if (!list.length) {{
    grid.innerHTML = `<div style="color:var(--muted);font-size:12.5px">No matching routes found for &ldquo;${{query}}&rdquo;.</div>`;
    return;
  }}
  grid.innerHTML = list.map(r => {{
    const cells = [];
    if (r.pm_kmh != null) cells.push(metricCell("PM / Sun Speed", `${{r.pm_kmh}} / ${{r.sun_kmh ?? "—"}} km/h`));
    if (r.bunch_rel != null) cells.push(metricCell("Bunching · Convoys", `${{r.bunch_rel}}% rel · ${{r.convoys}} (3+)`));
    if (r.pm_buf_min != null) cells.push(metricCell("PM Buffer (p90−p50)", `+${{r.pm_buf_min}}m (+${{r.pm_bti}}%)`));
    if (r.ontime != null) cells.push(metricCell("Origin On-Time", `${{r.ontime}}% (${{r.missing}}% miss)`));
    if (r.zero_pct != null) cells.push(metricCell("Ghost · Null Island", `${{r.ghost_pct}}% gh · ${{r.zero_pct}}% (0,0)`));
    if (!cells.length) cells.push(metricCell("4-Week Observations", fmt.format(r.rows)));
    return `<div class="r-card">
      <div class="r-top"><span class="r-badge">Route ${{r.short}}</span><span class="r-op">${{r.op}}</span></div>
      <div class="r-long" title="${{r.long}}">${{r.long || "—"}}</div>
      <div class="r-metrics">${{cells.slice(0, 4).join("")}}</div>
    </div>`;
  }}).join("");
}}

qEl.addEventListener("input", e => renderLookup(e.target.value));
renderLookup("");
</script>
</body>
</html>
"""

    out = base / "index.html"
    out.write_text(html)
    print(f"Wrote {out} ({out.stat().st_size / 1024:.1f} KB, {len(route_index)} searchable routes, {len(cards)} report cards)")


if __name__ == "__main__":
    main()
