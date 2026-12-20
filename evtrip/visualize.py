"""
Matplotlib figures for the BEV trip-planning workflow.

All figures use the Okabe-Ito colour-blind-safe palette, 150 dpi PNG
output into results/figures/.  Figure list:

  1. fig01_route_map          - route coloured by elevation
  2. fig02_elevation_profile  - elevation, grade and speed limits
  3. fig03_driving_cycle      - constructed v(t) vs limit envelope
  4. fig04_soc_modes          - SOC traces, Eco/Normal/Sport
  5. fig05_energy_breakdown   - energy components per mode
  6. fig06_mode_dashboard    - Wh/km, cost, duration, regen share
  7. fig07_power_flow         - battery power / regen pulses (Normal)
  8. fig08_charging_plan      - SOC vs distance, baseline vs optimized
  9. fig09_charging_compare   - stop time / cost / total time bars
"""
from __future__ import annotations

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

C = dict(blue="#0072B2", orange="#E69F00", green="#009E73",
         verm="#D55E00", pink="#CC79A7", sky="#56B4E9", yellow="#F0E442",
         black="#000000", grey="#7f7f7f")
MODE_COLORS = {"Eco": C["green"], "Normal": C["blue"], "Sport": C["verm"]}

plt.rcParams.update({
    "figure.dpi": 150, "savefig.dpi": 150,
    "font.size": 9.5, "axes.titlesize": 10.5, "axes.labelsize": 9.5,
    "axes.grid": True, "grid.alpha": 0.28, "grid.linewidth": 0.5,
    "axes.spines.top": False, "axes.spines.right": False,
    "legend.frameon": False, "figure.constrained_layout.use": True,
})


def _km(x): return np.asarray(x) / 1000.0


