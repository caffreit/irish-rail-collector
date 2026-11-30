"""Build Tranche 1 DART overview visuals (self-contained interactive HTML).

Reads a collected week-audit (or trial) directory produced by audit_coverage.py
and generates a single offline HTML file containing:
  1. Animated "Day in the Life" DART map (live 2-min train positions & delays)
  2. Delay distributions & percentiles (histogram, hourly fan chart, daily ranges)
  3. Time-of-day x day-of-week delay heatmap
  4. On-Time Scorecard by station (sized/coloured corridor map + SB vs NB dumbbell)
"""

from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import gzip
import json
import math
import re
import statistics
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dart_trial import parse_rows
from scripts.audit_coverage import TZ, around, passenger

# Canonical DART corridor stations (excluding Kilcoole) with geographic coordinates.
STATIONS_META = [
    # Malahide branch (north -> south)
    {"code": "MHIDE", "name": "Malahide", "short": "Malahide", "lat": 53.4509, "lon": -6.15649, "zone": "Malahide", "major": True},
    {"code": "PMNCK", "name": "Portmarnock", "short": "Portmarnock", "lat": 53.4169, "lon": -6.15120, "zone": "Malahide", "major": False},
    {"code": "GRGRD", "name": "Clongriffin", "short": "Clongriffin", "lat": 53.4032, "lon": -6.14839, "zone": "Malahide", "major": False},
    # Howth branch (east -> west into Howth Jct)
    {"code": "HOWTH", "name": "Howth", "short": "Howth", "lat": 53.3891, "lon": -6.07401, "zone": "Howth", "major": True},
    {"code": "SUTTN", "name": "Sutton", "short": "Sutton", "lat": 53.3920, "lon": -6.11448, "zone": "Howth", "major": False},
    {"code": "BYSDE", "name": "Bayside", "short": "Bayside", "lat": 53.3917, "lon": -6.13678, "zone": "Howth", "major": False},
    # Shared trunk & south suburban (north -> south)
    {"code": "HWTHJ", "name": "Howth Junction", "short": "Howth Jct", "lat": 53.3909, "lon": -6.15672, "zone": "North Trunk", "major": True},
    {"code": "KBRCK", "name": "Kilbarrack", "short": "Kilbarrack", "lat": 53.3870, "lon": -6.16163, "zone": "North Trunk", "major": False},
    {"code": "RAHNY", "name": "Raheny", "short": "Raheny", "lat": 53.3815, "lon": -6.17699, "zone": "North Trunk", "major": False},
    {"code": "HTOWN", "name": "Harmonstown", "short": "Harmonstown", "lat": 53.3786, "lon": -6.19131, "zone": "North Trunk", "major": False},
    {"code": "KLSTR", "name": "Killester", "short": "Killester", "lat": 53.3730, "lon": -6.20442, "zone": "North Trunk", "major": False},
    {"code": "CTARF", "name": "Clontarf Road", "short": "Clontarf Rd", "lat": 53.3629, "lon": -6.22753, "zone": "North Trunk", "major": True},
    {"code": "CNLLY", "name": "Dublin Connolly", "short": "Connolly", "lat": 53.3531, "lon": -6.24591, "zone": "City Core", "major": True},
    {"code": "TARA",  "name": "Tara Street", "short": "Tara St", "lat": 53.3470, "lon": -6.25425, "zone": "City Core", "major": False},
    {"code": "PERSE", "name": "Dublin Pearse", "short": "Pearse", "lat": 53.3433, "lon": -6.24829, "zone": "City Core", "major": True},
    {"code": "GCDK",  "name": "Grand Canal Dock", "short": "Grand Canal", "lat": 53.3397, "lon": -6.23773, "zone": "City Core", "major": True},
    {"code": "LDWNE", "name": "Lansdowne Road", "short": "Lansdowne", "lat": 53.3347, "lon": -6.22979, "zone": "South Suburbs", "major": False},
    {"code": "SMONT", "name": "Sandymount", "short": "Sandymount", "lat": 53.3281, "lon": -6.22116, "zone": "South Suburbs", "major": False},
    {"code": "SIDNY", "name": "Sydney Parade", "short": "Sydney Pde", "lat": 53.3206, "lon": -6.21112, "zone": "South Suburbs", "major": False},
    {"code": "BTSTN", "name": "Booterstown", "short": "Booterstown", "lat": 53.3099, "lon": -6.19498, "zone": "South Suburbs", "major": False},
    {"code": "BROCK", "name": "Blackrock", "short": "Blackrock", "lat": 53.3027, "lon": -6.17833, "zone": "South Suburbs", "major": True},
    {"code": "SEAPT", "name": "Seapoint", "short": "Seapoint", "lat": 53.2991, "lon": -6.16512, "zone": "South Suburbs", "major": False},
    {"code": "SHILL", "name": "Salthill & Monkstown", "short": "Salthill", "lat": 53.2954, "lon": -6.15206, "zone": "South Suburbs", "major": False},
    {"code": "DLERY", "name": "Dun Laoghaire", "short": "Dun Laoghaire", "lat": 53.2951, "lon": -6.13498, "zone": "South Suburbs", "major": True},
    {"code": "SCOVE", "name": "Sandycove & Glasthule", "short": "Sandycove", "lat": 53.2878, "lon": -6.12712, "zone": "South Suburbs", "major": False},
    {"code": "GLGRY", "name": "Glenageary", "short": "Glenageary", "lat": 53.2812, "lon": -6.12289, "zone": "South Suburbs", "major": False},
    {"code": "DLKEY", "name": "Dalkey", "short": "Dalkey", "lat": 53.2756, "lon": -6.10333, "zone": "South Suburbs", "major": True},
    {"code": "KILNY", "name": "Killiney", "short": "Killiney", "lat": 53.2557, "lon": -6.11317, "zone": "South Suburbs", "major": False},
    {"code": "SKILL", "name": "Shankill", "short": "Shankill", "lat": 53.2364, "lon": -6.11691, "zone": "South Suburbs", "major": False},
    {"code": "WBROK", "name": "Woodbrook", "short": "Woodbrook", "lat": 53.2200, "lon": -6.11010, "zone": "South Suburbs", "major": False},
    {"code": "BRAY",  "name": "Bray", "short": "Bray", "lat": 53.2043, "lon": -6.10046, "zone": "South Suburbs", "major": True},
    {"code": "GSTNS", "name": "Greystones", "short": "Greystones", "lat": 53.1442, "lon": -6.06085, "zone": "Greystones", "major": True},
]

STATION_INDEX = {s["code"]: i for i, s in enumerate(STATIONS_META)}
MALAHIDE_CODES = {"MHIDE", "PMNCK", "GRGRD"}
HOWTH_CODES = {"HOWTH", "SUTTN", "BYSDE"}

DELAY_RE = re.compile(r"\((-?\d+)\s+mins?\s+(late|early)\)", re.I)


def parse_train_date(text: str) -> dt.date | None:
    if not text:
        return None
    try:
        return dt.datetime.strptime(text.strip(), "%d %b %Y").date()
    except ValueError:
        return None


def classify_journey(pattern: list[str]) -> tuple[str, str]:
    """Return (direction, branch) from canonical station order."""
    first = STATION_INDEX.get(pattern[0])
    last = STATION_INDEX.get(pattern[-1])
    if first is None or last is None:
        direction = "Southbound"
    elif first < last:
        direction = "Southbound"
    else:
        direction = "Northbound"

    pset = set(pattern)
    if pset & MALAHIDE_CODES:
        branch = "Malahide"
    elif pset & HOWTH_CODES:
        branch = "Howth"
    else:
        branch = "Core/Shuttle"
    return direction, branch


def extract_stop_arrivals(directory: Path) -> tuple[list[list], dict]:
    """Extract compact stop-arrival delay records from coverage.json + irishrail-evidence.json.

    Each compact record:
      [day_idx, hour, station_idx, dir_bit, branch_idx, delay_tenths_min]
      dir_bit: 0=Southbound, 1=Northbound
      branch_idx: 0=Malahide, 1=Howth, 2=Core/Shuttle
    """
    cov = json.loads((directory / "coverage.json").read_text())
    ev = json.loads((directory / "irishrail-evidence.json").read_text())

    day_set: set[str] = set()
    raw_records: list[tuple[str, int, int, int, int, int]] = []
    skipped_midnight = 0
    skipped_outlier = 0
    journeys_used = 0

    for j in cov["journeys"]:
        obs = j.get("observed_key")
        if not obs:
            continue
        ek = "|".join(obs)
        e = ev.get(ek)
        if not e:
            continue
        actuals = e.get("actuals", {})
        ps = passenger(e.get("latest_rows", []))
        if not ps:
            continue

        direction, branch = classify_journey(j["pattern"])
        dir_bit = 0 if direction == "Southbound" else 1
        branch_idx = 0 if branch == "Malahide" else (1 if branch == "Howth" else 2)
        start_ts = j["start"]
        used_any = False

        for r in ps:
            if r["locationtype"] == "O":
                continue
            loc = r["locationcode"].strip()
            s_idx = STATION_INDEX.get(loc)
            if s_idx is None:
                continue
            sched_str = r.get("scheduledarrival")
            act = actuals.get(loc + "|arrival")
            if not sched_str or sched_str == "00:00:00" or not act:
                continue
            if act.get("midnight_review"):
                skipped_midnight += 1
                continue
            sched_ts = around(sched_str, start_ts + 1800)
            if sched_ts is None:
                continue
            act_ts = around(act["value"], sched_ts)
            if act_ts is None:
                continue
            delay_min = (act_ts - sched_ts) / 60.0
            if abs(delay_min) > 120:
                skipped_outlier += 1
                continue
            local_dt = dt.datetime.fromtimestamp(sched_ts, TZ)
            day_str = local_dt.date().isoformat()
            day_set.add(day_str)
            raw_records.append((day_str, local_dt.hour, s_idx, dir_bit, branch_idx, round(delay_min * 10)))
            used_any = True

        if used_any:
            journeys_used += 1

    days = sorted(day_set)
    day_to_idx = {d: i for i, d in enumerate(days)}
    compact = [[day_to_idx[d], h, s, dr, br, dm] for (d, h, s, dr, br, dm) in raw_records]

    meta = {
        "days": days,
        "window": cov["window"],
        "polls_loaded": cov["polls_loaded"],
        "journeys_scheduled": len(cov["journeys"]),
        "journeys_used": journeys_used,
        "arrivals_count": len(compact),
        "skipped_midnight": skipped_midnight,
        "skipped_outlier": skipped_outlier,
    }
    return compact, meta


