"""
Physics models for the battery electric vehicle.

Components
----------
- motor_torque_speed_envelope : PMSM torque limit vs speed
- motor_power_loss           : calibrated PMSM loss model (copper/iron/windage)
- ocv_pack, battery_current  : NMC pack OCV curve and DC terminal current
- regen_power_limit          : motor + battery regen ceiling incl. SOC taper
- charge_power_kw            : DC fast-charge taper curve
- pack_current_for_power     : solve I from terminal power (quadratic)

All functions are pure and vectorisable (numpy arrays welcome), so the same
code drives the trip simulator, the charging optimizer and the MATLAB port.
"""
import numpy as np

from .config import Vehicle


# --------------------------------------------------------------------------
# E-machine
# --------------------------------------------------------------------------
def motor_torque_speed_envelope(veh: Vehicle, omega_rad_s):
    """Peak torque [Nm] available at motor shaft speed omega [rad/s]."""
    omega = np.asarray(omega_rad_s, dtype=float)
    t_peak = np.minimum(veh.motor_peak_torque_nm,
                        veh.motor_peak_kw * 1000.0 /
                        np.maximum(omega, veh.motor_base_speed_rad_s))
    t_peak = np.where(omega <= veh.motor_base_speed_rad_s,
                      veh.motor_peak_torque_nm,
                      np.minimum(veh.motor_peak_torque_nm, t_peak))
    return np.where(omega > veh.motor_max_speed_rad_s, 0.0, t_peak)


def motor_power_loss(veh: Vehicle, torque_nm, omega_rad_s):
    """Shaft power dissipated inside the PMSM [W].

    P_loss = c0 + a*T^2 (copper) + b*omega^1.5 (iron + windage)
    """
    torque = np.abs(np.asarray(torque_nm, dtype=float))
    omega = np.abs(np.asarray(omega_rad_s, dtype=float))
    return (veh.motor_loss_c0_w
            + veh.motor_loss_a * torque ** 2
            + veh.motor_loss_b * omega ** 1.5)


def wheel_speed_to_motor(v_ms: float, veh: Vehicle) -> float:
    return v_ms / veh.wheel_radius_m * veh.final_drive_ratio


def traction_limits_kw(veh: Vehicle, v_ms):
    """Peak tractive (discharge) electrical power at a given speed [kW]."""
    omega = np.asarray(v_ms, dtype=float) / veh.wheel_radius_m * veh.final_drive_ratio
    t_max = motor_torque_speed_envelope(veh, omega)
    p_mech_w = t_max * omega * veh.final_drive_eff
    return p_mech_w / 1000.0


# --------------------------------------------------------------------------
# Battery
# --------------------------------------------------------------------------
def ocv_pack(veh: Vehicle, soc):
    """Pack open-circuit voltage [V] vs SOC (NMC cell curve x series count)."""
    v_cell = np.interp(np.clip(soc, 0.0, 1.0), veh.ocv_soc, veh.ocv_v)
    return v_cell * veh.cells_in_series


def r_discharge(veh: Vehicle, soc):
    """Pack discharge resistance [Ohm], growing at low SOC."""
    return veh.r_discharge_ohm * (1.0 + veh.r_soc_factor * (1.0 - np.asarray(soc)))


def pack_current_for_power(veh: Vehicle, p_terminal_w, soc):
    """Battery DC current [A] (positive = discharge) for terminal power [W].

    Solves P = V_oc*I - I^2*R for the discharge direction and
    P = V_oc*I + I^2*R for the charge direction (I<0).
    """
    soc_arr = np.asarray(soc, dtype=float)
    v_oc = ocv_pack(veh, soc_arr)
    p = np.asarray(p_terminal_w, dtype=float)
    r = np.where(p >= 0.0,
                 r_discharge(veh, soc_arr),
                 veh.r_charge_ohm)
    # P = V*I - R*I^2  ->  I = (V - sqrt(V^2 - 4*R*P)) / (2R)  (physical root)
    disc = np.maximum(v_oc ** 2 - 4.0 * r * p, 0.0)
    i_pos = (v_oc - np.sqrt(disc)) / (2.0 * r)
    # Charging: P = V*I + R*I^2 with I<0 -> I = (V - sqrt(V^2 + 4*R*P)) / (2R), P<0
    disc_c = v_oc ** 2 - 4.0 * r * p          # p<0 makes this > V^2
    i_neg = (v_oc - np.sqrt(disc_c)) / (2.0 * r)
    return np.where(p >= 0.0, i_pos, i_neg)


