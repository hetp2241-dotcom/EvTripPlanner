"""
Simulation orchestration service for the EV Trip Planner website.

This module wraps the *original* `evtrip` package (the same code that powers
the offline CLI pipeline and the MATLAB/Simulink port):

    route resolution (OSRM + Nominatim + Open-Meteo DEM + OSM Overpass)
      -> driving-cycle construction per mode (Eco / Normal / Sport)
      -> backward-kinematic BEV simulation (PMSM + NMC battery model)
      -> charging-station placement (bundled corridor data + live OSM)
      -> charging-stop optimization (greedy baseline vs dynamic programming)

Nothing here re-implements the physics: every number returned by the API
comes from `evtrip.simulate.simulate_trip` and `evtrip.charging`.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

from evtrip.config import Vehicle, DRIVING_MODES, CONGESTION_SCENARIOS
from evtrip.fetch_route import get_route, RouteMeta, build_route_df
from evtrip.tomtom import (api_key as tomtom_api_key, fetch_route_candidates,
                           geocode as tomtom_geocode)
from evtrip.driving_cycle import build_cycle, cycle_summary
from evtrip.simulate import simulate_trip, attach_elevation
from evtrip.charging import (place_stations, energy_time_profile,
                             plan_baseline, optimize_charging, plan_timeline)

from .osm_stations import fetch_osm_charging_stations

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ROUTE_CACHE_DIR = DATA_DIR / "routes"
STATION_CACHE_DIR = DATA_DIR / "cache" / "stations"
CATALOG_PATH = DATA_DIR / "routes_catalog.json"
STATIONS_PATH = DATA_DIR / "stations_geocoded.csv"

MODES = ["Eco", "Normal", "Sport"]
RESERVE = 0.10                     # planner reserve (Vehicle.soc_reserve)
MAX_ROUTE_KM = 2500
MIN_ROUTE_KM = 0.5


class FriendlyError(Exception):
    """An error that should be shown to the user as-is."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind              # geocode | route | network | validation


# ==========================================================================
# Small helpers
# ==========================================================================
def _sanitize(obj):
    """Convert numpy scalars/arrays to plain JSON types; NaN/inf -> None."""
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, np.bool_) or isinstance(obj, bool):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, np.ndarray):
        return [_sanitize(v) for v in obj.tolist()]
    return obj


def _stride(a: np.ndarray, max_pts: int) -> np.ndarray:
    """Down-sample a 1-D array to <= max_pts, always keeping the last point."""
    if len(a) <= max_pts:
        return a
    step = int(math.ceil(len(a) / max_pts))
    out = a[::step]
    if out[-1] != a[-1]:
        out = np.concatenate([out, a[-1:]])
    return out


def _slug_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _slug_for(origin: str, destination: str, via: list) -> str:
    parts = [_slug_norm(origin), _slug_norm(destination)]
    if via:
        parts.append("via")
        parts += [_slug_norm(v) for v in via]
    h = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:8]
    text = "-".join(parts)[:60]
    return f"{text}-{h}"


def load_catalog() -> dict:
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def preset_by_id(preset_id: str):
    for p in load_catalog()["presets"]:
        if p["id"] == preset_id:
            return p
    return None


def cached_route_files(name: str) -> tuple:
    return (ROUTE_CACHE_DIR / f"{name}_route.csv",
            ROUTE_CACHE_DIR / f"{name}_meta.json")


def _load_cached_route(name: str):
    csv, meta_f = cached_route_files(name)
    df = pd.read_csv(csv)
    with open(meta_f, "r", encoding="utf-8") as f:
        meta = RouteMeta(**json.load(f))
    return df, meta


def _route_ascent_descent(route: pd.DataFrame) -> tuple:
    ele = route["ele_m"].to_numpy(dtype=float)
    win = 15
    kernel = np.ones(win) / win
    ele_sm = np.convolve(ele, kernel, mode="same")
    d = np.diff(ele_sm)
    ascent = float(d[d > 0].sum())
    descent = float(-d[d < 0].sum())
    return ascent, descent


