"""Analyse Greater Dublin bus speeds and congestion patterns from the Oct 2025 archive.

Uses deduplicated, fresh GPS fixes per trip with leading/trailing terminus layovers
trimmed so mid-route traffic delays and bus-stop dwells are measured accurately
without depot/terminus parking biasing speeds toward zero.

Run with:
    uv run --with pyarrow --with numpy python scripts/analyse_dublin_speed.py
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq


DUBLIN = ZoneInfo("Europe/Dublin")

# Greater Dublin bounding box
DUB_LAT_MIN, DUB_LAT_MAX = 53.17, 53.55
DUB_LON_MIN, DUB_LON_MAX = -6.58, -6.04

# High-res grid for Dublin speed map (~220m x ~220m cells)
GRID_LAT_MIN, GRID_LAT_MAX = 53.255, 53.425
GRID_LON_MIN, GRID_LON_MAX = -6.430, -6.110
GRID_DLAT = 0.0020   # ~222 m
GRID_DLON = 0.0033   # ~220 m at 53.35 N

# O'Connell Bridge centre for concentric distance rings
CITY_LAT, CITY_LON = 53.3472, -6.2591
COS_DUB = math.cos(math.radians(CITY_LAT))
M_PER_DEG_LAT = 111_320.0
M_PER_DEG_LON = 111_320.0 * COS_DUB

# Histogram bins for speed (0..80 km/h in 1 km/h steps) — compact & exact p25/p50/p75!
N_SPEED_BINS = 81  # index 0..80, 80 = 80+ km/h

# Known Dublin corridors / pinch points (name, lat, lon, radius_m)
LANDMARKS = [
    ("College Green / Dame St", 53.3444, -6.2610, 320),
    ("O'Connell Bridge / Bachelors Walk", 53.3474, -6.2590, 280),
    ("O'Connell St Upper / Parnell Sq", 53.3518, -6.2612, 320),
    ("North & South Quays (Four Courts–Heuston)", 53.3462, -6.2785, 550),
    ("Pearse St / Westland Row", 53.3442, -6.2495, 350),
    ("St Stephen's Green / Dawson / Kildare", 53.3396, -6.2585, 360),
    ("Camden St / Rathmines Rd", 53.3305, -6.2650, 450),
    ("Baggot St / Leeson St", 53.3338, -6.2492, 420),
    ("Drumcondra Rd / Dorset St", 53.3620, -6.2585, 500),
    ("Phibsborough Cross", 53.3605, -6.2725, 380),
    ("Inchicore / Kilmainham / Thomas St", 53.3422, -6.3005, 550),
    ("Donnybrook / Morehampton Rd (N11)", 53.3208, -6.2355, 500),
    ("Stillorgan Rd / UCD (N11)", 53.3010, -6.2145, 650),
    ("Fairview / Malahide Rd", 53.3645, -6.2360, 500),
    ("Swords Rd / Whitehall", 53.3810, -6.2465, 550),
    ("Navan Rd / Cabra", 53.3675, -6.3080, 550),
    ("Lucan Rd / Chapelizod Bypass (N4)", 53.3490, -6.3480, 650),
    ("Blanchardstown Centre / N3", 53.3915, -6.3890, 650),
    ("Tallaght / Belgard Rd", 53.2895, -6.3690, 650),
    ("Dún Laoghaire / Monkstown", 53.2935, -6.1400, 550),
]


def hist_quantile(hist: list[int], q: float) -> float | None:
    total = sum(hist)
    if total == 0:
        return None
    target = q * total
    acc = 0
    for i, c in enumerate(hist):
        acc += c
        if acc >= target:
            return float(i) + 0.5
    return float(len(hist) - 1)


def hist_stats(hist: list[int]) -> dict:
    total = sum(hist)
    if total == 0:
        return {"n": 0, "p50": None, "p25": None, "p75": None, "mean": None, "pct_under_10": None}
    mean = sum((i + 0.5) * c for i, c in enumerate(hist)) / total
    under10 = sum(hist[:10]) / total
    return {
        "n": total,
        "p50": round(hist_quantile(hist, 0.50), 1),
        "p25": round(hist_quantile(hist, 0.25), 1),
        "p75": round(hist_quantile(hist, 0.75), 1),
        "mean": round(mean, 1),
        "pct_under_10": round(under10 * 100.0, 1),
    }


def process_day(args: tuple[str, str, str, int]) -> str:
    """Process one UTC date of Parquet snapshots into compact speed histograms."""
    day_str, archive_str, cache_str, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    day_dir = Path(archive_str) / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))
    if stride > 1:
        files = files[::stride]

    # Collect deduplicated fixes per trip: key -> dict[ts_sec -> (lat, lon)]
    trips: dict[tuple[str, str, str, str, str], dict[int, tuple[float, float]]] = defaultdict(dict)

    for path in files:
        tbl = pq.read_table(
            path,
            columns=["route_id", "trip_id", "vehicle_id", "start_date", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        lat = tbl["lat"]
        lon = tbl["lon"]
        age_ns = pc.cast(pc.subtract(tbl["recorded_at"], tbl["timestamp"]), "int64")
        mask = pc.and_(
            pc.and_(pc.greater_equal(lat, DUB_LAT_MIN), pc.less_equal(lat, DUB_LAT_MAX)),
            pc.and_(
                pc.and_(pc.greater_equal(lon, DUB_LON_MIN), pc.less_equal(lon, DUB_LON_MAX)),
                pc.and_(pc.greater_equal(age_ns, -5_000_000_000), pc.less_equal(age_ns, 120_000_000_000)),
            ),
        )
        f = tbl.filter(mask)
        if f.num_rows == 0:
            continue

        rids = f["route_id"].to_pylist()
        tids = f["trip_id"].to_pylist()
        vids = f["vehicle_id"].to_pylist()
        sdates = f["start_date"].to_pylist()
        stimes = f["start_time"].to_pylist()
        lats = f["lat"].to_pylist()
        lons = f["lon"].to_pylist()
        ts_sec = pc.divide(pc.cast(f["timestamp"], "int64"), 1_000_000_000).to_pylist()

        for rid, tid, vid, sd, st, y, x, ts in zip(rids, tids, vids, sdates, stimes, lats, lons, ts_sec):
            if not (rid and tid and vid):
                continue
            ts_i = int(ts)
            trips[(rid, tid, vid, sd or "", st or "")][ts_i] = (y, x)

    # Aggregators for this day
    # hourly_ring[hour][ring] -> list[int] (speed histogram)
    # rings: "inner" (<3km), "mid" (3-8km), "outer" (8-18km), "all" (<18km)
    hourly_ring: dict[str, dict[str, list[int]]] = defaultdict(
        lambda: {r: [0] * N_SPEED_BINS for r in ("inner", "mid", "outer", "all")}
    )
    # period_grid[period][cell_key] -> [sum_speed_x10, count, under10_count, hist_compact]
    # Actually keep [sum_speed, count, under10, b0..b15 (5 km/h bins)] or exact 2 km/h bins (40 bins) -> super small!
    # Wait: even simpler: keep 2 km/h bins (0..40) per active grid cell for 3 periods: am_peak, pm_peak, midday
    N_GRID_BINS = 41  # 0-2, 2-4, ..., 80+ km/h
    period_grid: dict[str, dict[str, list[int]]] = {
        "am_peak": defaultdict(lambda: [0] * N_GRID_BINS),
        "pm_peak": defaultdict(lambda: [0] * N_GRID_BINS),
        "midday": defaultdict(lambda: [0] * N_GRID_BINS),
    }
    landmark_hist: dict[str, dict[str, list[int]]] = {
        "am_peak": defaultdict(lambda: [0] * N_SPEED_BINS),
        "pm_peak": defaultdict(lambda: [0] * N_SPEED_BINS),
        "midday": defaultdict(lambda: [0] * N_SPEED_BINS),
    }
    # route_period[route_id][period] -> speed histogram (1 km/h bins)
    route_period: dict[str, dict[str, list[int]]] = defaultdict(
        lambda: {p: [0] * N_SPEED_BINS for p in ("am_peak", "pm_peak", "midday", "all")}
    )

    total_segments = 0
    total_trips_used = 0

    for (rid, tid, vid, sd, st), pts_map in trips.items():
        if len(pts_map) < 4:
            continue
        pts = sorted(pts_map.items())  # [(ts, (lat, lon)), ...]

        # Trim leading and trailing stationary terminus layovers (>15m movement marks active run)
        start_idx = 0
        lat0, lon0 = pts[0][1]
        for i in range(1, len(pts)):
            dy = (pts[i][1][0] - lat0) * M_PER_DEG_LAT
            dx = (pts[i][1][1] - lon0) * M_PER_DEG_LON
            if dy * dy + dx * dx >= 25.0 * 25.0:
                start_idx = max(0, i - 1)
                break
        else:
            continue  # never left terminus

        end_idx = len(pts) - 1
        latE, lonE = pts[-1][1]
        for i in range(len(pts) - 2, start_idx, -1):
            dy = (pts[i][1][0] - latE) * M_PER_DEG_LAT
            dx = (pts[i][1][1] - lonE) * M_PER_DEG_LON
            if dy * dy + dx * dx >= 25.0 * 25.0:
                end_idx = min(len(pts) - 1, i + 1)
                break

        if end_idx - start_idx < 2:
            continue
        total_trips_used += 1

        for i in range(start_idx, end_idx):
            ts1, (y1, x1) = pts[i]
            ts2, (y2, x2) = pts[i + 1]
            dt = ts2 - ts1
            if dt < 15 or dt > 120:
                continue
            dy = (y2 - y1) * M_PER_DEG_LAT
            dx = (x2 - x1) * M_PER_DEG_LON
            dist_m = math.hypot(dy, dx)
            speed_kmh = (dist_m / dt) * 3.6
            if speed_kmh > 105.0:
                continue

            total_segments += 1
            ym = 0.5 * (y1 + y2)
            xm = 0.5 * (x1 + x2)
            tm = int(0.5 * (ts1 + ts2))
            dt_dub = datetime.fromtimestamp(tm, DUBLIN)
            hour = dt_dub.hour
            minute_of_day = hour * 60 + dt_dub.minute

            sbin = min(N_SPEED_BINS - 1, int(speed_kmh))
            gbin = min(N_GRID_BINS - 1, int(speed_kmh // 2))

            # Distance from O'Connell Bridge
            r_km = math.hypot((ym - CITY_LAT) * M_PER_DEG_LAT, (xm - CITY_LON) * M_PER_DEG_LON) / 1000.0
            if r_km <= 18.0:
                ring = "inner" if r_km < 3.0 else ("mid" if r_km < 8.0 else "outer")
                hkey = str(hour)
                hourly_ring[hkey][ring][sbin] += 1
                hourly_ring[hkey]["all"][sbin] += 1

            # Determine time-of-day window
            period = None
            if 450 <= minute_of_day < 570:       # 07:30 - 09:30
                period = "am_peak"
            elif 990 <= minute_of_day < 1110:    # 16:30 - 18:30
                period = "pm_peak"
            elif 660 <= minute_of_day < 960:     # 11:00 - 16:00
                period = "midday"

            route_period[rid]["all"][sbin] += 1
            if period:
                route_period[rid][period][sbin] += 1
                if GRID_LAT_MIN <= ym < GRID_LAT_MAX and GRID_LON_MIN <= xm < GRID_LON_MAX:
                    gy = int((ym - GRID_LAT_MIN) / GRID_DLAT)
                    gx = int((xm - GRID_LON_MIN) / GRID_DLON)
                    period_grid[period][f"{gy},{gx}"][gbin] += 1

                # Landmark zones (within 10km only to stay fast)
                if r_km <= 15.0:
                    for lname, llat, llon, lrad in LANDMARKS:
                        ldy = (ym - llat) * M_PER_DEG_LAT
                        if abs(ldy) > lrad:
                            continue
                        ldx = (xm - llon) * M_PER_DEG_LON
                        if ldy * ldy + ldx * ldx <= lrad * lrad:
                            landmark_hist[period][lname][sbin] += 1

    payload = {
        "date": day_str,
        "dow": date.fromisoformat(day_str).strftime("%a"),
        "is_weekday": date.fromisoformat(day_str).weekday() < 5,
        "trips_used": total_trips_used,
        "segments": total_segments,
        "hourly_ring": dict(hourly_ring),
        "period_grid": {p: dict(cells) for p, cells in period_grid.items()},
        "landmark_hist": {p: dict(lms) for p, lms in landmark_hist.items()},
        "route_period": dict(route_period),
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def add_hist(dst: list[int], src: list[int]) -> None:
    for i, v in enumerate(src):
        dst[i] += v


def grid_hist_median(hist: list[int]) -> tuple[int, float | None, float]:
    total = sum(hist)
    if total == 0:
        return (0, None, 0.0)
    target = 0.5 * total
    acc = 0
    med = 0.0
    for i, c in enumerate(hist):
        acc += c
        if acc >= target:
            med = i * 2.0 + 1.0
            break
    under10 = sum(hist[:5]) / total * 100.0
    return (total, round(med, 1), round(under10, 1))


def aggregate(archive_dir: Path, cache_dir: Path, matches_path: Path, output_path: Path) -> dict:
    # Load route matcher if available
    route_lookup = {}
    if matches_path.exists():
        mdata = json.loads(matches_path.read_text())
        for rid, info in mdata["route_id_matches"].items():
            if info["confidence"] == "high" and info["matched_short_name"]:
                route_lookup[rid] = (
                    info["agency_id"],
                    info["agency_name"],
                    info["matched_short_name"],
                    info["matched_long_name"],
                    info["matched_gtfs_route_id"],
                )

    # Exclude partial first/last days (2025-09-28, 2025-10-27) and bank holiday/marathon Sun (2025-10-26) from baseline averages
    day_files = sorted(cache_dir.glob("*.json"))
    excluded_baseline = {"2025-09-28", "2025-10-27", "2025-10-26"}
    # Also note 2025-10-14 had Dublin Bus midday feed drop; keep it for dow check? Actually track all full days and flag it!

    hourly_by_daytype = {
        dt: {str(h): {r: [0] * N_SPEED_BINS for r in ("inner", "mid", "outer", "all")} for h in range(24)}
        for dt in ("weekday", "saturday", "sunday")
    }
    dow_peak = {
        dow: {p: {r: [0] * N_SPEED_BINS for r in ("inner", "all")} for p in ("am_peak", "pm_peak")}
        for dow in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    }
    grid_agg = {
        "wk_am": defaultdict(lambda: [0] * 41),
        "wk_pm": defaultdict(lambda: [0] * 41),
        "sun_mid": defaultdict(lambda: [0] * 41),
    }
    lm_agg = {
        "wk_am": defaultdict(lambda: [0] * N_SPEED_BINS),
        "wk_pm": defaultdict(lambda: [0] * N_SPEED_BINS),
        "sun_mid": defaultdict(lambda: [0] * N_SPEED_BINS),
    }
    # matched_route_agg[gtfs_route_id] -> {meta, wk_am, wk_pm, sun_mid, all}
    route_agg: dict[str, dict] = {}

    total_segments = 0
    total_trips = 0
    daily_overview = []

    for f in day_files:
        d = json.loads(f.read_text())
        ds = d["date"]
        dow = d["dow"]
        total_segments += d["segments"]
        total_trips += d["trips_used"]

        # Daily inner-city AM & PM speed for overview
        am_inner = [0] * N_SPEED_BINS
        pm_inner = [0] * N_SPEED_BINS
        for h in ("8",):
            if h in d["hourly_ring"]:
                add_hist(am_inner, d["hourly_ring"][h]["inner"])
        for h in ("17",):
            if h in d["hourly_ring"]:
                add_hist(pm_inner, d["hourly_ring"][h]["inner"])
        daily_overview.append({
            "date": ds,
            "dow": dow,
            "segments": d["segments"],
            "am_08_inner_p50": hist_stats(am_inner)["p50"],
            "pm_17_inner_p50": hist_stats(pm_inner)["p50"],
        })

        if ds in excluded_baseline:
            continue

        daytype = "weekday" if d["is_weekday"] else ("saturday" if dow == "Sat" else "sunday")

        for h, rings in d["hourly_ring"].items():
            for r, hist in rings.items():
                add_hist(hourly_by_daytype[daytype][h][r], hist)
            if h in ("8",):
                add_hist(dow_peak[dow]["am_peak"]["inner"], rings["inner"])
                add_hist(dow_peak[dow]["am_peak"]["all"], rings["all"])
            elif h in ("17",):
                add_hist(dow_peak[dow]["pm_peak"]["inner"], rings["inner"])
                add_hist(dow_peak[dow]["pm_peak"]["all"], rings["all"])

        if daytype == "weekday":
            for cell, hist in d["period_grid"]["am_peak"].items():
                add_hist(grid_agg["wk_am"][cell], hist)
            for cell, hist in d["period_grid"]["pm_peak"].items():
                add_hist(grid_agg["wk_pm"][cell], hist)
            for lname, hist in d["landmark_hist"]["am_peak"].items():
                add_hist(lm_agg["wk_am"][lname], hist)
            for lname, hist in d["landmark_hist"]["pm_peak"].items():
                add_hist(lm_agg["wk_pm"][lname], hist)
        elif daytype == "sunday":
            for cell, hist in d["period_grid"]["midday"].items():
                add_hist(grid_agg["sun_mid"][cell], hist)
            for lname, hist in d["landmark_hist"]["midday"].items():
                add_hist(lm_agg["sun_mid"][lname], hist)

        for rid, periods in d["route_period"].items():
            info = route_lookup.get(rid)
            if not info:
                continue
            aid, aname, sname, lname, grid_id = info
            if aid not in ("1", "3"):  # Dublin Bus + Go-Ahead Dublin
                continue
            entry = route_agg.setdefault(
                grid_id,
                {
                    "gtfs_route_id": grid_id,
                    "agency_id": aid,
                    "agency_name": aname,
                    "short_name": sname,
                    "long_name": lname,
                    "wk_am": [0] * N_SPEED_BINS,
                    "wk_pm": [0] * N_SPEED_BINS,
                    "sun_mid": [0] * N_SPEED_BINS,
                    "all": [0] * N_SPEED_BINS,
                },
            )
            add_hist(entry["all"], periods["all"])
            if daytype == "weekday":
                add_hist(entry["wk_am"], periods["am_peak"])
                add_hist(entry["wk_pm"], periods["pm_peak"])
            elif daytype == "sunday":
                add_hist(entry["sun_mid"], periods["midday"])

    # Build final summaries
    hourly_out = {}
    for dt, hmap in hourly_by_daytype.items():
        hourly_out[dt] = {
            h: {r: hist_stats(hist) for r, hist in rings.items()}
            for h, rings in hmap.items()
        }

    dow_out = {
        dow: {
            p: {r: hist_stats(hist) for r, hist in rings.items()}
            for p, rings in pmap.items()
        }
        for dow, pmap in dow_peak.items()
    }

    # Spatial grid cells with >= 40 observations in at least one period
    all_cells = set(grid_agg["wk_am"]) | set(grid_agg["wk_pm"]) | set(grid_agg["sun_mid"])
    grid_cells = []
    for cell in sorted(all_cells):
        gy, gx = map(int, cell.split(","))
        am_n, am_m, am_u10 = grid_hist_median(grid_agg["wk_am"][cell])
        pm_n, pm_m, pm_u10 = grid_hist_median(grid_agg["wk_pm"][cell])
        su_n, su_m, su_u10 = grid_hist_median(grid_agg["sun_mid"][cell])
        if max(am_n, pm_n, su_n) < 35:
            continue
        grid_cells.append({
            "gy": gy,
            "gx": gx,
            "lat": round(GRID_LAT_MIN + (gy + 0.5) * GRID_DLAT, 5),
            "lon": round(GRID_LON_MIN + (gx + 0.5) * GRID_DLON, 5),
            "am": [am_m, am_n, am_u10] if am_n >= 25 else None,
            "pm": [pm_m, pm_n, pm_u10] if pm_n >= 25 else None,
            "sun": [su_m, su_n, su_u10] if su_n >= 15 else None,
        })

    landmarks_out = []
    for lname, llat, llon, lrad in LANDMARKS:
        am_s = hist_stats(lm_agg["wk_am"][lname])
        pm_s = hist_stats(lm_agg["wk_pm"][lname])
        su_s = hist_stats(lm_agg["sun_mid"][lname])
        if pm_s["n"] < 50:
            continue
        landmarks_out.append({
            "name": lname,
            "lat": llat,
            "lon": llon,
            "am": am_s,
            "pm": pm_s,
            "sun": su_s,
            "pm_vs_sun_drop_pct": (
                round((su_s["p50"] - pm_s["p50"]) / su_s["p50"] * 100.0, 1)
                if su_s["p50"] and pm_s["p50"]
                else None
            ),
        })
    landmarks_out.sort(key=lambda x: x["pm"]["p50"] if x["pm"]["p50"] is not None else 999)

    routes_out = []
    for entry in route_agg.values():
        am_s = hist_stats(entry["wk_am"])
        pm_s = hist_stats(entry["wk_pm"])
        su_s = hist_stats(entry["sun_mid"])
        all_s = hist_stats(entry["all"])
        if pm_s["n"] < 200 or am_s["n"] < 200:
            continue
        routes_out.append({
            "short_name": entry["short_name"],
            "long_name": entry["long_name"],
            "agency_id": entry["agency_id"],
            "agency_name": entry["agency_name"],
            "am": am_s,
            "pm": pm_s,
            "sun": su_s,
            "all": all_s,
            "pm_penalty_pct": (
                round((su_s["p50"] - pm_s["p50"]) / su_s["p50"] * 100.0, 1)
                if su_s["p50"] and pm_s["p50"] and su_s["n"] >= 600 and su_s["p50"] >= 3.0
                else None
            ),
        })
    routes_out.sort(key=lambda x: x["pm"]["p50"])

    result = {
        "meta": {
            "total_segments": total_segments,
            "total_trips": total_trips,
            "days_processed": len(day_files),
            "grid": {
                "lat_min": GRID_LAT_MIN,
                "lat_max": GRID_LAT_MAX,
                "lon_min": GRID_LON_MIN,
                "lon_max": GRID_LON_MAX,
                "dlat": GRID_DLAT,
                "dlon": GRID_DLON,
                "cell_count": len(grid_cells),
            },
        },
        "daily_overview": daily_overview,
        "hourly": hourly_out,
        "dow_peak": dow_out,
        "landmarks": landmarks_out,
        "routes": routes_out,
        "grid_cells": grid_cells,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} ({len(grid_cells):,} grid cells, {len(routes_out)} Dublin routes, {total_segments:,} speed segments)")
    print("\n=== Slowest Dublin Corridors (PM Peak 16:30-18:30 vs AM Peak vs Sunday) ===")
    for lm in landmarks_out[:12]:
        print(
            f"  {lm['name']:<42} | PM={lm['pm']['p50']:>4.1f} km/h ({lm['pm']['pct_under_10']:>4.1f}% <10) | "
            f"AM={lm['am']['p50']:>4.1f} | Sun={lm['sun']['p50']:>4.1f} | drop={lm['pm_vs_sun_drop_pct']}%"
        )
    print("\n=== Slowest 12 Matched Dublin Routes (PM Peak) ===")
    for r in routes_out[:12]:
        print(
            f"  [{r['agency_id']}] {r['short_name']:<5} {r['long_name'][:32]:<32} | "
            f"PM={r['pm']['p50']:>4.1f} | AM={r['am']['p50']:>4.1f} | Sun={str(r['sun']['p50']):>4} km/h (n={r['pm']['n']:,})"
        )
    print("\n=== Fastest 8 Matched Dublin Routes (PM Peak) ===")
    for r in routes_out[-8:][::-1]:
        print(
            f"  [{r['agency_id']}] {r['short_name']:<5} {r['long_name'][:32]:<32} | "
            f"PM={r['pm']['p50']:>4.1f} | AM={r['am']['p50']:>4.1f} | Sun={str(r['sun']['p50']):>4} km/h (n={r['pm']['n']:,})"
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/dublin-speed-daily"))
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/dublin-speed.json"))
    parser.add_argument("--stride", type=int, default=2, help="Snapshot stride (2 = ~60s spacing)")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    args.cache.mkdir(parents=True, exist_ok=True)
    day_dirs = sorted((args.archive / "vehicle_positions").glob("ingest_date=*"))
    days = [p.name.split("=", 1)[1] for p in day_dirs]

    jobs = [(day, str(args.archive), str(args.cache), args.stride) for day in days]
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_day, job): job[0] for job in jobs}
        for fut in as_completed(futs):
            day = fut.result()
            done += 1
            print(f"[{done:>2}/{len(days)}] Processed {day}", flush=True)

    aggregate(args.archive, args.cache, args.matches, args.output)


if __name__ == "__main__":
    main()