def battery_terminal_power(veh: Vehicle, p_terminal_w, soc):
    """Not needed externally; keep for clarity of the quadratic convention."""
    i = pack_current_for_power(veh, p_terminal_w, soc)
    v_oc = ocv_pack(veh, soc)
    r = np.where(p_terminal_w >= 0, r_discharge(veh, soc), veh.r_charge_ohm)
    return v_oc * i - np.sign(p_terminal_w) * (i ** 2) * r


# --------------------------------------------------------------------------
# Regeneration ceiling
# --------------------------------------------------------------------------
def regen_power_limit(veh: Vehicle, v_ms, soc):
    """Allowed regen electrical power [kW] (negative magnitude returned >= 0).

    Limited by (a) the e-machine's constant-power envelope on the generation
    side (approximated at 60 % of drive-side peak) and (b) the battery charge
    acceptance, which tapers to zero as SOC approaches ~0.97.
    """
    omega = np.asarray(v_ms, dtype=float) / veh.wheel_radius_m * veh.final_drive_ratio
    p_mech = 0.6 * veh.motor_peak_kw * 1000.0 * \
        np.clip(omega / veh.motor_base_speed_rad_s, 0.05, 1.0)
    p_batt_limit = veh.regen_power_limit_kw * 1000.0
    taper = np.clip((veh.regen_soc_taper_end - np.asarray(soc)) /
                    (veh.regen_soc_taper_end - veh.regen_soc_taper_start), 0.0, 1.0)
    limit_w = np.minimum(p_mech, p_batt_limit) * taper
    return limit_w / 1000.0


# --------------------------------------------------------------------------
# DC fast charging
# --------------------------------------------------------------------------
def charge_power_kw(veh: Vehicle, soc):
    """Tapered DC charge power [kW] at pack SOC."""
    return np.interp(np.clip(soc, 0.0, 1.0), veh.charge_soc, veh.charge_kw)


def charge_time_and_energy(veh: Vehicle, soc_in, soc_out, power_cap_kw=None):
    """Minutes and grid kWh to fast-charge from soc_in -> soc_out.

    Integrates the taper curve in small SOC steps (0.25 %).  Returns
    (minutes, grid_kwh); grid_kwh includes charge_efficiency losses and the
    fixed plug-in overhead.
    """
    if soc_out <= soc_in:
        return 0.0, 0.0
    cap = veh.usable_kwh
    soc = soc_in
    minutes = 0.0
    grid_kwh = 0.0
    step = 0.0025
    while soc < soc_out - 1e-9:
        s2 = min(soc + step, soc_out)
        kw = charge_power_kw(veh, soc)
        if power_cap_kw is not None:
            kw = min(kw, power_cap_kw)
        if kw <= 1.0:
            # beyond taper tail: 3 kW trickle to finish
            kw = 3.0
        d_energy_pack = (s2 - soc) * cap                    # kWh into pack
        minutes += d_energy_pack / kw * 60.0
        grid_kwh += d_energy_pack / veh.charge_efficiency
        soc = s2
    minutes += veh.charge_plug_overhead_min
    return minutes, grid_kwh


# --------------------------------------------------------------------------
# Road-load helper (used by simulator and by quick consumption estimates)
# --------------------------------------------------------------------------
def road_load_force(veh: Vehicle, v_ms, grade_rad, accel_ms2):
    """Tractive force [N] needed at the wheels (positive = driving)."""
    m = veh.test_mass_kg
    f_accel = m * accel_ms2
    f_grade = m * veh.gravity * np.sin(grade_rad)
    f_roll = veh.crr * m * veh.gravity * np.cos(grade_rad)
    f_aero = 0.5 * veh.air_density * veh.cd * veh.frontal_area_m2 * v_ms ** 2
    return f_accel + f_grade + f_roll + f_aero