# --------------------------------------------------------------------------
def plot_route_map(route: pd.DataFrame, meta, stations=None, fname=None,
                   title_suffix=""):
    fig, ax = plt.subplots(figsize=(8.2, 5.6))
    sc = ax.scatter(route["lon"], route["lat"], c=route["ele_m"],
                    s=1.2, cmap="terrain", zorder=2)
    ax.plot(route["lon"], route["lat"], color="k", lw=0.25, alpha=0.35, zorder=1)
    cb = fig.colorbar(sc, ax=ax, pad=0.01, aspect=28)
    cb.set_label("Elevation [m] (Copernicus DEM)")
    ax.plot(route["lon"].iloc[0], route["lat"].iloc[0], marker="*",
            color=C["blue"], ms=14, zorder=5, label=f"Origin: {meta.origin}")
    ax.plot(route["lon"].iloc[-1], route["lat"].iloc[-1], marker="*",
            color=C["verm"], ms=14, zorder=5, label=f"Destination: {meta.destination}")
    if stations is not None and len(stations):
        ax.scatter(stations["lon"], stations["lat"], marker="s", s=26,
                   color=C["orange"], edgecolor="k", lw=0.4, zorder=6,
                   label="DC fast chargers")
    ax.set_xlabel("Longitude [deg E]")
    ax.set_ylabel("Latitude [deg N]")
    ax.set_title(f"Simulated route - {meta.origin} to {meta.destination} "
                 f"({meta.osrm_distance_km:.0f} km){title_suffix}")
    ax.legend(loc="upper right", fontsize=8.5)
    ax.set_aspect(1.0 / np.cos(np.radians(route["lat"].mean())))
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_elevation_profile(route: pd.DataFrame, cyc: pd.DataFrame, meta,
                           fname=None):
    fig, ax = plt.subplots(figsize=(8.2, 3.6))
    s = _km(route["s_m"])
    ax.fill_between(s, route["ele_m"], color=C["sky"], alpha=0.45, lw=0)
    ax.plot(s, route["ele_m"], color=C["blue"], lw=1.2, label="Elevation (DEM)")
    ax2 = ax.twinx()
    ax2.plot(_km(cyc["s_m"]), cyc["v_kmh"], color=C["verm"], lw=0.8, alpha=0.85,
             label="Driving-cycle speed")
    ax2.set_ylabel("Speed [km/h]", color=C["verm"])
    ax2.tick_params(axis="y", colors=C["verm"])
    ax2.grid(False)
    ax.set_xlabel("Distance along route [km]")
    ax.set_ylabel("Elevation [m]")
    ax.set_title(f"Elevation profile and simulated speed - {meta.origin} to "
                 f"{meta.destination}")
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper center", fontsize=8.5)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_driving_cycle(cyc: pd.DataFrame, meta, fname=None):
    fig, ax = plt.subplots(figsize=(8.2, 3.4))
    ax.plot(cyc["t_s"] / 60.0, cyc["v_kmh"], color=C["blue"], lw=0.7,
            label="Cycle speed")
    ax.plot(cyc["t_s"] / 60.0, cyc["speed_limit_kmh"], color=C["grey"],
            lw=0.6, ls="--", alpha=0.8, label="Speed limit (OSM)")
    stop = cyc["stopped"].to_numpy()
    if stop.any():
        edges = np.flatnonzero(stop[:-1] != stop[1:])
        for e in edges[::2]:
            ax.axvspan(cyc["t_s"].iloc[e] / 60.0,
                       cyc["t_s"].iloc[min(e + 1, len(cyc) - 1)] / 60.0,
                       color=C["pink"], alpha=0.30, lw=0)
    ax.set_xlabel("Time [min]")
    ax.set_ylabel("Speed [km/h]")
    ax.set_title(f"Constructed driving cycle from real-time map data "
                 f"({meta.origin} to {meta.destination})")
    ax.legend(loc="upper left", fontsize=8.5)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_soc_modes(mode_results: dict, reserve_pct=10.0, fname=None):
    fig, ax = plt.subplots(figsize=(8.2, 3.8))
    for mode, res in mode_results.items():
        ts = res["ts"]
        ax.plot(_km(ts["s_m"]), ts["soc_pct"],
                color=MODE_COLORS.get(mode, C["black"]),
                lw=1.0, label=f"{mode} (end {ts['soc_pct'].iloc[-1]:.1f} %)")
    ax.axhline(reserve_pct, color=C["verm"], ls="--", lw=0.9, alpha=0.8)
    ax.text(2, reserve_pct + 1.2, "10 % planning reserve", color=C["verm"],
            fontsize=8)
    ax.set_xlabel("Distance along route [km]")
    ax.set_ylabel("Battery state of charge [%]")
    ax.set_title("State of charge along the trip - driving-mode comparison")
    ax.legend(loc="lower left", fontsize=8.5)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_energy_breakdown(mode_results: dict, fname=None):
    comp = ["aero", "rolling", "grade_net", "accel_kinetic", "aux",
            "motor_loss", "friction_brake"]
    labels = ["Aerodynamic", "Rolling", "Grade (net)", "Kinetic (accel)",
              "Auxiliaries", "E-drive losses", "Friction brakes"]
    comp_colors = [C["sky"], C["blue"], C["pink"], C["yellow"], C["orange"],
                   C["verm"], C["black"]]
    fig, ax = plt.subplots(figsize=(8.2, 3.8))
    modes = list(mode_results.keys())
    bottom = np.zeros(len(modes))
    for k, lab, col in zip(comp, labels, comp_colors):
        vals = np.array([max(mode_results[m]["metrics"]
                             ["energy_breakdown_kwh"][k], 0.0)
                         for m in modes])
        ax.bar(modes, vals, bottom=bottom, label=lab, color=col, width=0.55)
        bottom += vals
    regen = np.array([mode_results[m]["metrics"]["regen_recovered_kwh"]
                      for m in modes])
    ax.bar(modes, -regen, color=C["sky"], width=0.55,
           label="Regen recovered (credit)")
    for i, m in enumerate(modes):
        net = mode_results[m]["metrics"]["battery_energy_net_kwh"]
        ax.text(i, bottom[i] + 0.3, f"net {net:.1f} kWh",
                ha="center", fontsize=8.5)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel("Energy [kWh]")
    ax.set_title("Where the energy goes - per driving mode (battery-out components; "
                 "regen shown as credit)")
    ax.legend(loc="center left", bbox_to_anchor=(1.01, 0.5), fontsize=8)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_mode_dashboard(mode_results: dict, fname=None):
    modes = list(mode_results.keys())
    whkm = [mode_results[m]["metrics"]["consumption_wh_per_km"] for m in modes]
    cost = [mode_results[m]["metrics"]["cost_inr"] for m in modes]
    dur = [mode_results[m]["metrics"]["duration_h"] for m in modes]
    socdrop = [mode_results[m]["metrics"]["soc_drop_pct"] for m in modes]
    regen_share = [100.0 * mode_results[m]["metrics"]["regen_recovered_kwh"] /
                   max(mode_results[m]["metrics"]["battery_energy_out_kwh"], 1e-9)
                   for m in modes]

    fig, axes = plt.subplots(1, 5, figsize=(11.6, 3.0))
    data = [(whkm, "Consumption\n[Wh/km]", "%.0f"),
            (cost, "Trip cost\n[INR, 8/kWh]", "%.0f"),
            (dur, "Duration\n[h]", "%.2f"),
            (socdrop, "SOC drop\n[% pts]", "%.1f"),
            (regen_share, "Regen share of\nbattery-out [%]", "%.1f")]
    for ax, (vals, lab, fmt) in zip(axes, data):
        bars = ax.bar(modes, vals, width=0.6,
                      color=[MODE_COLORS.get(m, C["black"]) for m in modes])
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v, fmt % v, ha="center",
                    va="bottom", fontsize=8)
        ax.set_title(lab, fontsize=9)
        ax.tick_params(axis="x", labelsize=8)
        ax.set_ylim(0, max(vals) * 1.18)
    fig.suptitle("Driving-mode comparison - key performance indicators",
                 fontsize=11)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_power_flow(sim: dict, fname=None):
    ts = sim["ts"]
    fig, ax = plt.subplots(figsize=(8.2, 3.6))
    ax.plot(ts["t_s"] / 60.0, ts["p_batt_kw"], color=C["blue"], lw=0.55,
            label="Battery power (+ discharge / - regen)")
    ax.fill_between(ts["t_s"] / 60.0, ts["p_batt_kw"], 0,
                    where=ts["p_batt_kw"] < 0, color=C["green"], alpha=0.5, lw=0)
    ax.axhline(0, color="k", lw=0.7)
    ax.set_xlabel("Time [min]")
    ax.set_ylabel("Electrical power [kW]")
    ax.set_title("Battery power over the trip (regeneration shaded green)")
    ax.legend(loc="upper left", fontsize=8.5)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_charging_plan(tl_base: pd.DataFrame, tl_opt: pd.DataFrame,
                       stations_used: pd.DataFrame, meta, fname=None):
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    ax.plot(tl_base["s_km"], tl_base["soc"] * 100.0, color=C["grey"], lw=1.3,
            ls="--", label="Baseline (charge-to-80 % when low)")
    ax.plot(tl_opt["s_km"], tl_opt["soc"] * 100.0, color=C["blue"], lw=1.5,
            label="DP-optimized plan")
    ax.axhline(10.0, color=C["verm"], ls=":", lw=1.0)
    ax.text(2, 11.5, "10 % reserve", color=C["verm"], fontsize=8)
    if len(stations_used):
        ax.scatter(stations_used["s_km"], np.zeros(len(stations_used)) + 2.5,
                   marker="^", s=42, color=C["orange"], edgecolor="k", lw=0.4,
                   zorder=5, label="Candidate DC chargers")
    ax.set_xlabel("Distance along route [km]")
    ax.set_ylabel("State of charge [%]")
    ax.set_title(f"Charging plan on {meta.origin} - {meta.destination} "
                 f"({meta.osrm_distance_km:.0f} km)")
    ax.set_ylim(0, 105)
    ax.legend(loc="lower left", fontsize=8.5)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig


