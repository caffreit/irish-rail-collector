"""Measure real-world commuter journey times & p90 Buffer Time across Oct 2025.

For the top ~60 high-confidence matched routes (Dublin Bus, Go-Ahead Dublin, and
Bus Eireann Cork 220), places directional gates at 10% and 90% of each route's
dominant GTFS shape (measuring 80% of the physical route while staying clear of
terminus layovers). Matches each individual trip crossing both gates in the same
direction to compute:
  - Median (p50) and 90th-percentile (p90) journey times by period (AM Peak, Midday,
    PM Peak, Sunday) and by day of week (Mon-Sun)
  - Commuter Buffer Time (p90 - p50 in minutes) and Buffer Time Index ((p90-p50)/p50)
  - Rush-hour penalty vs. Sunday baseline
  - Normalized hourly reliability envelope (p50, p75, p90 vs. Sunday = 1.00x)

Run with:
    uv run --with pyarrow python scripts/analyse_buffer_time.py --stride 2 --workers 4
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from datetime import date, datetime
import io
import json
import math
from pathlib import Path
import statistics
import zipfile
from zoneinfo import ZoneInfo

import pyarrow.compute as pc
import pyarrow.parquet as pq


DUBLIN = ZoneInfo("Europe/Dublin")
M_PER_DEG_LAT = 111_320.0
EXCLUDED_DATES = {"2025-09-28", "2025-10-14", "2025-10-26", "2025-10-27"}


def load_route_gates(gtfs_zip: Path, target_gids: set[str]) -> dict[str, dict]:
    """Build 10% and 90% directional gates along each route's dominant shape."""
    shape_counts: dict[str, Counter] = defaultdict(Counter)
    with zipfile.ZipFile(gtfs_zip) as zf:
        with zf.open("trips.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                gid = row["route_id"]
                if gid in target_gids and row.get("direction_id", "0") == "0" and row.get("shape_id"):
                    shape_counts[gid][row["shape_id"]] += 1
        missing = target_gids - set(shape_counts)
        if missing:
            with zf.open("trips.txt") as fp:
                for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                    gid = row["route_id"]
                    if gid in missing and row.get("shape_id"):
                        shape_counts[gid][row["shape_id"]] += 1

        chosen_shapes = {gid: cnt.most_common(1)[0][0] for gid, cnt in shape_counts.items() if cnt}
        needed_shapes = set(chosen_shapes.values())
        shape_pts: dict[str, list[tuple[int, float, float]]] = defaultdict(list)

        with zf.open("shapes.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                sid = row["shape_id"]
                if sid in needed_shapes:
                    shape_pts[sid].append((
                        int(row["shape_pt_sequence"]),
                        float(row["shape_pt_lat"]),
                        float(row["shape_pt_lon"]),
                    ))

    gates: dict[str, dict] = {}
    for gid, sid in chosen_shapes.items():
        pts = sorted(shape_pts[sid], key=lambda x: x[0])
        if len(pts) < 10:
            continue
        cos_lat = math.cos(math.radians(pts[len(pts) // 2][1]))
        m_lon = M_PER_DEG_LAT * cos_lat

        dists = [0.0]
        for i in range(1, len(pts)):
            dy = (pts[i][1] - pts[i - 1][1]) * M_PER_DEG_LAT
            dx = (pts[i][2] - pts[i - 1][2]) * m_lon
            dists.append(dists[-1] + math.hypot(dy, dx))
        total_len = dists[-1]
        if total_len < 3000.0:
            continue

        pair = []
        for frac in (0.10, 0.90):
            target_d = frac * total_len
            best_i = min(range(len(dists)), key=lambda i: abs(dists[i] - target_d))
            i_prev = best_i
            while i_prev > 0 and dists[best_i] - dists[i_prev] < 150.0:
                i_prev -= 1
            i_next = best_i
            while i_next < len(pts) - 1 and dists[i_next] - dists[best_i] < 150.0:
                i_next += 1
            ty = (pts[i_next][1] - pts[i_prev][1]) * M_PER_DEG_LAT
            tx = (pts[i_next][2] - pts[i_prev][2]) * m_lon
            norm = math.hypot(tx, ty)
            if norm < 1e-3:
                continue
            pair.append({
                "frac": frac,
                "lat": pts[best_i][1],
                "lon": pts[best_i][2],
                "tx": tx / norm,
                "ty": ty / norm,
                "m_lon": m_lon,
            })
        if len(pair) == 2:
            # Make sure the two gates aren't physically on top of each other (e.g., pure loop routes)
            sep_m = math.hypot(
                (pair[1]["lat"] - pair[0]["lat"]) * M_PER_DEG_LAT,
                (pair[1]["lon"] - pair[0]["lon"]) * m_lon,
            )
            if sep_m < 1200.0:
                continue
            gates[gid] = {
                "route_km": round(total_len / 1000.0, 1),
                "corridor_km": round(0.80 * total_len / 1000.0, 1),
                "g0": pair[0],
                "g1": pair[1],
            }
    return gates


def gate_crossing(pts: list[tuple[int, tuple[float, float]]], gate: dict) -> list[tuple[int, int]]:
    """Return list of (t_cross_sec, direction_sign) for a trip crossing a gate."""
    hits = []
    glat, glon = gate["lat"], gate["lon"]
    tx, ty, m_lon = gate["tx"], gate["ty"], gate["m_lon"]
    for i in range(len(pts) - 1):
        t1, (y1, x1) = pts[i]
        t2, (y2, x2) = pts[i + 1]
        dt = t2 - t1
        if dt < 5 or dt > 240:
            continue
        if abs(y1 - glat) > 0.014 and abs(y2 - glat) > 0.014:
            continue
        if abs(x1 - glon) > 0.022 and abs(x2 - glon) > 0.022:
            continue
        dy1 = (y1 - glat) * M_PER_DEG_LAT
        dx1 = (x1 - glon) * m_lon
        dy2 = (y2 - glat) * M_PER_DEG_LAT
        dx2 = (x2 - glon) * m_lon
        a1 = dx1 * tx + dy1 * ty
        a2 = dx2 * tx + dy2 * ty
        if a1 == a2:
            continue
        if (a1 <= 0.0 < a2) or (a1 >= 0.0 > a2):
            frac = (0.0 - a1) / (a2 - a1)
            cx_m = dx1 + frac * (dx2 - dx1)
            cy_m = dy1 + frac * (dy2 - dy1)
            perp = abs(cx_m * ty - cy_m * tx)
            if perp <= 300.0:
                t_c = int(round(t1 + frac * dt))
                direction = 1 if a2 > a1 else -1
                hits.append((t_c, direction))
    return hits


def process_day(args: tuple[str, str, str, dict[str, str], dict[str, dict], int]) -> str:
    """Extract matched 10%->90% and 90%->10% trip durations for one UTC date."""
    day_str, archive_str, cache_str, rid_to_gid, gates, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    day_dir = Path(archive_str) / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))
    if stride > 1:
        files = files[::stride]

    target_rids = set(rid_to_gid.keys())
    trips: dict[tuple[str, str, str, str, str], dict[int, tuple[float, float]]] = defaultdict(dict)

    for path in files:
        tbl = pq.read_table(
            path,
            columns=["route_id", "trip_id", "vehicle_id", "start_date", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        age_ns = pc.cast(pc.subtract(tbl["recorded_at"], tbl["timestamp"]), "int64")
        mask = pc.and_(
            pc.and_(pc.greater(tbl["lat"], 51.0), pc.less(tbl["lat"], 55.6)),
            pc.and_(
                pc.and_(pc.greater(tbl["lon"], -10.8), pc.less(tbl["lon"], -5.3)),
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
            if rid not in target_rids or not (tid and vid):
                continue
            gid = rid_to_gid[rid]
            trips[(gid, tid, vid, sd or "", st or "")][int(ts)] = (y, x)

    # Record journeys: gid -> list of [dep_ts, dur_min, dir_sign]
    journeys: dict[str, list[list]] = defaultdict(list)

    for (gid, tid, vid, sd, st), pts_map in trips.items():
        g = gates.get(gid)
        if not g or len(pts_map) < 8:
            continue
        pts = sorted(pts_map.items())
        h0 = gate_crossing(pts, g["g0"])
        if not h0:
            continue
        h1 = gate_crossing(pts, g["g1"])
        if not h1:
            continue

        corridor_km = g["corridor_km"]
        # Reasonable physical bounds: average speed between 3.5 km/h and 75 km/h
        min_dur = max(4.0, (corridor_km / 75.0) * 60.0)
        max_dur = min(210.0, (corridor_km / 3.5) * 60.0)

        # Forward (+1): crosses g0 (+1) then g1 (+1)
        pos0 = [t for t, d in h0 if d == 1]
        pos1 = [t for t, d in h1 if d == 1]
        if pos0 and pos1:
            t_start = pos0[0]
            valid_ends = [t for t in pos1 if t > t_start]
            if valid_ends:
                dur = (valid_ends[0] - t_start) / 60.0
                if min_dur <= dur <= max_dur:
                    journeys[gid].append([t_start, round(dur, 2), 1])

        # Reverse (-1): crosses g1 (-1) then g0 (-1)
        neg1 = [t for t, d in h1 if d == -1]
        neg0 = [t for t, d in h0 if d == -1]
        if neg1 and neg0:
            t_start = neg1[0]
            valid_ends = [t for t in neg0 if t > t_start]
            if valid_ends:
                dur = (valid_ends[0] - t_start) / 60.0
                if min_dur <= dur <= max_dur:
                    journeys[gid].append([t_start, round(dur, 2), -1])

    payload = {
        "date": day_str,
        "dow": date.fromisoformat(day_str).strftime("%a"),
        "is_weekday": date.fromisoformat(day_str).weekday() < 5,
        "journeys": dict(journeys),
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def pct_val(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = (len(s) - 1) * q
    lo = int(math.floor(idx))
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return s[lo] + frac * (s[hi] - s[lo])


def summarize_durs(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0}
    p50 = pct_val(vals, 0.50)
    p75 = pct_val(vals, 0.75)
    p90 = pct_val(vals, 0.90)
    buf = p90 - p50
    bti = (buf / p50 * 100.0) if p50 > 0 else 0.0
    return {
        "n": len(vals),
        "p50": round(p50, 1),
        "p75": round(p75, 1),
        "p90": round(p90, 1),
        "buffer_min": round(buf, 1),
        "bti_pct": round(bti, 1),
    }


def aggregate(
    cache_dir: Path,
    route_meta: dict[str, dict],
    gates: dict[str, dict],
    output_path: Path,
) -> dict:
    day_files = sorted(cache_dir.glob("*.json"))

    # Per-route collections
    # periods: am (07:00-09:30), midday (10:30-15:00), pm (16:00-18:30), peak (am+pm), wk_all (07:00-20:00), sun (Sun 09:00-20:00)
    route_periods: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    route_dir_periods: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    route_dow_peak: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    route_hour_wk: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))

    weekdays_used = 0
    total_journeys = 0

    for f in day_files:
        d = json.loads(f.read_text())
        ds = d["date"]
        if ds in EXCLUDED_DATES:
            continue
        dow = d["dow"]
        is_wk = d["is_weekday"]
        if is_wk:
            weekdays_used += 1

        for gid, jlist in d["journeys"].items():
            for dep_ts, dur_min, dir_sign in jlist:
                total_journeys += 1
                dt_dub = datetime.fromtimestamp(dep_ts, DUBLIN)
                hr = dt_dub.hour
                mod = hr * 60 + dt_dub.minute

                if is_wk:
                    if 420 <= mod < 1200:  # 07:00-20:00
                        route_periods[gid]["wk_all"].append(dur_min)
                    if 6 <= hr <= 22:
                        route_hour_wk[gid][hr].append(dur_min)
                    if 420 <= mod < 570:  # 07:00-09:30 AM peak
                        route_periods[gid]["am"].append(dur_min)
                        route_periods[gid]["peak"].append(dur_min)
                        route_dir_periods[gid][f"am_{dir_sign}"].append(dur_min)
                        route_dow_peak[gid][f"{dow}_am"].append(dur_min)
                    elif 630 <= mod < 900:  # 10:30-15:00 Midday
                        route_periods[gid]["midday"].append(dur_min)
                    elif 960 <= mod < 1110:  # 16:00-18:30 PM peak
                        route_periods[gid]["pm"].append(dur_min)
                        route_periods[gid]["peak"].append(dur_min)
                        route_dir_periods[gid][f"pm_{dir_sign}"].append(dur_min)
                        route_dow_peak[gid][f"{dow}_pm"].append(dur_min)
                elif dow == "Sat":
                    if 540 <= mod < 1140:
                        route_periods[gid]["sat"].append(dur_min)
                        if 960 <= mod < 1110:
                            route_dow_peak[gid]["Sat_pm"].append(dur_min)
                elif dow == "Sun":
                    if 540 <= mod < 1200:
                        route_periods[gid]["sun"].append(dur_min)
                        if 960 <= mod < 1110:
                            route_dow_peak[gid]["Sun_pm"].append(dur_min)

    routes_out = []
    # For normalized network curves (relative to each route's Sunday median = 1.00)
    norm_hourly: dict[int, list[float]] = defaultdict(list)
    norm_dow_am: dict[str, list[float]] = defaultdict(list)
    norm_dow_pm: dict[str, list[float]] = defaultdict(list)

    for gid, pmap in route_periods.items():
        pm_vals = pmap["pm"]
        am_vals = pmap["am"]
        sun_vals = pmap["sun"]
        peak_vals = pmap["peak"]
        if len(pm_vals) < 35 or len(am_vals) < 35 or len(sun_vals) < 20:
            continue

        am_s = summarize_durs(am_vals)
        pm_s = summarize_durs(pm_vals)
        mid_s = summarize_durs(pmap["midday"])
        peak_s = summarize_durs(peak_vals)
        sun_s = summarize_durs(sun_vals)
        sat_s = summarize_durs(pmap["sat"])

        # Worst single peak direction (e.g. inbound AM or outbound PM)
        best_dir_pm = None
        for dsign in ("1", "-1"):
            dvals = route_dir_periods[gid].get(f"pm_{dsign}", [])
            if len(dvals) >= 15:
                ds = summarize_durs(dvals)
                if best_dir_pm is None or ds["p90"] > best_dir_pm["p90"]:
                    best_dir_pm = {**ds, "dir": dsign}

        best_dir_am = None
        for dsign in ("1", "-1"):
            dvals = route_dir_periods[gid].get(f"am_{dsign}", [])
            if len(dvals) >= 15:
                ds = summarize_durs(dvals)
                if best_dir_am is None or ds["p90"] > best_dir_am["p90"]:
                    best_dir_am = {**ds, "dir": dsign}

        # Normalize against Sunday p50 for Dublin network-wide curves
        sun_med = sun_s["p50"]
        if sun_med and sun_med >= 8.0 and route_meta[gid]["agency_id"] in ("1", "3"):
            for hr, vals in route_hour_wk[gid].items():
                norm_hourly[hr].extend(v / sun_med for v in vals)
            for dow in ("Mon", "Tue", "Wed", "Thu", "Fri"):
                norm_dow_am[dow].extend(v / sun_med for v in route_dow_peak[gid].get(f"{dow}_am", []))
                norm_dow_pm[dow].extend(v / sun_med for v in route_dow_peak[gid].get(f"{dow}_pm", []))
            for dow in ("Sat", "Sun"):
                norm_dow_pm[dow].extend(v / sun_med for v in route_dow_peak[gid].get(f"{dow}_pm", []))

        rush_penalty_min = round(pm_s["p50"] - sun_s["p50"], 1)
        rush_penalty_pct = round((pm_s["p50"] - sun_s["p50"]) / sun_s["p50"] * 100.0, 1)
        total_extra_p90 = round(pm_s["p90"] - sun_s["p50"], 1)

        meta = route_meta[gid]
        routes_out.append({
            "gtfs_route_id": gid,
            "short_name": meta["short_name"],
            "long_name": meta["long_name"],
            "agency_id": meta["agency_id"],
            "agency_name": meta["agency_name"],
            "route_km": gates[gid]["route_km"],
            "corridor_km": gates[gid]["corridor_km"],
            "am": am_s,
            "midday": mid_s,
            "pm": pm_s,
            "peak": peak_s,
            "sat": sat_s,
            "sun": sun_s,
            "worst_pm_dir": best_dir_pm,
            "worst_am_dir": best_dir_am,
            "pm_rush_penalty_min": rush_penalty_min,
            "pm_rush_penalty_pct": rush_penalty_pct,
            "pm_total_extra_p90_min": total_extra_p90,
        })

    # Rank by PM Peak Commuter Buffer Time (p90 - p50) descending
    routes_out.sort(key=lambda r: (-r["pm"]["buffer_min"], -r["pm"]["bti_pct"]))

    # Network-wide hourly reliability envelope (multiplier vs Sunday p50 = 1.00)
    hourly_envelope = []
    for hr in range(6, 23):
        vals = norm_hourly.get(hr, [])
        if len(vals) < 100:
            continue
        p50 = pct_val(vals, 0.50)
        p75 = pct_val(vals, 0.75)
        p90 = pct_val(vals, 0.90)
        hourly_envelope.append({
            "hour": hr,
            "n": len(vals),
            "p50_mult": round(p50, 3),
            "p75_mult": round(p75, 3),
            "p90_mult": round(p90, 3),
            "bti_pct": round((p90 - p50) / p50 * 100.0, 1),
        })

    # Day-of-week normalized reliability
    dow_summary = []
    for dow in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"):
        pm_v = norm_dow_pm.get(dow, [])
        am_v = norm_dow_am.get(dow, [])
        pm_p50 = pct_val(pm_v, 0.50) if pm_v else None
        pm_p90 = pct_val(pm_v, 0.90) if pm_v else None
        am_p50 = pct_val(am_v, 0.50) if am_v else None
        am_p90 = pct_val(am_v, 0.90) if am_v else None
        dow_summary.append({
            "dow": dow,
            "pm_n": len(pm_v),
            "pm_p50_mult": round(pm_p50, 3) if pm_p50 else None,
            "pm_p90_mult": round(pm_p90, 3) if pm_p90 else None,
            "pm_bti_pct": round((pm_p90 - pm_p50) / pm_p50 * 100.0, 1) if (pm_p50 and pm_p90) else None,
            "am_p50_mult": round(am_p50, 3) if am_p50 else None,
            "am_p90_mult": round(am_p90, 3) if am_p90 else None,
            "am_bti_pct": round((am_p90 - am_p50) / am_p50 * 100.0, 1) if (am_p50 and am_p90) else None,
        })

    result = {
        "meta": {
            "weekdays_analysed": weekdays_used,
            "routes_analysed": len(routes_out),
            "total_end_to_end_journeys": total_journeys,
            "gate_span": "10% to 90% of route shape (80% of full corridor)",
        },
        "hourly_envelope": hourly_envelope,
        "dow_summary": dow_summary,
        "routes": routes_out,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} ({len(routes_out)} routes, {total_journeys:,} end-to-end journeys)")

    print("\n=== Dublin Day-of-Week Journey Multiplier (vs Sunday p50 = 1.00x) ===")
    for d in dow_summary:
        am_str = f"AM p50={d['am_p50_mult']:.2f}x p90={d['am_p90_mult']:.2f}x (BTI +{d['am_bti_pct']}%)" if d["am_p50_mult"] else "—"
        print(f"  {d['dow']}: PM p50={d['pm_p50_mult']:.2f}x p90={d['pm_p90_mult']:.2f}x (BTI +{d['pm_bti_pct']}%) | {am_str}")

    print("\n=== Hourly Reliability Envelope (Weekday vs Sunday p50 = 1.00x) ===")
    for h in hourly_envelope:
        print(f"  {h['hour']:02d}:00 | p50={h['p50_mult']:.2f}x | p90={h['p90_mult']:.2f}x | BTI=+{h['bti_pct']:>4.1f}% (n={h['n']:,})")

    print("\n=== Top 15 Biggest PM Peak Commuter Buffers (10%-90% corridor) ===")
    for i, r in enumerate(routes_out[:15], 1):
        pm, sun = r["pm"], r["sun"]
        print(
            f"  {i:>2}. [{r['agency_id']}] {r['short_name']:<4} ({r['corridor_km']:>4}km) {r['long_name'][:26]:<26} | "
            f"Sun={sun['p50']:>4}m | PM p50={pm['p50']:>4}m | p90={pm['p90']:>5}m | "
            f"Buffer=+{pm['buffer_min']:>4}m (+{pm['bti_pct']:>4}%) | n={pm['n']}"
        )

    print("\n=== Top 8 Most Predictable Routes in PM Peak (lowest Buffer Time Index %) ===")
    for i, r in enumerate(sorted(routes_out, key=lambda x: x["pm"]["bti_pct"])[:8], 1):
        pm, sun = r["pm"], r["sun"]
        print(
            f"  {i:>2}. [{r['agency_id']}] {r['short_name']:<4} ({r['corridor_km']:>4}km) {r['long_name'][:26]:<26} | "
            f"Sun={sun['p50']:>4}m | PM p50={pm['p50']:>4}m | p90={pm['p90']:>5}m | "
            f"Buffer=+{pm['buffer_min']:>4}m (+{pm['bti_pct']:>4}%)"
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument(
        "--gtfs",
        type=Path,
        default=Path(
            "data/timetables/realtime-operators/9690f1d4125596dbd95b8d21e355f0470d8463f86f775f9b64854bc182d0dc1d/feed.zip"
        ),
    )
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/buffer-daily"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/buffer-time.json"))
    parser.add_argument("--top-n", type=int, default=65)
    parser.add_argument("--stride", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    mdata = json.loads(args.matches.read_text())
    stitched: dict[str, dict] = {}
    for rid, info in mdata["route_id_matches"].items():
        if info["confidence"] != "high" or not info["matched_gtfs_route_id"]:
            continue
        aid = info["agency_id"]
        if aid not in ("1", "3") and info["matched_short_name"] != "220":
            continue
        gid = info["matched_gtfs_route_id"]
        e = stitched.setdefault(
            gid,
            {
                "gtfs_route_id": gid,
                "agency_id": aid,
                "agency_name": info["agency_name"],
                "short_name": info["matched_short_name"],
                "long_name": info["matched_long_name"],
                "rows": 0,
                "rids": [],
            },
        )
        e["rows"] += info["total_rows"]
        e["rids"].append(rid)

    selected = sorted(stitched.values(), key=lambda x: -x["rows"])[: args.top_n]
    target_gids = {e["gtfs_route_id"] for e in selected}
    route_meta = {e["gtfs_route_id"]: e for e in selected}
    rid_to_gid = {rid: e["gtfs_route_id"] for e in selected for rid in e["rids"]}

    gates = load_route_gates(args.gtfs, target_gids)
    rid_to_gid = {rid: gid for rid, gid in rid_to_gid.items() if gid in gates}
    print(f"Built 10%-90% directional gates for {len(gates)} routes ({len(rid_to_gid)} 2025 route_ids).", flush=True)

    args.cache.mkdir(parents=True, exist_ok=True)
    day_dirs = sorted((args.archive / "vehicle_positions").glob("ingest_date=*"))
    days = [p.name.split("=", 1)[1] for p in day_dirs if p.name.split("=", 1)[1] not in EXCLUDED_DATES]

    jobs = [(day, str(args.archive), str(args.cache), rid_to_gid, gates, args.stride) for day in days]
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_day, job): job[0] for job in jobs}
        for fut in as_completed(futs):
            day = fut.result()
            done += 1
            print(f"[{done:>2}/{len(days)}] Processed {day}", flush=True)

    aggregate(args.cache, route_meta, gates, args.output)


if __name__ == "__main__":
    main()
