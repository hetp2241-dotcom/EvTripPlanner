# EV Trip Planner - Full Website

Simulation-based trip planning for battery electric vehicles using **real-time
open map data** - delivered as a complete, locally-runnable web application.

Pick any two cities, choose a driving style (Eco / Normal / Sport), and the
app runs a real physics simulation over live map features: OSRM routing,
Copernicus DEM elevation, OpenStreetMap speed limits and charging stations.
It then optimizes DC fast-charging stops with dynamic programming and shows
everything on an interactive EV dashboard - map, elevation profile, battery
SOC, driving cycle, power flow, mode comparison and a charging plan with
rupee costs.

> No API keys are required. All map services are open (OSM/OSRM/Open-Meteo).
> Five India corridors ship pre-bundled so the demo works instantly and
> offline; any custom worldwide route is fetched live.

---

## Screenshots

| | |
| --- | --- |
| ![Dashboard](docs/screenshots/01_pune_mumbai_dashboard.png) | ![Charts](docs/screenshots/02_pune_mumbai_charts.png) |
| ![Charging optimizer](docs/screenshots/03_goa_charging_optimizer.png) | ![Mobile](docs/screenshots/06_mobile.png) |

More in `docs/screenshots/`.

## Features

- **Route selection** - preset corridors (Pune-Mumbai, Mumbai-Pune,
  Pune-Goa, Pune-Nashik, Mumbai-Ahmedabad) or any custom source/destination
  pair with Nominatim autocomplete and an optional via-waypoint.
- **Real map data pipeline** - OSRM routing geometry, Open-Meteo
  (Copernicus DEM GLO-90) elevation, OSM `maxspeed` tags via Overpass,
  live OSM charging stations, all cached locally.
- **Driving-cycle construction** - speed limits x traffic scenario,
  curvature-limited corner speeds, backward deceleration feasibility,
  powertrain-limited acceleration, urban signal stops.
- **BEV physics** - backward-kinematic longitudinal model: wheel forces,
  PMSM loss model, SiC inverter, NMC pack OCV + SOC-dependent resistance,
  regen blending with motor/battery limits and SOC taper, DC fast-charge
  taper curve.
- **Eco / Normal / Sport** - all three simulated per run; switch modes
  instantly in the UI.
- **Charging optimization** - greedy baseline vs dynamic programming over an
  SOC grid (objective balances charging minutes and rupees at a configurable
  value of time). Interactive comparison, stop-by-stop plan, SOC-vs-distance
  timeline with charging bands.
- **Interactive dashboard** - Leaflet route map with stations colored by
  power class and numbered charge-stop pins, elevation profile, SOC chart
  with charging overlay, driving cycle, battery power flow, mode-comparison
  table and Wh/km bars, station directory with data-source badges.
- **Robust engineering** - background job API with live progress stages,
  friendly errors for bad places / unreachable services / oversized routes,
  bundled-data fallback when the network is down.
- **MATLAB / Simulink track preserved** - the complete MATLAB implementation
  (17 `.m` files incl. `tripPlannerApp.m`, DP optimizer and Simulink cycle
  export) ships unchanged in `matlab/`; see `docs/simulink_integration.md`.

## Architecture

```
Browser (frontend/)                Python backend (backend/)
+------------------------+        +---------------------------------+
| index.html + app.js    |  HTTP  | FastAPI (main.py)               |
| Leaflet map            | -----> |   POST /api/simulate -> job_id  |
| Plotly charts          |        |   GET  /api/jobs/{id}  -> poll  |
| vanilla JS SPA         |        |   /api/presets /health /geocode |
+------------------------+        |   serves frontend/ as static    |
                                  | job pool (2 workers)            |
                                  | service.py  - orchestration     |
                                  |   + osm_stations.py (Overpass)  |
                                  +-----------+---------------------+
                                              |
                                      evtrip/ package (the simulation core)
                                      fetch_route -> driving_cycle ->
                                      simulate (bev_model) -> charging
                                      (+ config: Vehicle, modes, tariffs)
```

- **Backend**: FastAPI + uvicorn. Simulations run asynchronously in a thread
  pool; the frontend polls `/api/jobs/{id}` and renders live progress
  ("Fetching elevation...", "Simulating Sport mode...").
- **Simulation core**: the `evtrip` package - the same physics used by the
  offline CLI (`cli/run_all.py`) and mirrored 1:1 in the MATLAB track.
  No dummy data, no hardcoded results: every number in the UI is computed
  from the route's real geometry, DEM elevation and OSM attributes.
