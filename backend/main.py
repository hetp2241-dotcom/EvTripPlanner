"""
EV Trip Planner - FastAPI backend.

Serves the frontend (static SPA) and the simulation API:

    GET  /api/health          liveness + bundled-data info
    GET  /api/presets         preset route catalog
    GET  /api/vehicle         vehicle specification
    POST /api/simulate        start a simulation job  -> {job_id}
    GET  /api/jobs/{job_id}   poll job status/progress/result
    GET  /api/geocode?q=...   place lookup (Nominatim) for the UI autocomplete
    GET  /docs                interactive OpenAPI/Swagger UI

Simulations run in a small worker pool so the HTTP thread never blocks; the
frontend polls /api/jobs/{id} for live progress stages.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Use Windows' managed root certificates for outbound HTTPS validation when
# the optional truststore package is installed. This keeps TLS verification on.
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:  # fallback to Python's bundled certificate roots
    pass

import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .service import (run_pipeline, FriendlyError, load_catalog,
                      cached_route_files, preset_by_id, ROOT)
from .osm_stations import UA
from evtrip.config import Vehicle
from evtrip.fetch_route import geocode
from evtrip.tomtom import api_key as tomtom_api_key, search_places

APP_VERSION = "1.0.0"
FRONTEND_DIR = ROOT / "frontend"
MAX_JOBS = 40

app = FastAPI(
    title="EV Trip Planner API",
    description="Real-map BEV trip simulation: OSRM routing, Copernicus DEM "
                "elevation, OSM speed limits, PMSM/NMC physics, DP charging "
                "optimization.",
    version=APP_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=False,
    allow_methods=["*"], allow_headers=["*"],
)


# ==========================================================================
# Job store
# ==========================================================================
class SimulateRequest(BaseModel):
    preset_id: str | None = None
    origin: str | None = None
    destination: str | None = None
    via: list[str] = Field(default_factory=list)
    mode: str = "Normal"
    soc0: float = 0.95
    congestion: str = "offpeak"
    optimize_charging: bool = True
    refresh_route: bool = False


JOBS: dict = {}
JOBS_LOCK = threading.Lock()
EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sim")


def _trim_jobs():
    with JOBS_LOCK:
        if len(JOBS) <= MAX_JOBS:
            return
        done = sorted(
            (j for j in JOBS.values() if j["status"] in ("done", "error")),
            key=lambda j: j["created"],
        )
        for j in done[: len(done) - (MAX_JOBS - 10)]:
            JOBS.pop(j["id"], None)


def _run_job(job_id: str, req_dict: dict):
    job = JOBS.get(job_id)
    if job is None:
        return
    job["status"] = "running"
    job["started"] = time.time()

    def progress(stage: str, frac: float):
        with JOBS_LOCK:
            job["stage"] = stage
            job["progress"] = max(0.0, min(1.0, float(frac)))

    try:
        result = run_pipeline(req_dict, progress)
        with JOBS_LOCK:
            job["result"] = result
            job["status"] = "done"
            job["progress"] = 1.0
            job["stage"] = "Done"
            job["finished"] = time.time()
    except FriendlyError as e:
        with JOBS_LOCK:
            job["status"] = "error"
            job["error"] = {"kind": e.kind, "message": str(e)}
            job["finished"] = time.time()
    except Exception as e:                                       # noqa: BLE001
        traceback.print_exc()
        with JOBS_LOCK:
            job["status"] = "error"
            job["error"] = {
                "kind": "server",
                "message": "Unexpected server error during the simulation.",
                "detail": f"{type(e).__name__}: {e}",
            }
            job["finished"] = time.time()


# ==========================================================================
# API routes
# ==========================================================================
@app.get("/api/health")
def health():
    presets = load_catalog()["presets"]
    cached = [p["cache_name"] for p in presets
              if all(f.exists() for f in cached_route_files(p["cache_name"]))]
    return {
        "status": "ok",
        "version": APP_VERSION,
        "python_threads": True,
        "presets": len(presets),
        "bundled_routes": cached,
        "modes": ["Eco", "Normal", "Sport"],
        "tomtom_routing_configured": bool(tomtom_api_key()),
    }


@app.get("/api/presets")
def presets():
    cat = load_catalog()
    out = []
    for p in cat["presets"]:
        files = cached_route_files(p["cache_name"])
        out.append({**p, "cached": all(f.exists() for f in files)})
    return {"presets": out}


@app.get("/api/vehicle")
def vehicle():
    v = Vehicle()
    return {
        "name": v.name,
        "battery_gross_kwh": v.battery_gross_kwh,
        "battery_usable_kwh": v.usable_kwh,
        "motor_peak_kw": v.motor_peak_kw,
        "motor_peak_torque_nm": v.motor_peak_torque_nm,
        "top_speed_kmh": 165,
        "test_mass_kg": v.test_mass_kg,
        "cd": v.cd,
        "frontal_area_m2": v.frontal_area_m2,
        "home_tariff_inr_per_kwh": v.home_tariff_inr_per_kwh,
        "dc_tariff_inr_per_kwh": v.dc_tariff_inr_per_kwh,
    }


@app.post("/api/simulate")
def simulate(req: SimulateRequest):
    if req.mode not in ("Eco", "Normal", "Sport"):
        raise HTTPException(400, "mode must be Eco, Normal or Sport")
    if req.congestion not in ("offpeak", "evening_peak"):
        raise HTTPException(400, "congestion must be offpeak or evening_peak")
    if not (0.20 <= req.soc0 <= 1.0):
        raise HTTPException(400, "soc0 must be between 0.20 and 1.0")
    if not req.preset_id and not (req.origin and req.destination):
        raise HTTPException(400, "Provide preset_id or origin+destination")
    if not req.preset_id:
        o = (req.origin or "").strip()
        d = (req.destination or "").strip()
        if not o or not d:
            raise HTTPException(400, "Origin and destination are both required.")
        if o.lower() == d.lower():
            raise HTTPException(400,
                                "Origin and destination must be different places.")

    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "status": "queued",
        "stage": "Queued",
        "progress": 0.0,
        "created": time.time(),
        "result": None,
        "error": None,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    EXECUTOR.submit(_run_job, job_id, req.model_dump())
    _trim_jobs()
    return {"job_id": job_id, "status_url": f"/api/jobs/{job_id}"}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job id (server may have restarted)")
    out = {
        "id": job["id"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": round(job["progress"], 3),
        "elapsed_s": round((job.get("finished") or time.time()) - job["created"], 1),
    }
    if job["status"] == "done":
        out["result"] = job["result"]
    if job["status"] == "error":
        out["error"] = job["error"]
    return out


@app.get("/api/geocode")
def geocode_place(q: str):
    q = (q or "").strip()
    if len(q) < 3:
        raise HTTPException(400, "Query too short")
    if tomtom_api_key():
        try:
            return {"results": search_places(q, limit=5)}
        except RuntimeError as e:
            raise HTTPException(502, str(e))
    try:
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "json", "limit": 5},
            headers=UA, timeout=15,
        )
        r.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(502, f"Geocoder unreachable: {e}")
    return {"results": [
        {"display": h.get("display_name"),
         "lat": float(h["lat"]), "lon": float(h["lon"]),
         "type": h.get("type")}
        for h in r.json()
    ]}


# ==========================================================================
# Frontend (static SPA) - mounted last so /api routes win
# ==========================================================================
app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True),
          name="frontend")
