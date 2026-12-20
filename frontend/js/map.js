/* ============================================================
 * EV Trip Planner - Leaflet route + charging-station map
 * ============================================================ */
(function () {
  "use strict";

  const EVMap = {};
  let map = null;
  let layer = null;
  const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const TILE_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

  function powerClass(kw) {
    if (kw >= 50) return { color: "#fb7185", label: "DC fast (50 kW+)" };
    if (kw >= 20) return { color: "#fbbf24", label: "Fast AC / DC (20-49 kW)" };
    return { color: "#45c4ff", label: "Slow AC (<20 kW)" };
  }

  EVMap.init = function () {
    if (map) return map;
    map = L.map("map", { preferCanvas: true, zoomControl: true });
    L.tileLayer(TILE_URL, { attribution: TILE_ATTR, maxZoom: 18 }).addTo(map);
    layer = L.layerGroup().addTo(map);
    return map;
  };

  EVMap.invalidate = function () {
    if (map) setTimeout(() => map.invalidateSize(), 120);
  };

  function popupStation(st) {
    const pw = st.power_assumed
      ? `${st.max_kw} kW <i>(power not tagged - assumed)</i>`
      : `${st.max_kw} kW`;
    return `<div style="max-width:240px">
      <b>${st.name}</b><br>
      <span style="color:#94a5bd">${st.operator}</span><br>
      ${pw} &middot; &#8377;${st.price_inr_per_kwh}/kWh<br>
      km ${st.s_km} &middot; ${st.off_route_m > 150 ? Math.round(st.off_route_m) + " m off route &middot; " : ""}${st.curated ? '<span style="color:#34e39b">curated listing</span>' : '<span style="color:#45c4ff">OpenStreetMap live</span>'}
    </div>`;
  }

  /**
   * Draw the route, stations and optimized charge stops.
   */
  EVMap.draw = function (result, mode) {
    EVMap.init();
    layer.clearLayers();

    const pts = result.route.map_points;
    const latlngs = pts.lat.map((la, i) => [la, pts.lon[i]]);

    // shadow + main polyline
    L.polyline(latlngs, { color: "rgba(0,0,0,0.55)", weight: 8, opacity: 0.5 }).addTo(layer);
    L.polyline(latlngs, { color: "#34e39b", weight: 4.5, opacity: 0.95 }).addTo(layer);

    const first = latlngs[0], last = latlngs[latlngs.length - 1];
    L.marker(first, {
      icon: L.divIcon({ className: "", html: '<div class="start-marker">A</div>', iconSize: [22, 22], iconAnchor: [11, 11] }),
      zIndexOffset: 900,
    }).addTo(layer).bindPopup(`<b>Start</b><br>${result.route.origin}`);
    L.marker(last, {
      icon: L.divIcon({ className: "", html: '<div class="end-marker">B</div>', iconSize: [22, 22], iconAnchor: [11, 11] }),
      zIndexOffset: 900,
    }).addTo(layer).bindPopup(`<b>Destination</b><br>${result.route.destination}`);

    // stations (colored by power class)
    (result.charging.stations || []).forEach((st) => {
      const cls = powerClass(st.max_kw);
      L.circleMarker([st.lat, st.lon], {
        radius: st.curated ? 6 : 4.5,
        color: "#0b1220", weight: 1.5,
        fillColor: cls.color, fillOpacity: 0.92,
      }).addTo(layer).bindPopup(popupStation(st));
    });

    // optimized charging stops for the selected mode
    const ch = result.charging.modes[mode];
    if (ch && ch.required && ch.optimized) {
      ch.optimized.stops.forEach((st, i) => {
        const found = (result.charging.stations || []).find(
          (s) => Math.abs(s.s_km - st.s_km) < 0.3 && s.name === st.name
        );
        const pos = found ? [found.lat, found.lon] : null;
        if (pos) {
          L.marker(pos, {
            icon: L.divIcon({
              className: "",
              html: `<div class="chg-marker" style="background:#fbbf24"><span>${i + 1}</span></div>`,
              iconSize: [26, 26], iconAnchor: [13, 24],
            }),
            zIndexOffset: 1000,
          }).addTo(layer).bindPopup(
            `<b>Charging stop ${i + 1}</b><br>${st.name}<br>` +
            `${st.arrive_soc}% &rarr; ${st.depart_soc}% &middot; ${st.minutes} min<br>` +
            `${st.power_kw} kW &middot; &#8377;${st.cost_inr}`
          );
        }
      });
    }

    const bounds = L.latLngBounds(latlngs).pad(0.06);
    map.invalidateSize();
    map.fitBounds(bounds);
    // re-fit once the layout has settled (the map may have just been unhidden)
    setTimeout(() => { map.invalidateSize(); map.fitBounds(bounds); }, 220);
    EVMap.invalidate();
  };

  EVMap.legendHTML = function () {
    return `
      <div class="lg-row"><span class="lg-swatch" style="background:#34e39b"></span> Route (A to B)</div>
      <div class="lg-row"><span class="lg-swatch" style="background:#fb7185"></span> DC fast 50 kW+</div>
      <div class="lg-row"><span class="lg-swatch" style="background:#fbbf24"></span> Fast 20-49 kW</div>
      <div class="lg-row"><span class="lg-swatch" style="background:#45c4ff"></span> Slow AC &lt;20 kW</div>
      <div class="lg-row"><span class="lg-swatch" style="background:#fbbf24;border-radius:50%"></span> Numbered pin = optimized charge stop</div>`;
  };

  window.EVMap = EVMap;
})();
