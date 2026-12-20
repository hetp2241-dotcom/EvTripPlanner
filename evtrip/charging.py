"""
Charging-stop planning for long trips (Advanced Extension 2).

Inputs
------
- route table + a Normal-mode simulation of that route, which provides
      E(s)  cumulative net battery energy consumption [Wh]
      T(s)  cumulative driving time
- a charging-station table (CSV): name, operator, lat, lon, max_kw,
  price_inr_per_kwh  (real corridor data or OpenChargeMap with a key)

Planners
--------
- `plan_baseline`     : naive "drive until the reserve, then charge to 80 %"
- `optimize_charging`: dynamic programming over a discretised SOC grid.
  Node i = station i (node 0 = origin, node K+1 = destination).
  State: SOC on arrival at node i.  Decisions at a station: charge target
  SOC and which further node to drive to next (skipping allowed).
  Objective (all in "minute" units):
      min_time   : charge minutes
      min_cost   : energy cost  (with a tiny time tie-break)
      balanced   : charge minutes + rupees / (value_of_time / 60)

The charge-time model integrates the pack's DC taper curve, capped by the
station's power, plus a fixed plug-in overhead per stop.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Vehicle
from .bev_model import charge_power_kw


# ==========================================================================
# Stations
# ==========================================================================
STATION_COLUMNS = ["name", "operator", "lat", "lon", "max_kw",
                   "price_inr_per_kwh", "source"]
REQUIRED_COLUMNS = ["name", "operator", "max_kw", "price_inr_per_kwh"]


def load_stations(csv_path: str) -> pd.DataFrame:
    """Load a station table.

    Accepts either a fully-geocoded file (lat/lon columns) or a town-based
    file with a `town_query` column that `run_all.geocode_stations` resolves
    through Nominatim before `place_stations` is called.
    """
    df = pd.read_csv(csv_path)
    missing = set(REQUIRED_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"station file missing columns: {missing}")
    if not ({"lat", "lon"} <= set(df.columns)) and "town_query" not in df.columns:
        raise ValueError("station file needs either lat/lon or town_query")
    return df


def place_stations(stations: pd.DataFrame, route: pd.DataFrame,
                   max_off_route_km: float = 2.0) -> pd.DataFrame:
    """Project stations onto the route (nearest route sample)."""
    s_route = route["s_m"].to_numpy()
    lat_r = np.radians(route["lat"].to_numpy())
    lon_r = np.radians(route["lon"].to_numpy())
    coslat = np.cos(lat_r.mean())
    out = []
    for _, st in stations.iterrows():
        dlat = lat_r - np.radians(st["lat"])
        dlon = (lon_r - np.radians(st["lon"])) * coslat
        d2 = dlat ** 2 + dlon ** 2
        i = int(np.argmin(d2))
        dist_m = np.sqrt(d2[i]) * 6371000.0
        if dist_m <= max_off_route_km * 1000.0:
            row = dict(st)
            row["s_km"] = s_route[i] / 1000.0
            row["off_route_m"] = dist_m
            out.append(row)
    if not out:
        return pd.DataFrame(columns=["name", "operator", "lat", "lon",
                                     "max_kw", "price_inr_per_kwh",
                                     "source", "power_assumed", "curated",
                                     "s_km", "off_route_m"])
    df = pd.DataFrame(out).sort_values("s_km").reset_index(drop=True)
    return df


# ==========================================================================
# Route energy/time profile from a simulation
# ==========================================================================
def energy_time_profile(sim: dict) -> pd.DataFrame:
    """Cumulative net battery energy [Wh] and time [s] vs s_m."""
    ts = sim["ts"]
    s = np.maximum.accumulate(ts["s_m"].to_numpy())
    p = ts["p_batt_kw"].to_numpy() * 1000.0          # W
    dt = float(ts["t_s"].iloc[1] - ts["t_s"].iloc[0])
    e_cum = np.concatenate([[0.0], np.cumsum(p[:-1] * dt / 3600.0)])  # Wh
    t_cum = ts["t_s"].to_numpy() - ts["t_s"].iloc[0]
    return pd.DataFrame({"s_m": s, "e_wh": e_cum, "t_s": t_cum})


def _soc_at_s(prof: pd.DataFrame, s_m: float, soc0: float, veh: Vehicle,
              s_from: float = 0.0) -> float:
    """SOC at s_m, having departed s_from with soc0."""
    e = np.interp(s_m, prof["s_m"], prof["e_wh"]) - \
        np.interp(s_from, prof["s_m"], prof["e_wh"])
    return soc0 - e / 1000.0 / veh.usable_kwh


# ==========================================================================
# Charge-time model (fast, table-based)
# ==========================================================================
def charge_time_table(veh: Vehicle, power_cap_kw: float,
                      soc_grid: np.ndarray) -> tuple:
    """Cumulative minutes & grid kWh from SOC=0.05 to each grid level.

    Note: values are *pure* charging time; the plug-in overhead is added
    once per stop by the callers.
    """
    fine = np.arange(0.05, 1.0001, 0.0025)
    kw = np.asarray(charge_power_kw(veh, fine), dtype=float)
    kw = np.clip(np.minimum(kw, power_cap_kw), 3.0, None)
    d_pack_kwh = np.diff(fine) * veh.usable_kwh          # len = len(fine)-1
    cum_min = np.concatenate(
        [[0.0], np.cumsum(d_pack_kwh / kw[:-1] * 60.0)])
    cum_grid = np.concatenate(
        [[0.0], np.cumsum(d_pack_kwh)]) / veh.charge_efficiency
    t_at = np.interp(soc_grid, fine, cum_min)
    g_at = np.interp(soc_grid, fine, cum_grid)
    return t_at, g_at


# ==========================================================================
# Baseline planner
# ==========================================================================
def plan_baseline(stations: pd.DataFrame, prof: pd.DataFrame, veh: Vehicle,
                  soc0: float) -> dict:
    """Naive: run to the reserve, then fast-charge to 80 % at the last
    station before the reserve is hit."""
    reserve = veh.soc_reserve
    s_end = float(prof["s_m"].iloc[-1])
    stops = []
    soc = soc0
    s_now = 0.0
    t_charge = 0.0
    cost = 0.0
    guard = 0
    while _soc_at_s(prof, s_end, soc, veh, s_from=s_now) < reserve:
        guard += 1
        if guard > 12 or stations.empty:
            return {"feasible": False, "stops": stops,
                    "note": "baseline: no usable station before reserve"}
        # where does the reserve get hit, measured from the current position?
        e_wh = prof["e_wh"].to_numpy() - np.interp(s_now, prof["s_m"],
                                                   prof["e_wh"])
        soc_profile = soc - e_wh / 1000.0 / veh.usable_kwh
        below = np.flatnonzero(soc_profile < reserve)
        s_star = float(prof["s_m"].iloc[below[0]]) if len(below) else s_end
        cands = stations[(stations["s_km"] * 1000.0 > s_now + 1.0) &
                         (stations["s_km"] * 1000.0 <= s_star + 1000.0)]
        if cands.empty:
            return {"feasible": False, "stops": stops,
                    "note": "baseline: no station before reserve is hit"}
        st = cands.iloc[-1]
        soc_arr = _soc_at_s(prof, st["s_km"] * 1000.0, soc, veh, s_from=s_now)
        target = 0.80
        tt, gg = charge_time_table(veh, float(st["max_kw"]),
                                   np.array([soc_arr, target]))
        minutes = max(tt[1] - tt[0], 0.0) + veh.charge_plug_overhead_min
        grid_kwh = max(gg[1] - gg[0], 0.0)
        stops.append(dict(name=st["name"], operator=st["operator"],
                          s_km=float(st["s_km"]), arrive_soc=float(soc_arr),
                          depart_soc=target, minutes=float(minutes),
                          grid_kwh=float(grid_kwh),
                          cost_inr=float(grid_kwh * st["price_inr_per_kwh"]),
                          power_kw=float(st["max_kw"])))
        t_charge += minutes
        cost += stops[-1]["cost_inr"]
        soc = target
        s_now = st["s_km"] * 1000.0
    soc_end = _soc_at_s(prof, s_end, soc, veh, s_from=s_now)
    return {"feasible": True, "stops": stops, "charge_min": t_charge,
            "cost_inr": cost, "soc_end": float(soc_end),
            "note": "drive-to-reserve, charge to 80 %"}


# ==========================================================================
# DP planner
# ==========================================================================
def optimize_charging(stations: pd.DataFrame, prof: pd.DataFrame, veh: Vehicle,
                      soc0: float, objective: str = "balanced",
                      vot_inr_per_h: float = 400.0,
                      soc_step: float = 0.005) -> dict:
    if objective not in ("min_time", "min_cost", "balanced"):
        raise ValueError(objective)

    reserve = veh.soc_reserve
    usable = veh.usable_kwh
    soc_lo, soc_hi = reserve, 0.95
    grid = np.round(np.arange(soc_lo, soc_hi + 1e-9, soc_step), 6)
    ng = len(grid)
    BIG = 1e12
    ovh = veh.charge_plug_overhead_min

    # ---- route energy & drive time between nodes --------------------------
    s_end = float(prof["s_m"].iloc[-1])
    s_nodes = np.concatenate(
        [[0.0], stations["s_km"].to_numpy() * 1000.0, [s_end]])
    ns = len(s_nodes)                      # 0=origin, 1..K stations, K+1=dest
    e_wh_prof = prof["e_wh"].to_numpy()
    t_prof = prof["t_s"].to_numpy()
    s_prof = prof["s_m"].to_numpy()
    E = np.zeros((ns, ns))                 # kWh
    Tm = np.zeros((ns, ns))                # minutes
    for i in range(ns):
        for j in range(i + 1, ns):
            E[i, j] = (np.interp(s_nodes[j], s_prof, e_wh_prof) -
                       np.interp(s_nodes[i], s_prof, e_wh_prof)) / 1000.0
            Tm[i, j] = (np.interp(s_nodes[j], s_prof, t_prof) -
                        np.interp(s_nodes[i], s_prof, t_prof)) / 60.0

    # ---- per-station charge tables (node i uses station i-1) --------------
    t_tab = np.zeros((ns, ng))
    g_tab = np.zeros((ns, ng))
    for i in range(1, ns - 1):
        t_tab[i], g_tab[i] = charge_time_table(
            veh, float(stations.iloc[i - 1]["max_kw"]), grid)

    # objective weights (minutes per unit)
    if objective == "min_time":
        w_t, w_c = 1.0, 1e-7
    elif objective == "min_cost":
        w_t, w_c = 1e-7, 1.0
    else:                                   # balanced
        w_t, w_c = 1.0, 60.0 / vot_inr_per_h

    # ---- backward DP ------------------------------------------------------
    V = np.full((ns, ng), BIG)             # value from node i, arrival soc g
    choice = [[None] * ng for _ in range(ns)]
    V[ns - 1] = np.where(grid >= reserve - 1e-9, 0.0, BIG)

    for i in range(ns - 2, -1, -1):
        can_charge = (i > 0) and (i < ns - 1)
        # charge matrices [arrival a, target tg]
        if can_charge:
            dt_m = t_tab[i][None, :] - t_tab[i][:, None]      # (a,tg) minutes
            dg_k = g_tab[i][None, :] - g_tab[i][:, None]      # (a,tg) grid kWh
            price = float(stations.iloc[i - 1]["price_inr_per_kwh"])
            charge_min = np.where(dt_m > 1e-9, dt_m + ovh, 0.0)
            charge_obj = w_t * charge_min + w_c * dg_k * price
        for j in range(i + 1, ns):
            arr = grid - E[i, j] / usable                    # arrival at j per tg
            arr_idx = np.clip(np.searchsorted(grid, arr), 0, ng - 1)
            feas = arr >= reserve - 1e-9
            v_next = np.where(feas, V[j][arr_idx], BIG)      # f(tg)
            drive_obj = w_t * Tm[i, j]
            if not can_charge:
                # origin node: no charging, depart at arrival SOC (soc0)
                cand = drive_obj + v_next
                better = cand < V[i]
                if better.any():
                    V[i] = np.where(better, cand, V[i])
                    for a in np.flatnonzero(better):
                        choice[i][a] = (j, a)
                continue
            # obj(a, tg) = charge_obj(a, tg) + drive + v_next(tg)
            obj = charge_obj + drive_obj + v_next[None, :]
            obj = np.where(dt_m > -1e-9, obj, BIG)           # tg >= a only
            best_tg = np.argmin(obj, axis=1)
            best_val = obj[np.arange(ng), best_tg]
            better = best_val < V[i]
            if better.any():
                V[i] = np.where(better, best_val, V[i])
                for a in np.flatnonzero(better):
                    choice[i][a] = (j, int(best_tg[a]))

    # ---- start evaluation -------------------------------------------------
    a0 = int(np.clip(np.searchsorted(grid, soc0), 0, ng - 1))
    if V[0][a0] >= BIG / 2:
        return {"feasible": False,
                "note": "no feasible charging plan with the given stations"}

    # ---- reconstruct ------------------------------------------------------
    stops = []
    i, a = 0, a0
    guard = 0
    while i < ns - 1 and guard < 40:
        guard += 1
        ch = choice[i][a]
        if ch is None:
            break
        j, tg = ch
        if 0 < i < ns - 1 and tg > a:                       # charging stop
            st = stations.iloc[i - 1]
            minutes = (t_tab[i][tg] - t_tab[i][a]) + ovh
            grid_kwh = g_tab[i][tg] - g_tab[i][a]
            stops.append(dict(
                name=st["name"], operator=st["operator"],
                s_km=float(st["s_km"]), arrive_soc=float(grid[a]),
                depart_soc=float(grid[tg]), minutes=float(minutes),
                grid_kwh=float(grid_kwh),
                cost_inr=float(grid_kwh * st["price_inr_per_kwh"]),
                power_kw=float(st["max_kw"])))
        a = int(np.clip(np.searchsorted(
            grid, grid[tg] - E[i, j] / usable), 0, ng - 1))
        i = j

    charge_min = sum(s["minutes"] for s in stops)
    cost_inr = sum(s["cost_inr"] for s in stops)
    drive_min = float(t_prof[-1]) / 60.0
    if stops:
        soc_end = _soc_at_s(prof, s_end, stops[-1]["depart_soc"], veh,
                            s_from=stops[-1]["s_km"] * 1000.0)
    else:
        soc_end = _soc_at_s(prof, s_end, soc0, veh)
    return {
        "feasible": True, "objective": objective, "stops": stops,
        "charge_min": float(charge_min), "drive_min": drive_min,
        "total_min": float(drive_min + charge_min),
        "cost_inr": float(cost_inr), "soc_end": float(soc_end),
    }


# ==========================================================================
# Timeline for plotting
# ==========================================================================
def plan_timeline(prof: pd.DataFrame, veh: Vehicle, soc0: float,
                  stops: list) -> pd.DataFrame:
    """SOC and clock along the trip, including charging plateaus."""
    rows = []
    t = 0.0
    soc = soc0
    bounds = [0.0] + [s["s_km"] * 1000.0 for s in stops] + \
        [float(prof["s_m"].iloc[-1])]
    for k, (a, b) in enumerate(zip(bounds[:-1], bounds[1:])):
        e_a = np.interp(a, prof["s_m"], prof["e_wh"])
        t_a = np.interp(a, prof["s_m"], prof["t_s"])
        ss = np.linspace(a, b, 80)
        for s_m in ss:
            t_s = np.interp(s_m, prof["s_m"], prof["t_s"]) - t_a
            e_wh = np.interp(s_m, prof["s_m"], prof["e_wh"]) - e_a
            rows.append((t + t_s, s_m / 1000.0,
                         soc - e_wh / 1000.0 / veh.usable_kwh, "drive"))
        t += np.interp(b, prof["s_m"], prof["t_s"]) - t_a
        soc = soc - (np.interp(b, prof["s_m"], prof["e_wh"]) - e_a) / \
            1000.0 / veh.usable_kwh
        if k < len(stops):
            st = stops[k]
            t += st["minutes"]
            rows.append((t, st["s_km"], st["depart_soc"], "charge_end"))
            soc = st["depart_soc"]
    return pd.DataFrame(rows, columns=["t_min", "s_km", "soc", "phase"])
