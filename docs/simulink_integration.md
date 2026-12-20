# Simulink integration (Virtual Vehicle Composer workflow)

This document preserves the MATLAB / Simulink track of the EV Trip Planner
project. The website uses the Python port of the same physics, but the full
MATLAB implementation ships in `matlab/` and remains fully usable offline.

## 1. Generate the vehicle model (Virtual Vehicle Composer app)

1. Open VVC in MATLAB: `>> virtualVehicleComposer`, create a new vehicle.
2. Powertrain: **Battery Electric**, single motor, longitudinal.
3. Battery: gross 60 kWh, usable 96 %, nominal 400 V, 108 s NMC pack.
4. Motor: 160 kW / 310 Nm PMSM, base speed ~ 4,925 rpm, max ~ 11,940 rpm.
5. Drivetrain: single-speed, ratio 9.7, wheel radius 0.35 m.
6. Vehicle: 1,900 kg test mass, Cd 0.29, frontal area 2.27 m^2, Crr 0.009.
7. Export / generate the Simulink model (VVC builds the Powertrain Blockset
   model with map-based motor + battery pack blocks).

## 2. Apply the driving cycle

In the exported model use the **Driving Cycle Source** block (Vehicle
Dynamics / Powertrain Blockset): set the source to workspace variable
`DrivingCycle` (km/h), then run

```matlab
% after running exportSimulinkCycle.m or the CLI pipeline:
load('results/simulink/driving_cycle_pune_mumbai.mat')   % timeseries + arrays
```

The exported timeseries carries speed vs time; the grade array
(`grade_rad`) feeds the grade input of the Vehicle Body block.

## 3. Run and compare

Log the battery SOC and net-energy signals and compare against
`simulateBEV` outputs. The lumped Python/MATLAB model is a first-principles
approximation of the VVC model - expect a few percent difference from the
blockset's map-based component models.

## 4. KML route export

With the Mapping Toolbox, `exportSimulinkCycle.m` also writes a KML of the
route (see MathWorks "Mapping Toolbox: Exporting Vector Data to KML").

## 5. MATLAB file map

| File | Role |
| --- | --- |
| `bevParameters.m` | vehicle/mode/parameter source of truth |
| `fetchRouteData.m` | OSRM + Nominatim + Open-Meteo + Overpass (open data) |
| `fetchRouteGoogleMaps.m` | user-key Google Directions/Elevation variant |
| `buildDrivingCycle.m` | 2-pass cycle construction (limits, congestion, curvature, stops) |
| `simulateBEV.m` | longitudinal trip simulation (SOC, energy, cost) |
| `compareDrivingModes.m` | Eco / Normal / Sport comparison driver |
| `optimizeCharging.m`, `placeStationsOnRoute.m` | DP + baseline charging planners |
| `visualizeResults.m` | figures (uses Mapping Toolbox `geoplot` when present) |
| `exportSimulinkCycle.m` | timeseries + KML export |
| `tripPlannerApp.m` | programmatic uifigure app (mode, scenario, SOC, tariff) |
| `runDemo.m` | end-to-end demo script |

See `SETUP.md` section 15 for exact run instructions.