def extract_live_map_frames(directory: Path, days: list[str]) -> tuple[dict, dict]:
    """Extract 2-minute live train position frames grouped by calendar day."""
    inv = json.loads((directory / "inventory.json").read_text())
    prefix = inv["prefix"]
    obj = directory / "objects"
    polls = sorted((obj / prefix / "polls").rglob("*.json"))

    day_frames: dict[str, list] = {d: [] for d in days}
    codes: list[str] = []
    code_to_idx: dict[str, int] = {}
    routes: list[str] = []
    route_to_idx: dict[str, int] = {}
    notes: list[str] = []
    note_to_idx: dict[str, int] = {}

    midnight_fixed = 0
    stale_dropped = 0
    anomaly_dropped = 0

    def intern(lst: list[str], mp: dict[str, int], val: str) -> int:
        idx = mp.get(val)
        if idx is None:
            idx = len(lst)
            lst.append(val)
            mp[val] = idx
        return idx

    for pf in polls:
        p = json.loads(pf.read_text())
        obs_ts = p["observed_at"]
        local_dt = dt.datetime.fromtimestamp(obs_ts, TZ)
        day_str = local_dt.date().isoformat()
        if day_str not in day_frames:
            continue
        minute_of_day = local_dt.hour * 60 + local_dt.minute

        req_rows = None
        for req in p["requests"]:
            if req.get("source") != "irishrail" or req.get("error") or not req.get("raw_key"):
                continue
            method = urllib.parse.urlparse(req["url"]).path.rsplit("/", 1)[-1]
            if method.startswith("getCurrentTrains"):
                raw = gzip.decompress((obj / req["raw_key"]).read_bytes())
                req_rows = parse_rows(raw)
                break
        if req_rows is None:
            continue

        trains = []
        for row in req_rows:
            status = (row.get("trainstatus") or "").strip()
            if status not in ("R", "N"):
                continue
            lat = float(row.get("trainlatitude") or 0)
            lon = float(row.get("trainlongitude") or 0)
            if lat < 53.05 or lat > 53.55 or lon < -6.45 or lon > -5.95:
                continue

            msg_raw = (row.get("publicmessage") or "").replace("\\n", "\n")
            lines = [ln.strip() for ln in msg_raw.splitlines() if ln.strip()]
            tdate = parse_train_date(row.get("traindate") or "")

            delay_val: int | None = None
            dm = DELAY_RE.search(msg_raw)
            if dm:
                val = int(dm.group(1))
                if dm.group(2).lower() == "early":
                    val = -val
                # Handle Irish Rail's midnight rollover bug (e.g. 1445 mins late at 00:01 for prior-day service).
                if tdate and tdate < local_dt.date():
                    if local_dt.hour < 2 and 1380 <= val <= 1560:
                        val -= 1440
                        midnight_fixed += 1
                    else:
                        stale_dropped += 1
                        continue
                if abs(val) > 180:
                    anomaly_dropped += 1
                    continue
                delay_val = val
            else:
                if status == "R":
                    continue
                delay_val = 0

            # Extract compact route string (e.g. "07:12 Malahide -> Bray") and latest status line.
            route_str = ""
            if len(lines) >= 2:
                route_str = re.sub(r"\s*\(-?\d+\s+mins?\s+(?:late|early)\)", "", lines[1]).strip()
                route_str = route_str.replace(" - ", " ").replace(" to ", " → ")
            status_line = lines[2] if len(lines) >= 3 else (lines[1] if len(lines) >= 2 else "")

            code = (row.get("traincode") or "").strip()
            direction = (row.get("direction") or "").strip()
            dir_bit = 0 if direction == "Southbound" else 1
            st_bit = 1 if status == "R" else 0

            # Compact tuple: [codeIdx, lat*10000, lon*10000, delayMin, dirBit, statusBit, routeIdx, noteIdx]
            trains.append([
                intern(codes, code_to_idx, code),
                round(lat * 10000),
                round(lon * 10000),
                delay_val,
                dir_bit,
                st_bit,
                intern(routes, route_to_idx, route_str),
                intern(notes, note_to_idx, status_line),
            ])

        # Keep frames that have at least one running or upcoming train
        if trains:
            day_frames[day_str].append([minute_of_day, trains])

    # Sort frames chronologically per day and compute summary stats per day
    map_payload = {
        "codes": codes,
        "routes": routes,
        "notes": notes,
        "days": day_frames,
    }
    stats = {
        "midnight_fixed": midnight_fixed,
        "stale_dropped": stale_dropped,
        "anomaly_dropped": anomaly_dropped,
        "frames_total": sum(len(v) for v in day_frames.values()),
    }
    return map_payload, stats


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DART weekly performance</title>
<style>
  :root {
    color-scheme: light;
    --canvas: #eef4f3;
    --card: #ffffff;
    --foreground: #162d36;
    --muted-foreground: #405861;
    --primary: #006358;
    --primary-foreground: #ffffff;
    --secondary: #e7f2ef;
    --border: #becfce;
    --control-border: #758b8e;
    --ring: #165fa1;
    --radius: 10px;
    --popover: #162d36;
    --popover-foreground: #ffffff;
    --font-sans: "Trebuchet MS", system-ui, sans-serif;
    --font-mono: ui-monospace, monospace;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    background: var(--canvas);
    font-family: var(--font-sans);
    color: var(--foreground);
    line-height: 1.45;
  }
  .container {
    width: min(1200px, calc(100% - 32px));
    margin-inline: auto;
  }
  .intro {
    padding: 30px 0 24px;
    color: #fff;
    background: #103c40;
    border-bottom: 5px solid #47b8a2;
  }
  .intro h1 {
    margin: 0 0 6px;
    font-size: clamp(30px, 5vw, 52px);
    line-height: 1.12;
    letter-spacing: -0.035em;
  }
  .intro .sub { font-size: 15px; color: #d3ebe7; }
  .section-nav {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 24px;
    margin-top: 20px;
  }
  .section-nav a {
    color: inherit;
    font-weight: 700;
    text-underline-offset: 4px;
  }
  .wrap {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 22px;
    padding-block: 22px 40px;
  }
  .kpis {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
  }
  @media (max-width: 580px) {
    .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .kpi {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 12px 14px;
  }
  .kpi-lbl {
    font-size: 13px;
    color: var(--muted-foreground);
  }
  .kpi-val {
    font-size: clamp(21px, 2.5vw, 32px);
    font-weight: 700;
    margin-top: 2px;
    font-variant-numeric: tabular-nums;
  }
  .kpi-sub {
    font-size: 13px;
    color: var(--muted-foreground);
    margin-top: 2px;
  }
  .panel {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    min-width: 0;
    padding: clamp(14px, 3vw, 28px);
  }
  .panel-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 6px 12px;
    margin-bottom: 16px;
  }
  .panel-title {
    margin: 0 0 4px;
    font-size: clamp(22px, 3vw, 28px);
    font-weight: 700;
    letter-spacing: -0.01em;
  }
  .panel-sub {
    font-size: 14px;
    color: var(--muted-foreground);
  }
  .toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px 18px;
    margin-bottom: 16px;
    padding: 12px;
    background: var(--secondary);
    border-radius: var(--radius);
  }
  .btn-group {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 4px;
    align-items: center;
  }
  .grp-lbl {
    font-size: 13px;
    color: var(--muted-foreground);
    margin-right: 4px;
    font-weight: 700;
  }
  .btn, select {
    border: 1px solid var(--control-border);
    background: var(--card);
    color: var(--foreground);
    border-radius: calc(var(--radius) - 2px);
    min-height: 38px;
    padding: 7px 10px;
    font-weight: 600;
    font-size: 14px;
    cursor: pointer;
    font-family: inherit;
    line-height: 1.3;
  }
  .btn:hover, select:hover { box-shadow: inset 0 0 0 1px currentColor; }
  :focus-visible { outline: 3px solid var(--ring); outline-offset: 3px; }
  .intro a:focus-visible { outline-color: #9af4df; }
  .check-control {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 14px;
    cursor: pointer;
  }
  input[type="checkbox"] { accent-color: var(--primary); }
  .chart-scroll { overflow-x: auto; }
  .chart-scroll svg { min-width: 620px; }
  .scorecard-grid .chart-scroll svg { min-width: 400px; }

  .btn.active, .btn.play-btn {
    background: var(--primary);
    color: var(--primary-foreground);
    border-color: var(--primary);
    font-weight: 600;
  }
  .btn.play-btn {
    min-width: 72px;
    font-weight: 600;
  }
  input[type="range"] {
    width: 100%;
    accent-color: var(--primary);
    cursor: pointer;
    margin: 2px 0;
  }
  .legend {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    font-size: 13px;
    color: var(--muted-foreground);
    margin-top: 8px;
    align-items: center;
  }
  .leg-item {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .swatch {
    width: 10px;
    height: 10px;
    border-radius: 3px;
    display: inline-block;
    flex-shrink: 0;
  }
  .swatch.dot { border-radius: 999px; }

  /* Panel 1: Animated Map Layout */
  .map-grid {
    display: grid;
    grid-template-columns: minmax(0, 1.15fr) minmax(240px, 0.85fr);
    gap: 14px;
    align-items: start;
  }
  @media (max-width: 660px) {
    .map-grid { grid-template-columns: minmax(0, 1fr); }
  }
  .map-stage {
    border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px);
    overflow: hidden;
    position: relative;
    background: #d8edf4;
  }
  .map-side {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .clock-box {
    border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px);
    padding: 10px 12px;
    background: var(--secondary);
  }
  .clock-time {
    font-family: var(--font-mono);
    font-size: 30px;
    flex-wrap: wrap;
    gap: 4px 12px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    display: flex;
    justify-content: space-between;
    align-items: baseline;
  }
  .clock-day {
    font-family: var(--font-sans);
    font-size: 14px;
    font-weight: 500;
    color: var(--muted-foreground);
  }
  .live-stats {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 6px;
    margin-top: 8px;
  }
  .mini-stat {
    font-size: 13px;
    color: var(--muted-foreground);
  }
  .mini-stat b {
    display: block;
    font-size: 14px;
    color: var(--foreground);
    font-variant-numeric: tabular-nums;
  }
  .train-inspector {
    border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px);
    padding: 10px 12px;
    font-size: 14px;
    min-height: 76px;
  }
  .train-inspector .ti-head {
    font-weight: 600;
    margin-bottom: 3px;
    display: flex;
    justify-content: space-between;
    gap: 6px;
  }
  .train-inspector .ti-sub {
    color: var(--muted-foreground);
    font-size: 13px;
  }
  .train-list {
    border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px);
    overflow: hidden;
  }
  .train-list-head {
    font-size: 13px;
    color: var(--muted-foreground);
    padding: 6px 10px;
    border-bottom: 1px solid var(--border);
    background: var(--secondary);
  }
  .train-rows {
    max-height: 186px;
    overflow-y: auto;
  }
  .train-row {
    display: grid;
    grid-template-columns: 65px minmax(0, 1fr) auto;
    gap: 6px;
    padding: 5px 10px;
    font-size: 14px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
    align-items: center;
  }
  .train-row:last-child { border-bottom: none; }
  .train-row:hover, .train-row.pinned {
    background: var(--secondary);
  }
  .tcode {
    font-family: var(--font-mono);
    font-weight: 600;
    font-size: 13px;
  }
  .troute {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--muted-foreground);
    font-size: 13px;
  }
  .badge {
    display: inline-block;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 13px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: #fff;
  }
  .scrubber-wrap {
    margin-top: 10px;
  }
  .spark-wrap {
    margin-top: 2px;
    cursor: pointer;
  }

  /* Panel 2: Distributions */
  .stat-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    padding: 8px 12px;
    border-radius: calc(var(--radius) - 2px);
    background: var(--secondary);
    margin-bottom: 12px;
    font-size: 14px;
    font-variant-numeric: tabular-nums;
  }
  .stat-strip span { color: var(--muted-foreground); }
  .stat-strip b { color: var(--foreground); margin-left: 3px; }
  .dist-stack {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .subchart-title {
    font-size: 16px;
    font-weight: 600;
    margin: 0 0 4px 0;
  }
  .subchart-note {
    font-size: 13px;
    color: var(--muted-foreground);
    margin: 0 0 6px 0;
  }

  /* Panel 4: Station Scorecard */
  .scorecard-grid {
    display: grid;
    grid-template-columns: minmax(220px, 0.88fr) minmax(0, 1.35fr);
    gap: 14px;
    align-items: start;
  }
  @media (max-width: 660px) {
    .scorecard-grid { grid-template-columns: minmax(0, 1fr); }
  }
  .station-readout {
    border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px);
    padding: 8px 11px;
    font-size: 14px;
    margin-bottom: 10px;
    background: var(--secondary);
    min-height: 36px;
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    align-items: center;
  }

  /* Shared SVG & Tooltip */
  svg { display: block; width: 100%; height: auto; }
  svg text {
    fill: var(--foreground);
    font-family: var(--font-sans);
    font-size: 11px;
  }
  svg text.muted { fill: var(--muted-foreground); font-size: 10px; }
  svg text.geo { fill: var(--muted-foreground); font-size: 10px; font-style: italic; }
  .tip {
    position: fixed;
    z-index: 9999;
    pointer-events: none;
    background: var(--popover);
    color: var(--popover-foreground);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 7px 10px;
    font-size: 14px;
    line-height: 1.4;
    box-shadow: 0 6px 20px rgba(0,0,0,0.35);
    max-width: 280px;
    display: none;
  }
  .tip b { font-weight: 600; }
  details.method {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 12px 16px;
    font-size: 14px;
  }
  details.method summary {
    cursor: pointer;
    font-weight: 600;
    color: var(--foreground);
  }
  details.method ul {
    margin: 8px 0 2px 18px;
    padding: 0;
    color: var(--muted-foreground);
  }
  details.method li { margin: 4px 0; }
