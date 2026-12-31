"""Fleet Utilisation, Peak Vehicle Requirement (PVR), Overnight Network & Turnarounds (Oct 2025).

Analyses physical vehicle_id lifecycles across 26 clean days (19 weekdays, 4 Saturdays,
3 baseline Sundays) in the Oct 2025 NTA archive:
  1. 15-minute 24-hour fleet pulse (Weekday vs. Saturday vs. Sunday) & PVR per operator
  2. Monthly active fleet size, PVR, spare ratio, peak-to-midday ratio, daily active hours & km/bus
  3. Overnight 01:00-04:30 backbone routes (Weekday nights vs. Weekend Fri/Sat nights)
  4. Interlining (distinct routes per bus per day) & terminus turnaround/layover time by hour
  5. "Ironman" hardest-working individual vehicles across the month

Run with:
    uv run --with pyarrow python scripts/analyse_fleet_pulse.py --stride 2 --workers 4
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, datetime
import json
import math
from pathlib import Path
import statistics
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
M_LAT = 111_320.0
M_LON = 111_320.0 * math.cos(math.radians(53.35))
EXCLUDED_DATES = {"2025-09-28", "2025-10-14", "2025-10-26", "2025-10-27"}


def process_day(args: tuple[str, str, str, int]) -> str:
    """Profile one UTC date of vehicle lifecycles, 15-min PVR, overnight routes, and turnarounds."""
    day_str, archive_str, cache_str, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    day_dir = Path(archive_str) / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))
    if stride > 1:
        files = files[::stride]

    # 15-min Dublin clock bins (0..95) -> op -> set of active vehicles
    bins_op_vehs: dict[int, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    # Overnight 01:00-04:30 Dublin -> route_id -> count of active (15-min bin, vehicle) slots
    overnight_route_slots: dict[str, set[tuple[int, str]]] = defaultdict(set)

    # Per-vehicle daily tracks: (op, vid) -> {routes: set, bins: set, trips: dict[(rid,tid,st) -> list[(ts,lat,lon)]]}
    veh_routes: dict[tuple[str, str], set[str]] = defaultdict(set)
    veh_bins: dict[tuple[str, str], set[int]] = defaultdict(set)
    veh_trips: dict[tuple[str, str], dict[tuple[str, str, str], dict[int, tuple[float, float]]]] = defaultdict(
        lambda: defaultdict(dict)
    )

    for path in files:
        poll_ts = int(path.stem)
        dt_dub = datetime.fromtimestamp(poll_ts, DUBLIN)
        b15 = (dt_dub.hour * 60 + dt_dub.minute) // 15
        in_overnight = 4 <= b15 < 18  # 01:00 to 04:30 Dublin

        tbl = pq.read_table(
            path,
            columns=["route_id", "trip_id", "vehicle_id", "start_time", "lat", "lon", "recorded_at", "timestamp"],
        )
        age_ns = pc.cast(pc.subtract(tbl["recorded_at"], tbl["timestamp"]), "int64")
        # Include fresh positions (<=180s) for fleet pulse; valid Irish coords for distance/turnarounds
        fresh_mask = pc.and_(
            pc.greater_equal(age_ns, -5_000_000_000),
            pc.less_equal(age_ns, 180_000_000_000),
        )
        f = tbl.filter(fresh_mask)
        if f.num_rows == 0:
            continue

        rids = f["route_id"].to_pylist()
        tids = f["trip_id"].to_pylist()
        vids = f["vehicle_id"].to_pylist()
        stimes = f["start_time"].to_pylist()
        lats = f["lat"].to_pylist()
        lons = f["lon"].to_pylist()
        ts_s = pc.divide(pc.cast(f["timestamp"], "int64"), 1_000_000_000).to_pylist()

        for rid, tid, vid, st, y, x, vt in zip(rids, tids, vids, stimes, lats, lons, ts_s):
            if not (rid and vid):
                continue
            pref = rid.split("_")[0]
            op = PREFIX_TO_OP.get(pref)
            if not op:
                continue
            bins_op_vehs[b15][op].add(vid)
            vk = (op, vid)
            veh_routes[vk].add(rid)
            veh_bins[vk].add(b15)
            if in_overnight:
                overnight_route_slots[rid].add((b15, vid))
            if tid and y is not None and x is not None and 51.0 < y < 55.6 and -10.8 < x < -5.3:
                veh_trips[vk][(rid, tid, st or "")][int(vt)] = (y, x)

    # Compute per-vehicle daily distance (km), active hours, route count, and terminus turnarounds
    # turnaround_hist[op][hour] -> list of turnaround minutes (compact: rounded to 1 min, 2..60)
    turnarounds: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0] * 61))
    veh_summaries = []  # [op, vid, active_hrs, km, n_routes, n_trips]

    for (op, vid), bset in veh_bins.items():
        active_hrs = round(len(bset) * 0.25, 2)
        tmap = veh_trips.get((op, vid), {})
        total_km = 0.0
        trip_spans = []  # (first_move_ts, last_move_ts, y_start, x_start, y_end, x_end)

        for tkey, pts_map in tmap.items():
            if len(pts_map) < 3:
                continue
            pts = sorted(pts_map.items())
            # Compute trip distance (reject impossible >110 km/h jumps)
            trip_m = 0.0
            first_move = None
            last_move = None
            for i in range(len(pts) - 1):
                t1, (y1, x1) = pts[i]
                t2, (y2, x2) = pts[i + 1]
                dt = t2 - t1
                if dt < 5 or dt > 180:
                    continue
                d = math.hypot((y2 - y1) * M_LAT, (x2 - x1) * M_LON)
                if (d / dt) * 3.6 > 110.0:
                    continue
                trip_m += d
                if d >= 25.0:
                    if first_move is None:
                        first_move = (t1, y1, x1)
                    last_move = (t2, y2, x2)
            total_km += trip_m / 1000.0
            if first_move and last_move and trip_m >= 500.0:
                trip_spans.append((*first_move, *last_move))

        # Terminus turnarounds between consecutive active trips of this vehicle
        trip_spans.sort(key=lambda x: x[0])
        for i in range(len(trip_spans) - 1):
            _, _, _, t_end, ye, xe = trip_spans[i]
            t_start, ys, xs, _, _, _ = trip_spans[i + 1]
            gap_min = (t_start - t_end) / 60.0
            if 2.0 <= gap_min <= 60.0:
                sep_m = math.hypot((ys - ye) * M_LAT, (xs - xe) * M_LON)
                if sep_m <= 1500.0:  # real terminus turnaround (not dead-run to distant depot)
                    hr = str(datetime.fromtimestamp(int(t_end), DUBLIN).hour)
                    turnarounds[op][hr][min(60, int(round(gap_min)))] += 1

        veh_summaries.append([op, vid, active_hrs, round(total_km, 1), len(veh_routes[(op, vid)]), len(trip_spans)])

    pulse_15m = {
        str(b): {op: len(vs) for op, vs in opm.items()}
        for b, opm in bins_op_vehs.items()
    }
    overnight_counts = {rid: len(s) for rid, s in overnight_route_slots.items() if len(s) >= 2}

    payload = {
        "date": day_str,
        "dow": date.fromisoformat(day_str).strftime("%a"),
        "is_weekday": date.fromisoformat(day_str).weekday() < 5,
        "pulse_15m": pulse_15m,
        "overnight_route_slots": overnight_counts,
        "turnarounds": {op: dict(hm) for op, hm in turnarounds.items()},
        "veh_summaries": veh_summaries,
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def hist_quantile(hist: list[int], q: float) -> float | None:
    tot = sum(hist)
    if not tot:
        return None
    target = q * tot
    acc = 0
    for i, c in enumerate(hist):
        acc += c
        if acc >= target:
            return float(i)
    return float(len(hist) - 1)


def aggregate(cache_dir: Path, matches_path: Path, output_path: Path) -> dict:
    mdata = json.loads(matches_path.read_text())["route_id_matches"]
    rid_meta = {}
    for rid, info in mdata.items():
        if info["confidence"] in ("high", "medium") and info["matched_short_name"]:
            rid_meta[rid] = (info["matched_gtfs_route_id"], info["matched_short_name"], info["matched_long_name"], info["agency_id"])

    day_files = sorted(cache_dir.glob("*.json"))
    ops_order = ("Dublin Bus", "Bus Éireann", "Go-Ahead Dublin", "Go-Ahead Commuter", "Waterford City")

    # 15-min pulse averaged by daytype (weekday, saturday, sunday)
    pulse_raw = {dt: defaultdict(lambda: defaultdict(list)) for dt in ("weekday", "saturday", "sunday")}
    # Monthly active fleet per operator
    monthly_fleet: dict[str, set[str]] = defaultdict(set)
    # Weekday per-vehicle-day metrics
    wk_hrs: dict[str, list[float]] = defaultdict(list)
    wk_km: dict[str, list[float]] = defaultdict(list)
    wk_nroutes: dict[str, list[int]] = defaultdict(list)
    # Cumulative monthly totals per (op, vid) for Ironman leaderboard
    ironman: dict[tuple[str, str], dict] = defaultdict(lambda: {"days": 0, "hrs": 0.0, "km": 0.0, "trips": 0})

    # Overnight route vehicle-hours (1 slot = 0.25 vehicle-hour) split by wk_night (Tue-Fri AM) vs wknd_night (Sat/Sun AM)
    overnight_wk: dict[str, float] = Counter()
    overnight_wknd: dict[str, float] = Counter()
    overnight_meta: dict[str, dict] = {}
    n_wk_nights = 0
    n_wknd_nights = 0

    # Turnaround histograms by operator and by weekday hour
    ta_op = {op: [0] * 61 for op in ops_order}
    ta_hr = {str(h): [0] * 61 for h in range(24)}
    ta_op_peak = {op: {"am": [0] * 61, "mid": [0] * 61, "pm": [0] * 61} for op in ops_order}

    day_counts = Counter()

    for f in day_files:
        d = json.loads(f.read_text())
        if d["date"] in EXCLUDED_DATES:
            continue
        dow = d["dow"]
        dt = "weekday" if d["is_weekday"] else ("saturday" if dow == "Sat" else "sunday")
        day_counts[dt] += 1

        # 15-min pulse
        for b_str, opm in d["pulse_15m"].items():
            b = int(b_str)
            for op in ops_order:
                pulse_raw[dt][b][op].append(opm.get(op, 0))

        # Overnight (Sat & Sun early mornings = Fri/Sat party nights!)
        is_wknd_night = dow in ("Sat", "Sun")
        if is_wknd_night:
            n_wknd_nights += 1
        else:
            n_wk_nights += 1
        for rid, slots in d["overnight_route_slots"].items():
            info = rid_meta.get(rid)
            if not info:
                continue
            gid, sname, lname, aid = info
            overnight_meta[gid] = {"short_name": sname, "long_name": lname, "agency_id": aid}
            vhrs = slots * 0.25
            if is_wknd_night:
                overnight_wknd[gid] += vhrs
            else:
                overnight_wk[gid] += vhrs

        # Vehicle summaries
        for op, vid, hrs, km, nr, nt in d["veh_summaries"]:
            monthly_fleet[op].add(vid)
            im = ironman[(op, vid)]
            im["days"] += 1
            im["hrs"] += hrs
            im["km"] += km
            im["trips"] += nt
            if dt == "weekday" and hrs >= 1.0:
                wk_hrs[op].append(hrs)
                if km >= 5.0:
                    wk_km[op].append(km)
                wk_nroutes[op].append(nr)

        # Turnarounds (weekdays only for clean operational baseline)
        if dt == "weekday":
            for op, hmap in d["turnarounds"].items():
                if op not in ta_op:
                    continue
                for h_str, hist in hmap.items():
                    h = int(h_str)
                    for i, v in enumerate(hist):
                        ta_op[op][i] += v
                        ta_hr[h_str][i] += v
                        if 7 <= h < 10:
                            ta_op_peak[op]["am"][i] += v
                        elif 11 <= h < 15:
                            ta_op_peak[op]["mid"][i] += v
                        elif 16 <= h < 19:
                            ta_op_peak[op]["pm"][i] += v

    # Build averaged 15-min curves (96 bins)
    pulse_curves = {}
    for dt in ("weekday", "saturday", "sunday"):
        curve = []
        for b in range(96):
            row = {"bin": b, "time": f"{(b * 15) // 60:02d}:{(b * 15) % 60:02d}", "total": 0.0}
            for op in ops_order:
                vals = pulse_raw[dt][b].get(op, [0])
                avg = round(sum(vals) / max(1, day_counts[dt]), 1)
                row[op] = avg
                row["total"] = round(row["total"] + avg, 1)
            curve.append(row)
        pulse_curves[dt] = curve

    # Operator fleet utilisation scorecard
    op_scorecard = []
    for op in ops_order:
        wk_series = [(r["time"], r[op]) for r in pulse_curves["weekday"]]
        peak_time, pvr = max(wk_series, key=lambda x: x[1])
        am_peak = max(v for t, v in wk_series if "07:00" <= t <= "09:45")
        mid_avg = statistics.mean(v for t, v in wk_series if "11:00" <= t <= "14:00")
        pm_peak = max(v for t, v in wk_series if "16:00" <= t <= "18:45")
        sat_peak = max(r[op] for r in pulse_curves["saturday"])
        sun_peak = max(r[op] for r in pulse_curves["sunday"])
        fleet = len(monthly_fleet[op])
        spare_pct = round((1.0 - pvr / fleet) * 100.0, 1) if fleet else 0.0

        hrs_l = wk_hrs[op]
        km_l = wk_km[op]
        nr_l = wk_nroutes[op]
        interline_pct = round(sum(1 for x in nr_l if x >= 2) / max(1, len(nr_l)) * 100.0, 1)

        op_scorecard.append({
            "operator": op,
            "monthly_fleet": fleet,
            "pvr_weekday": round(pvr, 1),
            "pvr_time": peak_time,
            "am_peak": round(am_peak, 1),
            "midday_avg": round(mid_avg, 1),
            "pm_peak": round(pm_peak, 1),
            "sat_peak": round(sat_peak, 1),
            "sun_peak": round(sun_peak, 1),
            "peak_to_midday": round(pvr / max(1.0, mid_avg), 2),
            "spare_ratio_pct": spare_pct,
            "med_daily_hrs": round(statistics.median(hrs_l), 1) if hrs_l else 0.0,
            "med_daily_km": round(statistics.median(km_l), 0) if km_l else 0.0,
            "p90_daily_km": round(sorted(km_l)[int(0.9 * len(km_l))], 0) if km_l else 0.0,
            "interline_pct": interline_pct,
            "avg_routes_per_day": round(statistics.mean(nr_l), 2) if nr_l else 0.0,
            "ta_med_min": hist_quantile(ta_op[op], 0.50),
            "ta_p25_min": hist_quantile(ta_op[op], 0.25),
            "ta_am_med": hist_quantile(ta_op_peak[op]["am"], 0.50),
            "ta_mid_med": hist_quantile(ta_op_peak[op]["mid"], 0.50),
            "ta_pm_med": hist_quantile(ta_op_peak[op]["pm"], 0.50),
            "ta_count": sum(ta_op[op]),
        })

    # Overnight 24-hour backbone routes
    overnight_routes = []
    all_on_gids = set(overnight_wk) | set(overnight_wknd)
    for gid in all_on_gids:
        wk_avg = overnight_wk.get(gid, 0.0) / max(1, n_wk_nights)
        wknd_avg = overnight_wknd.get(gid, 0.0) / max(1, n_wknd_nights)
        if max(wk_avg, wknd_avg) < 1.0:
            continue
        meta = overnight_meta[gid]
        overnight_routes.append({
            "short_name": meta["short_name"],
            "long_name": meta["long_name"],
            "agency_id": meta["agency_id"],
            "wk_night_vhrs": round(wk_avg, 1),
            "wknd_night_vhrs": round(wknd_avg, 1),
            "wknd_surge_pct": round((wknd_avg - wk_avg) / max(0.25, wk_avg) * 100.0, 0),
        })
    overnight_routes.sort(key=lambda x: -x["wknd_night_vhrs"])

    # Hourly turnaround curve (06:00-22:00)
    hourly_turnaround = []
    for h in range(6, 23):
        hist = ta_hr[str(h)]
        tot = sum(hist)
        if tot < 200:
            continue
        under8 = sum(hist[:8]) / tot * 100.0
        hourly_turnaround.append({
            "hour": h,
            "n": tot,
            "p25_min": hist_quantile(hist, 0.25),
            "p50_min": hist_quantile(hist, 0.50),
            "p75_min": hist_quantile(hist, 0.75),
            "tight_under_8m_pct": round(under8, 1),
        })

    # Top Ironman vehicles (most km driven across the 26 clean days)
    ironman_list = [
        {
            "operator": op,
            "vehicle_id": vid,
            "days": v["days"],
            "total_hrs": round(v["hrs"], 1),
            "total_km": round(v["km"], 0),
            "avg_km_per_day": round(v["km"] / max(1, v["days"]), 0),
            "trips": v["trips"],
        }
        for (op, vid), v in ironman.items()
        if v["days"] >= 15
    ]
    ironman_by_km = sorted(ironman_list, key=lambda x: -x["total_km"])[:12]
    ironman_by_hrs = sorted(ironman_list, key=lambda x: -x["total_hrs"])[:12]

    nat_pvr_row = max(pulse_curves["weekday"], key=lambda r: r["total"])
    nat_fleet = sum(o["monthly_fleet"] for o in op_scorecard)
    nat_mid = round(statistics.mean(r["total"] for r in pulse_curves["weekday"] if "11:00" <= r["time"] <= "14:00"), 1)
    nat_night_wk = round(statistics.mean(r["total"] for r in pulse_curves["weekday"] if "02:00" <= r["time"] <= "04:00"), 1)
    nat_night_wknd = round(statistics.mean(r["total"] for r in pulse_curves["saturday"] if "02:00" <= r["time"] <= "04:00"), 1)

    result = {
        "meta": {
            "days_analysed": dict(day_counts),
            "national_monthly_fleet": nat_fleet,
            "national_pvr": nat_pvr_row["total"],
            "national_pvr_time": nat_pvr_row["time"],
            "national_midday": nat_mid,
            "national_overnight_wk": nat_night_wk,
            "national_overnight_sat": nat_night_wknd,
        },
        "operators": op_scorecard,
        "pulse_curves": pulse_curves,
        "overnight_routes": overnight_routes[:20],
        "hourly_turnaround": hourly_turnaround,
        "ironman_by_km": ironman_by_km,
        "ironman_by_hrs": ironman_by_hrs,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} (National fleet={nat_fleet:,}, Weekday PVR={nat_pvr_row['total']} at {nat_pvr_row['time']})")

    print("\n=== OPERATOR FLEET UTILISATION & PVR SCORECARD ===")
    for o in op_scorecard:
        print(
            f"  {o['operator']:<18} | fleet={o['monthly_fleet']:>4} | PVR={o['pvr_weekday']:>5.0f} ({o['pvr_time']}) | "
            f"AM={o['am_peak']:>4.0f} Mid={o['midday_avg']:>4.0f} PM={o['pm_peak']:>4.0f} (x{o['peak_to_midday']}) | "
            f"spare={o['spare_ratio_pct']:>4.1f}% | med={o['med_daily_hrs']}h/{o['med_daily_km']:.0f}km | "
            f"interline={o['interline_pct']:>4.1f}% | turn={o['ta_med_min']}m (PM {o['ta_pm_med']}m)"
        )

    print("\n=== TOP 12 OVERNIGHT (01:00-04:30) 24-HOUR BACKBONE ROUTES ===")
    for i, r in enumerate(overnight_routes[:12], 1):
        print(
            f"  {i:>2}. [{r['agency_id']}] {r['short_name']:<5} {r['long_name'][:28]:<28} | "
            f"Wk night={r['wk_night_vhrs']:>4.1f} veh-hrs | Wknd night={r['wknd_night_vhrs']:>4.1f} veh-hrs ({r['wknd_surge_pct']:+.0f}%)"
        )

    print("\n=== HOURLY TERMINUS TURNAROUND TIME (Weekdays) ===")
    for h in hourly_turnaround:
        print(f"  {h['hour']:02d}:00 | med={h['p50_min']:>4.0f}m (p25={h['p25_min']:>2.0f}m, p75={h['p75_min']:>2.0f}m) | <8m tight={h['tight_under_8m_pct']:>4.1f}% (n={h['n']:,})")

    print("\n=== IRONMAN BUSES (Most KM & Most Hours over 26 clean days) ===")
    print("  By KM:")
    for v in ironman_by_km[:5]:
        print(f"    {v['operator']:<18} #{v['vehicle_id']:<5} | {v['total_km']:>6,.0f} km ({v['avg_km_per_day']:.0f} km/day) | {v['total_hrs']} hrs over {v['days']}d")
    print("  By Hours:")
    for v in ironman_by_hrs[:5]:
        print(f"    {v['operator']:<18} #{v['vehicle_id']:<5} | {v['total_hrs']:>5.1f} hrs ({v['total_hrs']/v['days']:.1f} h/day) | {v['total_km']:,.0f} km over {v['days']}d")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/historical-audit"))
    parser.add_argument("--matches", type=Path, default=Path("data/historical-audit/route-matches.json"))
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/fleet-daily"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/fleet-pulse.json"))
    parser.add_argument("--stride", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    args.cache.mkdir(parents=True, exist_ok=True)
    day_dirs = sorted((args.archive / "vehicle_positions").glob("ingest_date=*"))
    days = [p.name.split("=", 1)[1] for p in day_dirs if p.name.split("=", 1)[1] not in EXCLUDED_DATES]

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
