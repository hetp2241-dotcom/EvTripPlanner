/* ============================================================
 * EV Trip Planner - Plotly charts (dark EV theme)
 * All draw* functions take the API result payload.
 * ============================================================ */
(function () {
  "use strict";

  const EVCharts = {};
  let lastPowerResult = null;
  let lastPowerMode = null;
  let lastPowerCompact = null;
  let lastPowerUltraCompact = null;

  const COLORS = {
    Eco: "#34e39b",
    Normal: "#45c4ff",
    Sport: "#fb7185",
    limit: "rgba(148,163,184,0.65)",
    grid: "rgba(148,163,184,0.13)",
    text: "#e7eef8",
    muted: "#94a5bd",
    charge: "#fbbf24",
    chargeFill: "rgba(251,191,36,0.10)",
  };

  function layout(extra) {
    return Object.assign({
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: COLORS.text, size: 12, family: "-apple-system, Segoe UI, Roboto, sans-serif" },
      margin: { l: 52, r: 22, t: 14, b: 40 },
      showlegend: true,
      legend: { orientation: "h", y: 1.12, x: 0, bgcolor: "rgba(0,0,0,0)" },
      hoverlabel: { bgcolor: "#101b2e", bordercolor: "rgba(148,163,184,.4)", font: { color: COLORS.text, size: 12 } },
      xaxis: { gridcolor: COLORS.grid, zeroline: false },
      yaxis: { gridcolor: COLORS.grid, zeroline: false },
    }, extra || {});
  }

  const CONFIG = { responsive: true, displayModeBar: false, doubleClick: "reset" };

  function render(id, traces, lay) {
    if (!window.Plotly) return;
    const el = document.getElementById(id);
    if (!el) return;
    if (el._data && el._fullLayout) {
      Plotly.react(el, traces, lay, CONFIG);
    } else {
      Plotly.newPlot(el, traces, lay, CONFIG);
    }
  }

  EVCharts.resizeAll = function () {
    if (!window.Plotly) return;
    const powerEl = document.getElementById("powerChart");
    if (powerEl && lastPowerResult) {
      const compact = powerEl.clientWidth < 420;
      const ultraCompact = powerEl.clientWidth < 220;
      if (compact !== lastPowerCompact || ultraCompact !== lastPowerUltraCompact) {
        EVCharts.drawPower(lastPowerResult, lastPowerMode);
      }
    }
    document.querySelectorAll(".chart, .chart.tall, .chart.small").forEach((el) => {
      if (el._fullLayout) Plotly.Plots.resize(el);
    });
  };

  /* ---------------- elevation profile ---------------- */
  EVCharts.drawElevation = function (result) {
    const p = result.route.profile;
    const custom = p.s_km.map((s, i) => ({
      km: s, elev: p.elev_m[i], cls: p.road_class[i], lim: p.limit_kmh[i],
    }));
    const trace = {
      x: p.s_km, y: p.elev_m, mode: "lines", name: "Elevation (m)",
      line: { color: COLORS.accent2, width: 2, shape: "spline", smoothing: 0.6 },
      fill: "tozeroy",
      fillcolor: "rgba(69,196,255,0.14)",
      customdata: custom,
      hovertemplate: "<b>%{customdata.km} km</b><br>Elevation %{customdata.elev} m<br>Road class: %{customdata.cls}<br>Speed limit: %{customdata.lim} km/h<extra></extra>",
    };
    render("elevChart", [trace], layout({
      xaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Distance (km)" } },
      yaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Elevation (m)", standoff: 8 } },
    }));
  };

  /* ---------------- SOC + charging plan ---------------- */
  EVCharts.drawSOC = function (result, mode) {
    const traces = [];
    ["Eco", "Normal", "Sport"].forEach((m) => {
      const s = result.modes[m].series;
      const sel = m === mode;
      traces.push({
        x: s.s_km, y: s.soc_pct, mode: "lines", name: m,
        line: { color: COLORS[m], width: sel ? 3.4 : 1.6, shape: "spline", smoothing: 0.5 },
        opacity: sel ? 1 : 0.55,
        hovertemplate: sel ? "<b>%{x} km</b> - SOC %{y:.1f}%<extra>" + m + "</extra>" : "%{x} km - %{y:.1f}%<extra>" + m + "</extra>",
      });
    });

    const ch = result.charging.modes[mode];
    const shapes = [{
      type: "line", x0: 0, x1: result.route.distance_km, yref: "paper",
      y0: 0.10, y1: 0.10, line: { color: "rgba(251,113,133,.55)", width: 1.2, dash: "dot" },
    }];
    if (ch && ch.required && ch.optimized) {
      ch.optimized.stops.forEach((st, i) => {
        shapes.push({
          type: "rect", xref: "x", yref: "paper",
          x0: st.s_km - 2, x1: st.s_km + 2, y0: 0, y1: 1,
          fillcolor: COLORS.chargeFill, line: { width: 0 },
        });
        shapes.push({
          type: "line", xref: "x", yref: "paper", x0: st.s_km, x1: st.s_km,
          y0: 0, y1: 1, line: { color: "rgba(251,191,36,.6)", width: 1.4, dash: "dash" },
        });
        traces.push({
          x: [st.s_km, st.s_km],
          y: [st.arrive_soc, st.depart_soc],
          mode: "markers+text", name: "Charge stop " + (i + 1),
          marker: { color: COLORS.charge, size: 11, symbol: ["circle", "star"], line: { width: 1.5, color: "#0b1220" } },
          text: [`${st.arrive_soc}% ->`, `-> ${st.depart_soc}%`],
          textposition: "top center", textfont: { color: COLORS.charge, size: 11 },
          hovertemplate: `<b>${st.name}</b><br>km %{x}<br>${st.arrive_soc}% -> ${st.depart_soc}% (${st.minutes} min, ${st.power_kw} kW)<extra>Stop ${i + 1}</extra>`,
          showlegend: i === 0,
        });
      });
    }
    render("socChart", traces, layout({
      xaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Distance (km)" }, range: [0, result.route.distance_km * 1.02] },
      yaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Battery SOC (%)", standoff: 8 }, range: [0, 102] },
      shapes,
    }));
  };

  /* ---------------- driving cycle (speed vs time) ---------------- */
  EVCharts.drawSpeed = function (result, mode) {
    const s = result.modes[mode].series;
    const traces = [
      {
        x: s.t_min, y: s.limit_kmh, mode: "lines", name: "Speed limit",
        line: { color: COLORS.limit, width: 1.2, dash: "dot" },
        hoverinfo: "skip",
      },
      {
        x: s.t_min, y: s.v_kmh, mode: "lines", name: mode + " speed",
        line: { color: COLORS[mode], width: 2.2 },
        hovertemplate: "<b>%{x} min</b> - %{y:.0f} km/h<extra></extra>",
      },
    ];
    render("speedChart", traces, layout({
      xaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Time (min)" } },
      yaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Speed (km/h)", standoff: 8 } },
    }));
  };

  /* ---------------- battery power flow ---------------- */
  EVCharts.drawPower = function (result, mode) {
    lastPowerResult = result;
    lastPowerMode = mode;
    const s = result.modes[mode].series;
    const pos = s.p_batt_kw.map((v) => (v > 0 ? v : 0));
    const neg = s.p_batt_kw.map((v) => (v < 0 ? v : 0));
    const traces = [
      {
        x: s.t_min, y: pos, mode: "lines", name: "Discharge (drive)",
        line: { color: COLORS.accent, width: 1.6 },
        fill: "tozeroy", fillcolor: "rgba(52,227,155,0.16)",
        hovertemplate: "<b>%{x} min</b> - %{y:.1f} kW<extra>Discharge</extra>",
      },
      {
        x: s.t_min, y: neg, mode: "lines", name: "Regen (charge)",
        line: { color: COLORS.accent2, width: 1.6 },
        fill: "tozeroy", fillcolor: "rgba(69,196,255,0.18)",
        hovertemplate: "<b>%{x} min</b> - %{y:.1f} kW<extra>Regen</extra>",
      },
    ];
    const m = result.modes[mode].metrics;
    const width = document.getElementById("powerChart")?.clientWidth || 400;
    const ultraCompact = width < 220;
    const compact = width < 420;
    lastPowerCompact = compact;
    lastPowerUltraCompact = ultraCompact;
    const legend = document.getElementById("powerLegend");
    if (legend) {
      legend.innerHTML = `<span class="power-legend-item"><i class="power-legend-swatch" style="background:${COLORS.accent}"></i>Drive</span>` +
        `<span class="power-legend-item"><i class="power-legend-swatch" style="background:${COLORS.accent2}"></i>Regen · ${m.regen_recovered_kwh.toFixed(1)} kWh recovered</span>`;
    }
    render("powerChart", traces, layout({
      margin: compact ? { l: ultraCompact ? 34 : 46, r: 8, t: 10, b: 42 } : { l: 62, r: 18, t: 12, b: 46 },
      showlegend: false,
      xaxis: { gridcolor: COLORS.grid, zeroline: false, automargin: true,
        tickfont: { size: compact ? 9 : 11 },
        title: { text: ultraCompact ? "min" : "Time (min)", standoff: 4 } },
      yaxis: { gridcolor: COLORS.grid, zeroline: false, automargin: true,
        tickfont: { size: compact ? 9 : 11 },
        title: { text: ultraCompact ? "kW" : "Battery power (kW)", standoff: 5 } },
    }));
  };

  /* ---------------- mode comparison bars ---------------- */
  EVCharts.drawModeBars = function (result) {
    const modes = ["Eco", "Normal", "Sport"];
    const trace = {
      x: modes,
      y: modes.map((m) => Math.round(result.modes[m].metrics.consumption_wh_per_km)),
      type: "bar",
      marker: { color: modes.map((m) => COLORS[m]), radius: [6, 6, 6] },
      hovertemplate: "<b>%{x}</b> - %{y} Wh/km<extra></extra>",
      showlegend: false,
    };
    render("modeBar", [trace], layout({
      margin: { l: 46, r: 10, t: 8, b: 28 },
      xaxis: { gridcolor: COLORS.grid, zeroline: false },
      yaxis: { gridcolor: COLORS.grid, zeroline: false, title: { text: "Wh/km", standoff: 6 } },
    }));
  };

  window.EVCharts = EVCharts;
})();