</style>
</head>
<body>
<header class="intro">
  <div class="container">
    <h1>DART weekly performance</h1>
    <div class="sub" id="subtitle"></div>
    <nav class="section-nav" aria-label="Dashboard sections">
      <a href="#train-map">Train map</a>
      <a href="#arrival-delays">Arrival delays</a>
      <a href="#hourly-heatmap">Hourly heatmap</a>
      <a href="#station-scorecard">Station scorecard</a>
    </nav>
  </div>
</header>
<main class="wrap container">
  <div class="kpis" id="kpis"></div>

  <!-- PANEL 1: ANIMATED DAY-IN-THE-LIFE MAP -->
  <section class="panel" id="train-map">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">Train map</h2>
        <div class="panel-sub">Train positions every two minutes, coloured by reported delay. Select a train or move the time slider.</div>
      </div>
    </div>
    <div class="toolbar">
      <div class="btn-group">
        <label class="grp-lbl" for="mapDay">Day</label>
        <select id="mapDay"></select>
      </div>
      <div class="btn-group">
        <button class="btn play-btn" id="playBtn">Play</button>
        <button class="btn" data-speed="1">1×</button>
        <button class="btn active" data-speed="4">4×</button>
        <button class="btn" data-speed="12">12×</button>
        <button class="btn" data-speed="25">25×</button>
      </div>
      <div class="btn-group">
        <button class="btn" id="jumpAm">08:30</button>
        <button class="btn" id="jumpPeak">Peak</button>
        <button class="btn" id="jumpPm">17:30</button>
      </div>
      <label class="check-control">
        <input type="checkbox" id="showUpcoming"> Upcoming (N)
      </label>
    </div>

    <div class="map-grid">
      <div>
        <div class="map-stage">
          <svg id="liveMapSvg" viewBox="0 0 400 500" style="height:430px" role="img" aria-label="Animated DART corridor map"></svg>
        </div>
        <div class="scrubber-wrap">
          <input type="range" id="timeSlider" aria-label="Time of day" min="0" max="1" value="0">
          <div class="spark-wrap" title="Click anywhere on the delay curve to jump to that time">
            <svg id="sparkSvg" viewBox="0 0 400 56" style="height:56px"></svg>
          </div>
        </div>
      </div>

      <div class="map-side">
        <div class="clock-box">
          <div class="clock-time">
            <span id="clockTime">--:--</span>
            <span class="clock-day" id="clockDay"></span>
          </div>
          <div class="live-stats">
            <div class="mini-stat">Running<b id="liveRunning">0</b></div>
            <div class="mini-stat">Late &gt;3m<b id="liveLate">0</b></div>
            <div class="mini-stat">Delay sum<b id="liveSum">0m</b></div>
          </div>
        </div>

        <div class="train-inspector" id="trainInspector">
          <div class="ti-head"><span>Click or hover a train</span></div>
          <div class="ti-sub">Inspect live route, delay, and Irish Rail status message. Circles = Southbound, diamonds = Northbound.</div>
        </div>

        <div class="train-list">
          <div class="train-list-head" id="trainListHead">Active trains (most delayed first)</div>
          <div class="train-rows" id="trainRows"></div>
        </div>
      </div>
    </div>

    <div class="legend">
      <span class="leg-item"><i class="swatch dot" style="background:#22c55e"></i>≤ 1m (on time)</span>
      <span class="leg-item"><i class="swatch dot" style="background:#eab308"></i>2–3m</span>
      <span class="leg-item"><i class="swatch dot" style="background:#b7490c"></i>4–10m</span>
      <span class="leg-item"><i class="swatch dot" style="background:#ce3333"></i>11–20m</span>
      <span class="leg-item"><i class="swatch dot" style="background:#b91c1c"></i>&gt; 20m</span>
      <span class="leg-item">● Southbound · ◆ Northbound</span>
    </div>
  </section>

  <!-- PANEL 2: DISTRIBUTIONS & PERCENTILES -->
  <section class="panel" id="arrival-delays">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">Arrival delays</h2>
        <div class="panel-sub">Actual arrival times compared with the timetable.</div>
      </div>
    </div>
    <div class="toolbar">
      <div class="btn-group" id="distDirBtns">
        <span class="grp-lbl">Direction</span>
        <button class="btn active" data-val="all">All</button>
        <button class="btn" data-val="0">Southbound</button>
        <button class="btn" data-val="1">Northbound</button>
      </div>
      <div class="btn-group" id="distBranchBtns">
        <span class="grp-lbl">Branch</span>
        <button class="btn active" data-val="all">All</button>
        <button class="btn" data-val="0">Malahide</button>
        <button class="btn" data-val="1">Howth</button>
        <button class="btn" data-val="2">Core/Shuttle</button>
      </div>
      <div class="btn-group" id="distDayTypeBtns">
        <span class="grp-lbl">Days</span>
        <button class="btn active" data-val="all">All</button>
        <button class="btn" data-val="weekday">Weekdays</button>
        <button class="btn" data-val="weekend">Weekend</button>
      </div>
      <label class="check-control">
        <input type="checkbox" id="showP99"> Show p99 on hourly chart
      </label>
    </div>

    <div class="stat-strip" id="distStats"></div>

    <div class="dist-stack">
      <div>
        <div class="subchart-title">Arrival Delay Distribution (1-minute bins, −5 to 25+ min)</div>
        <div class="chart-scroll"><svg id="histSvg" viewBox="0 0 700 205" style="height:205px"></svg></div>
      </div>
      <div>
        <div class="subchart-title">Hourly Delay Percentiles (06:00–23:00 Dublin time)</div>
        <div class="subchart-note">Outer band: p10–p90 · Inner band: p25–p75 · Solid line: p50 (median) · Dashed: p95 · Toggle p99 above</div>
        <div class="chart-scroll"><svg id="fanSvg" viewBox="0 0 700 230" style="height:230px"></svg></div>
      </div>
      <div>
        <div class="subchart-title">Daily delay percentiles</div>
        <div class="subchart-note">Thick bar: p25–p75 · Dot: p50 median · Whisker: p10–p95 · Diamond: p99</div>
        <div class="chart-scroll"><svg id="dailySvg" viewBox="0 0 700 215" style="height:215px"></svg></div>
      </div>
    </div>
  </section>

  <!-- PANEL 3: TIME-OF-DAY x DAY-OF-WEEK HEATMAP -->
  <section class="panel" id="hourly-heatmap">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">Hourly delay heatmap</h2>
        <div class="panel-sub">Compare delays by date and hour of the day.</div>
      </div>
    </div>
    <div class="toolbar">
      <div class="btn-group" id="hmMetricBtns">
        <span class="grp-lbl">Metric</span>
        <button class="btn active" data-val="mean">Mean delay</button>
        <button class="btn" data-val="p50">Median (p50)</button>
        <button class="btn" data-val="pct3">% &gt; 3m late</button>
        <button class="btn" data-val="p95">p95 delay</button>
        <button class="btn" data-val="sum">Total late mins</button>
      </div>
      <div class="btn-group" id="hmDirBtns">
        <span class="grp-lbl">Direction</span>
        <button class="btn active" data-val="all">All</button>
        <button class="btn" data-val="0">Southbound</button>
        <button class="btn" data-val="1">Northbound</button>
      </div>
    </div>
    <div class="chart-scroll"><svg id="heatmapSvg" viewBox="0 0 700 265" style="height:265px"></svg></div>
    <div class="legend" id="hmLegend"></div>
  </section>

  <!-- PANEL 4: ON-TIME SCORECARD BY STATION -->
  <section class="panel" id="station-scorecard">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">Station scorecard</h2>
        <div class="panel-sub">Compare northbound and southbound arrivals at each station.</div>
      </div>
    </div>
    <div class="toolbar">
      <div class="btn-group" id="stMetricBtns">
        <span class="grp-lbl">Metric</span>
        <button class="btn active" data-val="mean">Mean delay</button>
        <button class="btn" data-val="p50">Median</button>
        <button class="btn" data-val="pct3">% &gt; 3m</button>
        <button class="btn" data-val="pct5">% &gt; 5m</button>
        <button class="btn" data-val="p95">p95</button>
      </div>
      <div class="btn-group" id="stSliceBtns">
        <span class="grp-lbl">Period</span>
        <button class="btn active" data-val="all">All days</button>
        <button class="btn" data-val="weekday">Weekdays</button>
        <button class="btn" data-val="wed">Wed 25</button>
        <button class="btn" data-val="calm">Thu–Fri</button>
        <button class="btn" data-val="weekend">Weekend</button>
      </div>
      <div class="btn-group" id="stMapDirBtns">
        <span class="grp-lbl">Map dots</span>
        <button class="btn active" data-val="all">Both</button>
        <button class="btn" data-val="0">Southbound</button>
        <button class="btn" data-val="1">Northbound</button>
      </div>
    </div>

    <div class="station-readout" id="stationReadout">
      Hover any station on the map or chart to compare Southbound vs. Northbound performance.
    </div>

    <div class="scorecard-grid">
      <div class="map-stage">
        <svg id="scoreMapSvg" viewBox="0 0 320 560" style="height:560px" role="img" aria-label="Station scorecard geographic map"></svg>
      </div>
      <div>
        <div class="chart-scroll"><svg id="dumbbellSvg" viewBox="0 0 430 560" style="height:560px" role="img" aria-label="Northbound versus Southbound delay by station"></svg></div>
      </div>
    </div>

    <div class="legend">
      <span class="leg-item"><i class="swatch dot" style="background:#00759b"></i>Southbound</span>
      <span class="leg-item"><i class="swatch dot" style="background:#b7490c"></i>Northbound</span>
      <span class="leg-item">Dot size on map scales with metric value · Weekend engineering split closed Lansdowne–Shankill</span>
    </div>
  </section>

  <details class="method">
    <summary>Data notes &amp; methodology</summary>
    <ul id="methodList"></ul>
  </details>
</main>

<div class="tip" id="tip"></div>

<script>
const DATA_B64 = "__DATA_B64__";

async function boot() {
  const bin = Uint8Array.from(atob(DATA_B64), c => c.charCodeAt(0));
  const ds = new DecompressionStream('gzip');
  const text = await new Response(new Blob([bin]).stream().pipeThrough(ds)).text();
  const DATA = JSON.parse(text);
  runApp(DATA);
}

