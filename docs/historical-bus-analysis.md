# October 2025 Historical Bus Archive — Goals, Completed Analyses & Backlog

Reference guide for cross-thread context on the historical NTA GTFS-Realtime archive collected in autumn 2025 (`s3://irish-rail-data-prod/gtfs_rt/vehicle_positions/`, mirrored locally under `data/historical-audit/vehicle_positions/`).

## Dataset Summary & Key Gotchas

- **Coverage:** `2025-09-28 20:03 IST` to `2025-10-27 13:26 GMT` (28.7 days, 81,874 Parquet snapshots, 61,040,570 rows, 3.13 GB, 30 s median cadence; longest collector gap 9 min 21 s).
- **100% bus, zero trains/Luas:** Despite the S3 bucket name, NTA’s GTFS-R `Vehicles` endpoint publishes bus positions only across 5 operators: **Dublin Bus** (52.3%), **Bus Éireann** (36.0%), **Go-Ahead Dublin** (9.6%), **Go-Ahead Commuter** (1.5%), and **Bus Éireann Waterford** (0.7%).
- **Rotating feed prefixes:** The 1,026 distinct `route_id`s collapse to ~383 physical routes across 12 weekly/bi-weekly schedule prefixes (`4903/4921/4961/5029` Dublin Bus, `4947/4969` Bus Éireann, `4757/4968/4998` Go-Ahead Dublin, `4820` Go-Ahead Commuter, `4772/5049` Waterford).
- **Populated vs. null columns:** Coordinates, timestamps, `route_id`, `trip_id`, `vehicle_id`, `start_date`, `start_time` are ~100% populated. `speed_mps`, `bearing`, `license_plate`, `current_stop_sequence`, `current_status`, and `congestion_level` are 100% null.
- **Major archive events & anomalies (exclude from normal baselines):**
  - **Tue `2025-10-14` (`10:12–16:35`):** 6-hour near-100% Dublin Bus telemetry blackout (one lone survivor bus: `L25 #2122`), followed by an **8-day 10× Null Island `(0,0)` regression** (`22.5%–24.7%` of Dublin Bus pings from `14 Oct 16:35` until patched midday `Wed 22 Oct`, returning to `~2.4%`).
  - **Sun `2025-10-19`:** **BusConnects Phase 7 (F-Spine)** went live (`4961` → `5029`), retiring 10 legacy routes and launching `F1`, `F2`, `F3`, `23`, `24`, `80`, `82`, and `L89`.
  - **Sun `2025-10-26`:** **Dublin Marathon Sunday** (`−46.2%` city-core buses at `09:30`), Bank Holiday weekend, and **DST clocks-back** (`+7,200 s` future-timestamp bug + `00:00–01:00 UTC` frozen rows).

---

## Completed Analyses

All offline HTML reports are linked from `data/historical-audit/index.html` (rebuild with `python3 scripts/build_historical_index.py`).

