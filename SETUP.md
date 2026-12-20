# SETUP.md - EV Trip Planner Full Website

Complete installation and operation guide. Follow it top to bottom on a
**fresh Windows machine** and you will be running the website in a few
minutes with **three terminal commands** (or one double-click with
`start_windows.bat`).

- Supported OS: Windows 10/11 (primary), macOS 12+, Linux (any recent distro)
- Skill level assumed: none - every command is copy-paste ready

---

## 1. System requirements

| Item | Minimum | Recommended |
| --- | --- | --- |
| Operating system | Windows 10 64-bit | Windows 11 |
| RAM | 4 GB | 8 GB |
| Disk space | 1.5 GB free | 3 GB |
| Python | **3.10** | 3.11 or 3.12 |
| Internet | needed for map tiles + live/custom routes | - |
| Browser | Chrome, Edge, Firefox (any current version) | - |

Notes:
- Node.js is **not required** to run the website (see section 3).
- MATLAB is **only** needed for the optional MATLAB/Simulink track
  (section 15). The website itself is 100% Python.
- The 5 preset routes work offline (bundled data). Live map tiles and
  custom routes need internet.

## 2. Required software installations

### 2.1 Install Python (Windows)

1. Open <https://www.python.org/downloads/> and download the latest
   Python 3.12 installer (or open **Microsoft Store** and search
   "Python 3.12" - both work).
2. Run the installer. **Important:** tick the box
   **"Add python.exe to PATH"** on the first screen.
3. Click *Install Now* and finish.

Verify: open **PowerShell** (Start > type "powershell") and run:

```powershell
python --version
# expected: Python 3.10.x - 3.12.x
```

If "python" is not recognized in CMD, try `py --version`; if neither works,
re-run the installer and tick "Add to PATH", or see section 14.

### 2.2 Nothing else to install

The web server, simulation engine and frontend assets all ship inside this
ZIP. There is no database to install and no Node/npm step.

## 3. Python and Node.js setup

- **Python** is the only runtime - it powers both the API backend and the
  simulation. Section 5-7 below set it up inside a virtual environment.