function runApp(DATA) {

const NS = 'http://www.w3.org/2000/svg';
const $ = id => document.getElementById(id);
const tipEl = $('tip');

const DAY_LABELS = {
  '2026-11-23': 'Mon 23 (PM)',
  '2026-11-24': 'Tue 24',
  '2026-11-25': 'Wed 25',
  '2026-11-26': 'Thu 26',
  '2026-11-27': 'Fri 27',
  '2026-11-28': 'Sat 28*',
  '2026-11-29': 'Sun 29*',
  '2026-11-30': 'Mon 30',
};
const WEEKEND_DAYS = new Set(['2026-11-28', '2026-11-29']);

// Accurate stylized Dublin coastline polygon (lon, lat) for visual geographic context.
// Land sits to the west; Irish Sea sits to the east.
const COAST_LINE = [
  [-6.165, 53.475], [-6.142, 53.462], [-6.146, 53.450], [-6.122, 53.446],
  [-6.118, 53.426], [-6.125, 53.410], [-6.132, 53.398],
  // Howth Head peninsula
  [-6.110, 53.394], [-6.074, 53.392], [-6.050, 53.385], [-6.052, 53.368],
  [-6.078, 53.364], [-6.112, 53.384],
  // Clontarf / Dublin Port / Liffey mouth
  [-6.150, 53.376], [-6.195, 53.363], [-6.224, 53.354], [-6.212, 53.347],
  [-6.235, 53.344], [-6.214, 53.337],
  // Sandymount -> Blackrock -> Dun Laoghaire -> Dalkey -> Killiney -> Bray -> Greystones
  [-6.208, 53.326], [-6.192, 53.314], [-6.174, 53.304], [-6.132, 53.298],
  [-6.112, 53.285], [-6.094, 53.276], [-6.104, 53.262], [-6.111, 53.236],
  [-6.096, 53.204], [-6.074, 53.194], [-6.078, 53.175], [-6.056, 53.144],
  [-6.048, 53.120]
];

const TRACK_PATHS = [
  ['MHIDE','PMNCK','GRGRD','HWTHJ'],
  ['HOWTH','SUTTN','BYSDE','HWTHJ'],
  ['HWTHJ','KBRCK','RAHNY','HTOWN','KLSTR','CTARF','CNLLY','TARA','PERSE','GCDK',
   'LDWNE','SMONT','SIDNY','BTSTN','BROCK','SEAPT','SHILL','DLERY','SCOVE','GLGRY',
   'DLKEY','KILNY','SKILL','WBROK','BRAY','GSTNS']
];

const ST_BY_CODE = Object.fromEntries(DATA.stations.map(s => [s.code, s]));

function el(tag, attrs = {}, text) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}

function showTip(evt, html) {
  tipEl.innerHTML = html;
  tipEl.style.display = 'block';
  const pad = 12;
  const w = tipEl.offsetWidth;
  const h = tipEl.offsetHeight;
  let x = evt.clientX + pad;
  let y = evt.clientY + pad;
  if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
  if (y + h > window.innerHeight - 8) y = evt.clientY - h - pad;
  tipEl.style.left = Math.max(8, x) + 'px';
  tipEl.style.top = Math.max(8, y) + 'px';
}
function hideTip() { tipEl.style.display = 'none'; }

function delayColor(m) {
  if (m <= 1) return '#22c55e';
  if (m <= 3) return '#eab308';
  if (m <= 10) return '#b7490c';
  if (m <= 20) return '#ce3333';
  return '#b91c1c';
}

function rampColor(t) {
  // Smooth 5-stop green -> lime -> amber -> orange -> red
  t = Math.max(0, Math.min(1, t));
  const stops = [
    [34, 197, 94],
    [132, 204, 22],
    [234, 179, 8],
    [249, 115, 22],
    [220, 38, 38],
  ];
  const scaled = t * (stops.length - 1);
  const i = Math.min(stops.length - 2, Math.floor(scaled));
  const f = scaled - i;
  const r = Math.round(stops[i][0] + (stops[i + 1][0] - stops[i][0]) * f);
  const g = Math.round(stops[i][1] + (stops[i + 1][1] - stops[i][1]) * f);
  const b = Math.round(stops[i][2] + (stops[i + 1][2] - stops[i][2]) * f);
  return `rgb(${r},${g},${b})`;
}