- **Frontend**: dependency-free vanilla JS SPA (Leaflet + Plotly are vendored
  locally in `frontend/vendor/`), dark EV-themed responsive design.
- **Data**: `data/routes/` holds bundled route tables captured from the open
  services at build time (CSV + metadata). Custom routes are fetched live and
  cached in the same folder. `data/stations_geocoded.csv` is the curated
  corridor-station table (sources cited per row); live OSM chargers extend it.

## API reference (summary)

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/api/health` | GET | liveness, version, bundled-route list |
| `/api/presets` | GET | preset catalog with cached flags |
| `/api/vehicle` | GET | vehicle spec (60 kWh / 160 kW / 1900 kg...) |
| `/api/simulate` | POST | start simulation job; body: preset_id **or** origin/destination/via, mode, soc0, congestion, optimize_charging, refresh_route |
| `/api/jobs/{id}` | GET | poll: status, stage, progress, result/error |
| `/api/geocode?q=` | GET | Nominatim place lookup for the UI autocomplete |
| `/docs` | GET | interactive OpenAPI/Swagger UI |

Full request/response shape: run the server and open `/docs`.

## Project structure

```
EV-Trip-Planner-Full-Website/
+-- README.md                 this file
+-- SETUP.md                  step-by-step install & run (Windows/macOS/Linux)
+-- TESTING-REPORT.md         what was tested and results
+-- requirements.txt          Python dependencies
+-- run_server.py             one-command launcher (port + browser)
+-- start_windows.bat/.ps1    one-click start for Windows
+-- start_mac_linux.sh        one-click start for macOS/Linux
+-- backend/                  FastAPI app (main.py, service.py, osm_stations.py)
+-- evtrip/                   simulation core (9 modules, shared with CLI/MATLAB)
+-- frontend/                 SPA (index.html, css/, js/, vendor/)
+-- data/                     bundled routes, station table, catalog, sample results
+-- cli/run_all.py            offline CLI pipeline (figures + static dashboard)
+-- matlab/                   full MATLAB implementation (17 .m files)
+-- docs/                     simulink_integration.md + screenshots/
+-- tests/api_smoke_test.py   end-to-end API test suite
```

## Data sources & licenses

| Data | Source | License/Note |
| --- | --- | --- |
| Routing geometry | OSRM demo server (OpenStreetMap) | ODbL 1.0 data |
| Geocoding | Nominatim | ODbL 1.0 |
| Elevation | Open-Meteo Elevation API | Copernicus DEM GLO-90 |
| Speed limits | OSM `maxspeed` via Overpass | ODbL 1.0 |
| Charging stations | operator-directory corridor listings (bundled, sources cited per row) + live OSM `amenity=charging_station` | ODbL 1.0 / directory data |
| Map tiles | OpenStreetMap tile servers | (c) OSM contributors |

Tariffs (INR 8/kWh home, INR 22/kWh highway DC, OSM-derived charger classes
18 or 12/kWh when unpriced) are documented planning assumptions, not quotes.

## Method (short)

1. **Route table**: 10 m distance grid; grade from a 250 m smoothed DEM
   window; road class from OSM way matching (KD-tree) with an OSRM
   step-name fallback; limits = OSM `maxspeed` else statutory class defaults.
2. **Driving cycle**: `v_target = min(limit x congestion, mode cap, corner
   speed)`; backward pass for deceleration feasibility; forward pass for
   mode + powertrain-limited acceleration; urban stop events per congestion
   scenario; resampled to a 0.5 s grid.
3. **BEV simulation**: `F = m a + m g sin(grade) + Crr m g cos(grade) +
   0.5 rho Cd A v^2` -> motor torque/speed -> PMSM loss (`c0 + a T^2 +
   b omega^1.5`) -> inverter -> NMC pack current (OCV - IR) -> SOC
   integration (Ah-based). Regen capped by motor envelope (60 % of peak)
   and battery SOC taper (0.90-0.97), split by mode brake blending.
4. **Charging optimization**: nodes = [origin, stations..., destination];
   state = arrival SOC on a 0.5 % grid; transitions = drive (energy/time
   profile) or charge (taper-curve integration capped by station power);
   objective = minutes + rupees / (VoT/hour). Baseline: drive to reserve,
   charge to 80 % at the last station before it.

Full methodology, assumptions table and validation notes: see the original
project README reproduced in `docs/` of the source repository and the
comments inside `evtrip/*.py`.

## Disclaimer

Planning/education tool, not a navigation product. Real-world consumption
varies with weather, traffic, tyre pressure, driving style and charger
availability. Verify chargers in a live app before driving.
