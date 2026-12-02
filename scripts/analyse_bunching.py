"""Measure directional bus bunching, Excess Waiting Time (EWT), and convoys across Oct 2025.

For the top ~60 high-confidence matched routes (Dublin Bus, Go-Ahead Dublin, and
Bus Eireann Cork 220), places 3 direction-aware virtual screenlines along each
route's primary GTFS shape (at 25%, 50%, and 75% of route length), interpolates
exact crossing timestamps per trip, and computes:
  - Median headway
  - Bunching rate: absolute (< 2 min) and relative (< 25% of median headway)
  - Big-gap rate (> 2x median headway)
  - Excess Waiting Time (TfL EWT = actual random wait - perfectly even wait)
  - Multi-bus convoy events (3+, 4+, 5+ buses within <= 3 min in same direction)
  - Bunching growth along the route (25% -> 50% -> 75% checkpoint progression)

Run with:
    uv run --with pyarrow python scripts/analyse_bunching.py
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

# Exclude partial first/last days, Dublin Bus 14 Oct outage, and Marathon/DST Sunday 26 Oct
EXCLUDED_DATES = {"2025-09-28", "2025-10-14", "2025-10-26", "2025-10-27"}


def load_route_checkpoints(gtfs_zip: Path, target_gids: set[str]) -> dict[str, list[dict]]:
    """Build 3 directional checkpoints (25%, 50%, 75%) along each route's dominant shape."""
    shape_counts: dict[str, Counter] = defaultdict(Counter)
    with zipfile.ZipFile(gtfs_zip) as zf:
        with zf.open("trips.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                gid = row["route_id"]
                if gid in target_gids and row.get("direction_id", "0") == "0" and row.get("shape_id"):
                    shape_counts[gid][row["shape_id"]] += 1
        # Fallback to any direction if direction_id==0 wasn't found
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

    checkpoints: dict[str, list[dict]] = {}
    for gid, sid in chosen_shapes.items():
        pts = sorted(shape_pts[sid], key=lambda x: x[0])
        if len(pts) < 10:
            continue
        cos_lat = math.cos(math.radians(pts[len(pts) // 2][1]))
        m_lon = M_PER_DEG_LAT * cos_lat

        # Cumulative distance along shape
        dists = [0.0]
        for i in range(1, len(pts)):
            dy = (pts[i][1] - pts[i - 1][1]) * M_PER_DEG_LAT
            dx = (pts[i][2] - pts[i - 1][2]) * m_lon
            dists.append(dists[-1] + math.hypot(dy, dx))
        total_len = dists[-1]
        if total_len < 1500.0:
            continue

        cps = []
        for idx, frac in enumerate((0.25, 0.50, 0.75)):
            target_d = frac * total_len
            # Find closest index
            best_i = min(range(len(dists)), key=lambda i: abs(dists[i] - target_d))
            # Tangent averaged over +/- 150m window along shape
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
            cps.append({
                "idx": idx,
                "frac": frac,
                "lat": pts[best_i][1],
                "lon": pts[best_i][2],
                "tx": tx / norm,
                "ty": ty / norm,
                "m_lon": m_lon,
                "route_km": round(total_len / 1000.0, 1),
            })
        if len(cps) == 3:
            checkpoints[gid] = cps
    return checkpoints


def process_day(args: tuple[str, str, str, dict[str, str], dict[str, list[dict]], int]) -> str:
    """Extract directional checkpoint crossings for one UTC date."""
    day_str, archive_str, cache_str, rid_to_gid, checkpoints, stride = args
    cache_file = Path(cache_str) / f"{day_str}.json"
    if cache_file.exists():
        return day_str

    day_dir = Path(archive_str) / "vehicle_positions" / f"ingest_date={day_str}"
    files = sorted(day_dir.glob("hour=*/*.parquet"))
    if stride > 1:
        files = files[::stride]

    target_rids = set(rid_to_gid.keys())
    # Group deduplicated fixes per trip: (gid, trip_id, vehicle_id, start_date, start_time) -> {ts: (lat, lon)}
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

    # crossings[gid][cp_idx][dir_key] -> list of [t_cross_sec, vehicle_id, trip_id]
    crossings: dict[str, list[dict[str, list]]] = {
        gid: [{"1": [], "-1": []} for _ in range(3)]
        for gid in checkpoints
    }

    for (gid, tid, vid, sd, st), pts_map in trips.items():
        cps = checkpoints.get(gid)
        if not cps or len(pts_map) < 3:
            continue
        pts = sorted(pts_map.items())
        seen_cp_dir = set()

        for i in range(len(pts) - 1):
            t1, (y1, x1) = pts[i]
            t2, (y2, x2) = pts[i + 1]
            dt = t2 - t1
            if dt < 5 or dt > 180:
                continue

            for cp in cps:
                # Fast bounding check (~1.2 km) before projection
                if abs(y1 - cp["lat"]) > 0.012 and abs(y2 - cp["lat"]) > 0.012:
                    continue
                if abs(x1 - cp["lon"]) > 0.018 and abs(x2 - cp["lon"]) > 0.018:
                    continue

                dy1 = (y1 - cp["lat"]) * M_PER_DEG_LAT
                dx1 = (x1 - cp["lon"]) * cp["m_lon"]
                dy2 = (y2 - cp["lat"]) * M_PER_DEG_LAT
                dx2 = (x2 - cp["lon"]) * cp["m_lon"]

                a1 = dx1 * cp["tx"] + dy1 * cp["ty"]
                a2 = dx2 * cp["tx"] + dy2 * cp["ty"]

                if a1 == a2:
                    continue
                if (a1 <= 0.0 < a2) or (a1 >= 0.0 > a2):
                    # Interpolate crossing point
                    frac = (0.0 - a1) / (a2 - a1)
                    cx_m = dx1 + frac * (dx2 - dx1)
                    cy_m = dy1 + frac * (dy2 - dy1)
                    # Lateral distance from checkpoint centre
                    perp = abs(cx_m * cp["ty"] - cy_m * cp["tx"])
                    if perp > 240.0:
                        continue
                    direction = "1" if a2 > a1 else "-1"
                    key = (cp["idx"], direction)
                    if key in seen_cp_dir:
                        continue
                    seen_cp_dir.add(key)
                    t_cross = int(round(t1 + frac * dt))
                    crossings[gid][cp["idx"]][direction].append([t_cross, vid, tid])

    # Sort and deduplicate same vehicle crossing within 300s on same (gid, cp, dir)
    cleaned: dict[str, list[dict[str, list]]] = {}
    for gid, cp_list in crossings.items():
        cleaned[gid] = []
        for dmap in cp_list:
            out_dmap = {}
            for dkey, rows in dmap.items():
                rows.sort(key=lambda r: r[0])
                last_by_veh: dict[str, int] = {}
                deduped = []
                for t_c, vid, tid in rows:
                    prev_t = last_by_veh.get(vid)
                    if prev_t is not None and t_c - prev_t < 300:
                        continue
                    last_by_veh[vid] = t_c
                    deduped.append([t_c, vid, tid])
                out_dmap[dkey] = deduped
            cleaned[gid].append(out_dmap)

    payload = {
        "date": day_str,
        "dow": date.fromisoformat(day_str).strftime("%a"),
        "is_weekday": date.fromisoformat(day_str).weekday() < 5,
        "crossings": cleaned,
    }
    cache_file.write_text(json.dumps(payload))
    return day_str


def compute_headway_stats(headways_min: list[float], ref_median: float | None = None) -> dict:
    if not headways_min:
        return {"n": 0}
    med = ref_median if ref_median is not None else statistics.median(headways_min)
    mean = sum(headways_min) / len(headways_min)
    # TfL Excess Waiting Time: EWT = sum(h^2)/(2*sum(h)) - mean/2
    actual_wait = sum(h * h for h in headways_min) / (2.0 * sum(headways_min))
    even_wait = mean / 2.0
    ewt = max(0.0, actual_wait - even_wait)
    n = len(headways_min)
    bunch_2m = sum(1 for h in headways_min if h <= 2.0) / n * 100.0
    bunch_rel = sum(1 for h in headways_min if h <= 0.25 * med) / n * 100.0
    big_gap = sum(1 for h in headways_min if h >= 2.0 * med) / n * 100.0
    p90 = sorted(headways_min)[min(n - 1, int(0.90 * n))]
    return {
        "n": n,
        "median_min": round(med, 1),
        "mean_min": round(mean, 1),
        "p90_min": round(p90, 1),
        "bunch_2m_pct": round(bunch_2m, 1),
        "bunch_rel_pct": round(bunch_rel, 1),
        "big_gap_pct": round(big_gap, 1),
        "ewt_min": round(ewt, 2),
        "actual_wait_min": round(actual_wait, 2),
    }


def find_convoys(events: list[tuple[int, str, str]], window_sec: int = 180) -> list[dict]:
    """Find maximal clusters of >=3 distinct vehicles crossing within window_sec."""
    convoys = []
    n = len(events)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and events[j + 1][0] - events[i][0] <= window_sec:
            j += 1
        size = j - i + 1
        if size >= 3:
            span_sec = events[j][0] - events[i][0]
            gap_before_min = round((events[i][0] - events[i - 1][0]) / 60.0, 1) if i > 0 else None
            # Only record gap if same service day (< 90 min)
            if gap_before_min is not None and gap_before_min > 90.0:
                gap_before_min = None
            convoys.append({
                "size": size,
                "start_ts": events[i][0],
                "span_sec": span_sec,
                "gap_before_min": gap_before_min,
                "vehicles": [e[1] for e in events[i : j + 1]],
            })
            i = j + 1
        else:
            i += 1
    return convoys


def aggregate(
    cache_dir: Path,
    route_meta: dict[str, dict],
    checkpoints: dict[str, list[dict]],
    output_path: Path,
) -> dict:
    day_files = sorted(cache_dir.glob("*.json"))

    # First pass: inspect checkpoint quality (self-crossing loop rate & directional balance)
    cp_self_cross_both: dict[tuple[str, int], int] = Counter()
    cp_self_cross_tot: dict[tuple[str, int], int] = Counter()
    cp_dir_counts: dict[tuple[str, int, str], int] = Counter()

    day_payloads = []
    for f in day_files:
        d = json.loads(f.read_text())
        if d["date"] in EXCLUDED_DATES or not d["is_weekday"]:
            continue
        day_payloads.append(d)
        for gid, cp_list in d["crossings"].items():
            for cp_idx in range(3):
                t_pos = {x[2] for x in cp_list[cp_idx]["1"]}
                t_neg = {x[2] for x in cp_list[cp_idx]["-1"]}
                cp_self_cross_both[(gid, cp_idx)] += len(t_pos & t_neg)
                cp_self_cross_tot[(gid, cp_idx)] += len(t_pos | t_neg)
                cp_dir_counts[(gid, cp_idx, "1")] += len(cp_list[cp_idx]["1"])
                cp_dir_counts[(gid, cp_idx, "-1")] += len(cp_list[cp_idx]["-1"])

    # Choose the cleanest representative checkpoint per route (prefer 50% if non-loop & balanced)
    valid_cps: dict[str, set[int]] = {}
    primary_cp: dict[str, int] = {}
    for gid in checkpoints:
        clean = []
        for cp_idx in range(3):
            tot = cp_self_cross_tot[(gid, cp_idx)]
            sc_pct = (cp_self_cross_both[(gid, cp_idx)] / tot * 100.0) if tot else 100.0
            n1 = cp_dir_counts[(gid, cp_idx, "1")]
            n2 = cp_dir_counts[(gid, cp_idx, "-1")]
            bal = (min(n1, n2) / max(n1, n2)) if max(n1, n2) > 0 else 0.0
            if sc_pct <= 10.0 and bal >= 0.50:
                clean.append((cp_idx, n1 + n2, sc_pct, bal))
        if not clean:
            # Fallback to lowest self-cross checkpoint
            best_fallback = min(
                range(3),
                key=lambda i: (cp_self_cross_both[(gid, i)] / max(1, cp_self_cross_tot[(gid, i)])),
            )
            valid_cps[gid] = {best_fallback}
            primary_cp[gid] = best_fallback
        else:
            max_n = max(x[1] for x in clean)
            well_covered = [x for x in clean if x[1] >= 0.65 * max_n]
            valid_cps[gid] = {x[0] for x in well_covered}
            # Prefer 1 (50%), then 2 (75%), then 0 (25%)
            for pref in (1, 2, 0):
                if pref in valid_cps[gid]:
                    primary_cp[gid] = pref
                    break

    # Collect weekday daytime (07:00-20:00 Dublin) headways per route, checkpoint (0,1,2), and hour
    route_cp_hw: dict[str, list[list[float]]] = {gid: [[], [], []] for gid in checkpoints}
    route_mid_period: dict[str, dict[str, list[float]]] = {
        gid: {"am": [], "mid": [], "pm": []} for gid in checkpoints
    }
    hourly_mid_hw: dict[int, list[float]] = defaultdict(list)
    hourly_bunch_flags: dict[int, list[int]] = defaultdict(list)  # 1 if <=2min else 0
    operator_hw: dict[str, list[float]] = defaultdict(list)
    operator_rel_bunch: dict[str, list[int]] = defaultdict(list)
    convoys_by_route: dict[str, list[dict]] = defaultdict(list)
    all_convoys: list[dict] = []

    weekdays_used = len(day_payloads)
    for d in day_payloads:
        crossings = d["crossings"]

        for gid, cp_list in crossings.items():
            p_cp = primary_cp[gid]
            for cp_idx in range(3):
                for dkey in ("1", "-1"):
                    rows = cp_list[cp_idx][dkey]
                    # Filter to 07:00 - 20:00 Dublin local time
                    daytime = []
                    for t_c, vid, tid in rows:
                        hr = datetime.fromtimestamp(t_c, DUBLIN).hour
                        if 7 <= hr < 20:
                            daytime.append((t_c, vid, tid, hr))
                    if len(daytime) < 4:
                        continue

                    for k in range(1, len(daytime)):
                        h_min = (daytime[k][0] - daytime[k - 1][0]) / 60.0
                        if h_min <= 0.0 or h_min > 90.0:
                            continue
                        route_cp_hw[gid][cp_idx].append(h_min)
                        if cp_idx == p_cp:
                            hr = daytime[k][3]
                            hourly_mid_hw[hr].append(h_min)
                            hourly_bunch_flags[hr].append(1 if h_min <= 2.0 else 0)
                            if 7 <= hr < 10:
                                route_mid_period[gid]["am"].append(h_min)
                            elif 10 <= hr < 16:
                                route_mid_period[gid]["mid"].append(h_min)
                            elif 16 <= hr < 19:
                                route_mid_period[gid]["pm"].append(h_min)

                    # Find 3+ bus convoys at the route's primary clean checkpoint
                    if cp_idx == p_cp:
                        ev = [(x[0], x[1], x[2]) for x in daytime]
                        for cv in find_convoys(ev, window_sec=180):
                            dt_local = datetime.fromtimestamp(cv["start_ts"], DUBLIN)
                            cv_rec = {
                                **cv,
                                "gid": gid,
                                "short_name": route_meta[gid]["short_name"],
                                "long_name": route_meta[gid]["long_name"],
                                "agency_id": route_meta[gid]["agency_id"],
                                "direction": dkey,
                                "checkpoint_pct": (p_cp + 1) * 25,
                                "local_time": dt_local.strftime("%a %d %b %H:%M"),
                            }
                            convoys_by_route[gid].append(cv_rec)
                            all_convoys.append(cv_rec)

    routes_out = []
    # Aggregate 25% -> 50% -> 75% bunching progression ONLY for routes where all 3 checkpoints are clean
    prog_buckets = [[], [], []]
    prog_2m = [[], [], []]
    prog_ewt = [[], [], []]

    for gid, cps_hw in route_cp_hw.items():
        p_cp = primary_cp[gid]
        mid_hw = cps_hw[p_cp]
        if len(mid_hw) < 120:
            continue
        mid_stats = compute_headway_stats(mid_hw)
        # Focus on frequent routes (median headway <= 30 min)
        if mid_stats["median_min"] > 30.0:
            continue

        early_stats = compute_headway_stats(cps_hw[0], ref_median=mid_stats["median_min"])
        late_stats = compute_headway_stats(cps_hw[2], ref_median=mid_stats["median_min"])
        am_stats = compute_headway_stats(route_mid_period[gid]["am"], ref_median=mid_stats["median_min"])
        off_stats = compute_headway_stats(route_mid_period[gid]["mid"], ref_median=mid_stats["median_min"])
        pm_stats = compute_headway_stats(route_mid_period[gid]["pm"], ref_median=mid_stats["median_min"])

        meta = route_meta[gid]
        cvs = convoys_by_route.get(gid, [])
        cv3 = len(cvs)
        cv4 = sum(1 for c in cvs if c["size"] >= 4)

        op_key = meta["agency_id"]
        med_ref = mid_stats["median_min"]
        operator_hw[op_key].extend(mid_hw)
        operator_rel_bunch[op_key].extend(1 if h <= 0.25 * med_ref else 0 for h in mid_hw)

        if valid_cps[gid] == {0, 1, 2} and early_stats["n"] >= 80 and late_stats["n"] >= 80:
            prog_buckets[0].append(early_stats["bunch_rel_pct"])
            prog_buckets[1].append(mid_stats["bunch_rel_pct"])
            prog_buckets[2].append(late_stats["bunch_rel_pct"])
            prog_2m[0].append(early_stats["bunch_2m_pct"])
            prog_2m[1].append(mid_stats["bunch_2m_pct"])
            prog_2m[2].append(late_stats["bunch_2m_pct"])
            prog_ewt[0].append(early_stats["ewt_min"])
            prog_ewt[1].append(mid_stats["ewt_min"])
            prog_ewt[2].append(late_stats["ewt_min"])

        routes_out.append({
            "gtfs_route_id": gid,
            "short_name": meta["short_name"],
            "long_name": meta["long_name"],
            "agency_id": meta["agency_id"],
            "agency_name": meta["agency_name"],
            "route_km": checkpoints[gid][1]["route_km"],
            "primary_cp_pct": (p_cp + 1) * 25,
            "mid": mid_stats,
            "early": early_stats,
            "late": late_stats,
            "am": am_stats,
            "offpeak": off_stats,
            "pm": pm_stats,
            "convoys_3plus": cv3,
            "convoys_4plus": cv4,
            "convoys_per_weekday": round(cv3 / max(1, weekdays_used), 2),
        })

    # Rank by relative bunching % (primary) and EWT
    routes_out.sort(key=lambda r: (-r["mid"]["bunch_rel_pct"], -r["mid"]["ewt_min"]))

    # Hourly summary across all frequent routes
    hourly_out = []
    for hr in range(7, 20):
        flags = hourly_bunch_flags.get(hr, [])
        hws = hourly_mid_hw.get(hr, [])
        if not flags:
            continue
        hourly_out.append({
            "hour": hr,
            "n": len(flags),
            "bunch_2m_pct": round(sum(flags) / len(flags) * 100.0, 1),
            "median_hw_min": round(statistics.median(hws), 1),
        })

    # Operator comparison summary (Dublin Bus vs Go-Ahead Dublin vs Cork 220)
    op_summary = {}
    op_names = {"1": "Dublin Bus", "3": "Go-Ahead Dublin", "2": "Bus Éireann (Cork 220)"}
    for op_key, hws in operator_hw.items():
        if not hws:
            continue
        st = compute_headway_stats(hws)
        rel_flags = operator_rel_bunch[op_key]
        op_routes = [r for r in routes_out if r["agency_id"] == op_key]
        op_summary[op_key] = {
            "name": op_names.get(op_key, op_key),
            "routes": len(op_routes),
            "headways": len(hws),
            "median_hw_min": st["median_min"],
            "bunch_2m_pct": st["bunch_2m_pct"],
            "bunch_rel_pct": round(sum(rel_flags) / len(rel_flags) * 100.0, 1),
            "avg_route_ewt_min": round(statistics.mean(r["mid"]["ewt_min"] for r in op_routes), 2),
            "convoys_3plus": sum(r["convoys_3plus"] for r in op_routes),
        }

    # Route progression 25% -> 50% -> 75%
    progression = {
        "routes_included": len(prog_buckets[0]),
        "checkpoints": [
            {
                "label": lbl,
                "avg_bunch_rel_pct": round(statistics.mean(prog_buckets[i]), 1),
                "avg_bunch_2m_pct": round(statistics.mean(prog_2m[i]), 1),
                "avg_ewt_min": round(statistics.mean(prog_ewt[i]), 2),
            }
            for i, lbl in enumerate(("25% along route", "50% (Mid-route)", "75% (Near end)"))
        ],
    }

    # Biggest individual convoy events (filter to routes included in routes_out)
    valid_gids = {r["gtfs_route_id"] for r in routes_out}
    top_convoys = [c for c in all_convoys if c["gid"] in valid_gids]
    top_convoys.sort(key=lambda c: (-c["size"], -(c["gap_before_min"] or 0), c["span_sec"]))

    result = {
        "meta": {
            "weekdays_analysed": weekdays_used,
            "excluded_dates": sorted(EXCLUDED_DATES),
            "routes_analysed": len(routes_out),
            "total_mid_headways": sum(r["mid"]["n"] for r in routes_out),
            "total_convoys_3plus": sum(r["convoys_3plus"] for r in routes_out),
            "total_convoys_4plus": sum(r["convoys_4plus"] for r in routes_out),
        },
        "operator_summary": op_summary,
        "progression": progression,
        "hourly": hourly_out,
        "routes": routes_out,
        "top_convoys": top_convoys[:25],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path} ({len(routes_out)} frequent routes, {result['meta']['total_mid_headways']:,} mid-route headways, {result['meta']['total_convoys_3plus']:,} 3+ bus convoys)")

    print("\n=== Operator Summary (Frequent Routes, Weekdays 07:00-20:00) ===")
    for op in op_summary.values():
        print(
            f"  {op['name']:<24} | {op['routes']:>2} rts | med={op['median_hw_min']:>4}m | "
            f"<2m={op['bunch_2m_pct']:>4}% | rel_bunch={op['bunch_rel_pct']:>4}% | "
            f"avg_EWT={op['avg_route_ewt_min']:>4}m | 3+convoys={op['convoys_3plus']}"
        )

    print("\n=== Bunching Growth Along Route (25% -> 50% -> 75%) ===")
    for cp in progression["checkpoints"]:
        print(f"  {cp['label']:<18}: rel_bunch={cp['avg_bunch_rel_pct']}%, <2m={cp['avg_bunch_2m_pct']}%, EWT={cp['avg_ewt_min']} min")

    print("\n=== Top 15 Worst Bunching Routes (by relative bunching % at mid-route) ===")
    for i, r in enumerate(routes_out[:15], 1):
        m = r["mid"]
        print(
            f"  {i:>2}. [{r['agency_id']}] {r['short_name']:<4} {r['long_name'][:28]:<28} | "
            f"med={m['median_min']:>4}m | rel={m['bunch_rel_pct']:>4}% | <2m={m['bunch_2m_pct']:>4}% | "
            f"gap>2x={m['big_gap_pct']:>4}% | EWT=+{m['ewt_min']:>4}m | 3+cv={r['convoys_3plus']}"
        )

    print("\n=== Top 10 Most Even / Reliable Frequent Routes ===")
    for i, r in enumerate(sorted(routes_out, key=lambda x: (x["mid"]["bunch_rel_pct"], x["mid"]["ewt_min"]))[:10], 1):
        m = r["mid"]
        print(
            f"  {i:>2}. [{r['agency_id']}] {r['short_name']:<4} {r['long_name'][:28]:<28} | "
            f"med={m['median_min']:>4}m | rel={m['bunch_rel_pct']:>4}% | <2m={m['bunch_2m_pct']:>4}% | "
            f"EWT=+{m['ewt_min']:>4}m | 3+cv={r['convoys_3plus']}"
        )

    print("\n=== Wildest Observed 'Bus Train' Convoys (within <= 3 min, same direction) ===")
    for c in top_convoys[:10]:
        print(
            f"  {c['size']}x Route {c['short_name']:<4} ({c['local_time']}) — "
            f"{c['size']} buses in {c['span_sec']}s (after {c['gap_before_min']} min gap) | vehs={c['vehicles']}"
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
    parser.add_argument("--cache", type=Path, default=Path("data/historical-audit/bunching-daily"))
    parser.add_argument("--output", type=Path, default=Path("data/historical-audit/bunching.json"))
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

    checkpoints = load_route_checkpoints(args.gtfs, target_gids)
    # Keep only routes that got valid 3-point checkpoints
    rid_to_gid = {rid: gid for rid, gid in rid_to_gid.items() if gid in checkpoints}
    print(f"Built 3-point directional checkpoints for {len(checkpoints)} routes ({len(rid_to_gid)} 2025 route_ids).")

    args.cache.mkdir(parents=True, exist_ok=True)
    day_dirs = sorted((args.archive / "vehicle_positions").glob("ingest_date=*"))
    days = [p.name.split("=", 1)[1] for p in day_dirs if p.name.split("=", 1)[1] not in EXCLUDED_DATES]

    jobs = [(day, str(args.archive), str(args.cache), rid_to_gid, checkpoints, args.stride) for day in days]
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(process_day, job): job[0] for job in jobs}
        for fut in as_completed(futs):
            day = fut.result()
            done += 1
            print(f"[{done:>2}/{len(days)}] Processed {day}", flush=True)

    aggregate(args.cache, route_meta, checkpoints, args.output)


if __name__ == "__main__":
    main()
