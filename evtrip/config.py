"""
Configuration for the BEV trip planner.

All physical parameters live here so every scenario, sweep or App run shares
one source of truth.  Values describe a *generic mid-size battery electric
vehicle* (C-segment SUV class).  Every number is either a public-domain
engineering value for this vehicle class or an explicit, documented modelling
assumption (see README.md, "Model assumptions" table).
"""
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Vehicle definition (generic mid-size BEV)
# ---------------------------------------------------------------------------
@dataclass
class Vehicle:
    name: str = "Generic mid-size BEV"

    # -- Battery pack (NMC, 400 V class) -----------------------------------
    battery_gross_kwh: float = 60.0     # gross (nameplate) energy
    battery_usable_frac: float = 0.96   # usable window of gross energy
    pack_nominal_v: float = 400.0        # nominal pack voltage
    r_discharge_ohm: float = 0.035       # pack DC internal resistance, discharge
    r_charge_ohm: float = 0.045          # pack DC internal resistance, charge/regen
    r_soc_factor: float = 0.35           # R_dis grows by up to +35 % near SOC=0
    regen_power_limit_kw: float = 100.0  # battery-side regen power ceiling
    regen_soc_taper_start: float = 0.90  # regen fades out above this SOC
    regen_soc_taper_end: float = 0.97    # full regen cut-off SOC
    charge_efficiency: float = 0.95      # grid-to-pack efficiency (AC->DC + battery loss)

    # -- Cell OCV curve (NMC, per-cell volts vs SOC) -----------------------
    ocv_soc: tuple = (0.00, 0.05, 0.10, 0.20, 0.40, 0.60, 0.80, 1.00)
    ocv_v: tuple = (3.00, 3.30, 3.42, 3.55, 3.65, 3.75, 3.95, 4.15)
    cells_in_series: int = 108          # 108 s x ~3.7 V ~ 400 V nominal

    # -- E-machine (PMSM) + drivetrain --------------------------------------
    motor_peak_kw: float = 160.0
    motor_peak_torque_nm: float = 310.0
    motor_base_speed_rad_s: float = 516.0   # ~4,925 rpm rated point
    motor_max_speed_rad_s: float = 1250.0   # ~11,940 rpm (≈165 km/h top speed)
    final_drive_ratio: float = 9.7
    wheel_radius_m: float = 0.35
    final_drive_eff: float = 0.98

    # PMSM loss model (mechanical loss at the shaft):
    #   P_loss = c0 + a*T^2 (copper) + b*omega^1.5 (iron + windage)   [W]
    # Calibrated so that:  ~91 % efficiency at highway cruise (light load),
    # ~97 % peak at mid load, ~95 % at rated power.  See README.
    motor_loss_c0_w: float = 100.0
    motor_loss_a: float = 0.09      # W / Nm^2
    motor_loss_b: float = 0.02      # W / (rad/s)^1.5
    inverter_eff: float = 0.985     # SiC inverter, near-flat

    # -- Vehicle longitudinal parameters -------------------------------------
    test_mass_kg: float = 1900.0     # kerb + occupants + cargo (ISO test mass)
    cd: float = 0.29                 # drag coefficient
    frontal_area_m2: float = 2.27
    crr: float = 0.009               # rolling-resistance coefficient (LRR tires)
    air_density: float = 1.164       # kg/m^3 at 30 degC, sea level
    gravity: float = 9.81
    aux_base_w: float = 300.0        # lights, ECUs, pumps (always on)

    # -- DC fast-charge power curve (kW vs SOC) -----------------------------
    charge_soc: tuple = (0.00, 0.05, 0.10, 0.30, 0.50, 0.70, 0.80, 0.90, 1.00)
    charge_kw: tuple = (130.0, 150.0, 150.0, 150.0, 115.0, 75.0, 48.0, 28.0, 10.0)
    charge_plug_overhead_min: float = 5.0   # plug-in / payment / unplug

    # -- Economics ------------------------------------------------------------
    home_tariff_inr_per_kwh: float = 8.0    # residential energy price
    dc_tariff_inr_per_kwh: float = 22.0     # highway DC fast-charging price

    @property
    def usable_kwh(self) -> float:
        return self.battery_gross_kwh * self.battery_usable_frac

    @property
    def soc_reserve(self) -> float:
        """Never plan below 10 % SOC."""
        return 0.10


# ---------------------------------------------------------------------------
# Driving modes (Advanced Extension 1)
# ---------------------------------------------------------------------------
DRIVING_MODES = {
    "Eco": dict(
        accel_max_ms2=1.2,     # gentle launches
        decel_max_ms2=1.5,    # early, long decelerations -> more regen window
        cruise_cap_kmh=90.0,   # caps the speed limit target
        regen_frac=0.9,        # share of braking energy targeted at the battery
        hvac_w=1000.0,         # trimmed climate control (30 degC day, cooling)
        label="Eco - relaxed pace, minimal HVAC",
    ),
    "Normal": dict(
        accel_max_ms2=2.0,
        decel_max_ms2=2.0,
        cruise_cap_kmh=100.0,
        regen_frac=0.8,
        hvac_w=1800.0,
        label="Normal - default calibration",
    ),
    "Sport": dict(
        accel_max_ms2=3.2,
        decel_max_ms2=2.5,
        cruise_cap_kmh=125.0,
        regen_frac=0.6,         # firmer friction-blended braking
        hvac_w=2200.0,
        label="Performance - higher speeds, stronger HVAC",
    ),
}

# ---------------------------------------------------------------------------
# Traffic congestion scenarios (modelling assumption, user-selectable)
# ---------------------------------------------------------------------------
# Per-road-class free-flow speed multipliers and urban stop-event density.
CONGESTION_SCENARIOS = {
    "offpeak": dict(
        label="Off-peak (mid-day)",
        mult={"motorway": 1.00, "trunk": 0.95, "primary": 0.85,
              "secondary": 0.80, "tertiary": 0.80, "residential": 0.60,
              "unclassified": 0.70, "service": 0.60, "default": 0.80},
        stop_spacing_m={"primary": 1500, "secondary": 1200, "tertiary": 900,
                        "residential": 700},
        stop_dwell_s=25.0,
    ),
    "evening_peak": dict(
        label="Evening peak (17:00-20:00)",
        mult={"motorway": 0.80, "trunk": 0.70, "primary": 0.50,
              "secondary": 0.50, "tertiary": 0.45, "residential": 0.40,
              "unclassified": 0.50, "service": 0.40, "default": 0.55},
        stop_spacing_m={"primary": 700, "secondary": 600, "tertiary": 500,
                        "residential": 400},
        stop_dwell_s=40.0,
    ),
}

# ---------------------------------------------------------------------------
# Statutory default speed limits by OSM road class (India, km/h).
# Overridden by real OSM `maxspeed` tags wherever the corridor query finds them.
# ---------------------------------------------------------------------------
SPEED_LIMITS_KMH = {
    "motorway": 100, "motorway_link": 60,
    "trunk": 80, "trunk_link": 50,
    "primary": 60, "primary_link": 45,
    "secondary": 50, "secondary_link": 40,
    "tertiary": 45, "tertiary_link": 35,
    "unclassified": 40, "residential": 30, "service": 20, "living_street": 20,
}

# Comfortable lateral acceleration for curvature-based corner speeds (m/s^2).
CORNERING_A_LAT_MS2 = 2.6

# Ambient scenario used for accessory load
AMBIENT_NOTE = "30 degC, cooling on (Western India typical)"
