"""Ghost Bus & RTPI Telemetry Health Audit across the Oct 2025 NTA archive.

Measures real-world telemetry failures that break live bus signage and apps:
  1. Null Island / off-Ireland GPS drops ((0,0) or outside Ireland)
  2. Stale / frozen GPS positions (>2 min, >5 min, >15 min old at poll time)
  3. "Time-travelling" buses (vehicle GPS clock ahead of feed timestamp)
  4. Stationary Ghost Trips (broadcast >=5 min on live feed while moving <150m total)
  5. Teleporting buses (>2 km jump in <=90s)
  6. Operator-by-operator RTPI Health Scorecard + Hall-of-Shame routes & individual vehicles

Run with:
    uv run --with pyarrow python scripts/analyse_ghost_buses.py --stride 2 --workers 4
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
import zipfile
from zoneinfo import ZoneInfo

import pyarrow.compute as pc
import pyarrow.parquet as pq


DUBLIN = ZoneInfo("Europe/Dublin")
PREFIX_TO_OP = {
    "4903": "Dublin Bus", "4921": "Dublin Bus", "4961": "Dublin Bus", "5029": "Dublin Bus",
    "4947": "Bus Éireann", "4969": "Bus Éireann",
    "4757": "Go-Ahead Dublin", "4968": "Go-Ahead Dublin", "4998": "Go-Ahead Dublin",
    "4820": "Go-Ahead Commuter",
    "4772": "Waterford City", "5049": "Waterford City",
}
M_PER_DEG_LAT = 111_320.0
M_PER_DEG_LON = 111_320.0 * math.cos(math.radians(53.35))


def process_day(args: tuple[str, str, str, int]) -> str:
    """Compute per-day telemetry health metrics and trip-level ghost signatures."""
    day_str, archive_str, cache_str, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    day_dir = Path(archive_str) / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))
    if stride > 1:
        files = files[::stride]

    # Operator-level row counters
    op_stats = defaultdict(lambda: Counter())
    # Hourly counters (Dublin clock)
    hourly_stats = defaultdict(lambda: Counter())
    # Route-level row counters (2025 route_id)
    route_stats = defaultdict(lambda: Counter())
    # Vehicle-level defect counters: (op, vehicle_id) -> Counter
    veh_defects = defaultdict(lambda: Counter())

    # Track per-trip lifespan & movement to catch Stationary Ghosts and Teleporters
    # trip_key = (op, rid, tid, vid, sd, st) -> [first_rec, last_rec, n_rows, n_zero, n_fresh, min_lat, max_lat, min_lon, max_lon, last_ts, last_lat, last_lon, max_jump_m, max_jump_dt, max_ahead_s, max_stale_s]
    # Use a compact list per trip for speed & low RAM
    trips: dict[tuple[str, str, str, str, str, str], list] = {}

    for path in files:
        tbl = pq.read_table(
            path,
            columns=["route_id", "trip_id", "vehicle_id", "start_date", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        rec_s = pc.divide(pc.cast(tbl["recorded_at"], "int64"), 1_000_000_000).to_pylist()
        veh_s = pc.divide(pc.cast(tbl["timestamp"], "int64"), 1_000_000_000).to_pylist()
        rids = tbl["route_id"].to_pylist()
        tids = tbl["trip_id"].to_pylist()
        vids = tbl["vehicle_id"].to_pylist()
        sdates = tbl["start_date"].to_pylist()
        stimes = tbl["start_time"].to_pylist()
        lats = tbl["lat"].to_pylist()
        lons = tbl["lon"].to_pylist()

        # Hour of snapshot in Dublin time
        if not rec_s:
            continue
        hr_key = str(datetime.fromtimestamp(int(rec_s[0]), DUBLIN).hour)

        for rid, tid, vid, sd, st, y, x, rt, vt in zip(rids, tids, vids, sdates, stimes, lats, lons, rec_s, veh_s):
            pref = rid.split("_")[0] if (rid and "_" in rid) else (rid or "none")
            op = PREFIX_TO_OP.get(pref, "Other")
            age = int(rt) - int(vt)
            is_zero = (y == 0.0 and x == 0.0)
            is_off_ireland = (not is_zero) and (y < 51.0 or y > 55.6 or x < -10.8 or x > -5.3)
            is_ahead = age < -5
            is_fresh = -5 <= age <= 60
            is_stale2 = age > 120
            is_stale5 = age > 300
            is_stale15 = age > 900

            os_c = op_stats[op]
            os_c["rows"] += 1
            hr_c = hourly_stats[hr_key]
            hr_c["rows"] += 1
            if rid:
                rt_c = route_stats[rid]
                rt_c["rows"] += 1
            else:
                rt_c = None

            if is_fresh:
                os_c["fresh_60s"] += 1
                hr_c["fresh_60s"] += 1
                if rt_c is not None:
                    rt_c["fresh_60s"] += 1
            if is_stale2:
                os_c["stale_2m"] += 1
                hr_c["stale_2m"] += 1
                if rt_c is not None:
                    rt_c["stale_2m"] += 1
            if is_stale5:
                os_c["stale_5m"] += 1
                hr_c["stale_5m"] += 1
                if rt_c is not None:
                    rt_c["stale_5m"] += 1
            if is_stale15:
                os_c["stale_15m"] += 1
                hr_c["stale_15m"] += 1
            if is_zero:
                os_c["zero_coord"] += 1
                hr_c["zero_coord"] += 1
                if rt_c is not None:
                    rt_c["zero_coord"] += 1
            if is_off_ireland:
                os_c["off_ireland"] += 1
            if is_ahead:
                os_c["clock_ahead"] += 1
                hr_c["clock_ahead"] += 1
                if rt_c is not None:
                    rt_c["clock_ahead"] += 1

            if vid and (is_zero or is_stale5 or is_ahead):
                vc = veh_defects[f"{op}|{vid}"]
                if is_zero:
                    vc["zero_coord"] += 1
                if is_stale5:
                    vc["stale_5m"] += 1
                if is_ahead:
                    vc["clock_ahead"] += 1
                    vc["max_ahead_s"] = max(vc["max_ahead_s"], -age)

            if rid and tid and vid:
                tkey = (op, rid, tid, vid, sd or "", st or "")
                tr = trips.get(tkey)
                valid_geo = not is_zero and not is_off_ireland
                if tr is None:
                    trips[tkey] = [
                        int(rt), int(rt), 1,
                        1 if is_zero else 0,
                        1 if (age <= 120 and age >= -5) else 0,
                        y if valid_geo else 999.0,
                        y if valid_geo else -999.0,
                        x if valid_geo else 999.0,
                        x if valid_geo else -999.0,
                        int(vt) if valid_geo else 0,
                        y if valid_geo else 0.0,
                        x if valid_geo else 0.0,
                        0.0, 0,  # max_jump_m, max_jump_dt
                        max(0, -age),
                        max(0, age),
                    ]
                else:
                    if int(rt) > tr[1]:
                        tr[1] = int(rt)
                    tr[2] += 1
                    if is_zero:
                        tr[3] += 1
                    if -5 <= age <= 120:
                        tr[4] += 1
                    if -age > tr[14]:
                        tr[14] = -age
                    if age > tr[15]:
                        tr[15] = age
                    if valid_geo:
                        if y < tr[5]: tr[5] = y
                        if y > tr[6]: tr[6] = y
                        if x < tr[7]: tr[7] = x
                        if x > tr[8]: tr[8] = x
                        if tr[9] > 0:
                            dt = int(vt) - tr[9]
                            if 5 <= dt <= 90:
                                jump_m = math.hypot((y - tr[10]) * M_PER_DEG_LAT, (x - tr[11]) * M_PER_DEG_LON)
                                if jump_m > tr[12]:
                                    tr[12] = jump_m
                                    tr[13] = dt
                        if int(vt) > tr[9]:
                            tr[9] = int(vt)
                            tr[10] = y
                            tr[11] = x

    # Summarize trip-level ghosts
    op_trip_stats = defaultdict(lambda: Counter())
    route_trip_stats = defaultdict(lambda: Counter())
    extreme_teleports = []
    extreme_zombies = []
    extreme_time_travel = []

    for (op, rid, tid, vid, sd, st), tr in trips.items():
        first_rec, last_rec, n_rows, n_zero, n_fresh, min_y, max_y, min_x, max_x, _, _, _, max_jump_m, max_jump_dt, max_ahead_s, max_stale_s = tr
        dur_s = last_rec - first_rec
        op_trip_stats[op]["trips"] += 1
        route_trip_stats[rid]["trips"] += 1

        if n_zero == n_rows and n_rows >= 3:
            op_trip_stats[op]["pure_null_island_trips"] += 1
            route_trip_stats[rid]["pure_null_island_trips"] += 1
            continue

        if min_y < 900.0:
            span_m = math.hypot((max_y - min_y) * M_PER_DEG_LAT, (max_x - min_x) * M_PER_DEG_LON)
        else:
            span_m = 0.0

        # Stationary Ghost Trip: on feed >= 5 min (300s) and >= 5 rows, yet total spatial bbox span < 150m
        if dur_s >= 300 and n_rows >= 5 and span_m < 150.0:
            op_trip_stats[op]["stationary_ghost_trips"] += 1
            route_trip_stats[rid]["stationary_ghost_trips"] += 1
            if dur_s >= 1800:  # >= 30 min stuck!
                extreme_zombies.append({
                    "date": day_str, "op": op, "rid": rid, "vid": vid, "tid": tid,
                    "start_time": st, "dur_min": round(dur_s / 60.0, 1),
                    "span_m": round(span_m, 1), "max_stale_min": round(max_stale_s / 60.0, 1),
                    "lat": round(min_y, 5), "lon": round(min_x, 5),
                })

        # Teleporting trip: > 2500m jump in <= 90s (~>100 km/h impossible jump, or >5km)
        if max_jump_m >= 3000.0 and max_jump_dt > 0:
            speed_kmh = (max_jump_m / max_jump_dt) * 3.6
            if speed_kmh >= 150.0:
                op_trip_stats[op]["teleport_trips"] += 1
                route_trip_stats[rid]["teleport_trips"] += 1
                if max_jump_m >= 10000.0:
                    extreme_teleports.append({
                        "date": day_str, "op": op, "rid": rid, "vid": vid, "tid": tid,
                        "jump_km": round(max_jump_m / 1000.0, 1), "dt_s": max_jump_dt,
                        "speed_kmh": round(speed_kmh, 0),
                    })

        if max_ahead_s >= 60:
            extreme_time_travel.append({
                "date": day_str, "op": op, "rid": rid, "vid": vid, "tid": tid,
                "ahead_s": max_ahead_s,
            })

    # Keep top anomalies per day to keep cache compact
    extreme_zombies.sort(key=lambda x: -x["dur_min"])
    extreme_teleports.sort(key=lambda x: -x["jump_km"])
    extreme_time_travel.sort(key=lambda x: -x["ahead_s"])

    # Keep only vehicles with significant defects
    top_veh_defects = {
        k: dict(v) for k, v in veh_defects.items()
        if v["zero_coord"] >= 5 or v["stale_5m"] >= 30 or v["clock_ahead"] >= 5
    }

    payload = {
        "date": day_str,
        "op_stats": {k: dict(v) for k, v in op_stats.items()},
        "op_trip_stats": {k: dict(v) for k, v in op_trip_stats.items()},
        "hourly_stats": {k: dict(v) for k, v in hourly_stats.items()},
        "route_stats": {k: dict(v) for k, v in route_stats.items()},
        "route_trip_stats": {k: dict(v) for k, v in route_trip_stats.items()},
        "veh_defects": top_veh_defects,
        "extreme_zombies": extreme_zombies[:20],
        "extreme_teleports": extreme_teleports[:20],
        "extreme_time_travel": extreme_time_travel[:20],
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def aggregate(cache_dir: Path, matches_path: Path, output_path: Path) -> dict:
    mdata = json.loads(matches_path.read_text())["route_id_matches"]
    rid_info = {}
    for rid, info in mdata.items():
        if info["confidence"] in ("high", "medium") and info["matched_short_name"]:
            rid_info[rid] = (
                info["matched_gtfs_route_id"],
                info["matched_short_name"],
                info["matched_long_name"],
                info["agency_id"],
            )

    day_files = sorted(cache_dir.glob("*.json"))
    op_rows = defaultdict(Counter)
    op_trips = defaultdict(Counter)
    hourly = defaultdict(Counter)
    # Aggregate by stitched physical route (gtfs_route_id)
    stitched_rows = defaultdict(Counter)
    stitched_trips = defaultdict(Counter)
    stitched_meta = {}

    veh_zero = Counter()
    veh_stale5 = Counter()
    veh_ahead = Counter()
    veh_max_ahead = Counter()
    veh_days_zero = defaultdict(set)

    all_zombies = []
    all_teleports = []
    all_tt = []

    for f in day_files:
        d = json.loads(f.read_text())
        ds = d["date"]
        for op, c in d["op_stats"].items():
            op_rows[op].update(c)
        for op, c in d["op_trip_stats"].items():
            op_trips[op].update(c)
        for hr, c in d["hourly_stats"].items():
            hourly[hr].update(c)

        for rid, c in d["route_stats"].items():
            info = rid_info.get(rid)
            if not info:
                continue
            gid, sname, lname, aid = info
            stitched_rows[gid].update(c)
            stitched_meta[gid] = {"short_name": sname, "long_name": lname, "agency_id": aid}
        for rid, c in d["route_trip_stats"].items():
            info = rid_info.get(rid)
            if not info:
                continue
            gid = info[0]
            stitched_trips[gid].update(c)

        for vkey, c in d["veh_defects"].items():
            if c.get("zero_coord"):
                veh_zero[vkey] += c["zero_coord"]
                veh_days_zero[vkey].add(ds)
            if c.get("stale_5m"):
                veh_stale5[vkey] += c["stale_5m"]
            if c.get("clock_ahead"):
                veh_ahead[vkey] += c["clock_ahead"]
            if c.get("max_ahead_s", 0) > veh_max_ahead[vkey]:
                veh_max_ahead[vkey] = c["max_ahead_s"]

        for item in d["extreme_zombies"]:
            info = rid_info.get(item["rid"])
            all_zombies.append({**item, "route": info[1] if info else item["rid"], "long_name": info[2] if info else ""})
        for item in d["extreme_teleports"]:
            info = rid_info.get(item["rid"])
            all_teleports.append({**item, "route": info[1] if info else item["rid"], "long_name": info[2] if info else ""})
        for item in d["extreme_time_travel"]:
            info = rid_info.get(item["rid"])
            all_tt.append({**item, "route": info[1] if info else item["rid"]})

    # Build Operator RTPI Trust Scorecard
    op_scorecard = []
    for op in ("Dublin Bus", "Bus Éireann", "Go-Ahead Dublin", "Go-Ahead Commuter", "Waterford City"):
        r = op_rows[op]
        t = op_trips[op]
        n_r = r["rows"]
        n_t = t["trips"]
        if not n_r:
            continue
        op_scorecard.append({
            "operator": op,
            "sampled_rows": n_r,
            "sampled_trips": n_t,
            "fresh_60s_pct": round(r["fresh_60s"] / n_r * 100.0, 2),
            "stale_2m_pct": round(r["stale_2m"] / n_r * 100.0, 2),
            "stale_5m_pct": round(r["stale_5m"] / n_r * 100.0, 2),
            "stale_15m_pct": round(r["stale_15m"] / n_r * 100.0, 2),
            "zero_coord_pct": round(r["zero_coord"] / n_r * 100.0, 3),
            "off_ireland_rows": r["off_ireland"],
            "clock_ahead_pct": round(r["clock_ahead"] / n_r * 100.0, 3),
            "stationary_ghost_pct": round(t["stationary_ghost_trips"] / max(1, n_t) * 100.0, 2),
            "pure_null_island_trips": t["pure_null_island_trips"],
            "teleport_trips": t["teleport_trips"],
            "teleport_pct": round(t["teleport_trips"] / max(1, n_t) * 100.0, 3),
        })

    # Haunted routes leaderboard (routes with >= 40,000 sampled rows)
    haunted_routes = []
    for gid, r in stitched_rows.items():
        if r["rows"] < 40_000:
            continue
        t = stitched_trips[gid]
        meta = stitched_meta[gid]
        n_r = r["rows"]
        n_t = t["trips"]
        stale2 = r["stale_2m"] / n_r * 100.0
        zero_p = r["zero_coord"] / n_r * 100.0
        ghost_p = t["stationary_ghost_trips"] / max(1, n_t) * 100.0
        haunted_routes.append({
            "gtfs_route_id": gid,
            "short_name": meta["short_name"],
            "long_name": meta["long_name"],
            "agency_id": meta["agency_id"],
            "sampled_rows": n_r,
            "sampled_trips": n_t,
            "stale_2m_pct": round(stale2, 1),
            "stale_5m_pct": round(r["stale_5m"] / n_r * 100.0, 1),
            "zero_coord_pct": round(zero_p, 2),
            "stationary_ghost_pct": round(ghost_p, 1),
            "teleport_trips": t["teleport_trips"],
            # Composite "Haunted Score" = stale_2m% + 2*zero_coord% + stationary_ghost%
            "haunted_score": round(stale2 + 2.0 * zero_p + ghost_p, 1),
        })
    haunted_routes.sort(key=lambda x: -x["haunted_score"])

    # Hourly defect rates
    hourly_out = []
    for hr in range(24):
        c = hourly[str(hr)]
        n_r = c["rows"]
        if not n_r:
            continue
        hourly_out.append({
            "hour": hr,
            "rows": n_r,
            "stale_2m_pct": round(c["stale_2m"] / n_r * 100.0, 1),
            "stale_5m_pct": round(c["stale_5m"] / n_r * 100.0, 1),
            "zero_coord_pct": round(c["zero_coord"] / n_r * 100.0, 2),
        })

    # Rogue vehicles Hall of Shame
    top_null_island_vehs = [
        {"vehicle": k.split("|")[1], "operator": k.split("|")[0], "zero_pings": cnt, "days": len(veh_days_zero[k])}
        for k, cnt in veh_zero.most_common(12)
    ]
    top_stale_vehs = [
        {"vehicle": k.split("|")[1], "operator": k.split("|")[0], "stale5_pings": cnt}
        for k, cnt in veh_stale5.most_common(12)
    ]
    top_tt_vehs = [
        {"vehicle": k.split("|")[1], "operator": k.split("|")[0], "ahead_pings": cnt, "max_ahead_s": veh_max_ahead[k]}
        for k, cnt in veh_ahead.most_common(12)
    ]

    all_zombies.sort(key=lambda x: -x["dur_min"])
    all_teleports.sort(key=lambda x: -x["jump_km"])
    all_tt.sort(key=lambda x: -x["ahead_s"])

    tot_rows = sum(r["rows"] for r in op_rows.values())
    tot_trips = sum(t["trips"] for t in op_trips.values())
    tot_ghost_trips = sum(t["stationary_ghost_trips"] for t in op_trips.values())
    tot_zero = sum(r["zero_coord"] for r in op_rows.values())
    tot_stale2 = sum(r["stale_2m"] for r in op_rows.values())
    tot_teleports = sum(t["teleport_trips"] for t in op_trips.values())
    tot_ahead = sum(r["clock_ahead"] for r in op_rows.values())

    result = {
        "meta": {
            "days_analysed": len(day_files),
            "sampled_rows": tot_rows,
            "sampled_trips": tot_trips,
            "stale_2m_pct": round(tot_stale2 / tot_rows * 100.0, 2),
            "zero_coord_rows": tot_zero,
            "zero_coord_pct": round(tot_zero / tot_rows * 100.0, 2),
            "clock_ahead_rows": tot_ahead,
            "stationary_ghost_trips": tot_ghost_trips,
            "stationary_ghost_pct": round(tot_ghost_trips / tot_trips * 100.0, 2),
            "teleport_trips": tot_teleports,
        },
        "operator_scorecard": op_scorecard,
        "hourly": hourly_out,
        "haunted_routes": haunted_routes[:25],
        "cleanest_routes": sorted(haunted_routes, key=lambda x: x["haunted_score"])[:10],
        "top_null_island_vehs": top_null_island_vehs,
        "top_stale_vehs": top_stale_vehs,
        "top_time_travel_vehs": top_tt_vehs,
        "extreme_zombies": all_zombies[:15],
        "extreme_teleports": all_teleports[:15],
        "extreme_time_travel": all_tt[:15],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} ({tot_rows:,} sampled rows, {tot_trips:,} trips)")

    print("\n=== OPERATOR RTPI HEALTH SCORECARD ===")
    for o in op_scorecard:
        print(
            f"  {o['operator']:<18} | fresh<60s={o['fresh_60s_pct']:>5.1f}% | stale>2m={o['stale_2m_pct']:>4.1f}% (>5m={o['stale_5m_pct']:>4.1f}%) | "
            f"(0,0)={o['zero_coord_pct']:>5.2f}% | ahead={o['clock_ahead_pct']:>5.2f}% | "
            f"ghost_trips={o['stationary_ghost_pct']:>4.1f}% | teleports={o['teleport_trips']}"
        )

    print("\n=== TOP 12 MOST 'HAUNTED' BUS ROUTES ===")
    for i, r in enumerate(haunted_routes[:12], 1):
        print(
            f"  {i:>2}. [{r['agency_id']}] {r['short_name']:<5} {r['long_name'][:28]:<28} | "
            f"stale>2m={r['stale_2m_pct']:>4.1f}% | (0,0)={r['zero_coord_pct']:>4.2f}% | "
            f"ghost_trips={r['stationary_ghost_pct']:>4.1f}% | teleports={r['teleport_trips']}"
        )

    print("\n=== MOST FREQUENT FLYERS TO NULL ISLAND (0, 0) ===")
    for v in top_null_island_vehs[:8]:
        print(f"  {v['operator']:<18} veh #{v['vehicle']:<6} | {v['zero_pings']:>6,} pings at (0,0) across {v['days']} days")

    print("\n=== WILDEST TIME-TRAVELLING BUSES (clock ahead) ===")
    for v in top_tt_vehs[:8]:
        print(f"  {v['operator']:<18} veh #{v['vehicle']:<6} | {v['ahead_pings']:>6,} future pings (max +{v['max_ahead_s']}s)")

    print("\n=== LONGEST STATIONARY ZOMBIE TRIPS ===")
    for z in all_zombies[:8]:
        print(f"  {z['date']} {z['op']} Route {z['route']} veh #{z['vid']} — stuck {z['dur_min']}m (moved {z['span_m']}m, max_stale={z['max_stale_min']}m)")

    print("\n=== BIGGEST GPS TELEPORTS ===")
    for tp in all_teleports[:8]:
        print(f"  {tp['date']} {tp['op']} Route {tp['route']} veh #{tp['vid']} — jumped {tp['jump_km']} km in {tp['dt_s']}s ({tp['speed_kmh']:.0f} km/h!)")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/ghost-daily"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/ghost-buses.json"))
    parser.add_argument("--stride", type=int, default=2)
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

    aggregate(args.cache, args.matches, args.output)


if __name__ == "__main__":
    main()