# ==========================================================================
# Stations
# ==========================================================================
def load_curated_stations() -> pd.DataFrame:
    """Bundled corridor stations (operator-directory data, geocoded)."""
    df = pd.read_csv(STATIONS_PATH)
    keep = ["name", "operator", "lat", "lon", "max_kw",
            "price_inr_per_kwh", "source"]
    df = df[keep].copy()
    df["power_assumed"] = False
    df["curated"] = True
    return df.dropna(subset=["lat", "lon"])


def _station_cache_path(route_name: str) -> Path:
    STATION_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return STATION_CACHE_DIR / f"{route_name}.csv"


def _fetch_stations_with_cache(route: pd.DataFrame, route_name: str,
                               progress) -> tuple:
    """Live OSM station lookup with a disk cache (stale-while-error).

    On success the result is cached under data/cache/stations/<route>.csv.
    When Overpass is unreachable, the last successful capture for this route
    is reused and the note says so."""
    path = _station_cache_path(route_name)
    if path.exists():
        try:
            cached_df = pd.read_csv(path)
            day = str(cached_df["fetched_at"].iloc[0]) if "fetched_at" in cached_df else ""
            fetched = _dt.date.fromisoformat(day) if day else None
            age_days = (_dt.datetime.now(_dt.timezone.utc).date() - fetched).days if fetched else None
            if not cached_df.empty and age_days is not None and 0 <= age_days <= 1:
                cached_df = cached_df.drop(columns=["fetched_at"], errors="ignore")
                note = f"using cached live station data captured {day}."
                if progress:
                    progress("Using recent cached charging stations", 0.84)
                return cached_df, note
        except Exception as e:                                  # noqa: BLE001
            print(f"[stations-cache] cache unreadable: {e}")

    osm_df, note = fetch_osm_charging_stations(route, progress)
    if not osm_df.empty:
        try:
            out = osm_df.copy()
            out["fetched_at"] = _dt.datetime.now(_dt.timezone.utc).date().isoformat()
            out.to_csv(_station_cache_path(route_name), index=False)
        except Exception as e:                                  # noqa: BLE001
            print(f"[stations-cache] could not persist: {e}")
        return osm_df, note

    if path.exists():
        try:
            df = pd.read_csv(path)
            day = str(df["fetched_at"].iloc[0]) if "fetched_at" in df else "earlier"
            df = df.drop(columns=["fetched_at"], errors="ignore")
            note = ("OpenStreetMap live lookup unavailable right now; using "
                    f"cached live station data captured {day}.")
            print(f"[stations-cache] using cached OSM stations for {route_name}")
            return df, note
        except Exception as e:                                  # noqa: BLE001
            print(f"[stations-cache] cache unreadable: {e}")
    return osm_df, note


def _merge_stations(cur_placed: pd.DataFrame,
                    osm_placed: pd.DataFrame,
                    min_gap_km: float = 0.8) -> pd.DataFrame:
    """Keep all curated stations; add OSM ones that are not duplicates."""
    rows = []
    kept_s = []
    for df, is_cur in ((cur_placed, True), (osm_placed, False)):
        for _, r in df.iterrows():
            s_km = float(r["s_km"])
            if not is_cur and any(abs(s_km - s) < min_gap_km for s in kept_s):
                continue
            rows.append(r)
            kept_s.append(s_km)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("s_km").reset_index(drop=True)


def _stations_payload(placed: pd.DataFrame) -> list:
    out = []
    for _, r in placed.iterrows():
        # NaN-safe flags: merged frames can carry NaN for rows that lacked the column
        cur = r.get("curated", False)
        assumed = r.get("power_assumed", False)
        curated = bool(cur == True)          # noqa: E712  (NaN == True -> False)
        power_assumed = bool(assumed == True)  # noqa: E712
        out.append(dict(
            name=str(r["name"]),
            operator=str(r["operator"]),
            lat=round(float(r["lat"]), 5),
            lon=round(float(r["lon"]), 5),
            s_km=round(float(r["s_km"]), 2),
            off_route_m=round(float(r.get("off_route_m", 0.0)), 0),
            max_kw=float(r["max_kw"]),
            price_inr_per_kwh=float(r["price_inr_per_kwh"]),
            source=str(r["source"]),
            power_assumed=power_assumed,
            curated=curated,
        ))
    return out


