"""Analyse two special-day anomalies in the Oct 2025 NTA vehicle-position archive:

1. Dublin Marathon Sunday & DST fallback (2025-10-26) vs. baseline Sundays (2025-10-12, 2025-10-19)
   - Spatial exclusion-zone & diversion heatmap (~220m grid over central/south/west Dublin)
   - 15-minute city-core bus activity & recovery timeline
   - Most impacted named Dublin routes + DST repeated-hour check

2. Tuesday 14 Oct 2025 Dublin Bus midday blackout vs. baseline Tuesdays (2025-10-07, 2025-10-21)
   - 5-minute operator-by-operator active vehicle & fresh-row timeline
   - Forensic check: staleness, (0,0) coords, route-level vs. vehicle-ID-band dropout pattern

Run with:
    uv run --with pyarrow python scripts/analyse_special_days.py
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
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

# Marathon focus grid (covers Phoenix Park, City Centre, Crumlin/Terenure, UCD/Ballsbridge, Drumcondra)
M_LAT_MIN, M_LAT_MAX = 53.295, 53.385
M_LON_MIN, M_LON_MAX = -6.365, -6.195
M_DLAT = 0.0018   # ~200m
M_DLON = 0.0030   # ~200m

CORE_LAT, CORE_LON = 53.3445, -6.2610  # College Green / St Stephen's Green core
M_LAT = 111_320.0
M_LON = 111_320.0 * math.cos(math.radians(CORE_LAT))


def load_route_names(matches_path: Path) -> dict[str, tuple[str, str, str]]:
    """Return route_id_2025 -> (short_name, long_name, agency_id) for high/medium matches."""
    data = json.loads(matches_path.read_text())
    out = {}
    for rid, info in data["route_id_matches"].items():
        if info["confidence"] in ("high", "medium") and info["matched_short_name"]:
            out[rid] = (info["matched_short_name"], info["matched_long_name"], info["agency_id"])
    return out


def analyse_sunday(archive_dir: Path, day_str: str, route_names: dict[str, tuple[str, str, str]], stride: int = 2) -> dict:
    """Profile one Sunday for Marathon comparison."""
    day_dir = archive_dir / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))[::stride]

    # 15-min bins (0..95 in Dublin local clock; note on DST day 01:00 repeats so track UTC too)
    # Use local minute-of-day bins for 06:00-22:00 (where IST/GMT never overlaps)
    bins_core_vehs: dict[int, set[str]] = defaultdict(set)
    bins_all_dub_vehs: dict[int, set[str]] = defaultdict(set)
    bins_core_rows = Counter()
    bins_snap_count = Counter()

    # Spatial grid during peak marathon window (08:30 - 14:30 local time)
    grid_counts = Counter()
    grid_snaps = 0

    # Route presence during 08:30 - 14:30 local time
    route_all_obs = Counter()
    route_core_obs = Counter()

    # DST 00:00 - 03:30 UTC check (15-min UTC bins)
    dst_utc_bins = defaultdict(lambda: {"snaps": 0, "rows": 0, "vehs": set(), "start_times_gt24": 0})

    for path in files:
        poll_ts = int(path.stem)
        dt_utc = datetime.fromtimestamp(poll_ts, timezone.utc)
        dt_dub = dt_utc.astimezone(DUBLIN)
        mod = dt_dub.hour * 60 + dt_dub.minute
        b15 = mod // 15

        tbl = pq.read_table(
            path,
            columns=["route_id", "vehicle_id", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        lat = tbl["lat"]
        lon = tbl["lon"]
        age_ns = pc.cast(pc.subtract(tbl["recorded_at"], tbl["timestamp"]), "int64")

        # DST check (00:00 - 03:30 UTC)
        if dt_utc.hour < 4:
            u15 = (dt_utc.hour * 60 + dt_utc.minute) // 15
            dst_utc_bins[u15]["snaps"] += 1
            dst_utc_bins[u15]["rows"] += tbl.num_rows
            for v, st in zip(tbl["vehicle_id"].to_pylist(), tbl["start_time"].to_pylist()):
                if v:
                    dst_utc_bins[u15]["vehs"].add(v)
                if st and st[:2].isdigit() and int(st[:2]) >= 24:
                    dst_utc_bins[u15]["start_times_gt24"] += 1

        # Filter to Greater Dublin fresh fixes
        mask = pc.and_(
            pc.and_(pc.greater_equal(lat, 53.17), pc.less_equal(lat, 53.55)),
            pc.and_(
                pc.and_(pc.greater_equal(lon, -6.58), pc.less_equal(lon, -6.04)),
                pc.and_(pc.greater_equal(age_ns, -5_000_000_000), pc.less_equal(age_ns, 120_000_000_000)),
            ),
        )
        f = tbl.filter(mask)
        bins_snap_count[b15] += 1
        in_marathon_window = 510 <= mod < 870  # 08:30 - 14:30 local
        if in_marathon_window:
            grid_snaps += 1

        rids = f["route_id"].to_pylist()
        vids = f["vehicle_id"].to_pylist()
        lats = f["lat"].to_pylist()
        lons = f["lon"].to_pylist()

        for rid, vid, y, x in zip(rids, vids, lats, lons):
            if not vid:
                continue
            bins_all_dub_vehs[b15].add(vid)
            r_km = math.hypot((y - CORE_LAT) * M_LAT, (x - CORE_LON) * M_LON) / 1000.0
            in_core = r_km <= 2.5
            if in_core:
                bins_core_vehs[b15].add(vid)
                bins_core_rows[b15] += 1

            if in_marathon_window:
                if M_LAT_MIN <= y < M_LAT_MAX and M_LON_MIN <= x < M_LON_MAX:
                    gy = int((y - M_LAT_MIN) / M_DLAT)
                    gx = int((x - M_LON_MIN) / M_DLON)
                    grid_counts[f"{gy},{gx}"] += 1
                rn = route_names.get(rid)
                if rn and rn[2] in ("1", "3"):
                    sname = rn[0]
                    route_all_obs[sname] += 1
                    if in_core:
                        route_core_obs[sname] += 1

    timeline = []
    for b15 in range(24, 88):  # 06:00 - 22:00 local
        snaps = bins_snap_count.get(b15, 0)
        timeline.append({
            "bin": b15,
            "time": f"{(b15 * 15) // 60:02d}:{(b15 * 15) % 60:02d}",
            "snaps": snaps,
            "core_vehs": len(bins_core_vehs.get(b15, set())),
            "all_dub_vehs": len(bins_all_dub_vehs.get(b15, set())),
            "core_rows_per_snap": round(bins_core_rows.get(b15, 0) / snaps, 1) if snaps else 0.0,
        })

    dst_summary = [
        {
            "utc_time": f"{(u * 15) // 60:02d}:{(u * 15) % 60:02d}",
            "avg_rows": round(v["rows"] / v["snaps"], 1) if v["snaps"] else 0.0,
            "distinct_vehs": len(v["vehs"]),
            "gt24_share_pct": round(v["start_times_gt24"] / v["rows"] * 100.0, 1) if v["rows"] else 0.0,
        }
        for u, v in sorted(dst_utc_bins.items())
    ]

    return {
        "date": day_str,
        "grid_snaps": grid_snaps,
        "grid_counts": dict(grid_counts),
        "timeline": timeline,
        "route_all_obs": dict(route_all_obs),
        "route_core_obs": dict(route_core_obs),
        "dst_utc": dst_summary,
    }


def analyse_tuesday_blackout(archive_dir: Path, day_str: str, route_names: dict[str, tuple[str, str, str]], stride: int = 2) -> dict:
    """5-minute resolution profile of a Tuesday (for dissecting the 14 Oct Dublin Bus outage)."""
    day_dir = archive_dir / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))[::stride]

    # 5-min bins from 06:00 to 20:00 Dublin time (bins 72..240)
    bins = defaultdict(lambda: {
        "snaps": 0,
        "op_rows": Counter(),
        "op_fresh_rows": Counter(),
        "op_vehs": defaultdict(set),
        "db_stale_gt2m": 0,
        "db_zero_coord": 0,
    })

    # Forensic breakdown during outage window (10:30 - 16:00 Dublin) vs pre-outage (08:00 - 10:00 Dublin)
    db_route_pre = Counter()
    db_route_out = Counter()
    db_vid_band_pre = Counter()
    db_vid_band_out = Counter()
    db_vehs_pre = set()
    db_vehs_out = set()

    for path in files:
        poll_ts = int(path.stem)
        dt_dub = datetime.fromtimestamp(poll_ts, DUBLIN)
        mod = dt_dub.hour * 60 + dt_dub.minute
        if mod < 360 or mod >= 1200:  # 06:00 - 20:00
            continue
        b5 = mod // 5

        tbl = pq.read_table(
            path,
            columns=["route_id", "vehicle_id", "lat", "lon", "recorded_at", "timestamp"],
        )
        age_s = pc.divide(pc.cast(pc.subtract(tbl["recorded_at"], tbl["timestamp"]), "int64"), 1_000_000_000.0).to_pylist()
        rids = tbl["route_id"].to_pylist()
        vids = tbl["vehicle_id"].to_pylist()
        lats = tbl["lat"].to_pylist()
        lons = tbl["lon"].to_pylist()

        b = bins[b5]
        b["snaps"] += 1
        in_pre = 480 <= mod < 600    # 08:00 - 10:00
        in_out = 630 <= mod < 960    # 10:30 - 16:00

        for rid, vid, y, x, age in zip(rids, vids, lats, lons, age_s):
            if not rid:
                continue
            pref = rid.split("_")[0]
            op = PREFIX_TO_OP.get(pref, "Other")
            b["op_rows"][op] += 1
            is_fresh = age is not None and -5.0 <= age <= 120.0
            if is_fresh:
                b["op_fresh_rows"][op] += 1
            if vid:
                b["op_vehs"][op].add(vid)
            if op == "Dublin Bus":
                if age is not None and age > 120.0:
                    b["db_stale_gt2m"] += 1
                if y == 0.0 and x == 0.0:
                    b["db_zero_coord"] += 1
                if in_pre or in_out:
                    rn = route_names.get(rid)
                    sname = rn[0] if rn else rid
                    band = f"{int(vid)//1000}xxx" if (vid and vid.isdigit()) else "other"
                    if in_pre:
                        db_route_pre[sname] += 1
                        db_vid_band_pre[band] += 1
                        if vid:
                            db_vehs_pre.add(vid)
                    else:
                        db_route_out[sname] += 1
                        db_vid_band_out[band] += 1
                        if vid:
                            db_vehs_out.add(vid)

    timeline = []
    for b5 in range(72, 240):
        b = bins.get(b5)
        snaps = b["snaps"] if b else 0
        db_r = b["op_rows"]["Dublin Bus"] if b else 0
        timeline.append({
            "bin": b5,
            "time": f"{(b5 * 5) // 60:02d}:{(b5 * 5) % 60:02d}",
            "snaps": snaps,
            "db_rows_per_snap": round(db_r / snaps, 1) if snaps else 0.0,
            "db_fresh_per_snap": round(b["op_fresh_rows"]["Dublin Bus"] / snaps, 1) if snaps else 0.0,
            "db_vehs": len(b["op_vehs"]["Dublin Bus"]) if b else 0,
            "db_stale_pct": round(b["db_stale_gt2m"] / db_r * 100.0, 1) if db_r else 0.0,
            "be_rows_per_snap": round(b["op_rows"]["Bus Éireann"] / snaps, 1) if snaps else 0.0,
            "ga_rows_per_snap": round(b["op_rows"]["Go-Ahead Dublin"] / snaps, 1) if snaps else 0.0,
        })

    return {
        "date": day_str,
        "timeline": timeline,
        "db_route_pre": dict(db_route_pre),
        "db_route_out": dict(db_route_out),
        "db_vid_band_pre": dict(db_vid_band_pre),
        "db_vid_band_out": dict(db_vid_band_out),
        "db_vehs_pre_count": len(db_vehs_pre),
        "db_vehs_out_count": len(db_vehs_out),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/special-days.json"))
    parser.add_argument("--stride", type=int, default=2)
    args = parser.parse_args()

    route_names = load_route_names(args.matches)

    print("Analysing Marathon Sunday (2025-10-26) vs. baseline Sundays (10-12, 10-19)...", flush=True)
    sun12 = analyse_sunday(args.archive, "2025-10-12", route_names, stride=args.stride)
    sun19 = analyse_sunday(args.archive, "2025-10-19", route_names, stride=args.stride)
    sun26 = analyse_sunday(args.archive, "2025-10-26", route_names, stride=args.stride)

    # Build Marathon spatial diff grid (normalize per snapshot)
    all_cells = set(sun12["grid_counts"]) | set(sun19["grid_counts"]) | set(sun26["grid_counts"])
    grid_diff = []
    for cell in sorted(all_cells):
        gy, gx = map(int, cell.split(","))
        base_rate = 0.5 * (
            sun12["grid_counts"].get(cell, 0) / max(1, sun12["grid_snaps"])
            + sun19["grid_counts"].get(cell, 0) / max(1, sun19["grid_snaps"])
        )
        mar_rate = sun26["grid_counts"].get(cell, 0) / max(1, sun26["grid_snaps"])
        # Require meaningful baseline OR marathon activity (~>= 15 obs over 6h window -> rate >= 0.04)
        if max(base_rate, mar_rate) < 0.045:
            continue
        if base_rate >= 0.045:
            pct_chg = (mar_rate - base_rate) / base_rate * 100.0
        else:
            pct_chg = 200.0  # newly activated diversion cell!
        grid_diff.append({
            "gy": gy,
            "gx": gx,
            "lat": round(M_LAT_MIN + (gy + 0.5) * M_DLAT, 5),
            "lon": round(M_LON_MIN + (gx + 0.5) * M_DLON, 5),
            "base": round(base_rate, 3),
            "mar": round(mar_rate, 3),
            "pct_chg": round(max(-100.0, min(250.0, pct_chg)), 1),
        })

    # Route impact on Marathon Sunday (compare 26 Oct vs 19 Oct, since both are post-F-Spine launch!)
    route_impacts = []
    for sname, base_core in sun19["route_core_obs"].items():
        if base_core < 80:
            continue
        mar_core = sun26["route_core_obs"].get(sname, 0)
        base_all = sun19["route_all_obs"].get(sname, 0)
        mar_all = sun26["route_all_obs"].get(sname, 0)
        core_drop = (mar_core - base_core) / base_core * 100.0
        all_drop = (mar_all - base_all) / base_all * 100.0 if base_all else 0.0
        route_impacts.append({
            "route": sname,
            "base_core": base_core,
            "mar_core": mar_core,
            "core_chg_pct": round(core_drop, 1),
            "all_chg_pct": round(all_drop, 1),
        })
    route_impacts.sort(key=lambda x: x["core_chg_pct"])

    print("Analysing Tuesday 14 Oct Dublin Bus blackout vs. baseline Tuesdays (10-07, 10-21)...", flush=True)
    tue07 = analyse_tuesday_blackout(args.archive, "2025-10-07", route_names, stride=args.stride)
    tue14 = analyse_tuesday_blackout(args.archive, "2025-10-14", route_names, stride=args.stride)
    tue21 = analyse_tuesday_blackout(args.archive, "2025-10-21", route_names, stride=args.stride)

    # Compare 14 Oct route drops vs 07 Oct during 10:30-16:00
    tue_route_drops = []
    for sname, base_n in tue07["db_route_out"].items():
        if base_n < 400:
            continue
        out_n = tue14["db_route_out"].get(sname, 0)
        chg = (out_n - base_n) / base_n * 100.0
        tue_route_drops.append({
            "route": sname,
            "tue07_obs": base_n,
            "tue14_obs": out_n,
            "chg_pct": round(chg, 1),
        })
    tue_route_drops.sort(key=lambda x: x["chg_pct"])

    # Compare vehicle ID bands on 14 Oct vs 07 Oct during 10:30-16:00
    vid_band_compare = []
    for band in sorted(set(tue07["db_vid_band_out"]) | set(tue14["db_vid_band_out"])):
        b07 = tue07["db_vid_band_out"].get(band, 0)
        b14 = tue14["db_vid_band_out"].get(band, 0)
        if max(b07, b14) < 500:
            continue
        vid_band_compare.append({
            "band": band,
            "tue07_obs": b07,
            "tue14_obs": b14,
            "chg_pct": round((b14 - b07) / max(1, b07) * 100.0, 1),
        })

    result = {
        "marathon": {
            "grid_meta": {
                "lat_min": M_LAT_MIN, "lat_max": M_LAT_MAX,
                "lon_min": M_LON_MIN, "lon_max": M_LON_MAX,
                "dlat": M_DLAT, "dlon": M_DLON,
                "cells": len(grid_diff),
            },
            "grid_diff": grid_diff,
            "sun12_timeline": sun12["timeline"],
            "sun19_timeline": sun19["timeline"],
            "sun26_timeline": sun26["timeline"],
            "route_impacts": route_impacts,
            "dst_sun19": sun19["dst_utc"],
            "dst_sun26": sun26["dst_utc"],
        },
        "blackout": {
            "tue07_timeline": tue07["timeline"],
            "tue14_timeline": tue14["timeline"],
            "tue21_timeline": tue21["timeline"],
            "route_drops": tue_route_drops,
            "vid_band_compare": vid_band_compare,
            "vehs_summary": {
                "tue07_out_vehs": tue07["db_vehs_out_count"],
                "tue14_out_vehs": tue14["db_vehs_out_count"],
                "tue21_out_vehs": tue21["db_vehs_out_count"],
            },
        },
    }
    args.output.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {args.output} ({args.output.stat().st_size / 1024:.1f} KB)")

    # Print rich terminal summary for inspection
    print("\n=== MARATHON SUNDAY (26 Oct) City-Core (<2.5km) Buses per Snapshot vs Baseline (12/19 Oct) ===")
    for i in range(0, len(sun26["timeline"]), 2):  # every 30 min
        t26 = sun26["timeline"][i]
        base_r = 0.5 * (sun12["timeline"][i]["core_rows_per_snap"] + sun19["timeline"][i]["core_rows_per_snap"])
        chg = (t26["core_rows_per_snap"] - base_r) / base_r * 100.0 if base_r > 0 else 0
        print(f"  {t26['time']} | 26 Oct={t26['core_rows_per_snap']:>5.1f} buses | Base={base_r:>5.1f} | {chg:>+6.1f}%")

    print("\n=== Most Impacted Routes in City Core (08:30-14:30, 26 Oct vs 19 Oct) ===")
    for r in route_impacts[:12]:
        print(f"  Route {r['route']:<5} | Core: {r['base_core']:>4} -> {r['mar_core']:>4} ({r['core_chg_pct']:>+6.1f}%) | All-Dublin: {r['all_chg_pct']:>+6.1f}%")

    print("\n=== TUE 14 OCT BLACKOUT — Dublin Bus Active Rows/Snap (30-min milestones + key drops) ===")
    for i, t14 in enumerate(tue14["timeline"]):
        t07 = tue07["timeline"][i]
        t21 = tue21["timeline"][i]
        base = 0.5 * (t07["db_rows_per_snap"] + t21["db_rows_per_snap"])
        pct = (t14["db_rows_per_snap"] - base) / base * 100.0 if base > 0 else 0
        if i % 6 == 0 or pct < -30:
            print(
                f"  {t14['time']} | DB={t14['db_rows_per_snap']:>5.1f} (base {base:>5.1f}, {pct:>+5.1f}%) | "
                f"fresh={t14['db_fresh_per_snap']:>5.1f} | stale={t14['db_stale_pct']:>4.1f}% | "
                f"BE={t14['be_rows_per_snap']:>5.1f} | GA={t14['ga_rows_per_snap']:>5.1f}"
            )

    print("\n=== Tue 14 Oct Forensic Check: Vehicle ID Bands (10:30-16:00 vs Tue 07 Oct) ===")
    for b in vid_band_compare:
        print(f"  Band {b['band']:<6}: Tue07={b['tue07_obs']:>7,} -> Tue14={b['tue14_obs']:>7,} ({b['chg_pct']:>+6.1f}%)")
    print(f"  Distinct Dublin Bus vehicles (10:30-16:00): Tue07={tue07['db_vehs_out_count']}, Tue14={tue14['db_vehs_out_count']}, Tue21={tue21['db_vehs_out_count']}")

    print("\n=== Tue 14 Oct Worst & Least Affected Dublin Bus Routes ===")
    print("  Most dropped:", [(r["route"], r["chg_pct"]) for r in tue_route_drops[:10]])
    print("  Least dropped:", [(r["route"], r["chg_pct"]) for r in tue_route_drops[-8:]])


if __name__ == "__main__":
    main()
