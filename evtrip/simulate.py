"""
BEV trip simulation over a driving cycle.

Backward-kinematic longitudinal simulation:

    cycle v(t), s(t), grade(s)
      -> wheel force  F = m*a + m*g*sin(theta) + Crr*m*g*cos(theta) + 0.5*rho*Cd*A*v^2
      -> motor shaft torque/speed (single-speed reducer)
      -> PMSM loss model (copper + iron) with inverter efficiency
      -> regenerative braking: battery/motor limits + driver brake-blending
      -> battery terminal power -> DC current -> SOC integration

Outputs full time series (for plots / Simulink comparison) and a metrics
dict (energy, Wh/km, SOC drop, cost, range estimate, energy breakdown).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import DRIVING_MODES, Vehicle
from .bev_model import (motor_power_loss, pack_current_for_power, ocv_pack,
                        r_discharge, regen_power_limit)


def simulate_trip(cyc: pd.DataFrame, veh: Vehicle, mode: str = "Normal",
                  soc0: float = 0.95) -> dict:
    """Simulate the trip; returns {'ts': DataFrame, 'metrics': dict}."""
    m = DRIVING_MODES[mode]
    dt = float(cyc["t_s"].iloc[1] - cyc["t_s"].iloc[0])
    t = cyc["t_s"].to_numpy()
    v = cyc["v_ms"].to_numpy()
    s = cyc["s_m"].to_numpy()
    grade = cyc["grade_rad"].to_numpy()
    a = np.gradient(v, t)                       # m/s^2 (cycle derivative)

    mass = veh.test_mass_kg
    g = veh.gravity
    F_aero = 0.5 * veh.air_density * veh.cd * veh.frontal_area_m2 * v ** 2
    F_roll = veh.crr * mass * g * np.cos(grade)
    F_grade = mass * g * np.sin(grade)
    F_accel = mass * a
    F_req = F_aero + F_roll + F_grade + F_accel        # N at wheels

    P_wheel = F_req * v                                 # W, signed
    omega_wheel = v / veh.wheel_radius_m
    omega_m = omega_wheel * veh.final_drive_ratio
    r = veh.wheel_radius_m
    G = veh.final_drive_ratio
    eta_fd = veh.final_drive_eff

    n = len(t)
    soc = np.empty(n)
    p_batt = np.empty(n)
    i_batt = np.empty(n)
    v_term = np.empty(n)
    p_regen = np.zeros(n)
    p_fric = np.zeros(n)
    p_mot_loss = np.zeros(n)

    soc_now = float(soc0)
    cap_ah = veh.usable_kwh * 1000.0 / veh.pack_nominal_v      # Ah
    p_aux = veh.aux_base_w + m["hvac_w"]

    soc_min = soc_now
    for k in range(n):
        vk = max(v[k], 0.0)
        pw = P_wheel[k]

        if pw >= 0.0:
            # ---- traction path ------------------------------------------
            p_mech = pw / eta_fd if vk > 0 else 0.0
            torque = (p_mech / omega_m[k]) if omega_m[k] > 1.0 else 0.0
            if omega_m[k] <= 1.0:
                torque = (F_req[k] * r / G) if F_req[k] > 0 else 0.0
            loss = motor_power_loss(veh, torque, omega_m[k]) if omega_m[k] > 1.0 \
                else (veh.motor_loss_c0_w if F_req[k] > 0 else 0.0)
            p_mot_loss[k] = loss
            p_elec = (p_mech + loss) / veh.inverter_eff if vk > 0 else p_aux
            if vk <= 1e-3:
                p_elec = p_aux                              # stationary: aux only
        else:
            # ---- braking path -------------------------------------------
            p_brake_wheel = -pw                             # > 0
            # driver brake-blending target (mode behaviour)
            target_wheel = m["regen_frac"] * p_brake_wheel
            # motor + battery ceiling (electrical side)
            cap_elec = regen_power_limit(veh, vk, soc_now) * 1000.0
            # wheel -> electrical conversion, loss model included
            p_mech_in = target_wheel * eta_fd
            torque_g = (p_mech_in / omega_m[k]) if omega_m[k] > 1.0 else 0.0
            loss = motor_power_loss(veh, torque_g, omega_m[k])
            p_gen_elec = max(p_mech_in - loss, 0.0) * veh.inverter_eff
            p_regen_elec = min(p_gen_elec, cap_elec)
            # map the electrical cap back to wheel power for friction split
            if p_gen_elec > 0:
                wheel_share = p_regen_elec / p_gen_elec
                p_wheel_regen = target_wheel * wheel_share
            else:
                p_wheel_regen = 0.0
            p_fric[k] = p_brake_wheel - p_wheel_regen
            p_regen[k] = p_regen_elec
            p_mot_loss[k] = loss
            p_elec = -p_regen_elec

        pb = p_elec + p_aux                                # terminal power, W
        p_batt[k] = pb
        cur = float(pack_current_for_power(veh, pb, soc_now))
        i_batt[k] = cur
        voc = float(ocv_pack(veh, soc_now))
        v_term[k] = voc - cur * (r_discharge(veh, soc_now) if cur >= 0
                                 else veh.r_charge_ohm)
        # integrate SOC (Ah-based)
        soc_now -= cur / (3600.0 * cap_ah) * dt
        soc_now = min(max(soc_now, 0.0), 1.0)
        soc[k] = soc_now
        soc_min = min(soc_min, soc_now)

    # ------------------------------------------------------------------
    # energy accounting
    # ------------------------------------------------------------------
    wh = dt / 3600.0
    e_batt_net = np.sum(p_batt) * wh                       # net Wh (discharge+)
    e_batt_out = np.sum(np.maximum(p_batt, 0.0)) * wh
    e_batt_in = np.sum(np.maximum(-p_batt, 0.0)) * wh
    e_fric = np.sum(p_fric) * wh
    e_regen = np.sum(p_regen) * wh
    e_aero = np.sum(F_aero * v) * wh
    e_roll = np.sum(F_roll * v) * wh
    e_grade = np.sum(F_grade * v) * wh                     # + climbing
    e_accel = np.sum(np.maximum(F_accel, 0.0) * v) * wh
    e_aux = p_aux * t[-1] * wh
    e_motor = np.sum(p_mot_loss) * wh

    dist_km = (s[-1] - s[0]) / 1000.0
    if dist_km <= 0:
        raise ValueError("cycle has zero distance")

    grid_kwh = e_batt_net / 1000.0 / veh.charge_efficiency  # refill at home
    cost_inr = grid_kwh * veh.home_tariff_inr_per_kwh

    metrics = dict(
        mode=mode,
        distance_km=float(dist_km),
        duration_h=float(t[-1] / 3600.0),
        soc_start=float(soc0),
        soc_end=float(soc[-1]),
        soc_drop_pct=float((soc0 - soc[-1]) * 100.0),
        soc_min_pct=float(soc_min * 100.0),
        battery_energy_net_kwh=float(e_batt_net / 1000.0),
        battery_energy_out_kwh=float(e_batt_out / 1000.0),
        regen_recovered_kwh=float(e_regen / 1000.0),
        friction_loss_kwh=float(e_fric / 1000.0),
        consumption_wh_per_km=float(e_batt_net / dist_km),
        consumption_kwh_per_100km=float(e_batt_net / 1000.0 / dist_km * 100.0),
        grid_kwh=float(grid_kwh),
        cost_inr=float(cost_inr),
        range_full_charge_km=float(veh.usable_kwh * 1000.0 /
                                    max(e_batt_net / dist_km, 1.0)),
        energy_breakdown_kwh=dict(
            aero=float(e_aero / 1000.0),
            rolling=float(e_roll / 1000.0),
            grade_net=float(e_grade / 1000.0),
            accel_kinetic=float(e_accel / 1000.0),
            aux=float(e_aux / 1000.0),
            motor_loss=float(e_motor / 1000.0),
            friction_brake=float(e_fric / 1000.0),
            regen_recovered=float(e_regen / 1000.0),
        ),
        avg_moving_speed_kmh=float(np.mean(v[v > 0.5]) * 3.6) if (v > 0.5).any() else 0.0,
    )

    ts = pd.DataFrame({
        "t_s": t, "s_m": s, "v_kmh": v * 3.6, "grade_pct": np.tan(grade) * 100.0,
        "soc_pct": soc * 100.0, "p_batt_kw": p_batt / 1000.0,
        "p_regen_kw": p_regen / 1000.0, "v_term_v": v_term,
        "i_batt_a": i_batt,
    })
    return {"ts": ts, "metrics": metrics}


def attach_elevation(ts: pd.DataFrame, route: pd.DataFrame) -> pd.DataFrame:
    """Add true route elevation to a simulation time series."""
    ts = ts.copy()
    ts["elev_m"] = np.interp(ts["s_m"], route["s_m"], route["ele_m"])
    return ts
