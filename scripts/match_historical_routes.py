"""Geometrically match Oct 2025 NTA vehicle-position route IDs to local GTFS routes.

Uses the local NTA GTFS Realtime static snapshot (shapes.txt + routes.txt) to
identify physical route short names, long names, and operators for the 1,026
versioned route_ids in data/historical-audit/vehicle_positions/, and stitches
together rotating weekly feed prefixes into unified physical routes.

Run with:
    uv run --with pyarrow python scripts/match_historical_routes.py
"""
from __future__ import annotations

import argparse
import csv
import glob
import io
import json
import math
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.parquet as pq


# Inferred operator mapping from Oct 2025 GTFS publish prefixes to NTA agency_id
PREFIX_TO_AGENCY = {
    "4903": "1",     # Dublin Bus (28-29 Sep)
    "4921": "1",     # Dublin Bus (29 Sep - 6 Oct)
    "4961": "1",     # Dublin Bus (6 - 20 Oct)
    "5029": "1",     # Dublin Bus (19 - 27 Oct)
    "4947": "2",     # Bus Eireann (28 Sep - 6 Oct)
    "4969": "2",     # Bus Eireann (6 - 27 Oct)
    "4757": "3",     # Go-Ahead Ireland Dublin (28 Sep - 13 Oct)
    "4968": "3",     # Go-Ahead Ireland Dublin (13 - 20 Oct)
    "4998": "3",     # Go-Ahead Ireland Dublin (19 - 27 Oct)
    "4820": "03C",   # Go-Ahead Ireland Commuter (28 Sep - 27 Oct)
    "4772": "WFRD",  # Bus Eireann Waterford (28 Sep - 22 Oct)
    "5049": "WFRD",  # Bus Eireann Waterford (22 - 27 Oct)
}

# ~150 m grid at Irish latitudes (~53.3 N)
LAT_STEP = 0.00135
LON_STEP = 0.00225


def cell_of(lat: float, lon: float) -> tuple[int, int]:
    return (int(round(lat / LAT_STEP)), int(round(lon / LON_STEP)))


def dilate(cells: set[tuple[int, int]], radius: int = 1) -> set[tuple[int, int]]:
    out = set()
    rng = range(-radius, radius + 1)
    for cy, cx in cells:
        for dy in rng:
            for dx in rng:
                out.add((cy + dy, cx + dx))
    return out


