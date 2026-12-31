"""Before vs. After Analysis of the BusConnects Phase 7 (F-Spine) Launch (19 Oct 2025).

Compares 8 clean full weekdays BEFORE launch (7-17 Oct, prefix 4961, excl. 14 Oct)
against Week 1 AFTER launch (20-24 Oct, prefix 5029), using unchanged major Dublin Bus
spines (E1, E2, 39A, 15, 27) as a Difference-in-Differences control group.

Measures:
  1. Fleet investment: daily trips, vehicle-hours, PVR, & 24-hour overnight (00:00-05:00) surge
  2. Spatial "Winners & Losers" bus-frequency change map (~220m grid across Dublin)
  3. Corridor-level combined headways & bunching at 4 real-world trunk screenlines
  4. Week-1 launch teething (Day 1 Mon 20 -> Day 5 Fri 24): origin punctuality,
     Null Island (0,0) rate, staleness, & per-route performance for F1, F2, F3, 23, 24, 80, 82, L89

Run with:
    uv run --with pyarrow python scripts/analyse_fspine.py --stride 2 --workers 4
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path
import statistics
from zoneinfo import ZoneInfo

import pyarrow.compute as pc
import pyarrow.parquet as pq


DUBLIN = ZoneInfo("Europe/Dublin")
M_LAT = 111_320.0
M_LON = 111_320.0 * math.cos(math.radians(53.35))

BEFORE_DAYS = [
    "2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10",
    "2025-10-13", "2025-10-15", "2025-10-16", "2025-10-17",
]
AFTER_DAYS = [
    "2025-10-20", "2025-10-21", "2025-10-22", "2025-10-23", "2025-10-24",
]

# 10 retired legacy routes in prefix 4961 (disappeared on 19 Oct 2025)
RETIRED_4961 = {
    "4961_109771", "4961_109739", "4961_109765", "4961_109773", "4961_109776",
    "4961_109730", "4961_109749", "4961_109753", "4961_109766", "4961_109740",
}

# 8 newly launched Phase 7 routes in prefix 5029 (live from 19 Oct 2025)
NEW_5029 = {
    "5029_112225": "F1",
    "5029_112226": "F2",
    "5029_112227": "F3",
    "5029_112168": "23",
    "5029_112169": "24",
    "5029_112194": "80",
    "5029_112195": "82",
    "5029_112274": "L89",
}

# Unchanged major Dublin Bus control spines (Difference-in-Differences baseline)
CONTROL_NAMES = {"E1", "E2", "39A", "15", "27"}

# Spatial diff grid covering the full Phase 7 footprint (Tallaght/Kiltipper to IKEA/Airport, Liffey Valley to Irishtown)
G_LAT_MIN, G_LAT_MAX = 53.268, 53.430
G_LON_MIN, G_LON_MAX = -6.405, -6.205
G_DLAT = 0.0022  # ~245 m
G_DLON = 0.0036  # ~240 m

# 4 corridor screenlines (name, lat, lon, tx, ty, half_width_m) — measures ALL Dublin Bus routes crossing!
SCREENLINES = [
    ("Finglas Rd / Glasnevin (F-Spine North)", 53.3745, -6.2808, -0.35, 0.94, 260),
    ("Phibsborough / Ballymun Rd (North Core)", 53.3630, -6.2715, 0.08, 0.997, 260),
    ("Kimmage Rd Lr / Harold's Cross (F-Spine South)", 53.3215, -6.2825, 0.50, 0.866, 300),
    ("Chapelizod Bypass (Route 80 / Legacy 26)", 53.3478, -6.3420, 0.96, -0.28, 260),
]


def parse_sched_ts(sd: str, st: str) -> int | None:
    try:
        hh, mm, ss = map(int, st.split(":"))
        base = datetime(int(sd[:4]), int(sd[4:6]), int(sd[6:8]), 0, 0, 0, tzinfo=DUBLIN)
        return int((base + timedelta(hours=hh, minutes=mm, seconds=ss)).timestamp())
    except Exception:
        return None


def process_day(args: tuple[str, str, str, set[str], set[str], int]) -> str:
    day_str, archive_str, cache_str, target_rids, control_rids, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    is_after = day_str in AFTER_DAYS
    db_pref = "5029" if is_after else "4961"
    sd_compact = day_str.replace("-", "")

    day_dir = Path(archive_str) / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))
    if stride > 1:
        files = files[::stride]

    # Spatial grid for ALL Dublin Bus fresh rows (07:00-20:00)
    grid_counts = Counter()
    grid_snaps = 0

    # Hourly vehicle-slot counts (15-min bins -> set of vehicles) for target Phase 7 routes & control routes
    target_bins: dict[int, set[str]] = defaultdict(set)
    control_bins: dict[int, set[str]] = defaultdict(set)
    hourly_target_vehs: dict[int, set[str]] = defaultdict(set)

    # Per-route telemetry & trip tracking for target + control routes
    route_rows = Counter()
    route_zero = Counter()
    route_stale2 = Counter()
    # Trip tracks for target + control + ALL Dublin Bus near screenlines
    # For origin punctuality & ghost trips: (rid, tid, vid, st) -> {pts, n_rows, n_zero}
    tracked_trips: dict[tuple[str, str, str, str], dict] = {}
    # For screenlines: ALL Dublin Bus trips (rid, tid, vid) -> dict[ts -> (lat, lon)]
    sl_trips: dict[tuple[str, str, str], dict[int, tuple[float, float]]] = defaultdict(dict)

    for path in files:
        poll_ts = int(path.stem)
        dt_dub = datetime.fromtimestamp(poll_ts, DUBLIN)
        b15 = (dt_dub.hour * 60 + dt_dub.minute) // 15
        in_daytime = 7 <= dt_dub.hour < 20
        if in_daytime:
            grid_snaps += 1

        tbl = pq.read_table(
            path,
            columns=["route_id", "trip_id", "vehicle_id", "start_date", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        rids = tbl["route_id"].to_pylist()
        tids = tbl["trip_id"].to_pylist()
        vids = tbl["vehicle_id"].to_pylist()
        sdates = tbl["start_date"].to_pylist()
        stimes = tbl["start_time"].to_pylist()
        lats = tbl["lat"].to_pylist()
        lons = tbl["lon"].to_pylist()
        age_s = pc.divide(pc.cast(pc.subtract(tbl["recorded_at"], tbl["timestamp"]), "int64"), 1_000_000_000.0).to_pylist()
        ts_s = pc.divide(pc.cast(tbl["timestamp"], "int64"), 1_000_000_000).to_pylist()

        for rid, tid, vid, sd, st, y, x, age, vt in zip(rids, tids, vids, sdates, stimes, lats, lons, age_s, ts_s):
            if not (rid and rid.startswith(db_pref + "_")):
                continue
            is_zero = (y == 0.0 and x == 0.0)
            is_fresh = age is not None and -5.0 <= age <= 120.0
            is_stale2 = age is not None and age > 120.0
            valid_geo = (not is_zero) and y is not None and x is not None and 53.15 < y < 53.55 and -6.6 < x < -6.0

            if in_daytime and is_fresh and valid_geo:
                if G_LAT_MIN <= y < G_LAT_MAX and G_LON_MIN <= x < G_LON_MAX:
                    gy = int((y - G_LAT_MIN) / G_DLAT)
                    gx = int((x - G_LON_MIN) / G_DLON)
                    grid_counts[f"{gy},{gx}"] += 1

            # Screenline tracking for ALL Dublin Bus fresh valid fixes (07:00-20:00)
            if is_fresh and valid_geo and tid and vid:
                # Only store if near any screenline bounding box (~1.5km) to stay ultra-fast
                for _, slat, slon, _, _, _ in SCREENLINES:
                    if abs(y - slat) < 0.015 and abs(x - slon) < 0.022:
                        sl_trips[(rid, tid, vid)][int(vt)] = (y, x)
                        break

            in_target = rid in target_rids
            in_control = rid in control_rids
            if not (in_target or in_control):
                continue

            route_rows[rid] += 1
            if is_zero:
                route_zero[rid] += 1
            if is_stale2:
                route_stale2[rid] += 1
            if is_fresh and vid:
                if in_target:
                    target_bins[b15].add(vid)
                    hourly_target_vehs[dt_dub.hour].add(vid)
                else:
                    control_bins[b15].add(vid)

            if tid and vid and st and sd == sd_compact:
                tk = (rid, tid, vid, st)
                rec = tracked_trips.get(tk)
                if rec is None:
                    rec = {"pts": {}, "n_rows": 0, "n_zero": 0}
                    tracked_trips[tk] = rec
                rec["n_rows"] += 1
                if is_zero:
                    rec["n_zero"] += 1
                elif is_fresh and valid_geo:
                    rec["pts"][int(vt)] = (y, x)

    # Evaluate screenline crossings (both directions) for combined corridor headways
    # sl_crossings[sl_idx][dir_str] -> list of [t_cross, vid, rid]
    sl_crossings = [{"1": [], "-1": []} for _ in range(len(SCREENLINES))]
    for (rid, tid, vid), pts_map in sl_trips.items():
        if len(pts_map) < 2:
            continue
        pts = sorted(pts_map.items())
        for sl_idx, (_, slat, slon, tx, ty, hw) in enumerate(SCREENLINES):
            seen_dir = set()
            for i in range(len(pts) - 1):
                t1, (y1, x1) = pts[i]
                t2, (y2, x2) = pts[i + 1]
                dt = t2 - t1
                if dt < 5 or dt > 180:
                    continue
                if abs(y1 - slat) > 0.012 and abs(y2 - slat) > 0.012:
                    continue
                dy1, dx1 = (y1 - slat) * M_LAT, (x1 - slon) * M_LON
                dy2, dx2 = (y2 - slat) * M_LAT, (x2 - slon) * M_LON
                a1 = dx1 * tx + dy1 * ty
                a2 = dx2 * tx + dy2 * ty
                if a1 == a2:
                    continue
                if (a1 <= 0.0 < a2) or (a1 >= 0.0 > a2):
                    frac = (0.0 - a1) / (a2 - a1)
                    cx, cy = dx1 + frac * (dx2 - dx1), dy1 + frac * (dy2 - dy1)
                    perp = abs(cx * ty - cy * tx)
                    if perp <= hw:
                        dkey = "1" if a2 > a1 else "-1"
                        if dkey in seen_dir:
                            continue
                        seen_dir.add(dkey)
                        tc = int(round(t1 + frac * dt))
                        sl_crossings[sl_idx][dkey].append([tc, vid, rid])

    # Sort & deduplicate same vehicle within 5 min
    for sl_idx in range(len(SCREENLINES)):
        for dkey in ("1", "-1"):
            rows = sorted(sl_crossings[sl_idx][dkey], key=lambda r: r[0])
            last_v = {}
            out = []
            for tc, vid, rid in rows:
                if vid in last_v and tc - last_v[vid] < 300:
                    continue
                last_v[vid] = tc
                out.append([tc, vid, rid])
            sl_crossings[sl_idx][dkey] = out

    # Evaluate origin punctuality & ghost trips for target + control routes
    # per_route_trips[rid] -> {total, moving, ghost, delays: []}
    per_route_trips = defaultdict(lambda: {"total": 0, "moving": 0, "ghost": 0, "delays": []})
    for (rid, tid, vid, st), rec in tracked_trips.items():
        pr = per_route_trips[rid]
        pr["total"] += 1
        pts_map = rec["pts"]
        if not pts_map:
            pr["ghost"] += 1
            continue
        pts = sorted(pts_map.items())
        t0, (y0, x0) = pts[0]
        moved_idx = None
        last_near = 0
        for i in range(1, len(pts)):
            d = math.hypot((pts[i][1][0] - y0) * M_LAT, (pts[i][1][1] - x0) * M_LON)
            if d < 60.0:
                last_near = i
            elif d >= 140.0:
                moved_idx = i
                break
        if moved_idx is None:
            pr["ghost"] += 1
            continue
        pr["moving"] += 1
        t_dep = 0.5 * (pts[last_near][0] + pts[moved_idx][0])
        sched = parse_sched_ts(sd_compact, st)
        if sched is not None:
            delay = round((t_dep - sched) / 60.0, 2)
            if -15.0 <= delay <= 45.0:
                pr["delays"].append(delay)

    # Vehicle-hours by hour for target & control
    target_bin_counts = {str(b): len(s) for b, s in target_bins.items()}
    control_bin_counts = {str(b): len(s) for b, s in control_bins.items()}

    payload = {
        "date": day_str,
        "dow": date.fromisoformat(day_str).strftime("%a"),
        "period": "after" if is_after else "before",
        "grid_snaps": grid_snaps,
        "grid_counts": dict(grid_counts),
        "target_bin_counts": target_bin_counts,
        "control_bin_counts": control_bin_counts,
        "route_rows": dict(route_rows),
        "route_zero": dict(route_zero),
        "route_stale2": dict(route_stale2),
        "per_route_trips": dict(per_route_trips),
        "sl_crossings": sl_crossings,
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def punc_stats(delays: list[float]) -> dict:
    if not delays:
        return {"n": 0}
    s = sorted(delays)
    n = len(s)
    ot = sum(1 for d in s if -1.0 <= d < 6.0) / n * 100.0
    l10 = sum(1 for d in s if d >= 10.0) / n * 100.0
    return {
        "n": n,
        "median_min": round(s[n // 2], 1),
        "ontime_pct": round(ot, 1),
        "sev_late_10_pct": round(l10, 1),
    }


def aggregate(cache_dir: Path, control_4961: set[str], control_5029: set[str], output_path: Path) -> dict:
    # Use GPS-clean days (before the 14 Oct Null-Island regression: Oct 7,8,9,10,13;
    # and after the 22 Oct midday fix: Oct 23,24) for apples-to-apples spatial, headway & punctuality comparisons!
    clean_before_dates = ["2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10", "2025-10-13"]
    clean_after_dates = ["2025-10-23", "2025-10-24"]

    days_before = [json.loads((cache_dir / f"{d}.json").read_text()) for d in clean_before_dates]
    days_after_clean = [json.loads((cache_dir / f"{d}.json").read_text()) for d in clean_after_dates]
    days_after_all = [json.loads((cache_dir / f"{d}.json").read_text()) for d in AFTER_DAYS]

    # 1. Service volume & 24h pulse (Phase 7 routes: 10 retired vs 8 new) + Control spines
    def summarize_period(days_list, target_set, control_set):
        n_d = len(days_list)
        # 96 15-min bins averaged
        t_curve = [round(sum(d["target_bin_counts"].get(str(b), 0) for d in days_list) / n_d, 1) for b in range(96)]
        c_curve = [round(sum(d["control_bin_counts"].get(str(b), 0) for d in days_list) / n_d, 1) for b in range(96)]
        t_vhrs = round(sum(t_curve) * 0.25, 1)
        c_vhrs = round(sum(c_curve) * 0.25, 1)
        t_night_vhrs = round(sum(t_curve[0:20]) * 0.25, 1)  # 00:00 - 05:00
        c_night_vhrs = round(sum(c_curve[0:20]) * 0.25, 1)
        t_pvr = max(t_curve)
        c_pvr = max(c_curve)

        # Telemetry & punctuality aggregated
        def group_metrics(rids):
            rows = sum(d["route_rows"].get(r, 0) for d in days_list for r in rids)
            zero = sum(d["route_zero"].get(r, 0) for d in days_list for r in rids)
            stale2 = sum(d["route_stale2"].get(r, 0) for d in days_list for r in rids)
            tot_t = sum(d["per_route_trips"].get(r, {}).get("total", 0) for d in days_list for r in rids)
            gh_t = sum(d["per_route_trips"].get(r, {}).get("ghost", 0) for d in days_list for r in rids)
            delays = []
            for d in days_list:
                for r in rids:
                    delays.extend(d["per_route_trips"].get(r, {}).get("delays", []))
            return {
                "daily_trips": round(tot_t / n_d, 1),
                "zero_pct": round(zero / max(1, rows) * 100.0, 2),
                "stale2_pct": round(stale2 / max(1, rows) * 100.0, 2),
                "ghost_trip_pct": round(gh_t / max(1, tot_t) * 100.0, 1),
                "punctuality": punc_stats(delays),
            }

        return {
            "days": n_d,
            "target_daily_vhrs": t_vhrs,
            "target_night_vhrs": t_night_vhrs,
            "target_pvr": t_pvr,
            "target_curve": t_curve,
            "target_metrics": group_metrics(target_set),
            "control_daily_vhrs": c_vhrs,
            "control_night_vhrs": c_night_vhrs,
            "control_pvr": c_pvr,
            "control_metrics": group_metrics(control_set),
        }

    before_sum = summarize_period(days_before, RETIRED_4961, control_4961)
    after_sum = summarize_period(days_after_clean, set(NEW_5029.keys()), control_5029)
    days_after = days_after_clean

    # 2. Daily Week-1 teething progression (Mon 20 -> Fri 24)
    week1_daily = []
    for d in days_after_all:
        t_rows = sum(d["route_rows"].get(r, 0) for r in NEW_5029)
        t_zero = sum(d["route_zero"].get(r, 0) for r in NEW_5029)
        t_stale = sum(d["route_stale2"].get(r, 0) for r in NEW_5029)
        t_delays = [x for r in NEW_5029 for x in d["per_route_trips"].get(r, {}).get("delays", [])]
        c_delays = [x for r in control_5029 for x in d["per_route_trips"].get(r, {}).get("delays", [])]
        t_vhrs = round(sum(d["target_bin_counts"].values()) * 0.25, 1)
        week1_daily.append({
            "date": d["date"],
            "dow": d["dow"],
            "vhrs": t_vhrs,
            "zero_pct": round(t_zero / max(1, t_rows) * 100.0, 1),
            "stale2_pct": round(t_stale / max(1, t_rows) * 100.0, 1),
            "target_punc": punc_stats(t_delays),
            "control_punc": punc_stats(c_delays),
        })

    # 3. Per-route breakdown of the 8 new Phase 7 routes in Week 1
    new_routes_out = []
    for rid, sname in NEW_5029.items():
        rows = sum(d["route_rows"].get(rid, 0) for d in days_after)
        zero = sum(d["route_zero"].get(rid, 0) for d in days_after)
        stale2 = sum(d["route_stale2"].get(rid, 0) for d in days_after)
        tot_t = sum(d["per_route_trips"].get(rid, {}).get("total", 0) for d in days_after)
        gh_t = sum(d["per_route_trips"].get(rid, {}).get("ghost", 0) for d in days_after)
        delays = [x for d in days_after for x in d["per_route_trips"].get(rid, {}).get("delays", [])]
        new_routes_out.append({
            "route": sname,
            "route_id": rid,
            "daily_trips": round(tot_t / len(days_after), 1),
            "zero_pct": round(zero / max(1, rows) * 100.0, 1),
            "stale2_pct": round(stale2 / max(1, rows) * 100.0, 1),
            "ghost_trip_pct": round(gh_t / max(1, tot_t) * 100.0, 1),
            "punctuality": punc_stats(delays),
        })
    new_routes_out.sort(key=lambda x: -x["daily_trips"])

    # 4. Combined corridor headways at the 4 screenlines (ALL Dublin Bus routes, 07:00-20:00)
    def sl_stats(days_list, sl_idx):
        hws = []
        tot_buses_day = 0
        for d in days_list:
            for dkey in ("1", "-1"):
                evs = [
                    r[0] for r in d["sl_crossings"][sl_idx][dkey]
                    if 7 <= datetime.fromtimestamp(r[0], DUBLIN).hour < 20
                ]
                tot_buses_day += len(evs)
                for a, b in zip(evs, evs[1:]):
                    hm = (b - a) / 60.0
                    if 0.0 < hm <= 60.0:
                        hws.append(hm)
        if not hws:
            return {"buses_per_day": 0}
        med = statistics.median(hws)
        mean = sum(hws) / len(hws)
        ewt = max(0.0, sum(h * h for h in hws) / (2.0 * sum(hws)) - mean / 2.0)
        b2m = sum(1 for h in hws if h <= 2.0) / len(hws) * 100.0
        return {
            "buses_per_day": round(tot_buses_day / len(days_list), 1),
            "median_hw_min": round(med, 2),
            "mean_hw_min": round(mean, 2),
            "ewt_min": round(ewt, 2),
            "bunch_2m_pct": round(b2m, 1),
            "n_hw": len(hws),
        }

    screenlines_out = []
    for idx, (name, lat, lon, _, _, _) in enumerate(SCREENLINES):
        b_s = sl_stats(days_before, idx)
        a_s = sl_stats(days_after, idx)
        chg_buses = round((a_s["buses_per_day"] - b_s["buses_per_day"]) / max(1, b_s["buses_per_day"]) * 100.0, 1)
        screenlines_out.append({
            "name": name, "lat": lat, "lon": lon,
            "before": b_s, "after": a_s, "buses_chg_pct": chg_buses,
        })

    # 5. Spatial Winners & Losers grid (ALL Dublin Bus routes 07:00-20:00, normalized per snapshot)
    b_snaps = sum(d["grid_snaps"] for d in days_before)
    a_snaps = sum(d["grid_snaps"] for d in days_after)
    b_grid = Counter()
    a_grid = Counter()
    for d in days_before:
        b_grid.update(d["grid_counts"])
    for d in days_after:
        a_grid.update(d["grid_counts"])

    grid_diff = []
    for cell in sorted(set(b_grid) | set(a_grid)):
        gy, gx = map(int, cell.split(","))
        br = b_grid.get(cell, 0) / max(1, b_snaps)
        ar = a_grid.get(cell, 0) / max(1, a_snaps)
        if max(br, ar) < 0.04:
            continue
        pct = ((ar - br) / br * 100.0) if br >= 0.04 else 200.0
        grid_diff.append({
            "gy": gy, "gx": gx,
            "lat": round(G_LAT_MIN + (gy + 0.5) * G_DLAT, 5),
            "lon": round(G_LON_MIN + (gx + 0.5) * G_DLON, 5),
            "before": round(br, 3),
            "after": round(ar, 3),
            "pct_chg": round(max(-100.0, min(200.0, pct)), 1),
        })

    result = {
        "meta": {
            "before_days": BEFORE_DAYS,
            "after_days": AFTER_DAYS,
            "retired_route_count": len(RETIRED_4961),
            "new_route_count": len(NEW_5029),
            "control_routes": sorted(CONTROL_NAMES),
            "grid": {
                "lat_min": G_LAT_MIN, "lat_max": G_LAT_MAX,
                "lon_min": G_LON_MIN, "lon_max": G_LON_MAX,
                "dlat": G_DLAT, "dlon": G_DLON,
                "cells": len(grid_diff),
            },
        },
        "before": before_sum,
        "after": after_sum,
        "week1_daily": week1_daily,
        "new_routes": new_routes_out,
        "screenlines": screenlines_out,
        "grid_diff": grid_diff,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} ({len(grid_diff):,} grid cells)")

    b, a = before_sum, after_sum
    print("\n=== PHASE 7 FLEET INVESTMENT (10 Retired Legacy vs. 8 New Routes) ===")
    print(f"  Daily Vehicle-Hours : {b['target_daily_vhrs']:>6.1f} -> {a['target_daily_vhrs']:>6.1f} ({(a['target_daily_vhrs']-b['target_daily_vhrs'])/b['target_daily_vhrs']*100:+.1f}%) | Control: {(a['control_daily_vhrs']-b['control_daily_vhrs'])/b['control_daily_vhrs']*100:+.1f}%")
    print(f"  Overnight (00-05)   : {b['target_night_vhrs']:>6.1f} -> {a['target_night_vhrs']:>6.1f} ({(a['target_night_vhrs']-b['target_night_vhrs'])/max(0.1,b['target_night_vhrs'])*100:+.1f}%) | Control: {(a['control_night_vhrs']-b['control_night_vhrs'])/max(0.1,b['control_night_vhrs'])*100:+.1f}%")
    print(f"  Weekday PVR (buses) : {b['target_pvr']:>6.1f} -> {a['target_pvr']:>6.1f} ({(a['target_pvr']-b['target_pvr'])/b['target_pvr']*100:+.1f}%) | Control: {(a['control_pvr']-b['control_pvr'])/b['control_pvr']*100:+.1f}%")
    print(f"  Daily Trips         : {b['target_metrics']['daily_trips']:>6.1f} -> {a['target_metrics']['daily_trips']:>6.1f}")
    print(f"  Origin On-Time %    : {b['target_metrics']['punctuality']['ontime_pct']:>5.1f}% -> {a['target_metrics']['punctuality']['ontime_pct']:>5.1f}% | Control: {b['control_metrics']['punctuality']['ontime_pct']}% -> {a['control_metrics']['punctuality']['ontime_pct']}%")
    print(f"  Null Island (0,0) % : {b['target_metrics']['zero_pct']:>5.2f}% -> {a['target_metrics']['zero_pct']:>5.2f}% | Control: {b['control_metrics']['zero_pct']}% -> {a['control_metrics']['zero_pct']}%")

    print("\n=== CORRIDOR SCREENLINES (ALL DUBLIN BUS ROUTES COMBINED, 07:00-20:00) ===")
    for sl in screenlines_out:
        bs, as_ = sl["before"], sl["after"]
        print(
            f"  {sl['name']:<46} | buses/day: {bs['buses_per_day']:>5.0f} -> {as_['buses_per_day']:>5.0f} ({sl['buses_chg_pct']:>+5.1f}%) | "
            f"med_hw: {bs['median_hw_min']}m -> {as_['median_hw_min']}m | EWT: +{bs['ewt_min']}m -> +{as_['ewt_min']}m"
        )

    print("\n=== WEEK-1 LAUNCH TEETHING (Mon 20 -> Fri 24 Oct) ===")
    for d in week1_daily:
        print(
            f"  {d['date']} ({d['dow']}) | vhrs={d['vhrs']:>6.1f} | OnTime={d['target_punc']['ontime_pct']:>4.1f}% (ctrl {d['control_punc']['ontime_pct']:>4.1f}%) | "
            f">10m={d['target_punc']['sev_late_10_pct']:>4.1f}% | (0,0)={d['zero_pct']:>4.1f}% | stale={d['stale2_pct']:>4.1f}%"
        )

    print("\n=== 8 NEW PHASE 7 ROUTES — WEEK 1 SCORECARD ===")
    for r in new_routes_out:
        p = r["punctuality"]
        print(
            f"  Route {r['route']:<4} | {r['daily_trips']:>5.0f} trips/day | OnTime={p['ontime_pct']:>4.1f}% (>10m={p['sev_late_10_pct']:>4.1f}%, med={p['median_min']:+.1f}m) | "
            f"(0,0)={r['zero_pct']:>4.1f}% | ghost={r['ghost_trip_pct']:>4.1f}%"
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/fspine-daily"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/fspine-impact.json"))
    parser.add_argument("--stride", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    mdata = json.loads(args.matches.read_text())["route_id_matches"]
    control_4961 = {rid for rid, info in mdata.items() if rid.startswith("4961_") and info["matched_short_name"] in CONTROL_NAMES and info["confidence"] == "high"}
    control_5029 = {rid for rid, info in mdata.items() if rid.startswith("5029_") and info["matched_short_name"] in CONTROL_NAMES and info["confidence"] == "high"}
    print(f"Control spines: 4961={len(control_4961)} ids, 5029={len(control_5029)} ids", flush=True)

    args.cache.mkdir(parents=True, exist_ok=True)
    jobs = []
    for ds in BEFORE_DAYS:
        jobs.append((ds, str(args.archive), str(args.cache), RETIRED_4961, control_4961, args.stride))
    for ds in AFTER_DAYS:
        jobs.append((ds, str(args.archive), str(args.cache), set(NEW_5029.keys()), control_5029, args.stride))

    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_day, job): job[0] for job in jobs}
        for fut in as_completed(futs):
            day = fut.result()
            done += 1
            print(f"[{done:>2}/{len(jobs)}] Processed {day}", flush=True)

    aggregate(args.cache, control_4961, control_5029, args.output)


if __name__ == "__main__":
    main()