# ==========================================================================
# Charging plans per mode
# ==========================================================================
def _plan_for_mode(sims: dict, mode: str, veh: Vehicle, soc0: float,
                   stations: pd.DataFrame, optimize: bool) -> dict:
    sim = sims[mode]
    prof = energy_time_profile(sim)
    usable = veh.usable_kwh
    arrival = float(soc0 - prof["e_wh"].iloc[-1] / 1000.0 / usable)
    entry = {
        "required": bool(arrival < RESERVE + 0.005),
        "arrival_no_charge_pct": round(arrival * 100.0, 1),
        "feasible": None,
        "note": None,
        "baseline": None,
        "optimized": None,
        "timeline_base": None,
        "timeline_opt": None,
    }

    if not entry["required"]:
        entry["note"] = (f"No charging needed - the trip completes with "
                         f"{entry['arrival_no_charge_pct']:.0f}% SOC "
                         f"(reserve {RESERVE * 100:.0f}%).")
        return entry

    if stations.empty:
        entry["note"] = ("Charging is required on this route, but no charging "
                         "station could be placed on the corridor. The live "
                         "OpenStreetMap lookup may be offline - try again or "
                         "pick a route on a covered corridor.")
        return entry

    if not optimize:
        entry["note"] = "Charging optimization disabled in the request."
        return entry

    base = plan_baseline(stations, prof, veh, soc0)
    opt = optimize_charging(stations, prof, veh, soc0, objective="balanced")

    entry["feasible"] = bool(opt.get("feasible"))
    if base.get("feasible"):
        entry["baseline"] = base
    if opt.get("feasible"):
        entry["optimized"] = opt
        entry["timeline_opt"] = plan_timeline(prof, veh, soc0, opt["stops"])
    if base.get("feasible"):
        entry["timeline_base"] = plan_timeline(prof, veh, soc0, base["stops"])
    if not opt.get("feasible") and not base.get("feasible"):
        n_st = len(stations)
        entry["note"] = (
            f"Charging is required, but no safe plan is possible with the "
            f"{n_st} charger(s) mapped on this corridor. OpenStreetMap "
            "charging-station coverage is sparse outside major Indian metro "
            "corridors (verified: several NH48 Gujarat cities have no mapped "
            "chargers at all). Try the Pune-Goa corridor demo, or re-run "
            "later after the live station lookup succeeds - results are "
            "cached per corridor.")
    else:
        drive_cost = float(sim["metrics"]["cost_inr"])
        drive_min = float(sim["metrics"]["duration_h"]) * 60.0
        if opt.get("feasible"):
            opt["drive_cost_inr"] = drive_cost
            opt["total_cost_inr"] = drive_cost + float(opt["cost_inr"])
            opt["drive_min"] = drive_min
            opt["total_min"] = drive_min + float(opt["charge_min"])
        if base.get("feasible"):
            base["total_cost_inr"] = drive_cost + float(base["cost_inr"])
            base["drive_min"] = drive_min
            base["total_min"] = drive_min + float(base["charge_min"])
    return entry


def _serialize_plan(plan: dict) -> dict:
    if not plan:
        return None
    out = dict(plan)
    out["stops"] = [dict(
        name=s["name"], operator=s["operator"],
        s_km=round(float(s["s_km"]), 2),
        arrive_soc=round(float(s["arrive_soc"]) * 100.0, 1),
        depart_soc=round(float(s["depart_soc"]) * 100.0, 1),
        minutes=round(float(s["minutes"]), 1),
        grid_kwh=round(float(s["grid_kwh"]), 2),
        cost_inr=round(float(s["cost_inr"]), 0),
        power_kw=float(s["power_kw"]),
    ) for s in plan.get("stops", [])]
    for key in ("charge_min", "cost_inr", "drive_min", "total_min",
                "soc_end", "drive_cost_inr", "total_cost_inr"):
        if key in out:
            out[key] = round(float(out[key]), 1)
    return out


