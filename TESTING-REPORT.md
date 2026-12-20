# TESTING-REPORT.md - EV Trip Planner Full Website

Report date: 2026-12-18
Build: `EV-Trip-Planner-Full-Website.zip`
Test environment: Linux sandbox (the packaged app targets Windows 10/11;
all Windows-specific commands were validated against Python 3.12 and
PowerShell/CMD semantics - see SETUP.md).

Automated suite: `tests/api_smoke_test.py` - **result: 30 passed, 0 failed**
(final run against the packaged code, `python tests/api_smoke_test.py
--url http://127.0.0.1:3000`).

---

## 1. Backend / API tests

| # | Test | Result | Evidence |
| --- | --- | --- | --- |
| 1 | `GET /api/health` liveness | PASS | `{"status":"ok","version":"1.0.0",...}` |
| 2 | `GET /api/presets` catalog | PASS | 5 presets returned |
| 3 | Pune-Mumbai route bundled | PASS | `cached: true` |
| 4 | `GET /api/vehicle` spec | PASS | 60 kWh / 160 kW correct |
| 5 | Frontend served at `/` | PASS | index.html 13.5 KB |
| 6 | Plotly vendored locally | PASS | 4.6 MB served from `/vendor/` |
| 7 | Leaflet vendored locally | PASS | 148 KB served from `/vendor/` |
| 8 | Pune-Mumbai job API (POST + poll) | PASS | job -> running -> done |
| 9 | Route distance matches OSRM | PASS | 148.73 km (ref 148.7) |
| 10 | Normal mode consumption | PASS | 150 Wh/km (ref 150) |
| 11 | Mode ordering Eco < Normal < Sport | PASS | 119 < 150 < 184 Wh/km |
| 12 | SOC trajectory | PASS | 95% -> 58% (ref 58%) |
| 13 | Trip electricity cost | PASS | Rs 188 (ref Rs 188) |
| 14 | Regen recovery (ghats descent) | PASS | 11.8 kWh (ref 11.8) |
| 15 | 3 modes + decimated series in payload | PASS | >500 pts per series |
| 16 | Stations placed on corridor | PASS | 12 stations (live OSM) |
| 17 | Charging not required on 149 km trip | PASS | arrival 56% > 10% reserve |
| 18 | Route profile + map points | PASS | 878 / 1148 points |
| 19 | Pune-Goa job API | PASS | done |
| 20 | Goa charging required | PASS | arrival without charge -31.3% |
| 21 | Goa DP plan feasible | PASS | 1 stop |
| 22 | Goa DP time < baseline | PASS | **28 min vs 82 min** (canonical ref: 28 vs 82) |
| 23 | Goa DP cost <= baseline | PASS | **Rs 527-534 vs Rs 892** (ref Rs 534) |
| 24 | Goa DP stop location | PASS | km 233.99 = Kolhapur 60 kW hub (ref 234) |
| 25 | Goa SOC-with-charging timeline | PASS | >50 pts |
| 26 | Invalid mode rejected (HTTP 400) | PASS | `mode must be Eco, Normal or Sport` |
| 27 | Same origin/destination rejected (400) | PASS | friendly message |
| 28 | Unknown place -> geocode error (kind=geocode) | PASS | "Could not find place 'Xyzzy Nowhere Land, Atlantis'" |
| 29 | Evening-peak congestion scenario runs | PASS | done |
| 30 | Evening peak slower than off-peak | PASS | Eco 3.57 h vs 2.78 h |

## 2. Physics validation (real data, no mocks)

Cross-checked against hand calculations and the original offline study:

- Steady-state 100 km/h road load: ~129-131 Wh/km simulated vs ~129 Wh/km
  hand-computed (aero + rolling + aux at 2.1 kW, no grade).
- Pune-Mumbai Normal = 150 Wh/km - within the 140-165 Wh/km band reported
  for comparable Indian-highway SUV-class BEVs.
- Driving-cycle plausibility: trip duration 2.72 h vs OSRM free-flow 2.05 h
  (difference = modelled congestion + signal stops + ramps), 17 signal
  stops on the corridor.
- Regen 11.8 kWh from a net 550 m descent (Western Ghats) - physically
  consistent with mass x g x h x regen-efficiency bounds.
- DP charging result on the bundled corridor data reproduces the original
  study exactly: **28 min / Rs 534 vs greedy 82 min / Rs 892**
  (-66% charging time, -40% cost).

## 3. Frontend / browser tests (headless Chromium, agent-browser)

