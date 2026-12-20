/* ============================================================
 * EV Trip Planner - application controller
 * ============================================================ */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    presets: [],
    vehicle: null,
    result: null,
    mode: "Normal",
    running: false,
  };

  const MODE_HINTS = {
    Eco: "Relaxed pace (90 km/h cap), gentle launches, strong regen, trimmed HVAC.",
    Normal: "Default calibration (100 km/h cap), balanced regen and comfort.",
    Sport: "Performance calibration (125 km/h cap), brisk launches, reduced regen, full HVAC.",
  };

  const ICON = {
    pin: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M12 2a7 7 0 0 0-7 7c0 5.25 7 13 7 13s7-7.75 7-13a7 7 0 0 0-7-7zm0 9.5A2.5 2.5 0 1 1 12 6a2.5 2.5 0 0 1 0 5.5z"/></svg>',
    clock: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 10.4 4.2 2.5-.8 1.3L11 13V6h2v6.4z"/></svg>',
    battery: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M16 7V5h-2V3h-4v2H8v2H4v12h16V7h-4zm-4 9.5-1-2.5H7.5l4.5-6-1 3.5h3.5l-4.5 5z"/></svg>',
    bolt: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M13 2 4.5 13.5H11L9.5 22 19 10h-6.5L13 2z"/></svg>',
    gauge: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M12 4a9 9 0 0 0-9 9 8.96 8.96 0 0 0 2.3 6h13.4a8.96 8.96 0 0 0 2.3-6 9 9 0 0 0-9-9zm0 3 4 6h-8l4-6z"/></svg>',
    coins: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M12 2a10 10 0 1 0 .001 20.001A10 10 0 0 0 12 2zm-1 15h-2v-2H7v-2h2v-2h2v2h2.6c-.3-.6-1.2-1-2.6-1.5-2-.7-3-1.6-3-3 0-1.6 1.3-2.7 3-2.9V4h1v1.1c1.8.2 3 1.3 3 2.9h-2c0-.7-.6-1-1.5-1s-1.4.4-1.4 1c0 .5.4.9 2 1.4 1.9.6 3.6 1.4 3.6 3.2 0 1.6-1.2 2.8-3.1 3.1V17h-1v-1.9z"/></svg>',
    soc: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M20 8h-2V6h-2v2h-2V6h-2v2h-2V6H8v2H6a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-6a2 2 0 0 0-2-2zm0 8H6v-6h14v6z"/></svg>',
    recycle: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M12 4 8 8h3v6h2V8h3l-4-4zm-7 9-2 5h4l-2-5zm14 0-2 5h4l-2-5z"/></svg>',
    timer: '<svg viewBox="0 0 24 24" width="13" height="13"><path fill="currentColor" d="M15 1H9v2h6V1zm-2 9h-2v6h2v-6zm6.03 1.61 1.42-1.42a10 10 0 1 0-2.83 2.83l1.41-1.41zM12 20a8 8 0 1 1 8-8 8 8 0 0 1-8 8z"/></svg>',
  };

  /* ------------------------------------------------ helpers */
  function toast(msg, ok = false) {
    const t = $("toast");
    t.textContent = msg;
    t.className = "toast" + (ok ? " ok" : "");
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.add("hidden"), 6000);
  }

  function fmtH(h) {
    if (!isFinite(h)) return "-";
    const m = Math.round(h * 60);
    return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
  }
  const inr = (n) => "\u20B9" + Math.round(n).toLocaleString("en-IN");
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function kpi(label, icon, value, sub, cls) {
    return `<div class="kpi ${cls || ""}">
      <div class="kpi-label">${icon}${label}</div>
      <div class="kpi-value">${value}</div>
      <div class="kpi-sub">${sub || ""}</div>
    </div>`;
  }

  /* ------------------------------------------------ loading / errors */
  function showState(which) {
    $("emptyState").classList.toggle("hidden", which !== "empty");
    $("loadingState").classList.toggle("hidden", which !== "loading");
    $("errorState").classList.toggle("hidden", which !== "error");
    $("dashboard").classList.toggle("hidden", which !== "dashboard");
  }

  function setRunning(on) {
    state.running = on;
    const btn = $("runBtn");
    btn.disabled = on;
    btn.innerHTML = on
      ? '<span class="spinner"></span><span>Simulating&hellip;</span>'
      : '<svg viewBox="0 0 24 24" width="18" height="18"><path fill="currentColor" d="M13 2 4.5 13.5H11L9.5 22 19 10h-6.5L13 2z"/></svg><span>Run simulation</span>';
  }

  /* ------------------------------------------------ request builder */
  function currentRequest() {
    const socVal = parseInt($("socRange").value, 10) / 100;
    const base = {
      mode: state.mode,
      soc0: socVal,
      congestion: $("trafficSel").value,
      optimize_charging: $("optCharge").checked,
      refresh_route: $("refreshData").checked,
    };
    if ($("routeSel").value !== "custom") {
      return Object.assign(base, { preset_id: $("routeSel").value });
    }
    const viaRaw = $("viaInput").value.trim();
    return Object.assign(base, {
      origin: $("originInput").value.trim(),
      destination: $("destInput").value.trim(),
      via: viaRaw ? [viaRaw] : [],
    });
  }

  function validateRequest(req) {
    if (req.preset_id) return null;
    if (!req.origin || !req.destination)
      return "Please enter both an origin and a destination (or pick a preset route).";
    if (req.origin.toLowerCase() === req.destination.toLowerCase())
      return "Origin and destination must be different places.";
    return null;
  }

  /* ------------------------------------------------ run */
  async function run() {
    if (state.running) return;
    const req = currentRequest();
    const problem = validateRequest(req);
    if (problem) { toast(problem); return; }

    setRunning(true);
    showState("loading");
    $("loadElapsed").textContent = "starting\u2026";
    $("loadBar").style.width = "4%";
    $("loadStage").textContent = "Starting simulation\u2026";

    try {
      const result = await EVApi.simulate(req, (stage, frac, elapsed) => {
        $("loadStage").textContent = stage + "\u2026";
        $("loadBar").style.width = Math.max(4, Math.round((frac || 0) * 100)) + "%";
        $("loadElapsed").textContent =
          `${Math.round(elapsed)} s elapsed \u00B7 real physics + live map data, please hold on`;
      });
      state.result = result;
      state.mode = result.selected_mode || state.mode;
      syncModeSeg();
      showState("dashboard");
      renderDashboard();
      toast(`Simulation done in ${result.meta.runtime_s}s - ${result.route.label}`, true);
    } catch (err) {
      showState("error");
      $("errorTitle").textContent =
        err.kind === "geocode" ? "Place not found" :
        err.kind === "network" ? "Map services unreachable" :
        err.kind === "validation" ? "Invalid request" : "Simulation failed";
      $("errorMessage").textContent = err.message || String(err);
      $("errorDetail").textContent = err.detail ? "Details: " + err.detail : "";
    } finally {
      setRunning(false);
    }
  }

  /* ------------------------------------------------ dashboard render */
  function renderDashboard() {
    const res = state.result;
    const m = res.modes[state.mode].metrics;
    const ch = res.charging.modes[state.mode];

    // header
    $("routeTitle").textContent = res.route.label;
    $("routeSub").textContent =
      `${res.route.origin} \u2192 ${res.route.destination}` +
      (res.route.via && res.route.via.length ? ` (via ${res.route.via.join(", ")})` : "") +
      ` \u00B7 traffic: ${res.request.congestion_label} \u00B7 start SOC ${Math.round(res.request.soc0 * 100)}%`;
    $("routeBadges").innerHTML =
      `<span class="chip ${res.route.cached ? "green" : "blue"}">${res.route.cached ? "bundled map data" : "live map data"}</span>` +
      (res.route.traffic_eta_min != null ? `<span class="chip green">TomTom live traffic · ${Math.round(res.route.traffic_eta_min)} min ETA</span>` : "") +
      `<span class="chip">${res.route.limit_coverage_pct}% real speed-limit tags</span>` +
      `<span class="chip">built in ${res.meta.runtime_s}s</span>` +
      (ch.required && ch.optimized ? `<span class="chip amber">${ch.optimized.stops.length} optimized charge stop${ch.optimized.stops.length > 1 ? "s" : ""}</span>` : "");
    renderRouteOptions(res.route_options || []);

    // KPIs
    const totalH = (ch && ch.optimized) ? ch.optimized.total_min / 60 : m.duration_h;
    const chargeMin = (ch && ch.optimized) ? ch.optimized.charge_min : 0;
    const range = m.range_full_charge_km;
    $("kpiGrid").innerHTML =
      kpi("Distance", ICON.pin, `${res.route.distance_km}<small>km</small>`, `${res.route.traffic_eta_min != null ? "TomTom free-flow" : "OSRM baseline"} ${Math.round(res.route.freeflow_min)} min`, "info") +
      kpi("Drive time", ICON.clock, fmtH(m.duration_h), `avg moving ${Math.round(m.avg_moving_speed_kmh)} km/h`, "info") +
      kpi("Total incl. charging", ICON.timer, fmtH(totalH), chargeMin ? `+${Math.round(chargeMin)} min charging` : "no charging stops", chargeMin ? "" : "good") +
      kpi("Energy use", ICON.battery, `${m.battery_energy_net_kwh.toFixed(1)}<small>kWh</small>`, `grid refill ${m.grid_kwh.toFixed(1)} kWh`, "info") +
      kpi("Consumption", ICON.gauge, `${Math.round(m.consumption_wh_per_km)}<small>Wh/km</small>`, `range @100%: ${Math.round(range)} km`, state.mode === "Sport" ? "sport" : state.mode === "Eco" ? "good" : "") +
      kpi("Electricity cost", ICON.coins, inr(m.cost_inr), `\u20B98/kWh home tariff equivalent`, "info") +
      kpi("SOC on arrival", ICON.soc, `${Math.round(m.soc_end * 100)}<small>%</small>`,
        (ch && ch.optimized) ? `with optimized charging: ${Math.round(ch.optimized.soc_end * 100)}%` : (m.soc_end * 100 < 15 ? "below comfortable margin!" : `from ${Math.round(m.soc_start * 100)}% start`),
        m.soc_end * 100 < 15 ? "warn" : "good") +
      kpi("Regen recovered", ICON.recycle, `${m.regen_recovered_kwh.toFixed(1)}<small>kWh</small>`, `${res.route.descent_m} m net descent`, "");

    // chips
    $("elevChips").innerHTML =
      `<span class="chip blue">\u2191 ${res.route.ascent_m} m ascent</span>` +
      `<span class="chip green">\u2193 ${res.route.descent_m} m descent</span>` +
      `<span class="chip">${res.route.min_elev_m}-${res.route.max_elev_m} m range</span>`;
    $("speedChips").innerHTML =
      `<span class="chip">max ${Math.round(m.max_speed_kmh)} km/h</span>` +
      `<span class="chip">${m.stop_count} signal stops</span>` +
      `<span class="chip">${Math.round(m.stopped_time_min)} min stopped</span>`;
    const regenShare = Math.round(100 * m.regen_recovered_kwh / Math.max(m.battery_energy_out_kwh, 0.1));
    $("powerChips").innerHTML =
      `<span class="chip blue" title="Peak battery power">Peak ${Math.max(...res.modes[state.mode].series.p_batt_kw).toFixed(0)} kW</span>` +
      `<span class="chip green" title="Regenerative share of battery demand">Regen ${regenShare}%</span>`;
    $("socChips").innerHTML = `<span class="chip ${state.mode === "Eco" ? "green" : state.mode === "Sport" ? "pink" : "blue"}">selected: ${state.mode}</span>`;

    // charts + map
    EVCharts.drawElevation(res);
    EVCharts.drawSOC(res, state.mode);
    EVCharts.drawSpeed(res, state.mode);
    EVCharts.drawPower(res, state.mode);
    EVCharts.drawModeBars(res);
    EVMap.draw(res, state.mode);
    $("mapLegend").innerHTML = EVMap.legendHTML();

    renderModeTable(res);
    renderCharging(res);
    renderStations(res);
    EVCharts.resizeAll();
  }

  function renderRouteOptions(options) {
    const card = $("routeOptionsCard");
    if (!options.length) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const rows = options.map((option) => `
      <tr style="${option.recommended ? "background:rgba(52,227,155,.08)" : ""}">
        <td>${option.recommended ? '<b class="tbl-accent">Recommended</b>' : `Alternative ${option.rank}`}</td>
        <td class="num">${Math.floor(option.live_eta_min / 60)}h ${String(Math.round(option.live_eta_min % 60)).padStart(2, "0")}m</td>
        <td class="num">${Math.round(option.traffic_delay_min)} min</td>
        <td class="num">${option.distance_km} km</td>
        <td class="num">${option.estimated_energy_kwh} kWh</td>
        <td class="num">${Math.round(option.score_min)} min</td>
      </tr>`).join("");
    $("routeOptionsTable").innerHTML = `<thead><tr><th>Route</th><th class="num">Live ETA</th><th class="num">Traffic delay</th><th class="num">Distance</th><th class="num">EV energy</th><th class="num">EV score</th></tr></thead><tbody>${rows}</tbody>`;
  }

  function renderModeTable(res) {
    const rows = ["Eco", "Normal", "Sport"].map((m) => {
      const d = res.modes[m].metrics;
      const sel = m === state.mode;
      return `<tr style="${sel ? "background:rgba(52,227,155,.07)" : ""}">
        <td><b style="color:${sel ? "var(--accent)" : "inherit"}">${m}</b></td>
        <td class="num">${Math.round(d.consumption_wh_per_km)}</td>
        <td class="num">${d.battery_energy_net_kwh.toFixed(1)}</td>
        <td class="num">${fmtH(d.duration_h)}</td>
        <td class="num">${Math.round(d.avg_moving_speed_kmh)}</td>
        <td class="num">${Math.round(d.soc_end * 100)}%</td>
        <td class="num">${d.regen_recovered_kwh.toFixed(1)}</td>
        <td class="num">${inr(d.cost_inr)}</td>
        <td class="num tbl-accent">${Math.round(d.range_full_charge_km)} km</td>
      </tr>`;
    }).join("");
    $("modeTable").innerHTML = `<table class="data-table" style="margin-top:10px">
      <tr><th>Mode</th><th class="num">Wh/km</th><th class="num">kWh</th><th class="num">Drive</th>
      <th class="num">Avg km/h</th><th class="num">SOC end</th><th class="num">Regen kWh</th>
      <th class="num">Cost</th><th class="num">Range @100%</th></tr>${rows}</table>`;
  }

  function renderCharging(res) {
    const ch = res.charging.modes[state.mode];
    const body = $("chargingBody");
    $("chargeChips").innerHTML = "";

    if (!ch.required) {
      body.innerHTML = `<div class="banner ok"><svg viewBox="0 0 24 24" width="20" height="20"><path fill="#34e39b" d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2z"/></svg>
        <span><b>No charging needed</b> - the trip completes with ${Math.round(ch.arrival_no_charge_pct)}% SOC (reserve ${Math.round(res.vehicle.soc_reserve_pct)}%).</span></div>`;
      return;
    }
    if (!ch.optimized && !ch.baseline) {
      body.innerHTML = `<div class="banner dangerb"><b>Charging required but not feasible.</b>
        <span>${esc(ch.note || "No feasible plan with the available stations.")}</span></div>`;
      return;
    }

    const opt = ch.optimized, base = ch.baseline;
    const savedMin = (base ? base.charge_min - opt.charge_min : 0);
    const savedCost = (base ? base.cost_inr - opt.cost_inr : 0);
    $("chargeChips").innerHTML =
      (savedMin > 0 ? `<span class="chip green">DP saves ${Math.round(savedMin)} min</span>` : "") +
      (savedCost > 0 ? `<span class="chip green">\u20B9${Math.round(savedCost)} saved</span>` : "") +
      `<span class="chip amber">objective: balanced (time + \u20B9, value of time \u20B9400/h)</span>`;

    let html = "";
    if (base || opt) {
      html += `<div class="plan-compare">`;
      html += planBox("Baseline - greedy (charge to 80% at last station)", base, false);
      html += planBox("Optimized - dynamic programming over SOC grid", opt, true);
      html += `</div>`;
    }
    if (opt && opt.stops.length) {
      html += `<div class="table-wrap"><table class="data-table stop-table">
        <tr><th>#</th><th>Station</th><th class="num">km</th><th class="num">Power</th>
        <th class="num">SOC</th><th class="num">Time</th><th class="num">Grid kWh</th><th class="num">Cost</th></tr>` +
        opt.stops.map((s, i) => `<tr>
          <td><b>${i + 1}</b></td>
          <td>${esc(s.name)}<br><span style="color:var(--muted);font-size:11px">${esc(s.operator)}</span></td>
          <td class="num">${s.s_km}</td>
          <td class="num">${s.power_kw} kW</td>
          <td class="num">${s.arrive_soc}%<span class="soc-arrow">\u2192</span>${s.depart_soc}%</td>
          <td class="num">${Math.round(s.minutes)} min</td>
          <td class="num">${s.grid_kwh.toFixed(1)}</td>
          <td class="num tbl-accent">${inr(s.cost_inr)}</td>
        </tr>`).join("") + `</table></div>`;
      html += `<p class="hint tiny">Total trip electricity: ${inr(opt.total_cost_inr)} = ${inr(opt.drive_cost_inr)} drive (home-tariff equivalent) + ${inr(opt.cost_inr)} public fast charging.</p>`;
    } else if (ch.note) {
      html += `<p class="hint">${esc(ch.note)}</p>`;
    }
    body.innerHTML = html;
  }

  function planBox(title, plan, win) {
    if (!plan) {
      return `<div class="plan-box"><h3>${esc(title)}</h3><p class="hint">not feasible / no data</p></div>`;
    }
    return `<div class="plan-box ${win ? "win" : ""}">
      <h3>${esc(title)}</h3>
      <div class="plan-stats">
        <div class="plan-stat"><b class="${win ? "win" : ""}">${plan.stops.length}</b><span>stops</span></div>
        <div class="plan-stat"><b class="${win ? "win" : ""}">${Math.round(plan.charge_min)}<small> min</small></b><span>charging time</span></div>
        <div class="plan-stat"><b class="${win ? "win" : ""}">\u20B9${Math.round(plan.cost_inr)}</b><span>charging cost</span></div>
        <div class="plan-stat"><b>${Math.round(plan.soc_end * 100)}%</b><span>arrival SOC</span></div>
        <div class="plan-stat"><b>${plan.total_min != null ? fmtH(plan.total_min / 60) : "-"}</b><span>total trip</span></div>
      </div>
    </div>`;
  }

  function renderStations(res) {
    const list = res.charging.stations || [];
    $("stationsNote").textContent = res.charging.stations_note || "";
    $("stationChips").innerHTML = `<span class="chip blue">${list.length} on corridor</span>`;
    if (!list.length) {
      $("stationsTable").innerHTML = `<tr><td>No charging stations placed on this corridor.</td></tr>`;
      return;
    }
    $("stationsTable").innerHTML = `<tr>
      <th>Station</th><th>Operator</th><th class="num">km</th><th class="num">Power</th>
      <th class="num">\u20B9/kWh</th><th>Source</th><th class="num">Off-route</th></tr>` +
      list.map((s) => `<tr>
        <td>${esc(s.name)}</td>
        <td style="color:var(--muted)">${esc(s.operator)}</td>
        <td class="num">${s.s_km}</td>
        <td class="num">${s.max_kw}${s.power_assumed ? "*" : ""}</td>
        <td class="num">${s.price_inr_per_kwh}</td>
        <td><span class="badge ${s.curated ? "curated" : "osm"}">${s.curated ? "curated listing" : "OSM live"}</span></td>
        <td class="num">${s.off_route_m > 150 ? Math.round(s.off_route_m) + " m" : "on route"}</td>
      </tr>`).join("") +
      (list.some((s) => s.power_assumed)
        ? `<tr><td colspan="7" style="color:var(--muted);font-size:11px">* power not tagged in OpenStreetMap - assumed 30 kW for planning (documented assumption).</td></tr>`
        : "");
  }

  function syncModeSeg() {
    document.querySelectorAll("#modeSeg .seg").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === state.mode);
    });
    $("modeHint").textContent = MODE_HINTS[state.mode];
  }

  function switchMode(m) {
    if (!state.result || !state.result.modes[m]) return;
    state.mode = m;
    syncModeSeg();
    renderDashboard();
  }

  /* ------------------------------------------------ controls wiring */
  function fillRouteSelect() {
    const sel = $("routeSel");
    sel.innerHTML = "";
    state.presets.forEach((p) => {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent = `${p.label} - ${p.region}${p.cached ? "" : " (live fetch)"}`;
      sel.appendChild(o);
    });
    const o = document.createElement("option");
    o.value = "custom";
    o.textContent = "Custom route (type any two cities)";
    sel.appendChild(o);
  }

  function fillQuickRuns() {
    const box = $("quickRuns");
    box.innerHTML = "";
    state.presets.slice(0, 4).forEach((p) => {
      const b = document.createElement("button");
      b.className = "quick-run";
      b.innerHTML = `<b>${esc(p.label)}</b> \u00B7 ${esc(p.region)}`;
      b.addEventListener("click", () => {
        $("routeSel").value = p.id;
        $("customFields").classList.add("hidden");
        state.mode = "Normal";
        syncModeSeg();
        run();
      });
      box.appendChild(b);
    });
  }

  function onRouteChange() {
    const isCustom = $("routeSel").value === "custom";
    $("customFields").classList.toggle("hidden", !isCustom);
  }

  function swapRoute() {
    const cur = $("routeSel").value;
    if (cur !== "custom") {
      const p = state.presets.find((x) => x.id === cur);
      const rev = state.presets.find(
        (x) => x.origin === p.destination && x.destination === p.origin &&
          JSON.stringify(x.via) === JSON.stringify(p.via));
      if (rev) { $("routeSel").value = rev.id; onRouteChange(); return; }
      // no reverse preset: move to custom with reversed values
      $("routeSel").value = "custom";
      $("originInput").value = p.destination;
      $("destInput").value = p.origin;
      $("viaInput").value = (p.via || []).join(", ");
      onRouteChange();
      return;
    }
    const o = $("originInput").value;
    $("originInput").value = $("destInput").value;
    $("destInput").value = o;
  }

  /* autocomplete */
  function wireAutocomplete(inputId, acId) {
    const input = $(inputId), ac = $(acId);
    let timer = null, items = [], selIdx = -1;

    function hide() { ac.classList.add("hidden"); selIdx = -1; }

    function renderList() {
      if (!items.length) {
        ac.innerHTML = `<div class="ac-empty">No matching place found - try "City, State".</div>`;
        ac.classList.remove("hidden");
        return;
      }
      ac.innerHTML = items.map((it, i) =>
        `<div class="ac-item" data-i="${i}">${esc(it.display)}</div>`).join("");
      ac.classList.remove("hidden");
      ac.querySelectorAll(".ac-item").forEach((el) => {
        el.addEventListener("mousedown", (e) => {
          e.preventDefault();
          input.value = items[+el.dataset.i].display.split(", ").slice(0, 2).join(", ");
          hide();
        });
      });
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 3) { hide(); return; }
      timer = setTimeout(async () => {
        try {
          const data = await EVApi.geocode(q);
          items = data.results || [];
          renderList();
        } catch (_) { hide(); }
      }, 550);
    });
    input.addEventListener("blur", () => setTimeout(hide, 180));
    input.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
  }

  /* ------------------------------------------------ init */
  async function init() {
    // wiring
    $("runBtn").addEventListener("click", run);
    $("retryBtn").addEventListener("click", run);
    $("swapBtn").addEventListener("click", swapRoute);
    $("routeSel").addEventListener("change", onRouteChange);
    $("aboutBtn").addEventListener("click", () => $("aboutModal").classList.remove("hidden"));
    $("aboutClose").addEventListener("click", () => $("aboutModal").classList.add("hidden"));
    $("aboutModal").addEventListener("click", (e) => {
      if (e.target === $("aboutModal")) $("aboutModal").classList.add("hidden");
    });
    document.querySelectorAll("#modeSeg .seg").forEach((b) => {
      b.addEventListener("click", () => switchMode(b.dataset.mode));
    });
    const socR = $("socRange");
    const updateSoc = () => {
      $("socOut").textContent = socR.value + "%";
      socR.style.setProperty("--fill", ((socR.value - 30) / 70) * 100 + "%");
    };
    socR.addEventListener("input", updateSoc);
    updateSoc();
    syncModeSeg();
    wireAutocomplete("originInput", "originAc");
    wireAutocomplete("destInput", "destAc");
    window.addEventListener("resize", EVCharts.resizeAll);

    // health
    try {
      const h = await EVApi.health();
      $("apiStatus").className = "status-pill ok";
      $("apiStatus").innerHTML = '<i class="dot"></i><span>API online \u00B7 ' +
        h.bundled_routes.length + ' bundled routes</span>';
    } catch (_) {
      $("apiStatus").className = "status-pill down";
      $("apiStatus").innerHTML = '<i class="dot"></i><span>API offline - start the server (python run_server.py)</span>';
      toast("Cannot reach the backend API. Start it with: python run_server.py");
    }

    // presets + vehicle
    try {
      const p = await EVApi.presets();
      state.presets = p.presets;
      fillRouteSelect();
      fillQuickRuns();
    } catch (_) { toast("Could not load preset routes."); }

    try {
      const v = await EVApi.vehicle();
      state.vehicle = v;
      $("vehicleSpecs").innerHTML =
        `<div class="spec"><b>${v.battery_gross_kwh} kWh</b><span>battery (gross)</span></div>` +
        `<div class="spec"><b>${v.motor_peak_kw} kW</b><span>motor peak</span></div>` +
        `<div class="spec"><b>${v.test_mass_kg} kg</b><span>test mass</span></div>` +
        `<div class="spec"><b>Cd ${v.cd}</b><span>drag coeff.</span></div>` +
        `<div class="spec"><b>\u20B9${v.home_tariff_inr_per_kwh}/kWh</b><span>home tariff</span></div>` +
        `<div class="spec"><b>\u20B9${v.dc_tariff_inr_per_kwh}/kWh</b><span>highway DC tariff</span></div>`;
    } catch (_) {
      $("vehicleSpecs").innerHTML = `<div class="spec-skeleton"></div>`;
    }

    // auto-run the flagship preset for an instant demo
    if (state.presets.length) {
      $("routeSel").value = "pune_mumbai";
      setTimeout(run, 350);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
