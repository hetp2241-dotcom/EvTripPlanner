"""
Self-contained interactive HTML dashboard (results/dashboard.html).

One file, no server, no internet needed to view: Plotly.js is embedded
inline.  Sections: KPI header, route map, elevation profile, driving cycle,
SOC by mode, mode comparison, charging plan and stop table.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

MODE_COLORS = {"Eco": "#009E73", "Normal": "#0072B2", "Sport": "#D55E00"}


def _fig_html(fig):
    return fig.to_html(full_html=False, include_plotlyjs=False,
                       config={"displayModeBar": False})


def build_dashboard(core: dict, modes_res: dict, charging: dict | None,
                    out_path: str) -> str:
    meta = core["meta"]
    route = core["route"]
    cyc = core["cycle_normal"]
    m = core["metrics_normal"]

    html = ["""
    <html><head><meta charset="utf-8">
    <title>BEV Trip Planner - Results Dashboard</title>
    <script>""" + get_plotlyjs() + """</script>
    <style>
      body { font-family: 'Segoe UI', Arial, sans-serif; margin: 0;
             background: #f4f6f8; color: #1c2430; }
      .wrap { max-width: 1080px; margin: 0 auto; padding: 18px; }
      h1 { font-size: 22px; margin: 14px 0 4px; }
      h2 { font-size: 16px; margin: 26px 0 8px; border-left: 4px solid #0072B2;
           padding-left: 8px; }
      .sub { color: #5a6a7a; font-size: 13px; margin-bottom: 14px; }
      .kpis { display: flex; gap: 12px; flex-wrap: wrap; }
      .kpi { background: #fff; border-radius: 10px; padding: 12px 18px;
             box-shadow: 0 1px 3px rgba(20,40,60,.12); min-width: 150px; }
      .kpi .v { font-size: 22px; font-weight: 600; color: #0072B2; }
      .kpi .l { font-size: 12px; color: #5a6a7a; }
      .card { background: #fff; border-radius: 10px; padding: 10px;
              box-shadow: 0 1px 3px rgba(20,40,60,.12); margin-top: 8px; }
      table { border-collapse: collapse; width: 100%; font-size: 13px; }
      th { background: #eef3f7; text-align: left; padding: 6px 8px; }
      td { border-top: 1px solid #e5eaf0; padding: 6px 8px; }
      .foot { color: #7a8a9a; font-size: 11px; margin: 26px 0 10px; }
    </style></head><body><div class="wrap">
    """]
    html.append(
        f"<h1>BEV Trip Planner - {meta.origin} to {meta.destination}</h1>"
        f"<div class='sub'>Real-time map data workflow: OSRM routing, "
        f"Copernicus DEM elevation, OSM speed limits, PMSM/NMC vehicle model. "
        f"Vehicle: 60 kWh generic mid-size BEV. Tariff INR 8/kWh (home).</div>")

    # KPI row -------------------------------------------------------------
    kpis = [
        (f"{m['distance_km']:.0f} km", "Trip distance"),
        (f"{m['duration_h']:.2f} h", "Trip duration (Normal)"),
        (f"{m['consumption_wh_per_km']:.0f} Wh/km", "Energy consumption"),
        (f"Rs {m['cost_inr']:.0f}", "Trip energy cost @ Rs 8/kWh"),
        (f"{m['soc_end'] * 100:.0f} %", "SOC at arrival (from 95 %)"),
        (f"{m['range_full_charge_km']:.0f} km", "Extrapolated range"),
    ]
    html.append("<div class='kpis'>")
    for v, l in kpis:
        html.append(f"<div class='kpi'><div class='v'>{v}</div>"
                    f"<div class='l'>{l}</div></div>")
    html.append("</div>")

    # Route map ------------------------------------------------------------
    fig = go.Figure()
    fig.add_trace(go.Scattergeo(
        lon=route["lon"], lat=route["lat"], mode="lines+markers",
        marker=dict(size=2, color=route["ele_m"],
                    colorscale="Earth", showscale=True,
                    colorbar=dict(title="m")),
        line=dict(width=2, color="rgba(120,120,120,0.35)"),
        name="Route (colour = elevation)"))
    if charging and "stations" in charging and len(charging["stations"]):
        st = charging["stations"]
        fig.add_trace(go.Scattergeo(
            lon=st["lon"], lat=st["lat"], mode="markers",
            marker=dict(symbol="square", size=8, color="#E69F00",
                        line=dict(width=1, color="black")),
            name="DC chargers (long route)"))
    fig.update_geos(projection_type="mercator",
                    landcolor="#eef3ec", showcountries=True,
                    countrycolor="white", fitbounds="locations",
                    showlakes=True, lakecolor="#dbe8f4")
    fig.update_layout(height=430, margin=dict(l=10, r=10, t=30, b=10),
                      title="Route (OSRM / OpenStreetMap), coloured by DEM elevation")
    html.append("<h2>Route</h2><div class='card'>"
                + _fig_html(fig) + "</div>")

    # Elevation + speed ---------------------------------------------------
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=route["s_m"] / 1000.0, y=route["ele_m"], fill="tozeroy",
        mode="lines", line=dict(width=0.9, color="#56B4E9"),
        name="Elevation [m]"))
    fig.add_trace(go.Scatter(
        x=cyc["s_m"] / 1000.0, y=cyc["v_kmh"], mode="lines",
        line=dict(width=1.1, color="#D55E00"), name="Cycle speed [km/h]",
        yaxis="y2"))
    fig.update_layout(
        height=300, margin=dict(l=40, r=40, t=30, b=36),
        yaxis=dict(title="Elevation [m]"),
        yaxis2=dict(title="Speed [km/h]", overlaying="y", side="right"),
        xaxis=dict(title="Distance [km]"),
        title="Elevation profile and simulated speed")
    html.append("<h2>Elevation and grade (Copernicus DEM GLO-90)</h2>"
                "<div class='card'>" + _fig_html(fig) + "</div>")

    # Driving cycle --------------------------------------------------------
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=cyc["t_s"] / 60.0, y=cyc["v_kmh"], mode="lines",
        line=dict(width=1.2, color="#0072B2"), name="Cycle speed"))
    fig.add_trace(go.Scatter(
        x=cyc["t_s"] / 60.0, y=cyc["speed_limit_kmh"], mode="lines",
        line=dict(width=1.0, color="#7f7f7f", dash="dot"),
        name="Speed limit (OSM)"))
    fig.update_layout(height=300, margin=dict(l=40, r=20, t=30, b=36),
                      xaxis=dict(title="Time [min]"),
                      yaxis=dict(title="Speed [km/h]"),
                      title="Driving cycle constructed from real-time map data")
    html.append("<h2>Driving cycle</h2><div class='card'>"
                + _fig_html(fig) + "</div>")

    # SOC by mode ----------------------------------------------------------
    fig = go.Figure()
    for mode, res in modes_res.items():
        ts = res["ts"]
        fig.add_trace(go.Scatter(
            x=ts["s_m"] / 1000.0, y=ts["soc_pct"], mode="lines",
            line=dict(width=1.4, color=MODE_COLORS.get(mode, "#333")),
            name=f"{mode} - ends {ts['soc_pct'].iloc[-1]:.1f} %"))
    fig.add_hline(y=10, line=dict(color="#D55E00", dash="dot", width=1))
    fig.update_layout(height=320, margin=dict(l=40, r=20, t=30, b=36),
                      xaxis=dict(title="Distance [km]"),
                      yaxis=dict(title="SOC [%]"),
                      title="State of charge by driving mode (start 95 %)")
    html.append("<h2>Driving-mode comparison (Advanced Extension 1)</h2>"
                "<div class='card'>" + _fig_html(fig) + "</div>")

    # Mode comparison table -------------------------------------------------
    html.append("<div class='card'><table><tr>"
                "<th>Mode</th><th>Wh/km</th><th>kWh/100km</th>"
                "<th>SOC drop</th><th>Regen</th><th>Duration</th>"
                "<th>Cost</th></tr>")
    for mode, res in modes_res.items():
        mm = res["metrics"]
        html.append(
            f"<tr><td><b>{mode}</b></td>"
            f"<td>{mm['consumption_wh_per_km']:.0f}</td>"
            f"<td>{mm['consumption_kwh_per_100km']:.1f}</td>"
            f"<td>{mm['soc_drop_pct']:.1f} pts</td>"
            f"<td>{mm['regen_recovered_kwh']:.2f} kWh</td>"
            f"<td>{mm['duration_h']:.2f} h</td>"
            f"<td>Rs {mm['cost_inr']:.0f}</td></tr>")
    html.append("</table></div>")

    # Charging section -------------------------------------------------------
    if charging:
        html.append("<h2>Charging optimization on the long route "
                    "(Advanced Extension 2)</h2>")
        html.append(f"<div class='sub'>{charging['meta'].origin} to "
                    f"{charging['meta'].destination}, "
                    f"{charging['meta'].osrm_distance_km:.0f} km, "
                    f"start SOC {charging['soc0'] * 100:.0f} %</div>")
        fig = go.Figure()
        if charging.get("timeline_base") is not None:
            fig.add_trace(go.Scatter(
                x=charging["timeline_base"]["s_km"],
                y=charging["timeline_base"]["soc"] * 100,
                mode="lines", line=dict(width=1.4, color="#7f7f7f",
                                        dash="dash"),
                name="Baseline (charge-to-80 % when low)"))
        fig.add_trace(go.Scatter(
            x=charging["timeline_opt"]["s_km"],
            y=charging["timeline_opt"]["soc"] * 100,
            mode="lines", line=dict(width=1.7, color="#0072B2"),
            name="DP-optimized plan"))
        fig.add_hline(y=10, line=dict(color="#D55E00", dash="dot", width=1))
        fig.update_layout(height=340, margin=dict(l=40, r=20, t=30, b=36),
                          xaxis=dict(title="Distance [km]"),
                          yaxis=dict(title="SOC [%]"),
                          title="SOC along the trip incl. charging stops")
        html.append("<div class='card'>" + _fig_html(fig) + "</div>")

        opt = charging["plan_opt"]
        html.append("<div class='card'><table><tr><th>#</th><th>Station</th>"
                    "<th>Operator</th><th>km</th><th>Arrive SOC</th>"
                    "<th>Charge to</th><th>Energy</th><th>Stop time</th>"
                    "<th>Cost</th></tr>")
        for i, st in enumerate(opt["stops"], 1):
            html.append(
                f"<tr><td>{i}</td><td>{st['name']}</td>"
                f"<td>{st['operator']}</td><td>{st['s_km']:.0f}</td>"
                f"<td>{st['arrive_soc'] * 100:.0f} %</td>"
                f"<td>{st['depart_soc'] * 100:.0f} %</td>"
                f"<td>{st['grid_kwh']:.1f} kWh</td>"
                f"<td>{st['minutes']:.0f} min</td>"
                f"<td>Rs {st['cost_inr']:.0f}</td></tr>")
        html.append("</table></div>")

        b, o = charging["plan_base"], charging["plan_opt"]
        html.append(
            "<div class='card'><table><tr><th></th><th>Baseline</th>"
            "<th>Optimized</th></tr>"
            f"<tr><td>Stops</td><td>{len(b['stops'])}</td>"
            f"<td>{len(o['stops'])}</td></tr>"
            f"<tr><td>Charging time</td><td>{b.get('charge_min', 0):.0f} min</td>"
            f"<td>{o['charge_min']:.0f} min</td></tr>"
            f"<tr><td>Charging cost</td><td>Rs {b.get('cost_inr', 0):.0f}</td>"
            f"<td>Rs {o['cost_inr']:.0f}</td></tr>"
            f"<tr><td>Total trip time</td>"
            f"<td>{(b.get('drive_min', 0) + b.get('charge_min', 0)) / 60:.1f} h</td>"
            f"<td>{o['total_min'] / 60:.1f} h</td></tr></table></div>")

    html.append(
        "<div class='foot'>Generated by ev-trip-planner (Python replica of the "
        "MATLAB/Simulink workflow). Data: OpenStreetMap/OSRM (ODbL), "
        "Copernicus DEM GLO-90 via Open-Meteo, station directory from public "
        "operator listings (verify live availability in operator apps). "
        "Simulation results are model estimates.</div></div></body></html>")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    return out_path