- **Node.js**: optional. The frontend is a pre-built, dependency-free
  JavaScript app that the Python server serves directly, so Node is **not
  needed to run this project**. Install Node (from <https://nodejs.org>)
  only if you plan to add JS build tooling of your own.

## 4. How to extract the ZIP

1. Find `EV-Trip-Planner-Full-Website.zip` in your Downloads folder.
2. Right-click it > **Extract All...** > keep the suggested path
   (e.g. `C:\Users\<you>\Downloads\EV-Trip-Planner-Full-Website`) > Extract.
3. Open the extracted folder; you should see `run_server.py`,
   `start_windows.bat`, `requirements.txt`, `backend/`, `frontend/`,
   `data/`, `matlab/`, `docs/`, `tests/`.

> Avoid paths with unusual characters or a path deeper than ~200 characters.

## 5. How to create and activate a virtual environment

Open **PowerShell** in the extracted folder: click the address bar in File
Explorer, type `powershell` and press Enter. Then:

**PowerShell:**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
# if PowerShell blocks the script (red "running scripts is disabled" error):
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\venv\Scripts\Activate.ps1
```

**CMD (alternative):**

```cmd
python -m venv venv
venv\Scripts\activate.bat
```

Success looks like: your prompt now starts with `(venv)`.

## 6. How to install all Python dependencies

With `(venv)` active:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

This installs: fastapi, uvicorn, pydantic, numpy, pandas, scipy, requests
(+ matplotlib and plotly used by the optional CLI pipeline). Takes 1-3
minutes on a normal connection.

Verify:

```powershell
python -c "import fastapi, uvicorn, numpy, pandas, scipy; print('dependencies OK')"
```

## 7. How to install frontend dependencies

Nothing to do - the frontend ships pre-built. `frontend/vendor/` contains
Leaflet and Plotly locally, and `frontend/` is served by the Python server.
No `npm install`, no build step. (If you modify `frontend/js/*.js`, just
refresh the browser - there is no bundler.)

## 8. Environment variables and API key configuration

**No API keys are required for the existing open-data mode.** To enable the
optional TomTom live-traffic route comparison, copy `.env.example` to `.env`
and set `TOMTOM_API_KEY` to your key. The backend reads the key locally; it is
not sent to the browser. The app otherwise uses:

| Service | Key needed? |
| --- | --- |
| OSRM demo router | no |
| Nominatim geocoder | no |
| Open-Meteo elevation | no |
| Overpass (OSM) | no |
| OpenStreetMap tiles | no |

Optional configuration:

- Port/host: `python run_server.py --port 8080 --host 0.0.0.0`
- The Google Maps variant (`evtrip/fetch_route.py : google_maps_route`,
  MATLAB `fetchRouteGoogleMaps.m`) exists for parity with the original
  project brief and is **never called** by the website; it would use your
  own Google API key if you invoke it manually.

## 9. How to configure the database

**There is no database server.** Persistence is file-based:

- `data/routes/*.csv|*.json` - bundled + cached route tables (created
  automatically when you simulate a custom route)
- `data/stations_geocoded.csv` - curated charging-station table
- `data/routes_catalog.json` - preset definitions

To reset all cached data, delete files in `data/routes/` (the 5 bundled
presets will be re-downloaded live, or restore them from the ZIP).
Nothing else to configure.

## 10. How to start the backend server

The backend and frontend run in the same process (one port).

**Option A - one click (Windows):** double-click `start_windows.bat`
(first run creates venv + installs dependencies automatically, then starts
the server).

**Option B - terminal:** with `(venv)` active:

```powershell
python run_server.py
```

You should see:

```
==================================================================
  EV TRIP PLANNER
  Website + API : http://127.0.0.1:8000
  API docs      : http://127.0.0.1:8000/docs
  Stop server   : Ctrl+C
==================================================================
```

The browser opens automatically (use `--no-browser` to disable).
If port 8000 is busy it picks 8001, 8002 ... up to 8020.

## 11. How to start the frontend server

Not applicable - the frontend is served by the backend at the same URL
(step 10). In production-style terms: the FastAPI app mounts the static SPA
at `/` and the JSON API under `/api/*`.

## 12. How to access the website in a browser

Open <http://127.0.0.1:8000> (or the URL printed by step 10).

What you should see within ~1 minute:
1. "API online" pill in the top-right corner.
2. The Pune-Mumbai demo runs automatically; a progress panel shows live
   stages ("Simulating Eco mode...", "Fetching live charging stations...").
3. The dashboard appears: KPI cards, India map with the route, elevation
   profile, SOC chart, driving cycle, mode table, charging sections.

The Swagger API docs are at <http://127.0.0.1:8000/docs>.

## 13. How to run the EV simulation

**In the UI (recommended):**
1. *Route*: pick a preset corridor (Pune to Mumbai, Pune to Goa via
   Kolhapur, Mumbai to Ahmedabad, ...) or choose "Custom route" and type
   any two cities (autocomplete suggests real places; "Via" is optional).
2. *Driving style*: Eco / Normal / Sport; traffic scenario (off-peak /
   evening peak); start-SOC slider; charging-optimization toggle.
3. Click **Run simulation**. Presets finish in ~20-60 s (bundled data);
   custom routes fetch live map data first and take 1-3 minutes the first
   time (cached afterwards). Switching mode buttons re-renders instantly
   without re-simulating.

**REST API (for integration/testing):**

```powershell
# start a job
$body = '{"preset_id":"pune_goa","mode":"Normal","soc0":0.95,"congestion":"offpeak"}'
$job = (Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/simulate" `
        -ContentType "application/json" -Body $body)
$job.job_id

# poll until status=done (repeat every 2 s)
Invoke-RestMethod "http://127.0.0.1:8000/api/jobs/$($job.job_id)"
```

**Offline CLI pipeline (optional, figures + static dashboard HTML):**

```powershell
python cli\run_all.py --help
python cli\run_all.py            # writes results/figures, CSVs, dashboard.html
```

**Self-test:**

```powershell
python tests\api_smoke_test.py --url http://127.0.0.1:8000
```

## 14. How to troubleshoot common errors

| Symptom | Cause | Fix |
| --- | --- | --- |
| `python` not recognized | PATH not set | reinstall Python with "Add to PATH" ticked; or use the Microsoft Store installer; or use `py` instead of `python` |
| PowerShell refuses `.\venv\Scripts\Activate.ps1` | execution policy | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then retry; or use CMD `venv\Scripts\activate.bat` |
| `pip install` fails with SSL/network errors | proxy/firewall/AV | try again; corporate proxy: `pip install --proxy http://user:pass@proxy:port -r requirements.txt` |
| `python run_server.py` prints "Missing Python packages" | deps installed outside venv | activate venv (section 5), repeat section 6 |
| Browser shows nothing / "API offline" | server not running, or wrong port | check the terminal URL printed at startup; Windows Firewall prompt: click Allow |
| Port already in use | another app owns 8000 | the launcher auto-picks 8001+; or `python run_server.py --port 8090` |
| Simulation error "Place not found" | geocoder cannot resolve the text | use "City, State" (e.g. "Nashik, Maharashtra"); pick from the autocomplete suggestions |
| "Map services unreachable" | internet down / blocked | check connection; use preset routes (bundled data) meanwhile |
| Map tiles grey/blank | no internet (tiles are live) | simulation + charts still work from bundled data; reconnect for tiles |
| Live chargers missing on the map | Overpass momentarily down | noted in the UI; bundled corridor data still used; retry later |
| Very slow custom route (2-3 min) | live elevation + speed-limit fetch | normal for the first run; result is cached - the second run is fast |
| MATLAB `movfun`/`webread` errors | old MATLAB | use R2021b+; see section 15 |
| Antivirus slows startup | real-time scanning of venv | add the project folder to exclusions |

Still stuck? Run the smoke test (section 13) and check
`TESTING-REPORT.md` for the validated environment.

## 15. How to run the MATLAB implementation separately

The MATLAB track is independent of the website and ships unchanged.

1. **Requirements**: MATLAB R2021b or newer. No toolboxes are required for
   the core workflow (the DP optimizer and figures are base MATLAB; note
   that `visualizeResults.m` uses `geoplot` only if the Mapping Toolbox is
   present, and VVC/Simulink model generation needs Powertrain Blockset +
   Virtual Vehicle Composer, which are Simulink add-ons).
2. **Open the project**: in MATLAB, `cd` into the extracted folder's
   `matlab/` directory:

   ```matlab
   cd('C:\Users\<you>\Downloads\EV-Trip-Planner-Full-Website\matlab')
   ```

3. **Run the end-to-end demo** (fetches real open data or uses cache):

   ```matlab
   runDemo            % route fetch -> cycle -> simulation -> figures
   ```

4. **Compare driving modes** and **optimize charging**:

   ```matlab
   compareDrivingModes            % Eco vs Normal vs Sport
   % charging demo: see runDemo.m, which calls optimizeCharging.m
   ```

5. **Launch the interactive uifigure app**:

   ```matlab
   tripPlannerApp
   ```

6. **Simulink / Virtual Vehicle Composer workflow**: follow
   `docs\simulink_integration.md` - generate a BEV model in VVC, load the
   exported driving-cycle `.mat` into a Driving Cycle Source block, run and
   compare against `simulateBEV` outputs. The cycle export tool is
   `exportSimulinkCycle.m` (writes timeseries `.mat`, plus KML with the
   Mapping Toolbox).
7. **Internet note**: `fetchRouteData.m` uses the same open services
   (OSRM / Nominatim / Open-Meteo / Overpass). Without internet, it falls
   back to cached route CSVs when present.

---

## Quick reference (the 3-command path)

```powershell
# 1. inside the extracted folder - create + activate venv
python -m venv venv; .\venv\Scripts\Activate.ps1

# 2. install dependencies
python -m pip install -r requirements.txt

# 3. start the website (opens http://127.0.0.1:8000 automatically)
python run_server.py
```

Or simply double-click `start_windows.bat`.
