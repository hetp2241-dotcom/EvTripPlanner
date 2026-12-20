"""
ev-trip-planner: simulation-based trip planning for battery electric
vehicles using real-time open map data.

Python replica of the MATLAB/Simulink workflow described in the project
brief "Intelligent Trip Planning for Battery Electric Vehicles Using
Real-Time Map Data".

Modules
-------
config         vehicle, driving modes, tariffs, scenario assumptions
fetch_route    OSRM routing + DEM elevation + OSM speed limits (+ Google key variant)
driving_cycle  time-speed cycle construction from map features
bev_model      PMSM / battery / charge-curve physics
simulate       backward-kinematic trip simulation (SOC, energy, cost)
charging       charging-station placement + baseline & DP-optimized plans
visualize      matplotlib figures
dashboard      self-contained interactive HTML dashboard
"""
__version__ = "1.0.0"

from .config import Vehicle, DRIVING_MODES, CONGESTION_SCENARIOS  # noqa: F401