| # | Goal / Analysis | Status | Scripts | Outputs (`data/historical-audit/`) | Headline Findings |
| :-: | :--- | :---: | :--- | :--- | :--- |
| **0** | **Archive Profile & Coverage** | Done | `scripts/analyse_historical.py` | `profile.json`, `report.html` | 61.04M rows, 81,874 snapshots, hourly/daily cadence, position freshness (83.6% ≤60 s, 12.0% >2 min). |
| **1** | **Route-ID Geometric Matcher** | Done | `scripts/match_historical_routes.py` | `route-matches.json` | Matched 96.2% of rows (89.9% high-conf F1 ≥0.80) into 349 stitched physical routes via local GTFS shapes; detected the 19 Oct F-Spine launch. |
| **2** | **Dublin Bus Speed & Congestion Map** | Done | `scripts/analyse_dublin_speed.py`, `scripts/render_dublin_speed.py` | `dublin-speed.json`, `dublin-speed-map.html` | 13.6M active segments across 2,908 cells. Inner city hits 6.5 km/h at 17:00 (O’Connell Bridge 3.5 km/h); Tue–Thu hybrid crunch (Tue 17:00 = 5.5 km/h); Rathmines uniquely worse in AM (5.5 km/h); slowest routes `11` & `S2` (6.5 km/h). |
| **3** | **Bus Bunching (“3 Buses at Once”)** | Done | `scripts/analyse_bunching.py`, `scripts/render_bunching.py` | `bunching.json`, `bunching-report.html` | 61,433 directional headways, 181 3+ bus convoys. `E1` leads (18.3% rel, 65 convoys, incl. 5-bus N11 train); `S2` had 3 buses in 91 s after a 52.3m gap; bunching peaks 1h after traffic (09:00/18:00); route length drives bunching more than operator. |
| **4** | **Special-Day Replays (26 Oct & 14 Oct)** | Done | `scripts/analyse_special_days.py`, `scripts/render_special_days.py` | `special-days.json`, `special-days-report.html` | Marathon course closures & cyan diversion corridors (`N2 −85%`, `73 −83%`), DST overnight glitch, and 5-min dissection of the 14 Oct Dublin Bus blackout (15-min cache TTL, failed 14:15 restart, lone survivor `L25 #2122`). |
| **5** | **Commuter Buffer Time (p50 vs. p90)** | Done | `scripts/analyse_buffer_time.py`, `scripts/render_buffer_time.py` | `buffer-time.json`, `buffer-time-report.html` | 96,916 matched 10%→90% journeys across 60 routes. Worst commutes: Tue AM (`1.60×` p90) & Thu PM (`1.62×`). Orbitals (`S4`, `S8`, `L54`, `N2`) far more volatile than QBC spines (`C1`, `C2`, `39A`, `E2`); `15B` tops AM buffer (`+41.9%`). |
| **6** | **“Ghost Bus” & RTPI Health Audit** | Done | `scripts/analyse_ghost_buses.py`, `scripts/render_ghost_buses.py` | `ghost-buses.json`, `ghost-buses-report.html` | Go-Ahead leads (92–96% fresh, <0.8% ghost trips); 4,309 pure Null Island trips exclusively on Dublin Bus; Navan `NV2 #1137` froze 12.3h & 11.1h; Mach 17.5 Newry→Limerick teleport (`#6815`); +2h DST time-travellers; overnight stale rate triples (30% at 00:00). |
| **7** | **Fleet Utilisation, PVR & 24h Pulse** | Done | `scripts/analyse_fleet_pulse.py`, `scripts/render_fleet_pulse.py` | `fleet-pulse.json`, `fleet-pulse-report.html` | 2,187 monthly vehicles, 1,492 weekday PVR at 08:30, 343 peak-only buses off at midday, 37% of 17:00 turnarounds squeezed <8m (Go-Ahead 13m vs. BÉ 9m / Waterford 7m), 24h overnight backbone (`39A`, `15`, `N4`, `41`, `E1`, `109A`, `220`), & Ironman coaches (`#6878` Route 32 = 17,680 km in 24d). |
| **8** | **Schedule Adherence & Missing Trips** | Done | `scripts/analyse_schedule_adherence.py`, `scripts/render_schedule_adherence.py` | `schedule-adherence.json`, `schedule-adherence-report.html` | 167,000 recurring weekday trips audited against exact Oct 2025 `start_time` (NTA `−1..+5:59` window). Go-Ahead Dublin leads (73.5% on-time, 8.7% missing); Cork City dominates worst lateness (`208` 39.3%, `203` 41.6%, `219` 42.1%); Mon→Thu reliability slide; 22:00 absence peak (10.3%). |
| **Bonus** | **BusConnects Phase 7 (F-Spine) Launch** | Done | `scripts/analyse_fspine.py`, `scripts/render_fspine.py` | `fspine-impact.json`, `fspine-impact-report.html` | Clean-GPS DiD (7–13 Oct vs. 23–24 Oct, with unchanged control spines): `+529%` overnight vehicle-hours, `−15.8%` peak PVR, `+14.8%` buses on Kimmage/Harold’s Cross, `−30.3%` consolidation on Phibsborough/Ballymun, and ~4.6 pt Week-1 punctuality teething. |
| **Hub** | **Unified Index & Route Finder** | Done | `scripts/build_historical_index.py` | `index.html` | Links all 9 standalone reports + raw JSON and includes an offline 297-route Cross-Report Route Finder. |

---

## Future Ideas / Backlog

- [ ] **Regional city congestion maps (Cork, Galway, Limerick, Waterford):** Reuse the #2 speed-grid pipeline on Cork (`220`, `208`, `203`, `212`), Galway, Limerick (`304`, `301`), and Waterford (`W1–W5`) — especially given Cork’s poor #8 punctuality scores.
- [ ] **Authenticated Oct 2025 static GTFS join:** Pull an archived Oct 2025 `GTFS_Realtime.zip` from Mobility Database (`mdb-2364` / `mdb-2635`) or Transitland (`f-transport~for~ireland~realtime~operators`) to extend #8 from origin departures to **intermediate-stop punctuality** and verify one-off/non-recurring trips.
- [ ] **Weather & rainfall impact:** Join Met Éireann October 2025 hourly Dublin/Cork rainfall & wind data (e.g., Storm Amy on 3–4 Oct) against daily bus speeds, buffer times, and bunching.
- [ ] **Bus vs. Rail coastal corridor comparison:** Compare Oct 2025 coastal bus reliability (`E1`, `E2`, `7`, `7A`, `H1–H3`) against the Nov–Dec 2026 DART / Irish Rail corridor data collected in this repo.
- [ ] **Publish/export shareable summary:** Package key charts or a static site bundle from `data/historical-audit/index.html` and the standalone reports for external sharing.