function contrastText(rgb) {
  const channels = rgb.map(value => {
    const s = value / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  const luminance = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  return luminance > 0.179 ? '#000000' : '#ffffff';
}

function pct(sorted, p) {
  if (!sorted.length) return null;
  const k = (sorted.length - 1) * p / 100;
  const f = Math.floor(k);
  const c = Math.min(f + 1, sorted.length - 1);
  return sorted[f] + (sorted[c] - sorted[f]) * (k - f);
}

function calcStats(vals) {
  if (!vals.length) return null;
  const s = vals.slice().sort((a, b) => a - b);
  let sum = 0, posSum = 0, gt3 = 0, gt5 = 0;
  for (let i = 0; i < s.length; i++) {
    const v = s[i];
    sum += v;
    if (v > 0) posSum += v;
    if (v > 3) gt3++;
    if (v > 5) gt5++;
  }
  return {
    n: s.length,
    min: s[0],
    max: s[s.length - 1],
    mean: sum / s.length,
    p10: pct(s, 10),
    p25: pct(s, 25),
    p50: pct(s, 50),
    p75: pct(s, 75),
    p90: pct(s, 90),
    p95: pct(s, 95),
    p99: pct(s, 99),
    pct3: 100 * gt3 / s.length,
    pct5: 100 * gt5 / s.length,
    posSum,
  };
}

function fmtHM(minOfDay) {
  const h = Math.floor(minOfDay / 60) % 24;
  const m = minOfDay % 60;
  return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0');
}

function makeProjector(W, H, pad = 22) {
  // Preserve real geographic aspect ratio at 53.3°N
  const cosLat = Math.cos(53.32 * Math.PI / 180);
  const minLon = -6.285, maxLon = -6.030;
  const minLat = 53.130, maxLat = 53.465;
  const geoW = (maxLon - minLon) * cosLat;
  const geoH = (maxLat - minLat);
  const scale = Math.min((W - pad * 2) / geoW, (H - pad * 2) / geoH);
  const offX = (W - geoW * scale) / 2;
  const offY = (H - geoH * scale) / 2;
  return (lat, lon) => [
    offX + (lon - minLon) * cosLat * scale,
    offY + (maxLat - lat) * scale,
  ];
}

function drawBaseMap(svg, W, H, proj, opts = {}) {
  svg.replaceChildren();
  // Sea tint background
  svg.appendChild(el('rect', { x: 0, y: 0, width: W, height: H, fill: '#d8edf4' }));
  // Landmass polygon (west side of coastline)
  const pts = COAST_LINE.map(([lon, lat]) => proj(lat, lon));
  const polyD = `M 0,0 L ${pts[0][0].toFixed(1)},0 ` +
    pts.map(([x, y]) => `L ${x.toFixed(1)},${y.toFixed(1)}`).join(' ') +
    ` L ${pts[pts.length - 1][0].toFixed(1)},${H} L 0,${H} Z`;
  svg.appendChild(el('path', {
    d: polyD,
    fill: '#f5f8ee',
    stroke: '#91b7c1',
    'stroke-width': 1,
  }));

  // Geographic labels
  const labels = [
    [53.344, -6.092, 'Dublin Bay'],
    [53.370, -6.058, 'Howth Hd'],
    [53.240, -6.050, 'Irish Sea'],
  ];
  labels.forEach(([lat, lon, txt]) => {
    const [x, y] = proj(lat, lon);
    svg.appendChild(el('text', { x, y, class: 'geo', 'text-anchor': 'middle' }, txt));
  });

  // Track lines
  TRACK_PATHS.forEach(seq => {
    const d = seq.map((code, i) => {
      const s = ST_BY_CODE[code];
      const [x, y] = proj(s.lat, s.lon);
      return `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
    svg.appendChild(el('path', {
      d,
      fill: 'none',
      stroke: 'var(--muted-foreground)',
      'stroke-width': opts.trackWidth || 2.2,
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      opacity: opts.trackOpacity || 0.55,
    }));
  });
}

// ============================================================================
// HEADER KPIs
// ============================================================================
(function initHeader() {
  const allDelays = DATA.arrivals.map(r => r[5] / 10);
  const st = calcStats(allDelays);
  const dateFormat = new Intl.DateTimeFormat('en-IE', {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Europe/Dublin',
  });
  const firstDay = new Date(DATA.meta.days[0]);
  const lastDay = new Date(DATA.meta.days[DATA.meta.days.length - 1]);
  $('subtitle').textContent =
    `${dateFormat.formatRange(firstDay, lastDay)} · Dublin local time · ` +
    `${DATA.meta.polls_loaded.toLocaleString()} live polls · ${DATA.meta.journeys_used.toLocaleString()} DART services`;

  const kpis = [
    {
      lbl: 'Stop arrivals measured',
      val: st.n.toLocaleString(),
      sub: `${DATA.meta.journeys_used.toLocaleString()} / ${DATA.meta.journeys_scheduled.toLocaleString()} scheduled journeys`,
    },
    {
      lbl: 'Median / Mean delay',
      val: `${st.p50.toFixed(1)}m / ${st.mean.toFixed(1)}m`,
      sub: `IQR ${st.p25.toFixed(1)}m – ${st.p75.toFixed(1)}m`,
    },
    {
      lbl: 'Tail risk (p95 / Max)',
      val: `${st.p95.toFixed(1)}m / ${st.max.toFixed(0)}m`,
      sub: `p99 = ${st.p99.toFixed(1)}m (Wed 25 disruption)`,
    },
    {
      lbl: 'Arrivals > 3m / > 5m',
      val: `${st.pct3.toFixed(1)}% / ${st.pct5.toFixed(1)}%`,
      sub: `Sat–Sun engineering split on south line`,
    },
  ];
  $('kpis').innerHTML = kpis.map(k => `
    <div class="kpi">
      <div class="kpi-lbl">${k.lbl}</div>
      <div class="kpi-val">${k.val}</div>
      <div class="kpi-sub">${k.sub}</div>
    </div>
  `).join('');

  $('methodList').innerHTML = [
    `Stop-arrival charts (Panels 2–4) use actual arrival times vs. scheduled arrivals across ${DATA.meta.arrivals_count.toLocaleString()} passenger stop events (${DATA.meta.skipped_midnight} ambiguous midnight rows and ${DATA.meta.skipped_outlier} extreme >120m outliers excluded). Automatic arrival flags are kept as normal Irish Rail feed output.`,
    `The animated map (Panel 1) uses ${DATA.mapStats.frames_total.toLocaleString()} live 2-minute getCurrentTrainsXML snapshots. Irish Rail's midnight rollover quirk (${DATA.mapStats.midnight_fixed} prior-day post-midnight rows showing ~1440m late) is unwrapped by −1440m; ${DATA.mapStats.stale_dropped} stale next-morning ghost entries and ${DATA.mapStats.anomaly_dropped} >180m anomalies are filtered out.`,
    `Sat 28 & Sun 29 Nov had planned engineering works: trains ran Grand Canal Dock ↔ Malahide/Howth plus a Bray ↔ Greystones shuttle, leaving Lansdowne Rd–Shankill with zero weekend arrivals.`,
    `Collection window: ${DATA.meta.window.start.slice(0, 16).replace('T', ' ')} to ${DATA.meta.window.latest_poll.slice(0, 16).replace('T', ' ')} Dublin time (Mon 23 covers the evening start; Mon 30 runs through 20:48 discovery + 2h tail).`,
  ].map(s => `<li>${s}</li>`).join('');
})();

// ============================================================================
// PANEL 1: ANIMATED "DAY IN THE LIFE" MAP
// ============================================================================
(function initLiveMap() {
  const W = 400, H = 500;
  const proj = makeProjector(W, H, 26);
  const svg = $('liveMapSvg');
  const sparkSvg = $('sparkSvg');
  const daySel = $('mapDay');
  const slider = $('timeSlider');

  const availDays = DATA.meta.days.filter(d => (DATA.map.days[d] || []).length > 0);
  availDays.forEach(d => {
    const opt = document.createElement('option');
    opt.value = d;
    opt.textContent = `${DAY_LABELS[d] || d} (${DATA.map.days[d].length} frames)`;
    daySel.appendChild(opt);
  });
  // Default to Wed 25 Nov (most dramatic day)
  daySel.value = availDays.includes('2026-11-25') ? '2026-11-25' : availDays[0];

  let curDay = daySel.value;
  let frames = [];
  let frameSums = [];
  let frameIdx = 0;
  let playing = false;
  let speed = 4;
  let timer = null;
  let pinnedCode = null;

  // Static map layers + dynamic train layer
  let trainLayer = null;

  function buildStaticMap() {
    drawBaseMap(svg, W, H, proj, { trackWidth: 2.4, trackOpacity: 0.55 });
    // Station dots & selected major labels
    const labelOffset = {
      MHIDE: [-8, -2, 'end'],
      HOWTH: [0, -9, 'middle'],
      HWTHJ: [-8, -5, 'end'],
      CTARF: [-8, -4, 'end'],
      CNLLY: [-10, -1, 'end'],
      PERSE: [-10, 10, 'end'],
      GCDK:  [10, 1, 'start'],
      BROCK: [-9, 5, 'end'],
      DLERY: [9, 3, 'start'],
      DLKEY: [9, 3, 'start'],
      BRAY:  [-9, 4, 'end'],
      GSTNS: [-9, 4, 'end'],
    };
    DATA.stations.forEach(s => {
      const [x, y] = proj(s.lat, s.lon);
      const c = el('circle', {
        cx: x.toFixed(1),
        cy: y.toFixed(1),
        r: s.major ? 3.2 : 2.1,
        fill: 'var(--card)',
        stroke: 'var(--muted-foreground)',
        'stroke-width': s.major ? 1.4 : 1,
      });
      c.addEventListener('mousemove', e => showTip(e, `<b>${s.name}</b> (${s.code})<br>${s.zone} · ${s.lat.toFixed(4)}, ${s.lon.toFixed(4)}`));
      c.addEventListener('mouseleave', hideTip);
      svg.appendChild(c);
      if (labelOffset[s.code]) {
        const [dx, dy, anchor] = labelOffset[s.code];
        svg.appendChild(el('text', {
          x: (x + dx).toFixed(1),
          y: (y + dy).toFixed(1),
          'text-anchor': anchor,
          class: 'muted',
          style: 'font-size:9.5px;pointer-events:none',
        }, s.short));
      }
    });
    trainLayer = el('g', { id: 'trainLayer' });
    svg.appendChild(trainLayer);
  }

  function frameDelaySum(trList) {
    let s = 0;
    for (let i = 0; i < trList.length; i++) {
      if (trList[i][5] === 1 && trList[i][3] > 0) s += trList[i][3];
    }
    return s;
  }

  function loadDay(d, initialMode = 'peak') {
    curDay = d;
    frames = DATA.map.days[d] || [];
    frameSums = frames.map(f => frameDelaySum(f[1]));
    slider.min = 0;
    slider.max = Math.max(0, frames.length - 1);
    pinnedCode = null;

    if (initialMode === 'peak') {
      let bestI = 0, bestV = -1;
      frameSums.forEach((v, i) => { if (v > bestV) { bestV = v; bestI = i; } });
      frameIdx = bestI;
    } else if (initialMode === 'am') {
      frameIdx = findClosestMinute(8 * 60 + 30);
    } else {
      frameIdx = 0;
    }
    slider.value = frameIdx;
    drawSparkline();
    renderFrame();
  }

  function findClosestMinute(targetMin) {
    let best = 0, bestDiff = 1e9;
    frames.forEach((f, i) => {
      const diff = Math.abs(f[0] - targetMin);
      if (diff < bestDiff) { bestDiff = diff; best = i; }
    });
    return best;
  }

  let sparkCursor = null;
  function drawSparkline() {
    sparkSvg.replaceChildren();
    const sw = 400, sh = 56, px0 = 26, px1 = 394, py0 = 6, py1 = 40;
    const maxS = Math.max(20, ...frameSums);
    sparkSvg.appendChild(el('line', { x1: px0, y1: py1, x2: px1, y2: py1, stroke: 'var(--border)' }));
    sparkSvg.appendChild(el('text', { x: px0 - 3, y: py0 + 6, 'text-anchor': 'end', class: 'muted', style: 'font-size:8.5px' }, `${maxS}m`));
    sparkSvg.appendChild(el('text', { x: px0 - 3, y: py1, 'text-anchor': 'end', class: 'muted', style: 'font-size:8.5px' }, '0'));

    if (frames.length > 1) {
      const xOf = i => px0 + (i / (frames.length - 1)) * (px1 - px0);
      const yOf = v => py1 - (v / maxS) * (py1 - py0);
      let dArea = `M ${px0},${py1} `;
      let dLine = '';
      frames.forEach((f, i) => {
        const x = xOf(i).toFixed(1), y = yOf(frameSums[i]).toFixed(1);
        dArea += `L ${x},${y} `;
        dLine += `${i ? 'L' : 'M'}${x},${y} `;
      });
      dArea += `L ${px1},${py1} Z`;
      sparkSvg.appendChild(el('path', { d: dArea, fill: 'rgba(249,115,22,0.22)' }));
      sparkSvg.appendChild(el('path', { d: dLine, fill: 'none', stroke: '#b7490c', 'stroke-width': 1.4 }));

      // Hour ticks
      const ticks = [0, 0.25, 0.5, 0.75, 1];
      ticks.forEach(fr => {
        const idx = Math.round(fr * (frames.length - 1));
        const x = xOf(idx);
        sparkSvg.appendChild(el('text', {
          x: x.toFixed(1),
          y: 52,
          'text-anchor': fr === 0 ? 'start' : fr === 1 ? 'end' : 'middle',
          class: 'muted',
          style: 'font-size:9px',
        }, fmtHM(frames[idx][0])));
      });

      sparkCursor = el('line', {
        x1: xOf(frameIdx), y1: py0, x2: xOf(frameIdx), y2: py1,
        stroke: 'var(--primary)', 'stroke-width': 2,
      });
      sparkSvg.appendChild(sparkCursor);
    }
  }

  sparkSvg.addEventListener('click', e => {
    if (frames.length < 2) return;
    const rect = sparkSvg.getBoundingClientRect();
    const rel = ((e.clientX - rect.left) / rect.width) * 400;
    const frac = Math.max(0, Math.min(1, (rel - 26) / (394 - 26)));
    frameIdx = Math.round(frac * (frames.length - 1));
    slider.value = frameIdx;
    renderFrame();
  });

  function renderInspector(tr) {
    const box = $('trainInspector');
    if (!tr) {
      box.innerHTML = `<div class="ti-head"><span>Click or hover a train</span></div>
        <div class="ti-sub">Inspect live route, delay, and Irish Rail status message. Circles = Southbound, diamonds = Northbound.</div>`;
      return;
    }
    const code = DATA.map.codes[tr[0]];
    const delay = tr[3];
    const dir = tr[4] === 0 ? 'Southbound' : 'Northbound';
    const running = tr[5] === 1;
    const route = DATA.map.routes[tr[6]] || '';
    const note = DATA.map.notes[tr[7]] || '';
    const badgeCol = running ? delayColor(delay) : '#64748b';
    const badgeTxt = running ? (delay > 0 ? `+${delay}m` : `${delay}m`) : 'Upcoming';
    box.innerHTML = `
      <div class="ti-head">
        <span>${code} · ${dir}</span>
        <span class="badge" style="background:${badgeCol};color:${running && delay <= 3 ? '#000' : '#fff'}">${badgeTxt}</span>
      </div>
      <div style="font-weight:500;margin-bottom:2px">${route}</div>
      <div class="ti-sub">${note}</div>
    `;
  }

  function renderFrame() {
    if (!frames.length) return;
    const [minuteOfDay, trList] = frames[frameIdx];
    const showUpcoming = $('showUpcoming').checked;

    $('clockTime').textContent = fmtHM(minuteOfDay);
    $('clockDay').textContent = DAY_LABELS[curDay] || curDay;

    if (sparkCursor && frames.length > 1) {
      const cx = 26 + (frameIdx / (frames.length - 1)) * (394 - 26);
      sparkCursor.setAttribute('x1', cx.toFixed(1));
      sparkCursor.setAttribute('x2', cx.toFixed(1));
    }

    const running = trList.filter(t => t[5] === 1);
    const late3 = running.filter(t => t[3] > 3).length;
    const delaySum = running.reduce((a, t) => a + Math.max(0, t[3]), 0);
    $('liveRunning').textContent = running.length;
    $('liveLate').textContent = late3;
    $('liveSum').textContent = `${delaySum}m`;

    trainLayer.replaceChildren();
    const visible = showUpcoming ? trList : running;
    // Draw least delayed first so severe delays render cleanly on top
    const ordered = visible.slice().sort((a, b) => (a[5] - b[5]) || (a[3] - b[3]));
    let pinnedObj = null;

    ordered.forEach(tr => {
      const code = DATA.map.codes[tr[0]];
      const lat = tr[1] / 10000;
      const lon = tr[2] / 10000;
      const delay = tr[3];
      const dir = tr[4]; // 0=SB, 1=NB
      const isRun = tr[5] === 1;
      const [x, y] = proj(lat, lon);
      const isPinned = pinnedCode === code;
      if (isPinned) pinnedObj = tr;

      const r = !isRun ? 3.5 : (delay > 20 ? 7.2 : delay > 10 ? 6.2 : delay > 3 ? 5.2 : 4.4);
      const col = isRun ? delayColor(delay) : 'none';
      const stroke = isPinned ? '#ffffff' : (isRun ? 'rgba(15,23,42,0.8)' : '#94a3b8');
      const sw = isPinned ? 2.2 : 1.1;

      let shape;
      if (dir === 0) {
        // Southbound circle
        shape = el('circle', { cx: x.toFixed(1), cy: y.toFixed(1), r, fill: col, stroke, 'stroke-width': sw });
      } else {
        // Northbound diamond
        const d = `M ${x.toFixed(1)},${(y - r - 0.8).toFixed(1)} L ${(x + r + 0.8).toFixed(1)},${y.toFixed(1)} L ${x.toFixed(1)},${(y + r + 0.8).toFixed(1)} L ${(x - r - 0.8).toFixed(1)},${y.toFixed(1)} Z`;
        shape = el('path', { d, fill: col, stroke, 'stroke-width': sw });
      }
      shape.style.cursor = 'pointer';
      shape.addEventListener('mousemove', e => {
        renderInspector(tr);
        const rt = DATA.map.routes[tr[6]] || '';
        const nt = DATA.map.notes[tr[7]] || '';
        showTip(e, `<b>${code}</b> (${dir === 0 ? 'SB' : 'NB'}) · <b>${isRun ? (delay > 0 ? `+${delay}m` : `${delay}m`) : 'Upcoming'}</b><br>${rt}<br><span style="opacity:.8">${nt}</span>`);
      });
      shape.addEventListener('mouseleave', () => {
        hideTip();
        if (pinnedObj) renderInspector(pinnedObj);
      });
      shape.addEventListener('click', () => {
        pinnedCode = (pinnedCode === code) ? null : code;
        renderFrame();
      });
      trainLayer.appendChild(shape);
    });

    // Populate active trains list sorted by delay descending
    const sortedRun = running.slice().sort((a, b) => b[3] - a[3]);
    $('trainListHead').textContent = `Running trains (${sortedRun.length}) — click to pin`;
    const rowsEl = $('trainRows');
    if (!sortedRun.length) {
      rowsEl.innerHTML = '<div style="padding:10px;font-size:11.5px;color:var(--muted-foreground)">No running DART services at this time.</div>';
    } else {
      rowsEl.innerHTML = sortedRun.map(tr => {
        const code = DATA.map.codes[tr[0]];
        const delay = tr[3];
        const dir = tr[4] === 0 ? '↓' : '↑';
        const route = DATA.map.routes[tr[6]] || '';
        const cls = pinnedCode === code ? 'train-row pinned' : 'train-row';
        return `<div class="${cls}" data-code="${code}">
          <span class="tcode">${dir} ${code}</span>
          <span class="troute" title="${route}">${route}</span>
          <span class="badge" style="background:${delayColor(delay)};color:${delay <= 3 ? '#000' : '#fff'}">${delay > 0 ? '+' + delay + 'm' : delay + 'm'}</span>
        </div>`;
      }).join('');
      rowsEl.querySelectorAll('.train-row').forEach((rowEl, idx) => {
        rowEl.addEventListener('click', () => {
          const code = rowEl.dataset.code;
          pinnedCode = (pinnedCode === code) ? null : code;
          renderFrame();
        });
        rowEl.addEventListener('mouseenter', () => renderInspector(sortedRun[idx]));
      });
    }

    if (pinnedObj) renderInspector(pinnedObj);
    else if (sortedRun.length) renderInspector(sortedRun[0]);
    else renderInspector(null);
  }

  function stopPlay() {
    playing = false;
    $('playBtn').textContent = 'Play';
    $('playBtn').classList.remove('active');
    if (timer) { clearInterval(timer); timer = null; }
  }
  function startPlay() {
    stopPlay();
    playing = true;
    $('playBtn').textContent = 'Pause';
    $('playBtn').classList.add('active');
    const ms = Math.max(35, Math.round(600 / speed));
    timer = setInterval(() => {
      frameIdx = (frameIdx + 1) % frames.length;
      slider.value = frameIdx;
      renderFrame();
    }, ms);
  }

  $('playBtn').addEventListener('click', () => playing ? stopPlay() : startPlay());
  document.querySelectorAll('[data-speed]').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-speed]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      speed = Number(btn.dataset.speed);
      if (playing) startPlay();
    });
  });
  daySel.addEventListener('change', () => { stopPlay(); loadDay(daySel.value, 'peak'); });
  slider.addEventListener('input', () => { frameIdx = Number(slider.value); renderFrame(); });
  $('showUpcoming').addEventListener('change', renderFrame);
  $('jumpAm').addEventListener('click', () => { stopPlay(); frameIdx = findClosestMinute(8 * 60 + 30); slider.value = frameIdx; renderFrame(); });
  $('jumpPm').addEventListener('click', () => { stopPlay(); frameIdx = findClosestMinute(17 * 60 + 30); slider.value = frameIdx; renderFrame(); });
  $('jumpPeak').addEventListener('click', () => {
    stopPlay();
    let bestI = 0, bestV = -1;
    frameSums.forEach((v, i) => { if (v > bestV) { bestV = v; bestI = i; } });
    frameIdx = bestI;
    slider.value = frameIdx;
    renderFrame();
  });

  buildStaticMap();
  loadDay(curDay, 'peak');
})();

