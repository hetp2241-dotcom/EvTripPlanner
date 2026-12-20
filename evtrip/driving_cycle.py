"""
Driving-cycle construction from real-time map data.

Turns the processed route table (distance, road class, speed limits, road
grade from a DEM) into a physically consistent time-speed driving cycle:

    v_target(s) = min( speed limit x congestion ,
                       mode cruise cap ,
                       curvature-based corner speed )

A backward pass enforces feasible deceleration before every speed drop
(corner, stop line, lower limit), a forward pass enforces the mode's
acceleration limit *and* the powertrain's power-limited acceleration at
speed.  Urban stop events (signals) are injected as dwell periods using the
congestion scenario's stop density.

The result is exported on a uniform dt grid ready for Simulink's
Driving Cycle Source block or the Python simulator.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import DRIVING_MODES, CONGESTION_SCENARIOS, CORNERING_A_LAT_MS2


def _heading_changes(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Absolute heading change rate [|rad/m|] between consecutive samples."""
    lat_r = np.radians(lat)
    dx = np.diff(lon) * 111320.0 * np.cos(lat_r[:-1])
    dy = np.diff(lat) * 111320.0
    hdg = np.unwrap(np.arctan2(dx, dy))
    dh = np.abs(np.diff(hdg))
    return np.concatenate([[0.0], dh / 10.0, [0.0]])  # grid assumed 10 m


def _corner_speeds(route: pd.DataFrame, a_lat: float) -> np.ndarray:
    """Curvature-limited speed [m/s] with a conservative 60 m look-ahead."""
    dtheta = _heading_changes(route["lat"].to_numpy(), route["lon"].to_numpy())
    # conservative window: a corner must be slow if it is within 60 m ahead
    win = 6  # cells of 10 m
    kappa = pd.Series(dtheta).rolling(win, min_periods=1).max().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        v = np.sqrt(a_lat / np.maximum(kappa, 1e-9))
    return np.clip(v, 0.0, 45.0)


_CLASS_PRIORITY = ["motorway", "trunk", "primary", "secondary",
                   "tertiary", "unclassified", "residential"]


def _smooth_classes(cls: np.ndarray, ds: float = 10.0,
                   window_m: float = 300.0) -> np.ndarray:
    """Majority-vote road class over a sliding window.

    The nearest-way match can flicker between parallel OSM ways (main
    carriageway vs. service road); smoothing stabilises congestion
    multipliers and stop-event detection.
    """
    win = max(3, int(window_m / ds) | 1)
    best = np.full(len(cls), None, dtype=object)
    best_count = np.full(len(cls), -1.0)
    for c in _CLASS_PRIORITY + [x for x in np.unique(cls)
                                if x not in _CLASS_PRIORITY]:
        cnt = np.convolve((cls == c).astype(float),
                          np.ones(win) / win, mode="same")
        upd = cnt > best_count
        best_count[upd] = cnt[upd]
        best[upd] = c
    return best


def _stop_events(route: pd.DataFrame, scenario: dict,
                 min_gap_m: float = 500.0,
                 min_run_m: float = 300.0) -> pd.DataFrame:
    """Rows of (s_m, dwell_s) stop events on urban road classes."""
    s = route["s_m"].to_numpy()
    cls = route["highway_class"].to_numpy()
    ds = float(s[1] - s[0])
    rows = []
    for road_class, spacing in scenario["stop_spacing_m"].items():
        mask = cls == road_class
        if not mask.any():
            continue
        idx = np.flatnonzero(mask)
        splits = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
        for run in splits:
            if len(run) * ds < min_run_m:
                continue                       # too short to hold signals
            s0 = s[run[0]]
            s1 = s[run[-1]]
            pos = np.arange(s0, s1, spacing)
            for p in pos:
                rows.append((p, scenario["stop_dwell_s"]))
    if not rows:
        return pd.DataFrame(columns=["s_m", "dwell_s"])
    rows.sort()
    # de-duplicate stop events closer than min_gap_m
    dedup = [rows[0]]
    for p, d in rows[1:]:
        if p - dedup[-1][0] >= min_gap_m:
            dedup.append((p, d))
    return pd.DataFrame(dedup, columns=["s_m", "dwell_s"])