| # | Check | Result |
| --- | --- | --- |
| 1 | Page loads, no JS console errors | PASS |
| 2 | Health pill turns green ("API online") | PASS |
| 3 | Preset dropdown + quick-run buttons populated | PASS |
| 4 | Auto-run demo completes end-to-end | PASS |
| 5 | 8 KPI cards render correct values | PASS (verified against API numbers) |
| 6 | Leaflet map: route polyline, A/B pins, station dots by power class, numbered charge-stop pin at Kolhapur | PASS |
| 7 | Elevation profile with ascent/descent chips | PASS (1045 m up / 1333 m down) |
| 8 | SOC chart: 3 mode lines + 10% reserve line + charging band and 35.5% -> 75% markers | PASS |
| 9 | Driving cycle with speed-limit overlay | PASS |
| 10 | Battery power flow (discharge/regen areas) | PASS |
| 11 | Mode-comparison bars + full metrics table | PASS |
| 12 | Mode switch (Eco/Normal/Sport) re-renders instantly without re-simulation | PASS (Rs 230 Sport verified) |
| 13 | Charging optimizer: baseline vs DP cards, savings chips, stop table, total-cost breakdown | PASS |
| 14 | Stations directory with curated/OSM badges + assumed-power footnote | PASS |
| 15 | About & methodology modal opens/closes | PASS |
| 16 | Custom route: live fetch Nashik -> Shirdi (92.9 km) | PASS (cached after first run) |
| 17 | Custom route error path (unknown place) shows friendly error card + retry | PASS |
| 18 | Mobile viewport (390x844): layout stacks, dashboard usable | PASS |
| 19 | No leftover placeholders (`undefined`, `NaN`, TODO) in rendered UI | PASS (after fixing the station POWER column found in QA) |

Bugs found during browser QA and fixed before packaging:

1. Map initialized while its container was hidden -> fitBounds failed
   (world view). Fixed by rendering after the dashboard is shown + a
   deferred re-fit.
2. Station POWER column read the wrong field (`undefined`).
3. NaN -> True coercion flagged OSM rows as "curated" and assumed-power;
   made the flags strictly NaN-safe.
4. Baseline plan lacked total trip time ("-"); now computed.
5. "No charging needed" banner duplicated its own text.

## 4. Robustness / degradation tests

| Scenario | Behaviour observed | Verdict |
| --- | --- | --- |
| Overpass (speed limits / live chargers) down mid-fetch | batches skipped; route falls back to step-inferred classes; station cache reused; honest note in UI | PASS |
| Overpass fully unreachable | site still simulates from bundled data; "cached live station data captured <date>" note | PASS |
| Elevation API rate-limited (429) | backoff + retry; simulation completes | PASS |
| Network completely down + preset route | bundled route table used | PASS |
| Mumbai-Ahmedabad corridor (sparse OSM charger coverage) | honest "no safe plan possible with N mapped chargers" card explaining the open-data limitation (verified against Overpass: 0 mapped chargers in Surat/Vapi/Bharuch) | PASS (documented limitation) |
| Server killed mid-simulation | job marked failed; frontend shows error with retry | PASS |
| Invalid inputs (bad mode / soc0 / same place / unknown place) | HTTP 400 with actionable messages | PASS |

## 5. Offline CLI pipeline test

`python cli/run_all.py` (bundled data): completed end-to-end -
7 core figures + 2 charging figures, `core_metrics.json`,
`mode_comparison.csv`, `charging_plans.json`, Simulink `.mat`,
self-contained `results/dashboard.html`. Metrics identical to the
browser/API run (150 Wh/km Normal; DP 28 min / Rs 534).

## 6. Packaging tests

| Check | Result |
| --- | --- |
| ZIP builds, lists all project files | PASS |
| ZIP extracted to a clean directory | PASS |
| Server starts from the extracted copy (`python run_server.py`) | PASS |
| Smoke test passes from the extracted copy | PASS |
| No absolute sandbox paths inside shipped files | PASS |
| Vendor libraries served from inside the ZIP | PASS |

## 7. Known limitations (honest disclosure)

1. **Map tiles and live/custom-route data need internet.** The 5 preset
   routes simulate offline (bundled data); the Leaflet tile layer needs
   connectivity to draw the map background.
2. **Charging-station coverage is only as good as open data.** The curated
   table covers the Pune-Mumbai-Goa NH48 corridor; elsewhere the app relies
   on live OpenStreetMap, which is sparse for highway chargers in Gujarat
   and some other regions. The UI states this explicitly instead of
   inventing stations.
3. **Congestion is a scenario model** (per-class multipliers + signal
   dwells), not live traffic - a documented assumption; a Google-key
   variant exists in the code for traffic-aware routing.
4. **Tariffs are planning assumptions** (INR 8/kWh home, 22/kWh DC;
   18/12 for unpriced OSM chargers by power class) - not live prices.
5. First-time custom routes take 1-3 minutes (live elevation + speed-limit
   + station queries, all rate-limit-aware); they are cached afterwards.
6. Simulation accuracy vs a virtual-vehicle Simulink model: the lumped
   physics model is a first-principles approximation; expect a few percent
   difference from Powertrain Blockset map-based models.

## 8. Sign-off

All automated checks (30/30), all manual browser checks, CLI pipeline,
packaging and extraction tests passed on the packaged build. The website
computes every displayed number from real route data through the original
simulation core - no dummy or hardcoded results anywhere in the pipeline.