// ============================================================================
// PANEL 2: DELAY DISTRIBUTIONS & PERCENTILES
// ============================================================================
(function initDistributions() {
  const state = { dir: 'all', branch: 'all', dayType: 'all' };

  function bindGroup(id, key) {
    $(id).querySelectorAll('.btn').forEach(btn => {
      btn.addEventListener('click', () => {
        $(id).querySelectorAll('.btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        state[key] = btn.dataset.val;
        render();
      });
    });
  }
  bindGroup('distDirBtns', 'dir');
  bindGroup('distBranchBtns', 'branch');
  bindGroup('distDayTypeBtns', 'dayType');
  $('showP99').addEventListener('change', render);

  function filtered() {
    return DATA.arrivals.filter(r => {
      if (state.dir !== 'all' && String(r[3]) !== state.dir) return false;
      if (state.branch !== 'all' && String(r[4]) !== state.branch) return false;
      if (state.dayType !== 'all') {
        const isWknd = WEEKEND_DAYS.has(DATA.meta.days[r[0]]);
        if (state.dayType === 'weekend' && !isWknd) return false;
        if (state.dayType === 'weekday' && isWknd) return false;
      }
      return true;
    });
  }

  function render() {
    const rows = filtered();
    const vals = rows.map(r => r[5] / 10);
    const st = calcStats(vals);
    if (!st) {
      $('distStats').innerHTML = '<span>No matching stop arrivals in this filter.</span>';
      $('histSvg').replaceChildren();
      $('fanSvg').replaceChildren();
      $('dailySvg').replaceChildren();
      return;
    }

    $('distStats').innerHTML = [
      ['n', st.n.toLocaleString()],
      ['p50 (median)', st.p50.toFixed(1) + 'm'],
      ['Mean', st.mean.toFixed(2) + 'm'],
      ['p75', st.p75.toFixed(1) + 'm'],
      ['p90', st.p90.toFixed(1) + 'm'],
      ['p95', st.p95.toFixed(1) + 'm'],
      ['p99', st.p99.toFixed(1) + 'm'],
      ['Max', st.max.toFixed(1) + 'm'],
      ['> 3m', st.pct3.toFixed(1) + '%'],
    ].map(([k, v]) => `<span>${k}:<b>${v}</b></span>`).join('');

    drawHistogram(vals, st);
    drawHourlyFan(rows);
    drawDailyRanges(rows);
  }

  function drawHistogram(vals, st) {
    const svg = $('histSvg');
    svg.replaceChildren();
    const W = 700, H = 205, x0 = 46, x1 = 684, y0 = 22, y1 = 172;
    const minBin = -5, maxBin = 25; // last bin = 25+
    const nBins = maxBin - minBin + 1;
    const counts = new Array(nBins).fill(0);
    vals.forEach(v => {
      const b = Math.max(minBin, Math.min(maxBin, Math.floor(v)));
      counts[b - minBin]++;
    });
    const maxC = Math.max(1, ...counts);
    const bw = (x1 - x0) / nBins;

    // Grid
    for (let j = 0; j <= 4; j++) {
      const c = Math.round(maxC * j / 4);
      const y = y1 - (y1 - y0) * j / 4;
      svg.appendChild(el('line', { x1: x0, y1: y, x2: x1, y2: y, stroke: 'var(--border)' }));
      svg.appendChild(el('text', { x: x0 - 6, y: y + 3.5, 'text-anchor': 'end', class: 'muted' }, c.toLocaleString()));
    }

    counts.forEach((c, idx) => {
      const binVal = minBin + idx;
      const h = (c / maxC) * (y1 - y0);
      const x = x0 + idx * bw;
      const rect = el('rect', {
        x: (x + 0.8).toFixed(1),
        y: (y1 - h).toFixed(1),
        width: Math.max(1, bw - 1.6).toFixed(1),
        height: h.toFixed(1),
        rx: 1.5,
        fill: delayColor(binVal + 0.5),
        opacity: 0.86,
      });
      const lbl = binVal === maxBin ? `≥ ${maxBin} min` : `${binVal} to ${binVal + 1} min`;
      rect.addEventListener('mousemove', e => showTip(e, `<b>${lbl}</b><br>${c.toLocaleString()} arrivals (${(100 * c / vals.length).toFixed(1)}%)`));
      rect.addEventListener('mouseleave', hideTip);
      svg.appendChild(rect);

      if (binVal % 5 === 0 || binVal === maxBin) {
        svg.appendChild(el('text', {
          x: (x + bw / 2).toFixed(1),
          y: y1 + 14,
          'text-anchor': 'middle',
          class: 'muted',
        }, binVal === maxBin ? '25+m' : `${binVal}m`));
      }
    });

    // Reference lines: p50, Mean, p90, p95
    const xOfVal = v => x0 + (Math.max(minBin, Math.min(maxBin + 0.8, v)) - minBin) * bw;
    const markers = [
      { v: st.p50, lbl: `p50 ${st.p50.toFixed(1)}m`, col: '#00759b', dy: 0 },
      { v: st.mean, lbl: `Mean ${st.mean.toFixed(1)}m`, col: '#6840ad', dy: 12 },
      { v: st.p90, lbl: `p90 ${st.p90.toFixed(1)}m`, col: '#8a5700', dy: 0 },
      { v: st.p95, lbl: `p95 ${st.p95.toFixed(1)}m`, col: '#ce3333', dy: 12 },
    ];
    markers.forEach(m => {
      const mx = xOfVal(m.v);
      svg.appendChild(el('line', {
        x1: mx.toFixed(1), y1: y0, x2: mx.toFixed(1), y2: y1,
        stroke: m.col, 'stroke-width': 1.6, 'stroke-dasharray': '4 3',
      }));
      svg.appendChild(el('text', {
        x: Math.min(x1 - 4, mx + 3).toFixed(1),
        y: (y0 - 6 + m.dy).toFixed(1),
        'text-anchor': mx > x1 - 75 ? 'end' : 'start',
        style: `fill:${m.col};font-size:10px;font-weight:600`,
      }, m.lbl));
    });
    svg.appendChild(el('text', { x: (x0 + x1) / 2, y: H - 3, 'text-anchor': 'middle', class: 'muted' }, 'Arrival delay vs. timetable (minutes)'));
  }

  function drawHourlyFan(rows) {
    const svg = $('fanSvg');
    svg.replaceChildren();
    const W = 700, H = 230, x0 = 46, x1 = 684, y0 = 16, y1 = 194;
    const hours = [];
    for (let h = 6; h <= 23; h++) hours.push(h);

    const byH = new Map(hours.map(h => [h, []]));
    rows.forEach(r => { if (byH.has(r[1])) byH.get(r[1]).push(r[5] / 10); });
    const pts = hours.map(h => ({ h, st: calcStats(byH.get(h)) }));
    const valid = pts.filter(p => p.st && p.st.n >= 5);
    if (!valid.length) return;

    const showP99 = $('showP99').checked;
    const rawMax = Math.max(10, ...valid.map(p => showP99 ? p.st.p99 : p.st.p95));
    const yMax = Math.ceil(Math.max(15, rawMax * 1.12) / 5) * 5;
    const yMin = -2;

    const xOf = h => x0 + ((h - 6) / 17) * (x1 - x0);
    const yOf = v => y1 - ((Math.max(yMin, Math.min(yMax, v)) - yMin) / (yMax - yMin)) * (y1 - y0);

    // Grid
    const yStep = Math.max(5, Math.ceil((yMax / 4) / 5) * 5);
    for (let v = 0; v <= yMax; v += yStep) {
      const y = yOf(v);
      svg.appendChild(el('line', { x1: x0, y1: y, x2: x1, y2: y, stroke: v === 0 ? 'var(--muted-foreground)' : 'var(--border)', 'stroke-dasharray': v === 0 ? '3 3' : '' }));
      svg.appendChild(el('text', { x: x0 - 6, y: y + 3.5, 'text-anchor': 'end', class: 'muted' }, `${v}m`));
    }

    function bandPath(lowKey, highKey) {
      let d = '';
      valid.forEach((p, i) => { d += `${i ? 'L' : 'M'}${xOf(p.h).toFixed(1)},${yOf(p.st[highKey]).toFixed(1)} `; });
      for (let i = valid.length - 1; i >= 0; i--) {
        d += `L ${xOf(valid[i].h).toFixed(1)},${yOf(valid[i].st[lowKey]).toFixed(1)} `;
      }
      return d + 'Z';
    }
    function linePath(key) {
      return valid.map((p, i) => `${i ? 'L' : 'M'}${xOf(p.h).toFixed(1)},${yOf(p.st[key]).toFixed(1)}`).join(' ');
    }

    svg.appendChild(el('path', { d: bandPath('p10', 'p90'), fill: 'rgba(56,189,248,0.14)' }));
    svg.appendChild(el('path', { d: bandPath('p25', 'p75'), fill: 'rgba(56,189,248,0.28)' }));
    if (showP99) {
      svg.appendChild(el('path', { d: linePath('p99'), fill: 'none', stroke: '#ce3333', 'stroke-width': 1.3, 'stroke-dasharray': '2 3', opacity: 0.85 }));
    }
    svg.appendChild(el('path', { d: linePath('p95'), fill: 'none', stroke: '#b7490c', 'stroke-width': 1.8, 'stroke-dasharray': '5 3' }));
    svg.appendChild(el('path', { d: linePath('p50'), fill: 'none', stroke: '#00759b', 'stroke-width': 2.4 }));

    // Hour labels + interactive hover columns
    const colW = (x1 - x0) / 17;
    hours.forEach(h => {
      const x = xOf(h);
      if (h % 2 === 0 || h === 23) {
        svg.appendChild(el('text', { x: x.toFixed(1), y: y1 + 15, 'text-anchor': 'middle', class: 'muted' }, `${String(h).padStart(2, '0')}:00`));
      }
      const p = pts[h - 6];
      if (p.st && p.st.n >= 5) {
        svg.appendChild(el('circle', { cx: x.toFixed(1), cy: yOf(p.st.p50).toFixed(1), r: 3, fill: '#00759b' }));
        const hit = el('rect', {
          x: (x - colW / 2).toFixed(1), y: y0, width: colW.toFixed(1), height: y1 - y0,
          fill: 'transparent', style: 'cursor:crosshair',
        });
        hit.addEventListener('mousemove', e => showTip(e,
          `<b>${String(h).padStart(2, '0')}:00–${String(h + 1).padStart(2, '0')}:00</b> (n=${p.st.n.toLocaleString()})<br>` +
          `p50: <b>${p.st.p50.toFixed(1)}m</b> · Mean: ${p.st.mean.toFixed(1)}m<br>` +
          `p75: ${p.st.p75.toFixed(1)}m · p90: ${p.st.p90.toFixed(1)}m<br>` +
          `p95: <b>${p.st.p95.toFixed(1)}m</b> · p99: ${p.st.p99.toFixed(1)}m<br>` +
          `Late &gt;3m: ${p.st.pct3.toFixed(1)}%`
        ));
        hit.addEventListener('mouseleave', hideTip);
        svg.appendChild(hit);
      }
    });
  }

  function drawDailyRanges(rows) {
    const svg = $('dailySvg');
    svg.replaceChildren();
    const W = 700, H = 215, x0 = 96, x1 = 622, y0 = 10, y1 = 186;
    const byD = DATA.meta.days.map((d, di) => ({
      day: d,
      label: DAY_LABELS[d] || d,
      st: calcStats(rows.filter(r => r[0] === di).map(r => r[5] / 10)),
    }));
    const valid = byD.filter(d => d.st);
    if (!valid.length) return;
    const xMax = Math.ceil(Math.max(20, ...valid.map(d => Math.min(90, d.st.p99 * 1.05))) / 5) * 5;
    const xMin = -3;
    const xOf = v => x0 + ((Math.max(xMin, Math.min(xMax, v)) - xMin) / (xMax - xMin)) * (x1 - x0);
    const rowH = (y1 - y0) / byD.length;

    const xStep = Math.max(5, Math.ceil((xMax / 5) / 5) * 5);
    for (let v = 0; v <= xMax; v += xStep) {
      const x = xOf(v);
      svg.appendChild(el('line', { x1: x, y1: y0, x2: x, y2: y1, stroke: v === 0 ? 'var(--muted-foreground)' : 'var(--border)', 'stroke-dasharray': v === 0 ? '3 3' : '' }));
      svg.appendChild(el('text', { x: x.toFixed(1), y: y1 + 15, 'text-anchor': 'middle', class: 'muted' }, `${v}m`));
    }

    byD.forEach((d, i) => {
      const cy = y0 + (i + 0.5) * rowH;
      svg.appendChild(el('text', { x: x0 - 8, y: cy + 3.5, 'text-anchor': 'end' }, d.label));
      if (!d.st) {
        svg.appendChild(el('text', { x: x0 + 6, y: cy + 3.5, class: 'muted' }, '—'));
        return;
      }
      const s = d.st;
      // Whisker p10 -> p95
      svg.appendChild(el('line', {
        x1: xOf(s.p10).toFixed(1), y1: cy, x2: xOf(s.p95).toFixed(1), y2: cy,
        stroke: 'var(--muted-foreground)', 'stroke-width': 1.6,
      }));
      // p25 -> p75 box
      const bx1 = xOf(s.p25), bx2 = xOf(s.p75);
      svg.appendChild(el('rect', {
        x: bx1.toFixed(1), y: (cy - 5).toFixed(1),
        width: Math.max(2, bx2 - bx1).toFixed(1), height: 10, rx: 3,
        fill: delayColor(s.p50), opacity: 0.78,
      }));
      // p50 dot
      svg.appendChild(el('circle', { cx: xOf(s.p50).toFixed(1), cy: cy.toFixed(1), r: 4, fill: '#ffffff', stroke: '#0f172a', 'stroke-width': 1.3 }));
      // p99 diamond
      const px = xOf(s.p99);
      svg.appendChild(el('path', {
        d: `M ${px},${cy - 4} L ${px + 4},${cy} L ${px},${cy + 4} L ${px - 4},${cy} Z`,
        fill: '#ce3333',
      }));
      svg.appendChild(el('text', { x: x1 + 14, y: cy + 3.5, class: 'muted' }, `p50 ${s.p50.toFixed(1)}m`));

      const hit = el('rect', { x: x0, y: cy - rowH / 2, width: x1 - x0 + 72, height: rowH, fill: 'transparent', style: 'cursor:pointer' });
      hit.addEventListener('mousemove', e => showTip(e,
        `<b>${d.label} (${d.day})</b> · n=${s.n.toLocaleString()}<br>` +
        `p50: <b>${s.p50.toFixed(1)}m</b> · Mean: ${s.mean.toFixed(2)}m<br>` +
        `IQR: ${s.p25.toFixed(1)}m – ${s.p75.toFixed(1)}m<br>` +
        `p95: <b>${s.p95.toFixed(1)}m</b> · p99: ${s.p99.toFixed(1)}m · Max: ${s.max.toFixed(1)}m<br>` +
        `Late &gt;3m: ${s.pct3.toFixed(1)}%`
      ));
      hit.addEventListener('mouseleave', hideTip);
      svg.appendChild(hit);
    });
  }

  render();
})();

// ============================================================================
// PANEL 3: TIME-OF-DAY x DAY-OF-WEEK HEATMAP
// ============================================================================
(function initHeatmap() {
  const state = { metric: 'mean', dir: 'all' };

  function bind(id, key) {
    $(id).querySelectorAll('.btn').forEach(btn => {
      btn.addEventListener('click', () => {
        $(id).querySelectorAll('.btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        state[key] = btn.dataset.val;
        render();
      });
    });
  }
  bind('hmMetricBtns', 'metric');
  bind('hmDirBtns', 'dir');

  const METRIC_CFG = {
    mean: { label: 'Mean arrival delay (min)', cap: 15, fmt: v => v.toFixed(1), val: s => s.mean },
    p50:  { label: 'Median arrival delay (min)', cap: 12, fmt: v => v.toFixed(1), val: s => s.p50 },
    pct3: { label: '% arrivals > 3 min late', cap: 100, fmt: v => Math.round(v) + '%', val: s => s.pct3 },
    p95:  { label: 'p95 arrival delay (min)', cap: 30, fmt: v => Math.round(v) + '', val: s => s.p95 },
    sum:  { label: 'Total positive late arrival-mins', cap: 3500, fmt: v => v >= 1000 ? (v / 1000).toFixed(1) + 'k' : String(Math.round(v)), val: s => s.posSum },
  };

  function render() {
    const svg = $('heatmapSvg');
    svg.replaceChildren();
    const cfg = METRIC_CFG[state.metric];
    const W = 700, H = 265, x0 = 92, x1 = 692, y0 = 24, y1 = 244;
    const hours = [];
    for (let h = 6; h <= 23; h++) hours.push(h);
    const nDays = DATA.meta.days.length;
    const cw = (x1 - x0) / hours.length;
    const ch = (y1 - y0) / nDays;

    // Bucket values
    const grid = Array.from({ length: nDays }, () => Array.from({ length: hours.length }, () => []));
    DATA.arrivals.forEach(r => {
      if (state.dir !== 'all' && String(r[3]) !== state.dir) return;
      const hi = r[1] - 6;
      if (hi < 0 || hi >= hours.length) return;
      grid[r[0]][hi].push(r[5] / 10);
    });

    // Hour headers
    hours.forEach((h, hi) => {
      svg.appendChild(el('text', {
        x: (x0 + (hi + 0.5) * cw).toFixed(1),
        y: y0 - 7,
        'text-anchor': 'middle',
        class: 'muted',
      }, String(h).padStart(2, '0')));
    });

    // Rows
    DATA.meta.days.forEach((day, di) => {
      const y = y0 + di * ch;
      svg.appendChild(el('text', { x: x0 - 7, y: (y + ch / 2 + 3.5).toFixed(1), 'text-anchor': 'end' }, DAY_LABELS[day] || day));
      hours.forEach((h, hi) => {
        const x = x0 + hi * cw;
        const vals = grid[di][hi];
        if (!vals.length) {
          svg.appendChild(el('rect', {
            x: (x + 1.5).toFixed(1), y: (y + 1.5).toFixed(1),
            width: (cw - 3).toFixed(1), height: (ch - 3).toFixed(1),
            rx: 3, fill: 'var(--secondary)', opacity: 0.45,
          }));
          return;
        }
        const st = calcStats(vals);
        const v = cfg.val(st);
        const t = Math.max(0, Math.min(1, v / cfg.cap));
        const fill = rampColor(t);
        const rect = el('rect', {
          x: (x + 1.5).toFixed(1), y: (y + 1.5).toFixed(1),
          width: (cw - 3).toFixed(1), height: (ch - 3).toFixed(1),
          rx: 3, fill, style: 'cursor:pointer',
        });
        const txt = el('text', {
          x: (x + cw / 2).toFixed(1),
          y: (y + ch / 2 + 3.5).toFixed(1),
          'text-anchor': 'middle',
          style: `fill:${contrastText(fill.match(/\d+/g).map(Number))};font-size:9.5px;font-weight:600;pointer-events:none`,
        }, cfg.fmt(v));

        rect.addEventListener('mousemove', e => showTip(e,
          `<b>${DAY_LABELS[day] || day} · ${String(h).padStart(2, '0')}:00–${String(h + 1).padStart(2, '0')}:00</b><br>` +
          `Arrivals: ${st.n} · Mean: <b>${st.mean.toFixed(1)}m</b> · Median: ${st.p50.toFixed(1)}m<br>` +
          `p95: ${st.p95.toFixed(1)}m · Max: ${st.max.toFixed(1)}m<br>` +
          `Late &gt;3m: <b>${st.pct3.toFixed(1)}%</b> · Total late mins: ${Math.round(st.posSum).toLocaleString()}m`
        ));
        rect.addEventListener('mouseleave', hideTip);
        svg.appendChild(rect);
        svg.appendChild(txt);
      });
    });

    svg.appendChild(el('text', { x: (x0 + x1) / 2, y: H - 4, 'text-anchor': 'middle', class: 'muted' }, 'Hour of day (Dublin local time)'));

    // Scale legend
    const steps = [0, 0.25, 0.5, 0.75, 1];
    $('hmLegend').innerHTML = `<span style="font-weight:600;color:var(--foreground)">${cfg.label}:</span>` +
      steps.map(t => `<span class="leg-item"><i class="swatch" style="background:${rampColor(t)}"></i>${cfg.fmt(t * cfg.cap)}${t === 1 ? '+' : ''}</span>`).join('');
  }

  render();
})();

// ============================================================================
// PANEL 4: ON-TIME SCORECARD BY STATION
// ============================================================================
(function initStationScorecard() {
  const state = { metric: 'mean', slice: 'all', mapDir: 'all', hoverIdx: null };

  function bind(id, key) {
    $(id).querySelectorAll('.btn').forEach(btn => {
      btn.addEventListener('click', () => {
        $(id).querySelectorAll('.btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        state[key] = btn.dataset.val;
        render();
      });
    });
  }
  bind('stMetricBtns', 'metric');
  bind('stSliceBtns', 'slice');
  bind('stMapDirBtns', 'mapDir');

  const METRIC_CFG = {
    mean: { label: 'Mean arrival delay (min)', cap: 12, fmt: v => v.toFixed(1) + 'm', val: s => s.mean },
    p50:  { label: 'Median arrival delay (min)', cap: 10, fmt: v => v.toFixed(1) + 'm', val: s => s.p50 },
    pct3: { label: '% arrivals > 3 min late', cap: 100, fmt: v => v.toFixed(0) + '%', val: s => s.pct3 },
    pct5: { label: '% arrivals > 5 min late', cap: 100, fmt: v => v.toFixed(0) + '%', val: s => s.pct5 },
    p95:  { label: 'p95 arrival delay (min)', cap: 30, fmt: v => v.toFixed(1) + 'm', val: s => s.p95 },
  };

  function inSlice(dayStr) {
    if (state.slice === 'all') return true;
    if (state.slice === 'weekend') return WEEKEND_DAYS.has(dayStr);
    if (state.slice === 'weekday') return !WEEKEND_DAYS.has(dayStr);
    if (state.slice === 'wed') return dayStr === '2026-11-25';
    if (state.slice === 'calm') return dayStr === '2026-11-26' || dayStr === '2026-11-27';
    return true;
  }

  let stationStats = [];

  function computeStations() {
    const n = DATA.stations.length;
    const allB = Array.from({ length: n }, () => []);
    const sbB = Array.from({ length: n }, () => []);
    const nbB = Array.from({ length: n }, () => []);
    DATA.arrivals.forEach(r => {
      if (!inSlice(DATA.meta.days[r[0]])) return;
      const v = r[5] / 10;
      allB[r[2]].push(v);
      if (r[3] === 0) sbB[r[2]].push(v);
      else nbB[r[2]].push(v);
    });
    stationStats = DATA.stations.map((s, i) => ({
      station: s,
      all: calcStats(allB[i]),
      sb: calcStats(sbB[i]),
      nb: calcStats(nbB[i]),
    }));
  }

  function updateReadout(idx) {
    const elR = $('stationReadout');
    if (idx === null) {
      elR.innerHTML = 'Hover any station on the map or chart to compare Southbound vs. Northbound performance.';
      return;
    }
    const row = stationStats[idx];
    const fmtSide = (lbl, col, s) => s
      ? `<span style="color:${col};font-weight:600">${lbl}:</span> Mean <b>${s.mean.toFixed(1)}m</b> · Med ${s.p50.toFixed(1)}m · p95 ${s.p95.toFixed(1)}m · &gt;3m <b>${s.pct3.toFixed(0)}%</b> (n=${s.n})`
      : `<span style="color:${col};font-weight:600">${lbl}:</span> no arrivals`;
    elR.innerHTML = `<b>${row.station.name}</b> (${row.station.zone}) · ${fmtSide('SB', '#00759b', row.sb)} · ${fmtSide('NB', '#b7490c', row.nb)}`;
  }

  function setHover(idx) {
    state.hoverIdx = idx;
    updateReadout(idx);
    document.querySelectorAll('.st-map-dot').forEach(d => {
      const i = Number(d.dataset.idx);
      d.setAttribute('stroke-width', i === idx ? 2.6 : 1.1);
      d.setAttribute('stroke', i === idx ? '#ffffff' : 'rgba(15,23,42,0.75)');
    });
    document.querySelectorAll('.st-row-bg').forEach(r => {
      const i = Number(r.dataset.idx);
      r.setAttribute('fill', i === idx ? 'rgba(56,189,248,0.14)' : 'transparent');
    });
  }

  function render() {
    computeStations();
    const cfg = METRIC_CFG[state.metric];

    // 1. Geographic Scorecard Map
    const mapSvg = $('scoreMapSvg');
    const MW = 320, MH = 560;
    const proj = makeProjector(MW, MH, 26);
    drawBaseMap(mapSvg, MW, MH, proj, { trackWidth: 2, trackOpacity: 0.45 });

    const mapVals = stationStats.map(r => {
      const s = state.mapDir === 'all' ? r.all : (state.mapDir === '0' ? r.sb : r.nb);
      return s ? cfg.val(s) : null;
    });
    const nonNull = mapVals.filter(v => v !== null);
    const maxV = Math.max(cfg.cap * 0.4, ...(nonNull.length ? nonNull : [1]));

    const majorOffsets = {
      MHIDE: [-12, 3, 'end'],
      HOWTH: [0, -13, 'middle'],
      HWTHJ: [-12, -5, 'end'],
      CNLLY: [13, -6, 'start'],
      GCDK:  [13, 2, 'start'],
      BROCK: [-12, 6, 'end'],
      DLERY: [13, 3, 'start'],
      DLKEY: [13, 3, 'start'],
      BRAY:  [-12, 4, 'end'],
      GSTNS: [-12, 4, 'end'],
    };

    stationStats.forEach((row, i) => {
      const [x, y] = proj(row.station.lat, row.station.lon);
      const v = mapVals[i];
      if (v === null) {
        const c = el('circle', {
          cx: x.toFixed(1), cy: y.toFixed(1), r: 3,
          fill: 'none', stroke: 'var(--muted-foreground)', 'stroke-dasharray': '2 2',
          class: 'st-map-dot', 'data-idx': i,
        });
        c.addEventListener('mouseenter', () => setHover(i));
        mapSvg.appendChild(c);
      } else {
        const t = Math.max(0, Math.min(1, v / maxV));
        const r = 3.5 + t * 8.0;
        const c = el('circle', {
          cx: x.toFixed(1), cy: y.toFixed(1), r: r.toFixed(1),
          fill: rampColor(Math.min(1, v / cfg.cap)),
          stroke: 'rgba(15,23,42,0.75)', 'stroke-width': 1.1,
          opacity: 0.92, style: 'cursor:pointer',
          class: 'st-map-dot', 'data-idx': i,
        });
        c.addEventListener('mouseenter', () => setHover(i));
        c.addEventListener('mousemove', e => showTip(e, `<b>${row.station.name}</b><br>${cfg.label}: <b>${cfg.fmt(v)}</b>`));
        c.addEventListener('mouseleave', hideTip);
        mapSvg.appendChild(c);
      }
      if (majorOffsets[row.station.code]) {
        const [dx, dy, anchor] = majorOffsets[row.station.code];
        mapSvg.appendChild(el('text', {
          x: (x + dx).toFixed(1), y: (y + dy).toFixed(1),
          'text-anchor': anchor, class: 'muted', style: 'font-size:9px;pointer-events:none',
        }, row.station.short));
      }
    });

    // 2. Dumbbell Comparison Chart (Southbound vs Northbound)
    const dbSvg = $('dumbbellSvg');
    dbSvg.replaceChildren();
    const DW = 430, DH = 560, x0 = 104, x1 = 414, y0 = 20, y1 = 532;
    const allSideVals = stationStats.flatMap(r => [r.sb ? cfg.val(r.sb) : null, r.nb ? cfg.val(r.nb) : null]).filter(v => v !== null);
    const xMax = Math.max(5, Math.ceil(Math.max(...(allSideVals.length ? allSideVals : [10])) * 1.1 / 5) * 5);
    const xOf = v => x0 + (Math.max(0, Math.min(xMax, v)) / xMax) * (x1 - x0);
    const rowH = (y1 - y0) / DATA.stations.length;

    // Vertical grid
    for (let j = 0; j <= 4; j++) {
      const v = xMax * j / 4;
      const x = xOf(v);
      dbSvg.appendChild(el('line', { x1: x, y1: y0, x2: x, y2: y1, stroke: 'var(--border)' }));
      dbSvg.appendChild(el('text', { x: x.toFixed(1), y: y0 - 6, 'text-anchor': 'middle', class: 'muted' }, state.metric.startsWith('pct') ? `${Math.round(v)}%` : `${v.toFixed(0)}m`));
    }

    stationStats.forEach((row, i) => {
      const cy = y0 + (i + 0.5) * rowH;
      const bg = el('rect', {
        x: 0, y: (y0 + i * rowH).toFixed(1), width: DW, height: rowH.toFixed(1),
        fill: 'transparent', class: 'st-row-bg', 'data-idx': i, style: 'cursor:pointer',
      });
      bg.addEventListener('mouseenter', () => setHover(i));
      dbSvg.appendChild(bg);

      // Subtle zone divider before Howth branch & before Trunk
      if (row.station.code === 'HOWTH' || row.station.code === 'HWTHJ') {
        dbSvg.appendChild(el('line', { x1: 6, y1: (y0 + i * rowH).toFixed(1), x2: x1, y2: (y0 + i * rowH).toFixed(1), stroke: 'var(--border)', 'stroke-dasharray': '2 3' }));
      }

      dbSvg.appendChild(el('text', {
        x: x0 - 7, y: (cy + 3.2).toFixed(1), 'text-anchor': 'end',
        style: `font-size:10px;font-weight:${row.station.major ? '600' : '400'};pointer-events:none`,
      }, row.station.short));

      const vsb = row.sb ? cfg.val(row.sb) : null;
      const vnb = row.nb ? cfg.val(row.nb) : null;
      if (vsb !== null && vnb !== null) {
        dbSvg.appendChild(el('line', {
          x1: xOf(vsb).toFixed(1), y1: cy.toFixed(1),
          x2: xOf(vnb).toFixed(1), y2: cy.toFixed(1),
          stroke: 'var(--muted-foreground)', 'stroke-width': 2, opacity: 0.65,
          style: 'pointer-events:none',
        }));
      }
      if (vsb !== null) {
        dbSvg.appendChild(el('circle', {
          cx: xOf(vsb).toFixed(1), cy: cy.toFixed(1), r: 4.2,
          fill: '#00759b', stroke: 'rgba(15,23,42,0.75)', 'stroke-width': 0.9,
          style: 'pointer-events:none',
        }));
      }
      if (vnb !== null) {
        dbSvg.appendChild(el('circle', {
          cx: xOf(vnb).toFixed(1), cy: cy.toFixed(1), r: 4.2,
          fill: '#b7490c', stroke: 'rgba(15,23,42,0.75)', 'stroke-width': 0.9,
          style: 'pointer-events:none',
        }));
      }
      if (vsb === null && vnb === null) {
        dbSvg.appendChild(el('text', { x: x0 + 6, y: (cy + 3).toFixed(1), class: 'muted', style: 'font-size:9.5px;pointer-events:none' }, 'closed / no arrivals'));
      }
    });

    dbSvg.appendChild(el('text', { x: (x0 + x1) / 2, y: DH - 6, 'text-anchor': 'middle', class: 'muted' }, cfg.label));
    updateReadout(state.hoverIdx);
  }

  render();
})();
}
boot();
</script>
</body>
</html>
"""


def build(directory: Path, output: Path) -> None:
    arrivals, meta = extract_stop_arrivals(directory)
    live_map, map_stats = extract_live_map_frames(directory, meta["days"])

    payload = {
        "meta": meta,
        "mapStats": map_stats,
        "stations": STATIONS_META,
        "arrivals": arrivals,
        "map": live_map,
    }
    raw_json = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.b64encode(gzip.compress(raw_json, compresslevel=9)).decode("ascii")
    html = HTML_TEMPLATE.replace("__DATA_B64__", b64)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    print(
        f"Wrote {output} ({len(html):,} bytes, raw JSON {len(raw_json):,} bytes) | "
        f"{meta['arrivals_count']:,} arrivals, {map_stats['frames_total']:,} map frames"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Tranche 1 DART overview HTML")
    parser.add_argument("--directory", type=Path, default=Path("data/week-audit"))
    parser.add_argument("--output", type=Path, default=Path("data/week-audit/tranche1-visuals.html"))
    args = parser.parse_args()
    build(args.directory, args.output)


if __name__ == "__main__":
    main()
