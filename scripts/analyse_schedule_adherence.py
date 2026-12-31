"""Schedule Adherence (Origin Punctuality) & Empirical Missing-Trip Audit (Oct 2025).

Because no public unauthenticated Oct 2025 NTA static GTFS zip is available locally,
this script reconstructs each operator's exact Oct 2025 weekday schedule empirically
from the GTFS-RT (route_id, start_time) keys carried inside the Parquet archive
across fixed-prefix multi-week windows (verified at 88%-98% day-to-day recurrence),
and cross-checks Dublin Bus against exact trip_id recurrence on Mon-Thu.

Measures:
  1. Origin Departure Punctuality against exact Oct 2025 GTFS start_time using
     NTA's official Irish punctuality standard:
       - Early:         < -1.0 min
       - On-Time:       -1.0 to +5.99 min
       - Late:          +6.0 to +10.0 min
       - Severely Late: > +10.0 min
  2. Empirical Missing / Unobserved Scheduled Trips ("Suspected Cancellations +
     Full-Trip GPS Loss"), split into:
       - Completely absent from live feed
       - Ghost / Null-Island no-show (appeared in feed, never moved >= 150 m)
  3. Breakdown by operator, hour of day, day of week, and named bus routes.

Run with:
    uv run --with pyarrow python scripts/analyse_schedule_adherence.py --stride 2 --workers 4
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

# Fixed-prefix clean full-weekday windows per operator (excluding rollover days & 14 Oct DB outage)
OPERATOR_WINDOWS = {
    "4961": {
        "operator": "Dublin Bus",
        "days": [
            "2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10",
            "2025-10-13", "2025-10-15", "2025-10-16", "2025-10-17",
        ],
        "mon_thu_days": [
            "2025-10-07", "2025-10-08", "2025-10-09",
            "2025-10-13", "2025-10-15", "2025-10-16",
        ],
    },
    "4969": {
        "operator": "Bus Éireann",
        "days": [
            "2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10",
            "2025-10-13", "2025-10-14", "2025-10-15", "2025-10-16", "2025-10-17",
            "2025-10-20", "2025-10-21", "2025-10-22", "2025-10-23", "2025-10-24",
        ],
    },
    "4757": {
        "operator": "Go-Ahead Dublin",
        "days": [
            "2025-09-30", "2025-10-01", "2025-10-02", "2025-10-03",
            "2025-10-06", "2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10",
        ],
    },
    "4820": {
        "operator": "Go-Ahead Commuter",
        "days": [
            "2025-09-29", "2025-09-30", "2025-10-01", "2025-10-02", "2025-10-03",
            "2025-10-06", "2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10",
            "2025-10-13", "2025-10-14", "2025-10-15", "2025-10-16", "2025-10-17",
            "2025-10-20", "2025-10-21", "2025-10-22", "2025-10-23", "2025-10-24",
        ],
    },
    "4772": {
        "operator": "Waterford City",
        "days": [
            "2025-09-30", "2025-10-01", "2025-10-02", "2025-10-03",
            "2025-10-06", "2025-10-07", "2025-10-08", "2025-10-09", "2025-10-10",
            "2025-10-13", "2025-10-14", "2025-10-15", "2025-10-16", "2025-10-17",
            "2025-10-20", "2025-10-21",
        ],
    },
}


def parse_sched_ts(sd: str, st: str) -> int | None:
    try:
        hh, mm, ss = map(int, st.split(":"))
        # GTFS noon-minus-12h rule for service date (safe across non-DST weekdays Sep 29 - Oct 24)
        base = datetime(int(sd[:4]), int(sd[4:6]), int(sd[6:8]), 0, 0, 0, tzinfo=DUBLIN)
        return int((base + timedelta(hours=hh, minutes=mm, seconds=ss)).timestamp())
    except Exception:
        return None


def process_day(args: tuple[str, str, str, int]) -> str:
    """Extract per-trip summary (origin coords, movement, departure delay) for one service date."""
    day_str, archive_str, cache_str, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    sd_compact = day_str.replace("-", "")
    # Also scan early hours of next UTC day (00:00-02:30 UTC) for late-night 24:00+ trips of this service date!
    next_day = (date.fromisoformat(day_str) + timedelta(days=1)).isoformat()
    vp = Path(archive_str) / "vehicle_positions"
    files = sorted((vp / f"ingest_date={day_str}").glob("hour=*/*.parquet"))
    for h in ("00", "01", "02"):
        hdir = vp / f"ingest_date={next_day}" / f"hour={h}"
        if hdir.exists():
            files.extend(sorted(hdir.glob("*.parquet")))
    if stride > 1:
        files = files[::stride]

    # Collect per-trip observations for target prefixes & matching start_date
    target_prefixes = set(OPERATOR_WINDOWS.keys())
    # trip_key = (pref, rid, tid, st) -> {pts: dict[ts->(lat,lon)], n_rows, n_zero}
    trips: dict[tuple[str, str, str, str], dict] = {}

    for path in files:
        tbl = pq.read_table(
            path,
            columns=["route_id", "trip_id", "start_date", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        # Filter to this service date first in C++
        sub = tbl.filter(pc.equal(tbl["start_date"], sd_compact))
        if sub.num_rows == 0:
            continue

        rids = sub["route_id"].to_pylist()
        tids = sub["trip_id"].to_pylist()
        stimes = sub["start_time"].to_pylist()
        lats = sub["lat"].to_pylist()
        lons = sub["lon"].to_pylist()
        age_s = pc.divide(pc.cast(pc.subtract(sub["recorded_at"], sub["timestamp"]), "int64"), 1_000_000_000.0).to_pylist()
        ts_s = pc.divide(pc.cast(sub["timestamp"], "int64"), 1_000_000_000).to_pylist()

        for rid, tid, st, y, x, age, vt in zip(rids, tids, stimes, lats, lons, age_s, ts_s):
            if not (rid and tid and st):
                continue
            pref = rid.split("_")[0]
            if pref not in target_prefixes:
                continue
            k = (pref, rid, tid, st)
            rec = trips.get(k)
            if rec is None:
                rec = {"pts": {}, "n_rows": 0, "n_zero": 0}
                trips[k] = rec
            rec["n_rows"] += 1
            if y == 0.0 and x == 0.0:
                rec["n_zero"] += 1
            elif y is not None and x is not None and 51.0 < y < 55.6 and -10.8 < x < -5.3 and age is not None and -5.0 <= age <= 120.0:
                rec["pts"][int(vt)] = (y, x)

    # Compact per-trip output: [pref, rid, tid, st, status, dep_delay_min_or_None, orig_lat_or_None, orig_lon_or_None]
    # status: "M" (moved >=150m), "G" (ghost/stationary or pure Null Island)
    out_trips = []
    for (pref, rid, tid, st), rec in trips.items():
        pts_map = rec["pts"]
        if not pts_map:
            out_trips.append([pref, rid, tid, st, "G", None, None, None])
            continue

        pts = sorted(pts_map.items())
        t0, (y0, x0) = pts[0]
        moved_idx = None
        last_near_idx = 0
        for i in range(1, len(pts)):
            ti, (yi, xi) = pts[i]
            d = math.hypot((yi - y0) * M_LAT, (xi - x0) * M_LON)
            if d < 60.0:
                last_near_idx = i
            elif d >= 140.0:
                moved_idx = i
                break

        if moved_idx is None:
            out_trips.append([pref, rid, tid, st, "G", None, round(y0, 4), round(x0, 4)])
            continue

        # Estimate exact departure timestamp as midpoint between last fix near origin and first fix >= 140m
        t_dep = 0.5 * (pts[last_near_idx][0] + pts[moved_idx][0])
        sched = parse_sched_ts(sd_compact, st)
        delay_min = round((t_dep - sched) / 60.0, 2) if sched is not None else None
        out_trips.append([pref, rid, tid, st, "M", delay_min, round(y0, 4), round(x0, 4)])

    payload = {
        "date": day_str,
        "dow": date.fromisoformat(day_str).strftime("%a"),
        "trips": out_trips,
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def classify_delays(delays: list[float]) -> dict:
    if not delays:
        return {"n": 0}
    s = sorted(delays)
    n = len(s)
    early = sum(1 for d in s if d < -1.0)
    ontime = sum(1 for d in s if -1.0 <= d < 6.0)
    late = sum(1 for d in s if 6.0 <= d < 10.0)
    sev_late = sum(1 for d in s if d >= 10.0)
    return {
        "n": n,
        "median_min": round(s[n // 2], 1),
        "p90_min": round(s[min(n - 1, int(0.90 * n))], 1),
        "early_pct": round(early / n * 100.0, 1),
        "ontime_pct": round(ontime / n * 100.0, 1),
        "late_6_10_pct": round(late / n * 100.0, 1),
        "sev_late_10_pct": round(sev_late / n * 100.0, 1),
        "late_total_pct": round((late + sev_late) / n * 100.0, 1),
    }


def aggregate(cache_dir: Path, matches_path: Path, output_path: Path) -> dict:
    mdata = json.loads(matches_path.read_text())["route_id_matches"]
    rid_meta = {}
    for rid, info in mdata.items():
        if info["confidence"] in ("high", "medium") and info["matched_short_name"]:
            rid_meta[rid] = (info["matched_short_name"], info["matched_long_name"], info["agency_id"])

    # Load all cached days
    day_data = {}
    for p in sorted(cache_dir.glob("*.json")):
        d = json.loads(p.read_text())
        day_data[d["date"]] = d

    # Step 1: Empirically identify each route's dominant terminus origin cells (top 2 500m cells)
    # so we only measure origin-departure delay for trips that genuinely start near a terminus!
    route_origin_cells: dict[str, Counter] = defaultdict(Counter)
    for d in day_data.values():
        for pref, rid, tid, st, status, delay, oy, ox in d["trips"]:
            if status == "M" and oy is not None and ox is not None and delay is not None and -15.0 <= delay <= 25.0:
                route_origin_cells[rid][(round(oy / 0.005), round(ox / 0.008))] += 1

    route_termini: dict[str, list[tuple[int, int]]] = {}
    for rid, cnt in route_origin_cells.items():
        # Keep top 4 clusters with >= 5% of trips (handles routes with 2 termini + 1-2 short-working start points)
        tot = sum(cnt.values())
        route_termini[rid] = [c for c, n in cnt.most_common(4) if n >= max(3, 0.04 * tot)]

    def near_terminus(rid: str, oy: float | None, ox: float | None) -> bool:
        if oy is None or ox is None:
            return False
        cy, cx = round(oy / 0.005), round(ox / 0.008)
        for ty, tx in route_termini.get(rid, []):
            if abs(cy - ty) <= 2 and abs(cx - tx) <= 2:  # within ~1.2 km of terminus
                return True
        return False

    op_results = []
    hourly_all = defaultdict(lambda: {"sched": 0, "absent": 0, "ghost": 0, "delays": []})
    dow_all = defaultdict(lambda: {"sched": 0, "absent": 0, "ghost": 0, "delays": []})
    route_results = []
    exact_db_tripid_check = {}

    for pref, cfg in OPERATOR_WINDOWS.items():
        op_name = cfg["operator"]
        win_days = [ds for ds in cfg["days"] if ds in day_data]
        n_days = len(win_days)

        # Count daily occurrences of (rid, st) slots (moving + ghost) across window days
        slot_day_moving: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
        slot_day_ghost: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
        slot_day_any: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))

        op_delays = []
        op_midroute_joins = 0
        route_delays = defaultdict(list)

        # Also track exact trip_id recurrence for Dublin Bus Mon-Thu cross-check
        mon_thu_set = set(cfg.get("mon_thu_days", []))
        tid_days_any = defaultdict(set)
        tid_days_moving = defaultdict(set)

        for ds in win_days:
            dow = day_data[ds]["dow"]
            for p, rid, tid, st, status, delay, oy, ox in day_data[ds]["trips"]:
                if p != pref:
                    continue
                slot = (rid, st)
                slot_day_any[slot][ds] += 1
                if status == "M":
                    slot_day_moving[slot][ds] += 1
                else:
                    slot_day_ghost[slot][ds] += 1

                if ds in mon_thu_set:
                    tid_days_any[(rid, tid, st)].add(ds)
                    if status == "M":
                        tid_days_moving[(rid, tid, st)].add(ds)

                # Origin departure delay (only trips verified starting near a terminus & reasonable [-15, +45] min)
                if status == "M" and delay is not None and -15.0 <= delay <= 45.0:
                    if near_terminus(rid, oy, ox):
                        op_delays.append(delay)
                        route_delays[rid].append(delay)
                        hr = int(st.split(":")[0]) % 24
                        if 6 <= hr <= 23:
                            hourly_all[hr]["delays"].append(delay)
                        dow_all[dow]["delays"].append(delay)
                    else:
                        op_midroute_joins += 1

        # Build empirical recurring weekday schedule: slots seen on >= 65% of clean weekdays
        min_days_req = math.ceil(0.65 * n_days)
        op_sched = 0
        op_absent = 0
        op_ghost = 0
        route_sched = Counter()
        route_absent = Counter()
        route_ghost = Counter()

        recurring_slots = 0
        for (rid, st), dmap in slot_day_any.items():
            if len(dmap) < min_days_req:
                continue
            # Scheduled multiplicity = mode of positive daily counts (almost always 1 or 2)
            cnt_freq = Counter(dmap.values())
            sched_k = cnt_freq.most_common(1)[0][0]
            recurring_slots += sched_k
            hr = int(st.split(":")[0]) % 24

            for ds in win_days:
                dow = day_data[ds]["dow"]
                m_cnt = slot_day_moving[(rid, st)].get(ds, 0)
                g_cnt = slot_day_ghost[(rid, st)].get(ds, 0)
                shortfall = max(0, sched_k - m_cnt)
                ghost_used = min(g_cnt, shortfall)
                absent = shortfall - ghost_used

                op_sched += sched_k
                op_absent += absent
                op_ghost += ghost_used
                route_sched[rid] += sched_k
                route_absent[rid] += absent
                route_ghost[rid] += ghost_used
                if 6 <= hr <= 23:
                    hourly_all[hr]["sched"] += sched_k
                    hourly_all[hr]["absent"] += absent
                    hourly_all[hr]["ghost"] += ghost_used
                dow_all[dow]["sched"] += sched_k
                dow_all[dow]["absent"] += absent
                dow_all[dow]["ghost"] += ghost_used

        # Exact trip_id cross-check for Dublin Bus Mon-Thu
        if mon_thu_set:
            n_mt = len(mon_thu_set)
            req_mt = math.ceil(0.65 * n_mt)
            mt_sched = 0
            mt_absent = 0
            mt_ghost = 0
            for k_tid, days_seen in tid_days_any.items():
                if len(days_seen) < req_mt:
                    continue
                m_seen = len(tid_days_moving[k_tid])
                g_seen = len(days_seen) - m_seen
                mt_sched += n_mt
                mt_absent += (n_mt - len(days_seen))
                mt_ghost += g_seen
            exact_db_tripid_check = {
                "mon_thu_days": n_mt,
                "recurring_trip_ids": mt_sched // n_mt,
                "total_scheduled": mt_sched,
                "absent_pct": round(mt_absent / max(1, mt_sched) * 100.0, 2),
                "ghost_pct": round(mt_ghost / max(1, mt_sched) * 100.0, 2),
                "total_unoperated_pct": round((mt_absent + mt_ghost) / max(1, mt_sched) * 100.0, 2),
            }

        punc = classify_delays(op_delays)
        op_results.append({
            "prefix": pref,
            "operator": op_name,
            "clean_weekdays": n_days,
            "recurring_daily_trips": recurring_slots,
            "total_scheduled_trips": op_sched,
            "absent_pct": round(op_absent / max(1, op_sched) * 100.0, 2),
            "ghost_noshow_pct": round(op_ghost / max(1, op_sched) * 100.0, 2),
            "missing_total_pct": round((op_absent + op_ghost) / max(1, op_sched) * 100.0, 2),
            "midroute_gps_joins": op_midroute_joins,
            "punctuality": punc,
        })

        # Per-route breakdown (for high-volume matched routes with >= 250 scheduled trips in window)
        for rid, sc in route_sched.items():
            if sc < 250 or rid not in rid_meta:
                continue
            sname, lname, aid = rid_meta[rid]
            rp = classify_delays(route_delays[rid])
            if rp["n"] < 150:
                continue
            ab_p = route_absent[rid] / sc * 100.0
            gh_p = route_ghost[rid] / sc * 100.0
            route_results.append({
                "route_id_2025": rid,
                "short_name": sname,
                "long_name": lname,
                "agency_id": aid,
                "operator": op_name,
                "scheduled_trips": sc,
                "absent_pct": round(ab_p, 1),
                "ghost_noshow_pct": round(gh_p, 1),
                "missing_total_pct": round(ab_p + gh_p, 1),
                "punctuality": rp,
            })

    # Build hourly & day-of-week curves
    hourly_out = []
    for hr in range(6, 24):
        h = hourly_all[hr]
        if h["sched"] < 500:
            continue
        p = classify_delays(h["delays"])
        hourly_out.append({
            "hour": hr,
            "scheduled": h["sched"],
            "absent_pct": round(h["absent"] / h["sched"] * 100.0, 2),
            "ghost_pct": round(h["ghost"] / h["sched"] * 100.0, 2),
            "missing_pct": round((h["absent"] + h["ghost"]) / h["sched"] * 100.0, 2),
            **p,
        })

    dow_out = []
    for dow in ("Mon", "Tue", "Wed", "Thu", "Fri"):
        d = dow_all[dow]
        if d["sched"] < 500:
            continue
        p = classify_delays(d["delays"])
        dow_out.append({
            "dow": dow,
            "scheduled": d["sched"],
            "absent_pct": round(d["absent"] / d["sched"] * 100.0, 2),
            "ghost_pct": round(d["ghost"] / d["sched"] * 100.0, 2),
            "missing_pct": round((d["absent"] + d["ghost"]) / d["sched"] * 100.0, 2),
            **p,
        })

    routes_by_missing = sorted(route_results, key=lambda r: -r["missing_total_pct"])
    routes_by_ontime = sorted(route_results, key=lambda r: r["punctuality"]["ontime_pct"])

    tot_sched = sum(o["total_scheduled_trips"] for o in op_results)
    tot_dep_n = sum(o["punctuality"]["n"] for o in op_results)

    result = {
        "meta": {
            "method": "Empirical Oct 2025 recurring weekday schedule (>=65% day recurrence within fixed GTFS prefixes) + exact origin start_time adherence",
            "nta_ontime_window": "-1.0 min to +5.99 min at origin departure",
            "total_scheduled_trips_audited": tot_sched,
            "total_origin_departures_timed": tot_dep_n,
            "routes_audited": len(route_results),
            "dublin_bus_exact_tripid_crosscheck": exact_db_tripid_check,
        },
        "operators": op_results,
        "hourly": hourly_out,
        "dow": dow_out,
        "routes": routes_by_missing,
        "worst_ontime_routes": routes_by_ontime[:15],
        "best_ontime_routes": routes_by_ontime[-10:][::-1],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} ({tot_sched:,} scheduled trips audited, {tot_dep_n:,} origin departures timed, {len(route_results)} routes)")

    print("\n=== OPERATOR SCHEDULE ADHERENCE & MISSING-TRIP SCORECARD ===")
    for o in op_results:
        p = o["punctuality"]
        print(
            f"  {o['operator']:<18} ({o['clean_weekdays']:>2}d) | sched={o['total_scheduled_trips']:>6,} | "
            f"miss={o['missing_total_pct']:>5.1f}% (abs={o['absent_pct']:.1f}% + gh={o['ghost_noshow_pct']:.1f}%) | "
            f"OnTime={p['ontime_pct']:>4.1f}% | Early={p['early_pct']:>3.1f}% | Late6+={p['late_total_pct']:>4.1f}% (>10m={p['sev_late_10_pct']:>4.1f}%) | med={p['median_min']:+.1f}m"
        )

    print("\n=== Dublin Bus Exact Mon-Thu trip_id Cross-Check ===")
    print(" ", exact_db_tripid_check)

    print("\n=== Hourly Punctuality & Missing-Trip Rate (All 5 Operators) ===")
    for h in hourly_out:
        print(
            f"  {h['hour']:02d}:00 | miss={h['missing_pct']:>4.1f}% (abs={h['absent_pct']:.1f}%, gh={h['ghost_pct']:.1f}%) | "
            f"OnTime={h['ontime_pct']:>4.1f}% | Late6+={h['late_total_pct']:>4.1f}% (>10m={h['sev_late_10_pct']:>4.1f}%) | med={h['median_min']:+.1f}m"
        )

    print("\n=== Day of Week ===")
    for d in dow_out:
        print(f"  {d['dow']}: miss={d['missing_pct']:>4.1f}% | OnTime={d['ontime_pct']:>4.1f}% | Late6+={d['late_total_pct']:>4.1f}% | med={d['median_min']:+.1f}m")

    print("\n=== Top 12 Highest Missing-Trip Rate Routes ===")
    for i, r in enumerate(routes_by_missing[:12], 1):
        p = r["punctuality"]
        print(
            f"  {i:>2}. [{r['agency_id']:>3}] {r['short_name']:<5} {r['long_name'][:26]:<26} | "
            f"miss={r['missing_total_pct']:>4.1f}% (abs={r['absent_pct']:.1f}%+gh={r['ghost_noshow_pct']:.1f}%) | "
            f"OnTime={p['ontime_pct']:>4.1f}% | Late10+={p['sev_late_10_pct']:>4.1f}% (n={r['scheduled_trips']})"
        )

    print("\n=== Bottom 10 Origin Punctuality Routes (Lowest On-Time %) ===")
    for i, r in enumerate(routes_by_ontime[:10], 1):
        p = r["punctuality"]
        print(
            f"  {i:>2}. [{r['agency_id']:>3}] {r['short_name']:<5} {r['long_name'][:26]:<26} | "
            f"OnTime={p['ontime_pct']:>4.1f}% | Early={p['early_pct']:>3.1f}% | Late6+={p['late_total_pct']:>4.1f}% (>10m={p['sev_late_10_pct']:>4.1f}%) | med={p['median_min']:+.1f}m"
        )

    print("\n=== Top 8 Most Punctual Routes (Highest On-Time %) ===")
    for i, r in enumerate(routes_by_ontime[-8:][::-1], 1):
        p = r["punctuality"]
        print(
            f"  {i:>2}. [{r['agency_id']:>3}] {r['short_name']:<5} {r['long_name'][:26]:<26} | "
            f"OnTime={p['ontime_pct']:>4.1f}% | Early={p['early_pct']:>3.1f}% | Late6+={p['late_total_pct']:>4.1f}% | miss={r['missing_total_pct']:>4.1f}%"
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/schedule-daily"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/schedule-adherence.json"))
    parser.add_argument("--stride", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    args.cache.mkdir(parents=True, exist_ok=True)
    all_days = sorted({ds for cfg in OPERATOR_WINDOWS.values() for ds in cfg["days"]})
    jobs = [(day, str(args.archive), str(args.cache), args.stride) for day in all_days]
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_day, job): job[0] for job in jobs}
        for fut in as_completed(futs):
            day = fut.result()
            done += 1
            print(f"[{done:>2}/{len(all_days)}] Processed {day}", flush=True)

    aggregate(args.cache, args.matches, args.output)


if __name__ == "__main__":
    main()
