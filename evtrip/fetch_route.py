"""
Real-time map data acquisition for BEV trip planning.

Data sources (all open, no API key required)
--------------------------------------------
- Routing      : OSRM public demo server (OpenStreetMap data),
                 https://router.project-osrm.org  (OSLv1 / ODbL licensed data)
- Geocoding    : Nominatim, https://nominatim.openstreetmap.org
- Elevation    : Open-Meteo Elevation API (Copernicus DEM GLO-90),
                 https://api.open-meteo.com/v1/elevation
- Speed limits : OpenStreetMap `maxspeed` tags via Overpass API mirrors
                 (kumi.systems, osm.ch)  -- falls back to statutory class
                 defaults when a way carries no tag.

A Google Maps Directions + Elevation variant (`google_maps_route`) is included
for parity with the project brief; it requires the user's own API key and is
never called by the open-data demo.

Every fetched route is cached to  <cache_dir>/<name>_route.csv  (+ raw JSON)
so results are exactly reproducible offline.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd
import requests

from .config import SPEED_LIMITS_KMH

OSRM_URL = "https://router.project-osrm.org/route/v1/driving/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OPEN_METEO_ELEV = "https://api.open-meteo.com/v1/elevation"
OVERPASS_URLS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
UA = {"User-Agent": "ev-trip-planner (educational BEV simulation project)"}

R_EARTH_M = 6371000.0


# ==========================================================================
# Geocoding
# ==========================================================================
def geocode(place: str) -> tuple:
    """Return (lat, lon) for a free-text place using Nominatim."""
    r = requests.get(
        NOMINATIM_URL,
        params={"q": place, "format": "json", "limit": 1},
        headers=UA, timeout=20,
    )
    r.raise_for_status()
    hits = r.json()
    if not hits:
        raise ValueError(f"Geocoder could not resolve: {place!r}")
    best = hits[0]
    return float(best["lat"]), float(best["lon"])


# ==========================================================================
# Polyline decoding (Google/OSRM encoded polyline, precision 1e-6)
# ==========================================================================
def decode_polyline(s: str, precision: float = 1e-6) -> np.ndarray:
    """Decode an encoded polyline into an (N, 2) array of [lat, lon]."""
    coords = []
    index = lat = lon = 0
    while index < len(s):
        for which in (0, 1):  # 0 = lat, 1 = lon
            result, shift = 0, 0
            while True:
                b = ord(s[index]) - 63
                index += 1
                result |= (b & 0x1f) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(result >> 1) if (result & 1) else (result >> 1)
            if which == 0:
                lat += d
            else:
                lon += d
        coords.append((lat * precision, lon * precision))
    return np.array(coords)


# ==========================================================================
# OSRM routing
# ==========================================================================
def osrm_route(o_lat, o_lon, d_lat, d_lon, via_latlon=None) -> dict:
    """Fetch the driving route from the OSRM demo server.

    via_latlon: optional list of [lat, lon] waypoints the route must pass
    (e.g. Kolhapur on the Pune -> Goa corridor).
    """
    coords = f"{o_lon:.6f},{o_lat:.6f}"
    if via_latlon:
        for la, lo in via_latlon:
            coords += f";{lo:.6f},{la:.6f}"
    coords += f";{d_lon:.6f},{d_lat:.6f}"
    params = {
        "overview": "full",
        "geometries": "polyline6",
        "steps": "true",
        "annotations": "distance,duration",
        "alternatives": "2",
    }
    r = requests.get(OSRM_URL + coords, params=params, headers=UA, timeout=30)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok":
        raise RuntimeError(f"OSRM error: {data.get('code')}")
    return data


# ==========================================================================
# Elevation (Open-Meteo, Copernicus DEM GLO-90)
# ==========================================================================
def fetch_elevations(lats, lons, chunk: int = 100, sleep_s: float = 1.0,
                     max_retries: int = 4) -> np.ndarray:
    """Batched elevation lookup with 429 backoff. Returns metres (signed)."""
    lats = np.asarray(lats, dtype=float)
    lons = np.asarray(lons, dtype=float)
    out = np.empty(len(lats))
    for i in range(0, len(lats), chunk):
        la = ",".join(f"{v:.6f}" for v in lats[i:i + chunk])
        lo = ",".join(f"{v:.6f}" for v in lons[i:i + chunk])
        for attempt in range(max_retries):
            try:
                rr = requests.get(
                    OPEN_METEO_ELEV,
                    params={"latitude": la, "longitude": lo},
                    headers=UA, timeout=30,
                )
                if rr.status_code == 429:
                    wait = 5.0 * (attempt + 1)
                    print(f"[elevation] rate-limited, waiting {wait:.0f}s")
                    time.sleep(wait)
                    continue
                rr.raise_for_status()
                out[i:i + chunk] = rr.json()["elevation"]
                break
            except requests.RequestException:
                if attempt == max_retries - 1:
                    raise
                time.sleep(5.0 * (attempt + 1))
        time.sleep(sleep_s)
    return out


# ==========================================================================
# Overpass: corridor speed limits
# ==========================================================================
def _parse_maxspeed(tag) -> float:
    """Parse an OSM maxspeed tag to km/h; None when unusable."""
    if tag is None:
        return None
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mph|kph|km/h|kmh)?", str(tag))
    if not m:
        return None
    val = float(m.group(1))
    if m.group(2) == "mph":
        val *= 1.60934
    return val


def overpass_corridor_ways(coords_latlon: np.ndarray, radius_m: float = 400.0,
                           sample_every_m: float = 5000.0,
                           batch_points: int = 24,
                           max_duration_s: float = 20.0) -> pd.DataFrame:
    """Query Overpass for drivable ways near the route and return their
    vertices with `highway` class and parsed `maxspeed`.

    Corridor sample points are split into small batches (one multi-point
    `around` per request) to keep individual queries light; mirrors are
    tried in order with back-off.  A batch that still fails is skipped
    (those route sections fall back to step-inferred classes).  Ways are
    de-duplicated by OSM id.
    """
    import time as _time

    lats, lons = coords_latlon[:, 0], coords_latlon[:, 1]
    step_m = np.hypot(np.diff(lats) * 111320.0,
                      np.diff(lons) * 111320.0 * np.cos(np.radians(lats[:-1])))
    s = np.concatenate([[0.0], np.cumsum(step_m)])
    targets = np.arange(sample_every_m, s[-1], sample_every_m)
    idx = [0] + [int(np.searchsorted(s, st)) for st in targets if st < s[-1]]
    idx = sorted({i for i in idx if 0 <= i < len(lats)})
    if idx[-1] != len(lats) - 1:
        idx.append(len(lats) - 1)

    started = _time.monotonic()
    rows = []
    seen = set()
    failed = 0
    batches = [idx[i:i + batch_points] for i in range(0, len(idx), batch_points)]
    for bno, batch in enumerate(batches):
        if _time.monotonic() - started >= max_duration_s:
            print(f"[overpass] {max_duration_s:.0f}s lookup budget reached; "
                  "using fallback road classes for remaining sections")
            break
        pairs = ",".join(f"{lats[i]:.5f},{lons[i]:.5f}" for i in batch)
        q = (f'[out:json][timeout:8];'
             f'way(around:{radius_m:.0f},{pairs})["highway"]'
             f'["highway"~"^(motorway|motorway_link|trunk|trunk_link|primary|'
             f'primary_link|secondary|secondary_link|tertiary|tertiary_link|'
             f'unclassified|residential|living_street)$"];'
             f'out tags geom;')
        try:
            elements = _overpass_post(q, attempts=1, timeout_s=8)
        except RuntimeError as e:
            failed += 1
            print(f"[overpass] batch {bno + 1}/{len(batches)} failed: {e}")
            continue
        for el in elements:
            if el["id"] in seen:
                continue
            seen.add(el["id"])
            tags = el.get("tags", {})
            hw = tags.get("highway")
            vmax = _parse_maxspeed(tags.get("maxspeed"))
            for pt in (el.get("geometry") or []):
                rows.append((pt["lat"], pt["lon"], el["id"], hw, vmax))
        if (bno + 1) % 4 == 0 or bno == len(batches) - 1:
            print(f"[overpass] batch {bno + 1}/{len(batches)}, "
                  f"{len(seen)} unique ways")
    if failed == len(batches) or not rows:
        raise RuntimeError("all Overpass batches failed")
    if failed:
        print(f"[overpass] warning: {failed}/{len(batches)} batches skipped")
    return pd.DataFrame(rows, columns=["lat", "lon", "way_id", "highway",
                                       "maxspeed"])


def _overpass_post(query: str, attempts: int = 1,
                   timeout_s: float = 8.0) -> list:
    """POST to the Overpass mirrors with retry/back-off; returns elements."""
    import time as _time
    last_err = None
    for url in OVERPASS_URLS:
        for attempt in range(attempts):
            try:
                rr = requests.post(url, data={"data": query}, headers=UA,
                                   timeout=timeout_s)
                if rr.status_code in (429, 504, 502, 503):
                    continue
                rr.raise_for_status()
                if "json" not in rr.headers.get("content-type", ""):
                    raise RuntimeError("non-JSON Overpass response")
                return rr.json().get("elements", [])
            except Exception as e:                    # pragma: no cover
                last_err = e
                continue
    raise RuntimeError(f"Overpass unreachable: {last_err}")


def _match_route_to_ways(route: pd.DataFrame, ways: pd.DataFrame,
                         max_dist_m: float = 50.0) -> pd.DataFrame:
    """Nearest-way-vertex match (KD-tree) to attach highway/maxspeed to route."""
    from scipy.spatial import cKDTree

    n_ways = len(ways)
    lat0 = math.radians(route["lat"].mean())
    scale_x = R_EARTH_M * math.cos(lat0)
    way_xy = np.column_stack([
        np.radians(ways["lon"].to_numpy()) * scale_x,
        np.radians(ways["lat"].to_numpy()) * R_EARTH_M,
    ])
    tree = cKDTree(way_xy)
    r_xy = np.column_stack([
        np.radians(route["lon"].to_numpy()) * scale_x,
        np.radians(route["lat"].to_numpy()) * R_EARTH_M,
    ])
    dist, idx = tree.query(r_xy, distance_upper_bound=max_dist_m)
    ok = np.isfinite(dist) & (idx < n_ways)

    out = route.copy()
    highway = np.full(len(route), None, dtype=object)
    maxspeed = np.full(len(route), np.nan)
    if ok.any():
        way_hw = ways["highway"].to_numpy()
        way_ms = np.asarray(ways["maxspeed"].to_numpy(), dtype=float)
        highway[ok] = way_hw[idx[ok]]
        maxspeed[ok] = way_ms[idx[ok]]
    out["highway"] = highway
    out["maxspeed_kmh"] = maxspeed
    out["match_dist_m"] = np.where(ok, dist, np.inf)
    return out


# ==========================================================================
# Route assembly
# ==========================================================================
@dataclass
class RouteMeta:
    name: str
    origin: str
    destination: str
    osrm_distance_km: float
    osrm_freeflow_min: float
    elevation_source: str = "Open-Meteo / Copernicus DEM GLO-90"
    routing_source: str = "OSRM (OpenStreetMap)"
    limit_coverage: float = 0.0     # fraction of route with OSM maxspeed tags
    notes: str = ""


def _cumdist(coords: np.ndarray) -> np.ndarray:
    dlat = np.diff(coords[:, 0]) * 111320.0
    dlon = np.diff(coords[:, 1]) * 111320.0 * np.cos(np.radians(coords[:-1, 0]))
    return np.concatenate([[0.0], np.cumsum(np.hypot(dlat, dlon))])


def _steps_class_fallback(osrm_json: dict, s_raw: np.ndarray) -> np.ndarray:
    """Road class per route sample inferred from OSRM step names/refs.

    Heuristic fallback used wherever OSM way matching is unavailable:
      'Expressway' in name -> motorway | NH ref -> trunk | SH ref -> secondary
      named street -> primary | unnamed -> unclassified
    """
    steps = osrm_json["routes"][0]["legs"][0]["steps"]
    d = np.array([st.get("distance", 0.0) for st in steps], dtype=float)
    cum = np.concatenate([[0.0], np.cumsum(d)])
    cum = cum / max(cum[-1], 1.0) * s_raw[-1]
    classes = []
    for st in steps:
        name = (st.get("name") or "").lower()
        ref = (st.get("ref") or "").upper()
        refs = [tok.strip() for tok in ref.replace(";", " ").split()]
        if "expressway" in name or "freeway" in name:
            c = "motorway"
        elif any(r.startswith("NH") for r in refs):
            c = "trunk"
        elif any(r.startswith("SH") for r in refs):
            c = "secondary"
        elif name:
            c = "primary"
        else:
            c = "unclassified"
        classes.append(c)
    idx = np.clip(np.searchsorted(cum, s_raw, side="right") - 1,
                  0, len(classes) - 1)
    return np.array(classes)[idx]


def build_route_df(osrm_json: dict, meta_kw: dict, elevation_step_m: float = 200.0,
                   grid_step_m: float = 10.0,
                   include_osm_ways: bool = True,
                   include_elevation: bool = True,
                   fallback_speed_limit_kmh: float | None = None) -> pd.DataFrame:
    """Assemble the processed route table used by the rest of the pipeline."""
    route = osrm_json["routes"][0]
    coords = decode_polyline(route["geometry"])           # [lat, lon]
    s_raw = _cumdist(coords)
    total_km = route["distance"] / 1000.0

    # --- elevation on a subsampled grid, then interpolated ---------------
    # sample the polyline by distance (every `elevation_step_m` metres)
    idx = [0]
    next_s = elevation_step_m
    for i in range(1, len(coords)):
        if s_raw[i] >= next_s:
            idx.append(i)
            next_s += elevation_step_m
    idx.append(len(coords) - 1)
    idx = np.array(sorted(set(idx)))
    if include_elevation:
        ele_sub = fetch_elevations(coords[idx, 0], coords[idx, 1])
        ele = np.interp(s_raw, s_raw[idx], ele_sub)
    else:
        # Traffic alternatives are ranked with a fast, terrain-neutral EV
        # estimate. The recommended route gets the full DEM profile below.
        ele = np.zeros(len(coords), dtype=float)

    # --- road class: OSM way match (primary) + OSRM step inference (fallback)
    fallback_cls = _steps_class_fallback(osrm_json, s_raw)
    raw = pd.DataFrame({"lat": coords[:, 0], "lon": coords[:, 1],
                        "ele_m": ele, "s_m": s_raw})
    try:
        if not include_osm_ways:
            raise RuntimeError("road lookup skipped for route estimate")
        ways = overpass_corridor_ways(coords)
        raw = _match_route_to_ways(raw, ways)
        matched = raw["highway"].to_numpy()
        highway = np.where(pd.isna(matched), fallback_cls, matched)
        vmax = np.asarray(raw["maxspeed_kmh"].to_numpy(), dtype=float)
        limit_source = np.where(np.isfinite(vmax), "osm_maxspeed",
                                 "class_default")
    except Exception as e:                                # pragma: no cover
        if include_osm_ways:
            print(f"[fetch_route] Overpass unavailable ({e}); "
                  f"using OSRM step classes + statutory defaults")
        raw = pd.DataFrame({"lat": coords[:, 0], "lon": coords[:, 1],
                            "ele_m": ele, "s_m": s_raw})
        highway = fallback_cls
        vmax = np.full(len(s_raw), np.nan)
        limit_source = np.full(len(s_raw), "class_default")

    # --- uniform distance grid ---------------------------------------------
    s_grid = np.arange(0.0, s_raw[-1], grid_step_m)
    lat = np.interp(s_grid, s_raw, raw["lat"].to_numpy())
    lon = np.interp(s_grid, s_raw, raw["lon"].to_numpy())
    ele_g = np.interp(s_grid, s_raw, raw["ele_m"].to_numpy())

    # class on the uniform grid (nearest sample)
    cls_idx = np.searchsorted(s_raw, s_grid, side="right") - 1
    cls_idx = np.clip(cls_idx, 0, len(raw) - 1)
    hw = highway[cls_idx]
    vmax = vmax[cls_idx]
    vmax_src = limit_source[cls_idx]

    limits = np.array([SPEED_LIMITS_KMH.get(c, 40.0) for c in hw], dtype=float)
    if fallback_speed_limit_kmh is not None:
        limits[:] = float(np.clip(fallback_speed_limit_kmh, 30.0, 110.0))
    from_osm = np.isfinite(np.asarray(vmax, dtype=float))
    limits[from_osm] = np.asarray(vmax, dtype=float)[from_osm]

    df = pd.DataFrame({
        "s_m": s_grid,
        "lat": lat,
        "lon": lon,
        "ele_m": ele_g,
        "highway_class": hw,
        "speed_limit_kmh": limits,
        "limit_source": vmax_src,
    })
    if route.get("traffic_factor") is not None:
        # A route-wide live/free-flow ratio is a coarse calibration from
        # TomTom's ETA summary; it is not a point-by-point speed feed.
        df["traffic_factor"] = float(route["traffic_factor"])

    # --- road grade (elevation smoothed over a 250 m window) ---------------
    win = max(3, int(250.0 / grid_step_m) | 1)
    kernel = np.ones(win) / win
    ele_sm = np.convolve(ele_g, kernel, mode="same")
    dh = np.gradient(ele_sm, s_grid)
    df["grade_rad"] = np.arctan(np.clip(dh, -0.12, 0.12))

    meta = RouteMeta(
        osrm_distance_km=total_km,
        osrm_freeflow_min=route["duration"] / 60.0,
        limit_coverage=float(np.mean(vmax_src == "osm_maxspeed")),
        **meta_kw,
    )
    return df, meta


# ==========================================================================
# Public entry point with caching
# ==========================================================================
def get_route(origin: str, destination: str, name: str,
              cache_dir: str = "data", refresh: bool = False,
              grid_step_m: float = 10.0,
              elevation_step_m: float = 200.0,
              via: list = None) -> tuple:
    """Fetch (or load from cache) a processed route table.

    via: optional list of place names the route must pass (geocoded).
    Returns (route_df, meta).  Cached as <cache_dir>/<name>_route.csv and
    <cache_dir>/<name>_meta.json.
    """
    os.makedirs(cache_dir, exist_ok=True)
    csv = os.path.join(cache_dir, f"{name}_route.csv")
    meta_f = os.path.join(cache_dir, f"{name}_meta.json")
    if os.path.exists(csv) and os.path.exists(meta_f) and not refresh:
        df = pd.read_csv(csv)
        with open(meta_f) as f:
            meta = RouteMeta(**json.load(f))
        return df, meta

    print(f"[fetch_route] {origin} -> {destination}")
    o_lat, o_lon = geocode(origin)
    d_lat, d_lon = geocode(destination)
    via_latlon = None
    if via:
        via_latlon = [geocode(v) for v in via]
    data = osrm_route(o_lat, o_lon, d_lat, d_lon, via_latlon)
    df, meta = build_route_df(
        data,
        meta_kw={"name": name, "origin": origin, "destination": destination},
        grid_step_m=grid_step_m,
        elevation_step_m=elevation_step_m,
    )
    df.to_csv(csv, index=False)
    with open(meta_f, "w") as f:
        json.dump(asdict(meta), f, indent=2)
    print(f"[fetch_route] {len(df)} samples, {meta.osrm_distance_km:.1f} km, "
          f"maxspeed coverage {meta.limit_coverage * 100:.0f}%")
    return df, meta


# ==========================================================================
# Google Maps variant (requires the user's own API key; see project brief)
# ==========================================================================
def google_maps_route(api_key: str, origin: str, destination: str) -> tuple:
    """Same output format as `get_route` but from Google Maps Platform.

    Uses the Directions API (traffic-aware durations when departure_time is
    set) and the Elevation API.  Enable "Directions API" + "Elevation API"
    and pass your key.  Data (c) Google.

    Note: Google's ToS require the map tiles attribution; this function only
    extracts route geometry/elevation/speed features, not tiles.
    """
    import googlemaps  # pip install googlemaps
    gmaps = googlemaps.Client(key=api_key)
    dirs = gmaps.directions(origin, destination, mode="driving",
                            departure_time=int(time.time()))
    if not dirs:
        raise RuntimeError("Google Directions returned no route")
    leg = dirs[0]["legs"][0]
    pts = []
    for step in leg["steps"]:
        pts.append(step["start_location"])
        pts.append(step["end_location"])
    lats = [p["lat"] for p in pts]
    lons = [p["lng"] for p in pts]
    # thin to ~100 m and get elevation
    coords = np.column_stack([lats, lons])
    s = _cumdist(coords)
    keep = [0]
    for i in range(1, len(coords)):
        if s[i] - s[keep[-1]] >= 100.0:
            keep.append(i)
    keep.append(len(coords) - 1)
    keep = sorted(set(keep))
    elev = gmaps.elevation([(float(coords[i, 0]), float(coords[i, 1]))
                            for i in keep])
    ele = np.array([e["elevation"] for e in elev])

    s_g = np.arange(0, s[-1], 10.0)
    lat_g = np.interp(s_g, s[keep], coords[keep, 0])
    lon_g = np.interp(s_g, s[keep], coords[keep, 1])
    ele_g = np.interp(s_g, np.array(s)[keep], ele)
    win = max(3, 25 | 1)
    ele_sm = np.convolve(ele_g, np.ones(win) / win, mode="same")
    grade = np.arctan(np.clip(np.gradient(ele_sm, s_g), -0.12, 0.12))

    # per-step average speed from traffic-aware duration -> implied limit
    speeds = []
    for step in leg["steps"]:
        v = step["distance"]["value"] / max(step["duration"]["value"], 1) * 3.6
        speeds.append(min(v, 120.0))
    step_s = np.cumsum([0] + [st["distance"]["value"] for st in leg["steps"]])
    v_t = np.interp(s_g, step_s, [speeds[0]] + speeds)
    df = pd.DataFrame({
        "s_m": s_g, "lat": lat_g, "lon": lon_g, "ele_m": ele_g,
        "highway_class": "google_traffic", "speed_limit_kmh": v_t,
        "limit_source": "google_duration", "grade_rad": grade,
    })
    meta = RouteMeta(
        name="google", origin=origin, destination=destination,
        osrm_distance_km=leg["distance"]["value"] / 1000.0,
        osrm_freeflow_min=leg["duration"]["value"] / 60.0,
        routing_source="Google Maps Directions API",
    )
    return df, meta
