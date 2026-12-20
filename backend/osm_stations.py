"""
Live EV-charging-station lookup along a route via the OpenStreetMap Overpass
API (open data, no API key required).

The bundled curated corridor table (data/stations_geocoded.csv, sourced from
public operator directories) always takes priority; live OSM results are used
to cover ANY custom route worldwide.  OSM has no reliable price tags, so a
documented tariff assumption is applied by connector power class.

Everything here is resilient: a failed Overpass batch is skipped, and a
totally failed lookup simply returns an empty table (the website then falls
back to bundled data only and says so in the UI).
"""
from __future__ import annotations

import re
import time

import numpy as np
import pandas as pd
import requests

OVERPASS_URLS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]
UA = {"User-Agent": "ev-trip-planner-website (open-data BEV simulation)"}

# --------------------------------------------------------------------------
# Tag parsing
# --------------------------------------------------------------------------
def _parse_kw_value(v) -> float:
    """Parse a power-ish tag value ('150 kW', '2x50', '50000 W') to kW."""
    best = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(kW|kw|KW|W|w)?", str(v)):
        val = float(num)
        if unit and unit.lower() == "w":
            val /= 1000.0
        elif not unit and val > 400:          # bare number > 400 -> watts
            val /= 1000.0
        best = max(best, val)
    return best


def _kw_from_tags(tags: dict) -> float:
    """Best-guess charger power [kW] from OSM tags (0 when unknown)."""
    best = 0.0
    for k, v in tags.items():
        kl = k.lower()
        if kl.endswith(":output") or kl in ("power", "charge"):
            best = max(best, _parse_kw_value(v))
    return best


def assumed_tariff(max_kw: float) -> float:
    """Documented tariff assumption by connector class (INR/kWh).

    >=50 kW DC fast : 22.0   (typical Indian highway DC price)
    20-49 kW DC/AC  : 18.0
    < 20 kW slow AC : 12.0
    """
    if max_kw >= 50:
        return 22.0
    if max_kw >= 20:
        return 18.0
    return 12.0


# --------------------------------------------------------------------------
# Overpass query
# --------------------------------------------------------------------------
def _overpass_elements(query: str, attempts_per_mirror: int = 1,
                       timeout_s: float = 8.0) -> list:
    """POST to Overpass mirrors with short timeouts and no long back-off."""
    last_err = None
    for url in OVERPASS_URLS:
        for attempt in range(attempts_per_mirror):
            try:
                rr = requests.post(url, data={"data": query}, headers=UA,
                                   timeout=timeout_s)
                if rr.status_code in (429, 502, 503, 504):
                    continue
                rr.raise_for_status()
                if "json" not in rr.headers.get("content-type", ""):
                    raise RuntimeError("non-JSON Overpass response")
                return rr.json().get("elements", [])
            except Exception as e:                              # noqa: BLE001
                last_err = e
                continue
    raise RuntimeError(f"Overpass unreachable: {last_err}")


def _element_latlon(el: dict):
    if "lat" in el and "lon" in el:
        return float(el["lat"]), float(el["lon"])
    c = el.get("center") or {}
    if "lat" in c and "lon" in c:
        return float(c["lat"]), float(c["lon"])
    return None


def fetch_osm_charging_stations(route_df: pd.DataFrame,
                                progress=None,
                                sample_km: float = 40.0,
                                radius_m: int = 5000,
                                batch_points: int = 14,
                                cap: int = 600,
                                max_duration_s: float = 25.0) -> tuple:
    """Query Overpass for amenity=charging_station near the route.

    Returns (stations_df, note).  stations_df columns:
        name, operator, lat, lon, max_kw, price_inr_per_kwh,
        source, power_assumed
    An empty df + explanatory note is returned when the service cannot be
    reached (the website stays functional on bundled data).
    """
    def _p(stage, frac):
        if progress:
            progress(stage, frac)

    s = route_df["s_m"].to_numpy()
    lat = route_df["lat"].to_numpy()
    lon = route_df["lon"].to_numpy()

    targets = np.arange(0.0, s[-1] + 1.0, sample_km * 1000.0)
    idx = sorted({int(np.clip(np.searchsorted(s, t), 0, len(s) - 1))
                  for t in targets})
    batches = [idx[i:i + batch_points] for i in range(0, len(idx), batch_points)]

    rows, seen_keys, ok_batches = [], set(), 0
    total = 0
    started = time.monotonic()
    for bno, batch in enumerate(batches):
        if time.monotonic() - started >= max_duration_s:
            print(f"[osm-stations] {max_duration_s:.0f}s lookup budget reached; "
                  "using bundled and already-found stations")
            break
        pairs = ",".join(f"{lat[i]:.5f},{lon[i]:.5f}" for i in batch)
        q = (f"[out:json][timeout:8];"
             f"(node(around:{radius_m},{pairs})[amenity=charging_station];"
             f"way(around:{radius_m},{pairs})[amenity=charging_station];);"
             f"out tags center;")
        try:
            elements = _overpass_elements(q, attempts_per_mirror=1,
                                          timeout_s=8.0)
            ok_batches += 1
        except RuntimeError as e:
            print(f"[osm-stations] batch {bno + 1}/{len(batches)} failed: {e}")
            continue
        for el in elements:
            ll = _element_latlon(el)
            if ll is None:
                continue
            la, lo = ll
            key = (round(la, 4), round(lo, 4))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            tags = el.get("tags", {}) or {}
            kw = _kw_from_tags(tags)
            assumed = kw <= 0
            if assumed:
                kw = 30.0                        # documented assumption
            operator = (tags.get("operator") or tags.get("brand") or
                        "Unknown operator")
            name = tags.get("name") or f"{operator} charger"
            total += 1
            if total <= cap:
                rows.append(dict(
                    name=name[:80],
                    operator=operator[:60],
                    lat=la, lon=lo,
                    max_kw=float(kw),
                    price_inr_per_kwh=assumed_tariff(kw),
                    source="OpenStreetMap (live Overpass query)",
                    power_assumed=bool(assumed),
                ))
        _p(f"Fetching live charging stations (batch {bno + 1}/{len(batches)})",
           0.78 + 0.06 * (bno + 1) / max(len(batches), 1))

    df = pd.DataFrame(rows, columns=["name", "operator", "lat", "lon",
                                     "max_kw", "price_inr_per_kwh",
                                     "source", "power_assumed"])
    if len(batches) == 0:
        note = "OSM live lookup skipped (route too short)."
    elif ok_batches == 0:
        note = ("OpenStreetMap live station lookup unavailable right now; "
                "using bundled corridor data only.")
    else:
        skipped = len(batches) - ok_batches
        note = (f"OpenStreetMap live query: {len(df)} chargers found "
                f"({ok_batches}/{len(batches)} corridor batches ok"
                + (f", {skipped} skipped" if skipped else "") + ").")
    print(f"[osm-stations] {note}")
    return df, note