def _power_limited_accel(veh, v_ms: np.ndarray) -> np.ndarray:
    """Max acceleration [m/s^2] the e-machine sustains at speed v."""
    p_w = veh.motor_peak_kw * 1000.0 * 0.92          # 92 % sustained derate
    denom = veh.test_mass_kg * np.maximum(np.asarray(v_ms, dtype=float), 1.0)
    a = np.where(np.asarray(v_ms, dtype=float) > 1.0, p_w / denom, 3.5)
    return np.minimum(a, 3.5)


def build_cycle(route: pd.DataFrame, veh, mode: str = "Normal",
                congestion: str = "offpeak", dt: float = 0.5) -> pd.DataFrame:
    """Build the time-speed driving cycle for a route/mode/scenario.

    Returns a DataFrame with columns
        t_s, v_ms, v_kmh, s_m, grade_rad, speed_limit_kmh, highway_class, stopped
    on a uniform dt time grid.
    """
    m = DRIVING_MODES[mode]
    scen = CONGESTION_SCENARIOS[congestion]

    ds = float(route["s_m"].iloc[1] - route["s_m"].iloc[0])
    s = route["s_m"].to_numpy()
    limit_ms = route["speed_limit_kmh"].to_numpy() / 3.6
    # smoothed classes (nearest-way matching can flicker between parallel ways)
    cls = _smooth_classes(route["highway_class"].to_numpy(), ds=ds)

    # --- target speed profile ------------------------------------------
    cap_ms = m["cruise_cap_kmh"] / 3.6
    # median-filter the limit profile (400 m window) to suppress flicker
    # from parallel-way matching (ramps/service roads); then protect major
    # classes from implausibly low matched limits (e.g. 40 km/h slipway tags
    # bleeding onto the main carriageway) with a 60 km/h floor.
    lim_win = max(3, int(round(400.0 / ds)) | 1)
    limit_ms = pd.Series(limit_ms).rolling(lim_win, center=True,
                                           min_periods=1).median().to_numpy()
    major = np.isin(cls, ["motorway", "trunk"])
    limit_ms = np.where(major & (limit_ms < 60.0 / 3.6), 80.0 / 3.6, limit_ms)
    if "traffic_factor" in route.columns:
        # TomTom supplies a live-vs-free-flow route ETA ratio, not speeds at
        # each point. Apply that route-wide factor to legal/vehicle speed caps.
        factor = np.clip(route["traffic_factor"].to_numpy(dtype=float), 0.35, 1.0)
        v_target = np.minimum(limit_ms, cap_ms) * factor
    else:
        mult = np.array([scen["mult"].get(c, scen["mult"]["default"])
                         for c in cls])
        v_target = np.minimum(limit_ms * mult, cap_ms)
    v_corner = _corner_speeds(route, CORNERING_A_LAT_MS2)
    v_target = np.minimum(v_target, v_corner)
    v_target = np.clip(v_target, 0.0, None)

    # --- stop events (signals / junction dwells) ------------------------
    stops = (_stop_events(route, scen) if "traffic_factor" not in route.columns
             else pd.DataFrame(columns=["s_m", "dwell_s"]))
    stop_cells = np.unique(
        np.searchsorted(s, stops["s_m"].to_numpy())) if len(stops) else np.array([], int)
    stop_cells = np.clip(stop_cells, 0, len(s) - 1)
    v_target[stop_cells] = 0.0

    # --- backward pass: deceleration feasibility ------------------------
    n = len(s)
    v_lim = v_target.copy()
    a_dec = m["decel_max_ms2"]
    for i in range(n - 2, -1, -1):
        v_next = v_lim[i + 1]
        v_lim[i] = min(v_lim[i], np.sqrt(v_next ** 2 + 2.0 * a_dec * ds))

    # --- forward pass: acceleration limits (mode + powertrain) ----------
    v = np.zeros(n)
    v[0] = 0.0
    a_mode = m["accel_max_ms2"]
    a_pow = _power_limited_accel(veh, v_lim)
    for i in range(1, n):
        v_prev = v[i - 1]
        v_cap_pow = np.sqrt(max(v_prev, 0.0) ** 2 +
                            2.0 * min(a_mode, _power_limited_accel(veh, v_prev)) * ds)
        v[i] = min(v_lim[i], v_cap_pow)
        if v[i] < 1e-3 and v_lim[i] < 1e-3:
            v[i] = 0.0

    # --- distance -> time conversion (with dwells) ----------------------
    dwell_s = float(scen["stop_dwell_s"])
    dwell_by_cell = {int(c): dwell_s for c in stop_cells}
    t_rows, v_rows, s_rows, g_rows, l_rows, c_rows, stop_rows = [], [], [], [], [], [], []
    t = 0.0
    for i in range(n):
        t_rows.append(t)
        v_rows.append(v[i])
        s_rows.append(s[i])
        g_rows.append(route["grade_rad"].iloc[i])
        l_rows.append(route["speed_limit_kmh"].iloc[i])
        c_rows.append(cls[i])
        is_stop = v[i] <= 1e-6 and int(i) in dwell_by_cell
        stop_rows.append(bool(is_stop))
        if is_stop:
            t += dwell_by_cell[int(i)]
            # constant zero-speed dwell period
            t_rows.append(t)
            v_rows.append(0.0)
            s_rows.append(s[i])
            g_rows.append(route["grade_rad"].iloc[i])
            l_rows.append(route["speed_limit_kmh"].iloc[i])
            c_rows.append(cls[i])
            stop_rows.append(True)
        v_mid = 0.5 * (v[i] + (v[i + 1] if i + 1 < n else v[i]))
        t += ds / max(v_mid, 0.5)          # floor 0.5 m/s at crawl

    raw = pd.DataFrame({
        "t_s": t_rows, "v_ms": v_rows, "s_m": s_rows, "grade_rad": g_rows,
        "speed_limit_kmh": l_rows, "highway_class": c_rows, "stopped": stop_rows,
    })

    # --- resample to the uniform dt grid ---------------------------------
    t_u = np.arange(0.0, raw["t_s"].iloc[-1] + dt, dt)
    cyc = pd.DataFrame({
        "t_s": t_u,
        "v_ms": np.interp(t_u, raw["t_s"], raw["v_ms"]),
        "s_m": np.interp(t_u, raw["t_s"], raw["s_m"]),
    })
    cyc["v_kmh"] = cyc["v_ms"] * 3.6
    cyc["grade_rad"] = np.interp(cyc["s_m"], s, route["grade_rad"].to_numpy())
    cyc["speed_limit_kmh"] = np.interp(cyc["s_m"], s,
                                       route["speed_limit_kmh"].to_numpy())
    cls_nearest = np.searchsorted(s, cyc["s_m"].to_numpy(), side="right") - 1
    cyc["highway_class"] = cls[np.clip(cls_nearest, 0, n - 1)]
    cyc["stopped"] = cyc["v_ms"] < 0.1
    return cyc


def cycle_summary(cyc: pd.DataFrame, dt: float = 0.5) -> dict:
    """Human-readable summary of a driving cycle."""
    v = cyc["v_ms"].to_numpy()
    moving = v > 0.5
    stopped = cyc["stopped"].to_numpy()
    events = int(np.sum(stopped[1:] & ~stopped[:-1]))  # rising edges
    return dict(
        duration_min=float(cyc["t_s"].iloc[-1] / 60.0),
        distance_km=float(cyc["s_m"].iloc[-1] / 1000.0),
        avg_speed_kmh=float(np.mean(v[moving]) * 3.6) if moving.any() else 0.0,
        max_speed_kmh=float(np.max(v) * 3.6),
        stop_count=events,
        stopped_time_min=float(np.sum(stopped) * dt / 60.0),
    )