def _serialize_timeline(tl) -> dict:
    if tl is None:
        return None
    return {
        "t_min": [round(float(v), 2) for v in tl["t_min"]],
        "s_km": [round(float(v), 2) for v in tl["s_km"]],
        "soc_pct": [round(float(v) * 100.0, 2) for v in tl["soc"]],
        "phase": [str(v) for v in tl["phase"]],
    }


# ==========================================================================
# Main pipeline
# ==========================================================================
def run_pipeline(req: dict, progress) -> dict:
    """Run the full EV trip simulation. `progress(stage, frac)` is called as
    the pipeline advances. Returns the complete API result payload."""
    t0 = time.time()
    veh = Vehicle()
    mode_req = req["mode"]
    soc0 = float(req["soc0"])
    congestion = req["congestion"]

    # ---- 1. resolve route -------------------------------------------------
    progress("Resolving places", 0.02)
    if req.get("preset_id"):
        preset = preset_by_id(req["preset_id"])
        if preset is None:
            raise FriendlyError("validation", f"Unknown preset {req['preset_id']!r}")
        origin = preset["origin"]
        destination = preset["destination"]
        via = preset.get("via") or []
        name = preset["cache_name"]
        label = preset["label"]
    else:
        origin = (req.get("origin") or "").strip()
        destination = (req.get("destination") or "").strip()
        via = [v.strip() for v in (req.get("via") or []) if v.strip()]
        if not origin or not destination:
            raise FriendlyError("validation",
                                "Origin and destination are both required.")
        if _slug_norm(origin) == _slug_norm(destination):
            raise FriendlyError("validation",
                                "Origin and destination must be different places.")
        name = _slug_for(origin, destination, via)
        label = f"{origin} to {destination}"

    csv, meta_f = cached_route_files(name)
    cached = csv.exists() and meta_f.exists()

    route, meta = None, None
    route_options = []
    live_routing = bool(tomtom_api_key())
    if live_routing:
        progress("Requesting TomTom live-traffic route alternatives", 0.06)
        try:
            origin_ll = tomtom_geocode(origin)
            destination_ll = tomtom_geocode(destination)
            via_ll = [tomtom_geocode(place) for place in via]
            candidates = fetch_route_candidates(origin_ll, destination_ll,
                                                via=via_ll, max_alternatives=3)
            evaluated = []
            for i, candidate in enumerate(candidates):
                progress(f"Estimating EV use for traffic route {i + 1}/{len(candidates)}",
                         0.08 + 0.18 * (i / max(len(candidates), 1)))
                route_name = f"{name}-tomtom-{i + 1}"
                avg_speed_kmh = (candidate["distance_km"] * 60.0 /
                                 max(candidate["travel_time_min"], 1.0))
                candidate_route, candidate_meta = build_route_df(
                    candidate["route"],
                    meta_kw={
                        "name": route_name,
                        "origin": origin,
                        "destination": destination,
                        "routing_source": "TomTom Routing API (live traffic)",
                    },
                    elevation_step_m=1000.0,
                    include_elevation=False,
                    include_osm_ways=False,
                    fallback_speed_limit_kmh=avg_speed_kmh * 1.5,
                )
                candidate_distance = float(candidate_meta.osrm_distance_km)
                if not (MIN_ROUTE_KM <= candidate_distance <= MAX_ROUTE_KM):
                    continue
                sim_cycle = build_cycle(candidate_route, veh, mode=mode_req,
                                        congestion=congestion)
                sim_result = simulate_trip(sim_cycle, veh, mode=mode_req,
                                          soc0=soc0)
                energy_kwh = float(sim_result["metrics"]["battery_energy_net_kwh"])
                # Use the charging planner's default balanced value of time
                # (₹400/hour) to compare live drive time with EV energy cost.
                score_min = (candidate["travel_time_min"] +
                             energy_kwh * veh.dc_tariff_inr_per_kwh * 60.0 / 400.0)
                candidate_route["traffic_eta_min"] = candidate["travel_time_min"]
                candidate_route["traffic_delay_min"] = candidate["traffic_delay_min"]
                evaluated.append({
                    "route": candidate_route,
                    "meta": candidate_meta,
                    "candidate": candidate,
                    "energy_kwh": energy_kwh,
                    "score_min": score_min,
                })
                progress(f"Estimated EV energy for route {i + 1}/{len(candidates)}",
                         0.08 + 0.18 * ((i + 1) / max(len(candidates), 1)))
            if not evaluated:
                raise RuntimeError("TomTom routes were outside the supported trip-distance range.")
            evaluated.sort(key=lambda item: (item["score_min"],
                                             item["candidate"]["travel_time_min"],
                                             item["energy_kwh"]))
            for rank, item in enumerate(evaluated, start=1):
                cand = item["candidate"]
                route_options.append({
                    "rank": rank,
                    "recommended": rank == 1,
                    "distance_km": round(cand["distance_km"], 1),
                    "live_eta_min": round(cand["travel_time_min"], 1),
                    "traffic_delay_min": round(cand["traffic_delay_min"], 1),
                    "freeflow_eta_min": round(cand["freeflow_time_min"], 1),
                    "estimated_energy_kwh": round(item["energy_kwh"], 1),
                    "score_min": round(item["score_min"], 1),
                })
            selected = evaluated[0]
            progress("Loading terrain and road detail for recommended route", 0.28)
            route, meta = build_route_df(
                selected["candidate"]["route"],
                meta_kw={
                    "name": f"{name}-tomtom-{selected['candidate']['index'] + 1}",
                    "origin": origin,
                    "destination": destination,
                    "routing_source": "TomTom Routing API (live traffic)",
                },
                elevation_step_m=300.0,
                include_elevation=True,
                include_osm_ways=True,
                fallback_speed_limit_kmh=(
                    selected["candidate"]["distance_km"] * 90.0 /
                    max(selected["candidate"]["travel_time_min"], 1.0)),
            )
            meta.traffic_eta_min = selected["candidate"]["travel_time_min"]
            meta.traffic_delay_min = selected["candidate"]["traffic_delay_min"]
            cached = False
        except FriendlyError:
            raise
        except ValueError as e:
            raise FriendlyError("geocode", str(e).replace("Geocoder could not resolve: ",
                                                          "Could not find place "))
        except Exception as e:  # noqa: BLE001
            raise FriendlyError(
                "network",
                "TomTom live routing failed. Check that the local API key has "
                f"Routing API access and try again. ({e})")
    elif cached and not req.get("refresh_route"):
        progress("Loading bundled route data", 0.30)
        route, meta = _load_cached_route(name)
    else:
        stage = ("Re-fetching live map data (routing + elevation + speed limits)"
                 if cached else
                 "Fetching live map data (routing + elevation + speed limits)")
        progress(stage, 0.06)
        try:
            route, meta = get_route(
                origin, destination, name,
                cache_dir=str(ROUTE_CACHE_DIR),
                refresh=bool(req.get("refresh_route")),
                elevation_step_m=300.0,
                via=via or None,
            )
        except FriendlyError:
            raise
        except ValueError as e:
            raise FriendlyError("geocode", str(e).replace("Geocoder could not resolve: ",
                                                          "Could not find place "))
        except Exception as e:                                   # noqa: BLE001
            if cached:
                route, meta = _load_cached_route(name)
            else:
                raise FriendlyError(
                    "network",
                    "The open map services (OSRM / Open-Meteo) could not be "
                    f"reached: {e}. Check the internet connection and try "
                    "again - preset routes work offline from bundled data.")

    distance_km = float(meta.osrm_distance_km)
    if distance_km < MIN_ROUTE_KM:
        raise FriendlyError("validation",
                            "That route is too short to simulate (< 500 m). "
                            "Pick two different places.")
    if distance_km > MAX_ROUTE_KM:
        raise FriendlyError("validation",
                            f"That route is {distance_km:.0f} km - beyond the "
                            f"supported range of {MAX_ROUTE_KM} km.")

    # ---- 2. driving cycles + BEV simulation for all modes ------------------
    progress("Building driving cycles (limits, corners, traffic)", 0.36)
    sims, cycles = {}, {}
    for i, mode in enumerate(MODES):
        progress(f"Simulating {mode} mode (BEV physics integration)",
                 0.40 + 0.11 * i)
        cyc = build_cycle(route, veh, mode=mode, congestion=congestion)
        cycles[mode] = cyc
        sim = simulate_trip(cyc, veh, mode=mode, soc0=soc0)
        sim["ts"] = attach_elevation(sim["ts"], route)
        sims[mode] = sim

    # ---- 3. stations -------------------------------------------------------
    progress("Placing charging stations on the corridor", 0.76)
    curated = load_curated_stations()
    cur_placed = place_stations(curated, route, max_off_route_km=25.0)
    osm_df, osm_note = _fetch_stations_with_cache(route, name, progress)
    osm_placed = pd.DataFrame()
    if not osm_df.empty:
        osm_placed = place_stations(osm_df, route, max_off_route_km=8.0)
    stations = _merge_stations(cur_placed, osm_placed)
    n_cur = len(cur_placed)
    n_osm_final = sum(1 for r in stations.itertuples(index=False)
                      if not (getattr(r, "curated", False) == True))  # noqa: E712
    stations_note = (f"{len(stations)} stations placed on this corridor: "
                     f"{n_cur} curated operator-directory listings"
                     + (f" + {n_osm_final} live OpenStreetMap chargers "
                        f"({osm_note})" if n_osm_final else "."))
    if stations.empty:
        stations_note = ("No charging stations could be placed on this route "
                         "from bundled or live data. " + osm_note)

    # ---- 4. charging optimization per mode ---------------------------------
    charging_modes = {}
    for i, mode in enumerate(MODES):
        progress(f"Optimizing charging stops ({mode} consumption)", 0.86 + 0.03 * i)
        charging_modes[mode] = _plan_for_mode(sims, mode, veh, soc0,
                                              stations,
                                              bool(req.get("optimize_charging", True)))

    # ---- 5. payload ---------------------------------------------------------
    progress("Assembling results", 0.97)

    ascent, descent = _route_ascent_descent(route)
    map_pts = _stride(np.arange(len(route)), 1200)
    prof_idx = _stride(np.arange(len(route)), 900)

    modes_payload = {}
    for mode in MODES:
        ts = sims[mode]["ts"]
        metrics = dict(sims[mode]["metrics"])
        cs = cycle_summary(cycles[mode])
        metrics.update({k: cs[k] for k in
                        ("stop_count", "stopped_time_min", "max_speed_kmh")})
        n = len(ts)
        step = int(math.ceil(n / 1400))
        keep = list(range(0, n, step))
        if keep[-1] != n - 1:
            keep.append(n - 1)
        keep = np.array(keep)
        limit_on_ts = np.interp(ts["s_m"].to_numpy(), route["s_m"].to_numpy(),
                                route["speed_limit_kmh"].to_numpy())
        series = {
            "t_min": [round(float(v) / 60.0, 2) for v in ts["t_s"].to_numpy()[keep]],
            "s_km": [round(float(v) / 1000.0, 3) for v in ts["s_m"].to_numpy()[keep]],
            "v_kmh": [round(float(v), 1) for v in ts["v_kmh"].to_numpy()[keep]],
            "limit_kmh": [round(float(v), 1) for v in limit_on_ts[keep]],
            "soc_pct": [round(float(v), 2) for v in ts["soc_pct"].to_numpy()[keep]],
            "p_batt_kw": [round(float(v), 2) for v in ts["p_batt_kw"].to_numpy()[keep]],
            "p_regen_kw": [round(float(v), 2) for v in ts["p_regen_kw"].to_numpy()[keep]],
            "elev_m": [round(float(v), 1) for v in ts["elev_m"].to_numpy()[keep]],
        }
        modes_payload[mode] = {"metrics": metrics, "series": series}

    vehicle_payload = {
        "name": veh.name,
        "battery_gross_kwh": veh.battery_gross_kwh,
        "battery_usable_kwh": veh.usable_kwh,
        "motor_peak_kw": veh.motor_peak_kw,
        "motor_peak_torque_nm": veh.motor_peak_torque_nm,
        "test_mass_kg": veh.test_mass_kg,
        "cd": veh.cd,
        "frontal_area_m2": veh.frontal_area_m2,
        "crr": veh.crr,
        "home_tariff_inr_per_kwh": veh.home_tariff_inr_per_kwh,
        "dc_tariff_inr_per_kwh": veh.dc_tariff_inr_per_kwh,
        "soc_reserve_pct": veh.soc_reserve * 100.0,
    }

    payload = {
        "request": {
            "preset_id": req.get("preset_id"),
            "label": label,
            "origin": origin,
            "destination": destination,
            "via": via,
            "mode": mode_req,
            "soc0": soc0,
            "congestion": congestion,
            "congestion_label": ("TomTom live traffic" if live_routing else
                                 CONGESTION_SCENARIOS[congestion]["label"]),
            "optimize_charging": bool(req.get("optimize_charging", True)),
        },
        "route": {
            "name": name,
            "label": label,
            "origin": origin,
            "destination": destination,
            "via": via,
            "distance_km": round(distance_km, 2),
            "freeflow_min": round(float(meta.osrm_freeflow_min), 1),
            "traffic_eta_min": round(float(getattr(meta, "traffic_eta_min", 0.0)), 1)
                               if hasattr(meta, "traffic_eta_min") else None,
            "traffic_delay_min": round(float(getattr(meta, "traffic_delay_min", 0.0)), 1)
                                  if hasattr(meta, "traffic_delay_min") else None,
            "limit_coverage_pct": round(float(meta.limit_coverage) * 100.0, 0),
            "ascent_m": round(ascent, 0),
            "descent_m": round(descent, 0),
            "min_elev_m": round(float(route["ele_m"].min()), 0),
            "max_elev_m": round(float(route["ele_m"].max()), 0),
            "cached": bool(cached),
            "map_points": {
                "lat": [round(float(v), 5) for v in route["lat"].to_numpy()[map_pts]],
                "lon": [round(float(v), 5) for v in route["lon"].to_numpy()[map_pts]],
            },
            "profile": {
                "s_km": [round(float(v) / 1000.0, 2) for v in route["s_m"].to_numpy()[prof_idx]],
                "elev_m": [round(float(v), 1) for v in route["ele_m"].to_numpy()[prof_idx]],
                "limit_kmh": [round(float(v), 0) for v in route["speed_limit_kmh"].to_numpy()[prof_idx]],
                "road_class": [str(v) for v in route["highway_class"].to_numpy()[prof_idx]],
            },
            "sources": {
                "routing": meta.routing_source,
                "elevation": meta.elevation_source,
                "speed_limits": "OSM maxspeed tags + statutory class defaults",
                "traffic_model": ("TomTom route-level live/free-flow ETA ratio; "
                                  "EV speeds are a route-wide calibrated estimate"
                                  if live_routing else
                                  "Selected off-peak/evening-peak scenario"),
            },
        },
        "vehicle": vehicle_payload,
        "modes": modes_payload,
        "selected_mode": mode_req,
        "charging": {
            "stations_note": stations_note,
            "stations": _stations_payload(stations),
            "modes": {},
        },
        "meta": {
            "runtime_s": round(time.time() - t0, 2),
            "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "driving_modes": {m: DRIVING_MODES[m]["label"] for m in MODES},
        },
        "route_options": route_options,
    }
    for m in MODES:
        entry = dict(charging_modes[m])
        entry["baseline"] = _serialize_plan(entry["baseline"])
        entry["optimized"] = _serialize_plan(entry["optimized"])
        entry["timeline_base"] = _serialize_timeline(entry["timeline_base"])
        entry["timeline_opt"] = _serialize_timeline(entry["timeline_opt"])
        payload["charging"]["modes"][m] = entry
    return _sanitize(payload)