# --------------------------------------------------------------------------
def plot_charging_compare(base_plan: dict, opt_plan: dict, fname=None):
    fig, axes = plt.subplots(1, 3, figsize=(9.6, 3.0))
    rows = [("Baseline", base_plan, C["grey"]), ("DP-optimized", opt_plan,
                                                C["blue"])]
    # stop time
    vals = [p.get("charge_min", 0.0) for _, p, _ in rows]
    axes[0].bar(["Baseline", "Optimized"], vals, color=[C["grey"], C["blue"]],
               width=0.55)
    for i, v in enumerate(vals):
        axes[0].text(i, v, f"{v:.0f} min", ha="center", va="bottom", fontsize=8.5)
    axes[0].set_title("Stopped time")
    # cost
    vals = [p.get("cost_inr", 0.0) for _, p, _ in rows]
    axes[1].bar(["Baseline", "Optimized"], vals, color=[C["grey"], C["blue"]],
                width=0.55)
    for i, v in enumerate(vals):
        axes[1].text(i, v, f"Rs {v:.0f}", ha="center", va="bottom", fontsize=8.5)
    axes[1].set_title("Charging cost")
    # total
    base_total = base_plan.get("drive_min", 0) + base_plan.get("charge_min", 0)
    opt_total = opt_plan.get("total_min", base_total)
    axes[2].bar(["Baseline", "Optimized"], [base_total, opt_total],
               color=[C["grey"], C["blue"]], width=0.55)
    for i, v in enumerate([base_total, opt_total]):
        axes[2].text(i, v, f"{v / 60.0:.1f} h", ha="center", va="bottom",
                     fontsize=8.5)
    axes[2].set_title("Total trip time")
    fig.suptitle("Baseline vs optimized charging strategy", fontsize=11)
    if fname:
        fig.savefig(fname)
        plt.close(fig)
    return fig
