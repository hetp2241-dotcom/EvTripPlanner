#!/usr/bin/env python3
"""
Offline CLI pipeline for the EV Trip Planner (the original batch workflow).

This is the website's simulation core run head-to-head without the web UI.
It reproduces the full study end-to-end using bundled/real open map data:

  Core   Pune -> Mumbai  (~149 km): driving cycle, Eco/Normal/Sport mode
         comparison, energy / SOC / cost metrics, all figures.
  Long   Pune -> Goa (~470 km via Kolhapur): charging-stop planning with
         the baseline (charge-when-low) vs the DP-optimized strategy.

Outputs are written to <project root>/results/: figures/*.png, CSVs,
metrics JSON, a self-contained dashboard.html and a Simulink-ready .mat.

Usage (from the project root, with the virtual environment active):

    python cli/run_all.py                     # everything, cached data
    python cli/run_all.py --refresh           # re-download route data
    python cli/run_all.py --soc0 0.65         # different start SOC
    python cli/run_all.py --no-charging       # core trip only
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)

from evtrip.config import Vehicle, DRIVING_MODES  # noqa: E402
from evtrip import fetch_route, charging, visualize  # noqa: E402
from evtrip.driving_cycle import build_cycle, cycle_summary  # noqa: E402
from evtrip.simulate import simulate_trip, attach_elevation  # noqa: E402
from evtrip.charging import (load_stations, place_stations,  # noqa: E402
                             energy_time_profile, plan_baseline,
                             optimize_charging, plan_timeline)
from evtrip.dashboard import build_dashboard  # noqa: E402

DATA = os.path.join(ROOT, "data", "routes")
STATIONS = os.path.join(ROOT, "data", "stations_geocoded.csv")
RESULTS = os.path.join(ROOT, "results")
FIGS = os.path.join(RESULTS, "figures")
SIMULINK = os.path.join(RESULTS, "simulink")

CORE = dict(origin="Pune, Maharashtra, India",
            destination="Mumbai, Maharashtra, India",
            name="pune-mumbai")
LONG = dict(origin="Pune, Maharashtra, India",
            destination="Goa, India",
            name="pune-goa-via-kolhapur",
            via=["Kolhapur, Maharashtra, India"])


def header(txt):
    print("\n" + "=" * 74 + f"\n{txt}\n" + "=" * 74)


def export_simulink_cycle(cyc: pd.DataFrame, path: str):
    """Save the cycle as a .mat timeseries for Simulink's Driving Cycle
    Source block."""
    from scipy.io import savemat
    os.makedirs(os.path.dirname(path), exist_ok=True)
    savemat(path, {
        "time_s": cyc["t_s"].to_numpy(dtype=float),
        "speed_kmh": cyc["v_kmh"].to_numpy(dtype=float),
        "speed_ms": cyc["v_ms"].to_numpy(dtype=float),
        "grade_rad": cyc["grade_rad"].to_numpy(dtype=float),
        "distance_m": cyc["s_m"].to_numpy(dtype=float),
    })
    print(f"[simulink] cycle exported -> {path}")


def run_core(veh, soc0, refresh):
    header(f"CORE TRIP: {CORE['origin']} -> {CORE['destination']}")
    route, meta = fetch_route.get_route(
        CORE["origin"], CORE["destination"], CORE["name"],
        cache_dir=DATA, refresh=refresh)
    print(f"[route] {meta.osrm_distance_km:.1f} km, OSRM free-flow "
          f"{meta.osrm_freeflow_min:.0f} min, maxspeed coverage "
          f"{meta.limit_coverage * 100:.0f}%")

    cycles, mode_results = {}, {}
    for mode in DRIVING_MODES:
        cyc = build_cycle(route, veh, mode=mode, congestion="offpeak")
        cycles[mode] = cyc
        sim = simulate_trip(cyc, veh, mode=mode, soc0=soc0)
        sim["ts"] = attach_elevation(sim["ts"], route)
        mode_results[mode] = sim
        s = cycle_summary(cyc)
        m = sim["metrics"]
        print(f"[{mode:6s}] {s['duration_min'] / 60:.2f} h, "
              f"avg moving {s['avg_speed_kmh']:.0f} km/h, "
              f"{m['consumption_wh_per_km']:.0f} Wh/km, "
              f"SOC {m['soc_end'] * 100:.0f} %, Rs {m['cost_inr']:.0f}")

    cyc_n = cycles["Normal"]

    os.makedirs(FIGS, exist_ok=True)
    route.to_csv(os.path.join(RESULTS, "route_pune_mumbai.csv"), index=False)
    for mode, sim in mode_results.items():
        sim["ts"].to_csv(os.path.join(
            RESULTS, f"timeseries_{mode.lower()}.csv"), index=False)
    cyc_n.to_csv(os.path.join(RESULTS, "driving_cycle_normal.csv"),
                 index=False)
    export_simulink_cycle(
        cyc_n, os.path.join(SIMULINK, "driving_cycle_pune_mumbai.mat"))
    flat = {}
    for m, sim in mode_results.items():
        mm = dict(sim["metrics"])
        mm.pop("energy_breakdown_kwh", None)
        flat[m] = mm
    pd.DataFrame(flat).T.to_csv(os.path.join(RESULTS, "mode_comparison.csv"))
    with open(os.path.join(RESULTS, "core_metrics.json"), "w") as f:
        json.dump({m: sim["metrics"] for m, sim in mode_results.items()},
                  f, indent=2, default=float)

    visualize.plot_route_map(route, meta,
                             fname=os.path.join(FIGS, "fig01_route_map.png"))
    visualize.plot_elevation_profile(
        route, cyc_n, meta, fname=os.path.join(FIGS, "fig02_elevation_profile.png"))
    visualize.plot_driving_cycle(
        cyc_n, meta, fname=os.path.join(FIGS, "fig03_driving_cycle.png"))
    visualize.plot_soc_modes(
        mode_results, fname=os.path.join(FIGS, "fig04_soc_modes.png"))
    visualize.plot_energy_breakdown(
        mode_results, fname=os.path.join(FIGS, "fig05_energy_breakdown.png"))
    visualize.plot_mode_dashboard(
        mode_results, fname=os.path.join(FIGS, "fig06_mode_dashboard.png"))
    visualize.plot_power_flow(
        mode_results["Normal"],
        fname=os.path.join(FIGS, "fig07_power_flow.png"))
    print("[figures] 7 core figures written")

    core = dict(route=route, meta=meta, cycle_normal=cyc_n,
                metrics_normal=mode_results["Normal"]["metrics"])
    return core, mode_results


def load_station_table():
    """Geocoded corridor stations (bundled; no network needed)."""
    df = pd.read_csv(STATIONS)
    keep = ["name", "operator", "lat", "lon", "max_kw",
            "price_inr_per_kwh", "source"]
    df = df[keep].dropna(subset=["lat", "lon"])
    df["power_assumed"] = False
    return df


def run_long(veh, soc0, refresh):
    header(f"LONG TRIP: {LONG['origin']} -> {LONG['destination']}")
    route, meta = fetch_route.get_route(
        LONG["origin"], LONG["destination"], LONG["name"],
        cache_dir=DATA, refresh=refresh, elevation_step_m=450.0,
        via=LONG.get("via"))
    print(f"[route] {meta.osrm_distance_km:.1f} km, OSRM free-flow "
          f"{meta.osrm_freeflow_min:.0f} min")

    cyc = build_cycle(route, veh, mode="Normal", congestion="offpeak")
    sim = simulate_trip(cyc, veh, mode="Normal", soc0=soc0)
    prof = energy_time_profile(sim)
    print(f"[cycle] {cyc['t_s'].iloc[-1] / 3600:.2f} h, "
          f"{sim['metrics']['consumption_wh_per_km']:.0f} Wh/km")

    st = load_station_table()
    placed = place_stations(st, route, max_off_route_km=25.0)
    print(f"[stations] {len(placed)}/{len(st)} curated chargers on corridor")
    for _, r in placed.iterrows():
        print(f"          {r['name'][:34]:36s} km {r['s_km']:6.1f}  "
              f"{r['max_kw']:.0f} kW  {r['operator']}")

    no_charge_end = (soc0 - prof["e_wh"].iloc[-1] / 1000.0 / veh.usable_kwh)
    print(f"[check ] end SOC without charging: {no_charge_end * 100:.1f} %")

    base = plan_baseline(placed, prof, veh, soc0)
    opt = optimize_charging(placed, prof, veh, soc0, objective="balanced")
    print(f"[base  ] feasible={base['feasible']} stops={len(base['stops'])} "
          f"charge={base.get('charge_min', 0):.0f} min "
          f"cost=Rs {base.get('cost_inr', 0):.0f}")
    if opt["feasible"]:
        print(f"[optim ] feasible={opt['feasible']} stops={len(opt['stops'])} "
              f"charge={opt['charge_min']:.0f} min cost=Rs {opt['cost_inr']:.0f} "
              f"total={opt['total_min'] / 60:.1f} h")
    else:
        print(f"[optim ] feasible=False ({opt.get('note', '')})")

    tl_opt = plan_timeline(prof, veh, soc0, opt["stops"]) if opt["feasible"] \
        else None
    tl_base = plan_timeline(prof, veh, soc0, base["stops"]) if base["feasible"] \
        else None

    route.to_csv(os.path.join(RESULTS, "route_pune_goa.csv"), index=False)
    placed.to_csv(os.path.join(RESULTS, "charging_stations_placed.csv"),
                  index=False)
    if tl_base is not None:
        tl_base.to_csv(os.path.join(RESULTS, "charging_timeline_baseline.csv"),
                       index=False)
    if tl_opt is not None:
        tl_opt.to_csv(os.path.join(RESULTS, "charging_timeline_optimized.csv"),
                      index=False)
    with open(os.path.join(RESULTS, "charging_plans.json"), "w") as f:
        json.dump({"baseline": base, "optimized": opt}, f, indent=2,
                  default=float)

    if tl_base is not None and tl_opt is not None:
        visualize.plot_charging_plan(
            tl_base, tl_opt, placed, meta,
            fname=os.path.join(FIGS, "fig08_charging_plan.png"))
        visualize.plot_charging_compare(
            base, opt, fname=os.path.join(FIGS, "fig09_charging_compare.png"))
        print("[figures] 2 charging figures written")

    return dict(route=route, meta=meta, stations=placed, soc0=soc0,
                plan_base=base, plan_opt=opt,
                timeline_base=tl_base, timeline_opt=tl_opt)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true",
                    help="re-download route data (ignore cache)")
    ap.add_argument("--soc0", type=float, default=0.95,
                    help="start SOC fraction (default 0.95)")
    ap.add_argument("--no-charging", action="store_true",
                    help="skip the long-route charging demo")
    args = ap.parse_args()

    os.makedirs(RESULTS, exist_ok=True)
    os.makedirs(FIGS, exist_ok=True)
    veh = Vehicle()

    core, modes_res = run_core(veh, args.soc0, args.refresh)
    charging_res = None
    if not args.no_charging:
        try:
            charging_res = run_long(veh, args.soc0, args.refresh)
        except Exception as e:
            print(f"[long] charging demo skipped after error: {e}")

    dash = build_dashboard(core, modes_res, charging_res,
                           os.path.join(RESULTS, "dashboard.html"))
    print(f"\n[dashboard] {dash}")
    header("DONE")
    print(f"results : {RESULTS}")
    print(f"figures : {FIGS}")


if __name__ == "__main__":
    main()