def load_gtfs_route_cells(gtfs_zip: Path) -> tuple[dict[str, str], dict[str, dict]]:
    """Return (agencies, routes_by_id) where each route includes 150m grid cells."""
    agencies: dict[str, str] = {}
    routes: dict[str, dict] = {}
    route_to_shapes: dict[str, set[str]] = defaultdict(set)
    shape_to_routes: dict[str, set[str]] = defaultdict(set)

    with zipfile.ZipFile(gtfs_zip) as zf:
        with zf.open("agency.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                agencies[row["agency_id"]] = row["agency_name"]

        with zf.open("routes.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                if row.get("route_type") != "3":
                    continue  # buses only
                rid = row["route_id"]
                routes[rid] = {
                    "gtfs_route_id": rid,
                    "agency_id": row["agency_id"],
                    "agency_name": agencies.get(row["agency_id"], row["agency_id"]),
                    "short_name": row["route_short_name"],
                    "long_name": row["route_long_name"],
                    "cells": set(),
                }

        with zf.open("trips.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                rid = row["route_id"]
                sid = row.get("shape_id")
                if rid in routes and sid:
                    route_to_shapes[rid].add(sid)
                    shape_to_routes[sid].add(rid)

        with zf.open("shapes.txt") as fp:
            for row in csv.DictReader(io.TextIOWrapper(fp, encoding="utf-8-sig")):
                sid = row["shape_id"]
                rids = shape_to_routes.get(sid)
                if not rids:
                    continue
                c = cell_of(float(row["shape_pt_lat"]), float(row["shape_pt_lon"]))
                for rid in rids:
                    routes[rid]["cells"].add(c)

    for info in routes.values():
        info["dilated"] = dilate(info["cells"], radius=1)
        if info["cells"]:
            ys = [c[0] for c in info["cells"]]
            xs = [c[1] for c in info["cells"]]
            info["bbox"] = (min(ys), max(ys), min(xs), max(xs))
        else:
            info["bbox"] = None
    return agencies, routes


def sample_historical_cells(
    archive_dir: Path, stride: int = 8
) -> tuple[dict[str, Counter], Counter, dict[str, set[str]]]:
    """Scan sampled Parquet snapshots and collect 150m grid-cell counts per 2025 route_id."""
    vp_dir = archive_dir / "vehicle_positions"
    route_cells: dict[str, Counter] = defaultdict(Counter)
    route_obs = Counter()
    route_days: dict[str, set[str]] = defaultdict(set)

    day_dirs = sorted(vp_dir.glob("ingest_date=*"))
    total_files_read = 0
    for day_dir in day_dirs:
        day = day_dir.name.split("=", 1)[1]
        files = sorted(day_dir.glob("hour=*/*.parquet"))
        sampled = files[::stride]
        for path in sampled:
            total_files_read += 1
            table = pq.read_table(
                path,
                columns=["route_id", "lat", "lon", "recorded_at", "timestamp"],
            )
            # Keep valid Irish coordinates and reasonably fresh positions (<= 180s)
            lat = table["lat"]
            lon = table["lon"]
            age_ns = pc.cast(pc.subtract(table["recorded_at"], table["timestamp"]), "int64")
            mask = pc.and_(
                pc.and_(pc.greater(lat, 51.0), pc.less(lat, 55.6)),
                pc.and_(
                    pc.and_(pc.greater(lon, -10.8), pc.less(lon, -5.3)),
                    pc.and_(pc.greater_equal(age_ns, -10_000_000_000), pc.less_equal(age_ns, 180_000_000_000)),
                ),
            )
            filtered = table.filter(mask)
            rids = filtered["route_id"].to_pylist()
            lats = filtered["lat"].to_pylist()
            lons = filtered["lon"].to_pylist()
            for rid, y, x in zip(rids, lats, lons):
                if not rid:
                    continue
                route_cells[rid][cell_of(y, x)] += 1
                route_obs[rid] += 1
                route_days[rid].add(day)

    print(f"Sampled {total_files_read:,} Parquet snapshots across {len(day_dirs)} days; found {len(route_cells):,} route_ids.")
    return route_cells, route_obs, route_days


def bidirectional_score(
    obs_cells: set[tuple[int, int]],
    obs_dilated: set[tuple[int, int]],
    gtfs_cells: set[tuple[int, int]],
    gtfs_dilated: set[tuple[int, int]],
) -> tuple[float, float, float]:
    """Return (f1, precision_obs_on_gtfs, recall_gtfs_on_obs)."""
    if not obs_cells or not gtfs_cells:
        return (0.0, 0.0, 0.0)
    prec = sum(1 for c in obs_cells if c in gtfs_dilated) / len(obs_cells)
    rec = sum(1 for c in gtfs_cells if c in obs_dilated) / len(gtfs_cells)
    if prec + rec == 0:
        return (0.0, prec, rec)
    f1 = 2.0 * prec * rec / (prec + rec)
    return (f1, prec, rec)


def bbox_overlap(b1: tuple[int, int, int, int], b2: tuple[int, int, int, int], pad: int = 2) -> bool:
    return not (
        b1[1] + pad < b2[0]
        or b2[1] + pad < b1[0]
        or b1[3] + pad < b2[2]
        or b2[3] + pad < b1[2]
    )


def match_routes(
    archive_dir: Path,
    gtfs_zip: Path,
    output_path: Path,
    stride: int = 8,
) -> dict:
    # Load full-archive row counts per route_id from daily-profile-v1
    total_rows_by_route = Counter()
    for p in sorted((archive_dir / "daily-profile-v1").glob("*.json")):
        d = json.loads(p.read_text())
        total_rows_by_route.update(d["routes"])

    agencies, gtfs_routes = load_gtfs_route_cells(gtfs_zip)
    gtfs_by_agency: dict[str, list[dict]] = defaultdict(list)
    for info in gtfs_routes.values():
        if info["cells"]:
            gtfs_by_agency[info["agency_id"]].append(info)

    route_cells, route_obs, route_days = sample_historical_cells(archive_dir, stride=stride)

    matches = {}
    confidence_counts = Counter()
    confidence_rows = Counter()
    by_agency_stats = defaultdict(lambda: Counter())

    for rid, total_rows in total_rows_by_route.most_common():
        pref = rid.split("_")[0] if "_" in rid else rid
        agency_id = PREFIX_TO_AGENCY.get(pref)
        cell_counts = route_cells.get(rid, Counter())
        # Filter single-hit noise only if we have plenty of samples
        min_hits = 2 if sum(cell_counts.values()) >= 80 else 1
        obs_cells = {c for c, n in cell_counts.items() if n >= min_hits}
        if not obs_cells and cell_counts:
            obs_cells = set(cell_counts.keys())

        if not obs_cells or not agency_id:
            matches[rid] = {
                "route_id_2025": rid,
                "prefix": pref,
                "agency_id": agency_id,
                "agency_name": agencies.get(agency_id, "Unknown"),
                "total_rows": total_rows,
                "sampled_obs": route_obs.get(rid, 0),
                "active_days": len(route_days.get(rid, set())),
                "obs_cells": len(obs_cells),
                "confidence": "unmatched",
                "matched_short_name": None,
                "matched_long_name": None,
                "matched_gtfs_route_id": None,
                "f1": 0.0,
                "precision": 0.0,
                "recall": 0.0,
                "runner_up": None,
            }
            confidence_counts["unmatched"] += 1
            confidence_rows["unmatched"] += total_rows
            continue

        obs_dilated = dilate(obs_cells, radius=1)
        ys = [c[0] for c in obs_cells]
        xs = [c[1] for c in obs_cells]
        obs_bbox = (min(ys), max(ys), min(xs), max(xs))

        scored = []
        for cand in gtfs_by_agency.get(agency_id, []):
            if not bbox_overlap(obs_bbox, cand["bbox"]):
                continue
            f1, prec, rec = bidirectional_score(obs_cells, obs_dilated, cand["cells"], cand["dilated"])
            if f1 > 0:
                scored.append((f1, prec, rec, cand))

        scored.sort(key=lambda item: (-item[0], -item[1], item[3]["short_name"]))
        best = scored[0] if scored else None
        second = scored[1] if len(scored) > 1 else None

        if best is None:
            conf = "unmatched"
        else:
            f1, prec, rec, cand = best
            margin = f1 - (second[0] if second else 0.0)
            if (f1 >= 0.80 and margin >= 0.03) or f1 >= 0.90:
                conf = "high"
            elif f1 >= 0.60 or (prec >= 0.90 and rec >= 0.45):
                conf = "medium"
            else:
                conf = "low"

        confidence_counts[conf] += 1
        confidence_rows[conf] += total_rows
        by_agency_stats[agency_id][conf] += 1

        matches[rid] = {
            "route_id_2025": rid,
            "prefix": pref,
            "agency_id": agency_id,
            "agency_name": agencies.get(agency_id, agency_id),
            "total_rows": total_rows,
            "sampled_obs": route_obs.get(rid, 0),
            "active_days": len(route_days.get(rid, set())),
            "obs_cells": len(obs_cells),
            "confidence": conf,
            "matched_short_name": best[3]["short_name"] if best else None,
            "matched_long_name": best[3]["long_name"] if best else None,
            "matched_gtfs_route_id": best[3]["gtfs_route_id"] if best else None,
            "f1": round(best[0], 4) if best else 0.0,
            "precision": round(best[1], 4) if best else 0.0,
            "recall": round(best[2], 4) if best else 0.0,
            "runner_up": (
                {
                    "short_name": second[3]["short_name"],
                    "long_name": second[3]["long_name"],
                    "f1": round(second[0], 4),
                }
                if second
                else None
            ),
        }

    # Aggregate stitched physical routes (high + medium confidence matches)
    stitched: dict[str, dict] = {}
    for rid, info in matches.items():
        if info["confidence"] in ("high", "medium") and info["matched_gtfs_route_id"]:
            key = info["matched_gtfs_route_id"]
            entry = stitched.setdefault(
                key,
                {
                    "gtfs_route_id": key,
                    "agency_id": info["agency_id"],
                    "agency_name": info["agency_name"],
                    "short_name": info["matched_short_name"],
                    "long_name": info["matched_long_name"],
                    "total_rows": 0,
                    "route_ids_2025": [],
                    "prefixes": [],
                    "min_f1": 1.0,
                    "max_f1": 0.0,
                },
            )
            entry["total_rows"] += info["total_rows"]
            entry["route_ids_2025"].append(rid)
            if info["prefix"] not in entry["prefixes"]:
                entry["prefixes"].append(info["prefix"])
            entry["min_f1"] = min(entry["min_f1"], info["f1"])
            entry["max_f1"] = max(entry["max_f1"], info["f1"])

    stitched_list = sorted(stitched.values(), key=lambda x: -x["total_rows"])
    total_archive_rows = sum(total_rows_by_route.values())

    result = {
        "meta": {
            "gtfs_source": str(gtfs_zip),
            "archive_dir": str(archive_dir),
            "snapshot_stride": stride,
            "total_route_ids_2025": len(matches),
            "total_rows_with_route_id": total_archive_rows,
            "confidence_route_counts": dict(confidence_counts),
            "confidence_row_counts": dict(confidence_rows),
            "confidence_row_shares": {
                k: round(v / total_archive_rows, 4) for k, v in confidence_rows.items()
            },
            "stitched_physical_routes": len(stitched_list),
            "by_agency": {k: dict(v) for k, v in by_agency_stats.items()},
        },
        "stitched_routes": stitched_list,
        "route_id_matches": matches,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {output_path}")
    print("Confidence by route_id count:", dict(confidence_counts))
    print("Confidence by row share:", result["meta"]["confidence_row_shares"])
    print(f"Stitched physical routes (high+medium): {len(stitched_list)}")
    print("\nTop 20 stitched routes by total 4-week observations:")
    for i, r in enumerate(stitched_list[:20], 1):
        print(
            f"  {i:>2}. [{r['agency_id']:>4}] {r['short_name']:<6} "
            f"{r['long_name'][:36]:<36} | {r['total_rows']:>9,} rows | "
            f"{len(r['route_ids_2025'])} ids | F1={r['min_f1']:.2f}-{r['max_f1']:.2f}"
        )

    low_or_unmatched = [
        m for m in matches.values() if m["confidence"] in ("low", "unmatched")
    ]
    low_or_unmatched.sort(key=lambda x: -x["total_rows"])
    print(f"\nTop 15 low/unmatched route_ids (likely BusConnects changes or renamed routes):")
    for m in low_or_unmatched[:15]:
        print(
            f"  [{m['agency_id']}] {m['route_id_2025']:<12} | {m['total_rows']:>8,} rows | "
            f"best={m['matched_short_name']} ({m['matched_long_name']}) F1={m['f1']:.2f} "
            f"(P={m['precision']:.2f}, R={m['recall']:.2f})"
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        default=Path("data/historical-audit"),
    )
    parser.add_argument(
        "--gtfs",
        type=Path,
        default=Path(
            "data/timetables/realtime-operators/9690f1d4125596dbd95b8d21e355f0470d8463f86f775f9b64854bc182d0dc1d/feed.zip"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/historical-audit/route-matches.json"),
    )
    parser.add_argument("--stride", type=int, default=8)
    args = parser.parse_args()
    match_routes(args.archive, args.gtfs, args.output, stride=args.stride)
