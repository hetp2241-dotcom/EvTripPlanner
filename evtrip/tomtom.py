"""TomTom Routing API helpers for live-traffic route alternatives."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

import requests

ROUTING_URL = "https://api.tomtom.com/routing/1/calculateRoute/"
GEOCODE_URL = "https://api.tomtom.com/search/2/geocode/"
SEARCH_URL = "https://api.tomtom.com/search/2/search/"


def _load_local_env() -> None:
    """Load simple KEY=VALUE settings from the project .env file."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip().strip("\"'")
        if name and value and name not in os.environ:
            os.environ[name] = value


def api_key() -> str | None:
    _load_local_env()
    value = os.environ.get("TOMTOM_API_KEY", "").strip()
    return value or None


def _get_json(url: str, params: dict, product: str) -> dict:
    try:
        response = requests.get(url, params=params, timeout=20)
    except requests.RequestException:
        raise RuntimeError(f"TomTom {product} could not be reached.") from None
    if response.status_code in (401, 403):
        raise RuntimeError(f"TomTom rejected the key or it does not have {product} access.")
    try:
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        raise RuntimeError(f"TomTom {product} request failed (HTTP {response.status_code}).") from None


def geocode(place: str) -> tuple[float, float]:
    """Resolve a place using TomTom's Geocoding API; return (lat, lon)."""
    key = api_key()
    if not key:
        raise RuntimeError("TomTom is not configured.")
    data = _get_json(GEOCODE_URL + quote(place, safe="") + ".json",
                     {"key": key, "limit": 1}, "Geocoding API")
    results = data.get("results", [])
    if not results:
        raise ValueError(f"TomTom could not find {place!r}.")
    position = results[0]["position"]
    return float(position["lat"]), float(position["lon"])


def search_places(query: str, limit: int = 5) -> list[dict]:
    """Return place suggestions for the website's origin/destination fields."""
    key = api_key()
    if not key:
        return []
    data = _get_json(SEARCH_URL + quote(query, safe="") + ".json",
                     {"key": key, "limit": max(1, min(int(limit), 10)),
                      "typeahead": "true", "language": "en-GB"},
                     "Search API")
    results = []
    for item in data.get("results", []):
        position = item.get("position") or {}
        address = item.get("address") or {}
        if "lat" not in position or "lon" not in position:
            continue
        results.append({
            "display": address.get("freeformAddress") or (item.get("poi") or {}).get("name"),
            "lat": float(position["lat"]),
            "lon": float(position["lon"]),
            "type": item.get("type"),
        })
    return [item for item in results if item["display"]]


def _encode_polyline(points: list[tuple[float, float]], precision: int = 6) -> str:
    factor = 10 ** precision
    previous_lat = previous_lon = 0
    output = []
    for latitude, longitude in points:
        for axis, value in enumerate((round(latitude * factor),
                                      round(longitude * factor))):
            previous = previous_lat if axis == 0 else previous_lon
            delta = value - previous
            if axis == 0:
                previous_lat = value
            else:
                previous_lon = value
            encoded = ~(delta << 1) if delta < 0 else delta << 1
            while encoded >= 0x20:
                output.append(chr((0x20 | (encoded & 0x1f)) + 63))
                encoded >>= 5
            output.append(chr(encoded + 63))
    return "".join(output)


def _normalize_route(route: dict) -> dict:
    points: list[tuple[float, float]] = []
    for leg in route.get("legs", []):
        leg_points = leg.get("points") or []
        if leg_points:
            for point in leg_points:
                pair = (float(point["latitude"]), float(point["longitude"]))
                if not points or pair != points[-1]:
                    points.append(pair)
        elif leg.get("encodedPolyline"):
            from .fetch_route import decode_polyline
            precision = int(leg.get("encodedPolylinePrecision", 5))
            decoded = decode_polyline(leg["encodedPolyline"], 10 ** -precision)
            for point in decoded:
                pair = (float(point[0]), float(point[1]))
                if not points or pair != points[-1]:
                    points.append(pair)

    summary = route.get("summary", {})
    distance = float(summary.get("lengthInMeters", 0.0))
    live_duration = float(summary.get("travelTimeInSeconds", 0.0))
    freeflow_duration = float(summary.get("noTrafficTravelTimeInSeconds") or live_duration)
    traffic_factor = max(0.35, min(1.0, freeflow_duration / max(live_duration, 1.0)))
    if len(points) < 2 or distance <= 0 or live_duration <= 0:
        raise ValueError("TomTom returned a route without usable geometry or summary data.")
    # The existing route builder consumes an OSRM-shaped route object. Keep
    # the geometry and metrics, while road-class matching still comes from OSM.
    return {
        "distance": distance,
        "duration": freeflow_duration,
        "geometry": _encode_polyline(points),
        "legs": [{"steps": [{"distance": distance, "name": "", "ref": ""}]}],
        "traffic_factor": traffic_factor,
    }


def fetch_route_candidates(origin: tuple[float, float],
                           destination: tuple[float, float],
                           via: list[tuple[float, float]] | None = None,
                           max_alternatives: int = 5) -> list[dict]:
    """Fetch up to five routes, with live traffic, from TomTom."""
    key = api_key()
    if not key:
        raise RuntimeError("TomTom routing is not configured. Add TOMTOM_API_KEY to the project .env file.")
    locations = [origin, *(via or []), destination]
    path = ":".join(f"{lat:.6f},{lon:.6f}" for lat, lon in locations)
    try:
        response = requests.get(
            ROUTING_URL + path + "/json",
            params={
                "key": key,
                "traffic": "true",
                "departAt": "now",
                "routeType": "fastest",
                "maxAlternatives": max(0, min(int(max_alternatives), 5)),
                "alternativeType": "anyRoute",
                "routeRepresentation": "polyline",
                "sectionType": "traffic",
                "computeTravelTimeFor": "all",
                "report": "effectiveSettings",
            },
            timeout=45,
        )
    except requests.RequestException:
        raise RuntimeError("TomTom could not be reached. Check the connection and try again.") from None
    if response.status_code in (401, 403):
        raise RuntimeError("TomTom rejected the key or the key does not have Routing API access.")
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        # Do not echo the request URL: TomTom carries the API key in its query.
        raise RuntimeError(f"TomTom routing request failed (HTTP {response.status_code}).") from None
    candidates = []
    for index, route in enumerate(response.json().get("routes", [])):
        summary = route.get("summary", {})
        candidates.append({
            "index": index,
            "route": {"code": "Ok", "routes": [_normalize_route(route)]},
            "distance_km": float(summary.get("lengthInMeters", 0.0)) / 1000.0,
            "travel_time_min": float(summary.get("travelTimeInSeconds", 0.0)) / 60.0,
            "traffic_delay_min": float(summary.get("trafficDelayInSeconds", 0.0)) / 60.0,
            "freeflow_time_min": float(summary.get("noTrafficTravelTimeInSeconds", 0.0)) / 60.0,
        })
    if not candidates:
        raise RuntimeError("TomTom did not return a drivable route for these places.")
    return candidates
